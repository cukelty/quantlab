"""行情业务层（未来可独立成 market-service）。"""
from __future__ import annotations

from datetime import date

from app.core.config import settings
from app.domains.market import storage
from app.domains.market.providers import (
    DataProvider, SymbolInfo, base_symbols, board_of, get_provider, provider_status,
)
from app.infra.db import get_db
from app.infra.tasks import TaskContext, runner


def resolve_universe(universe: str) -> list[SymbolInfo]:
    """把标的池名称解析成标的列表（只读本地注册表，不联网）。

    支持的写法：
    - `demo`            30 只演示池（固定，不随全市场同步而膨胀）
    - `all`             全部在市标的（清单已同步时约 5500 只）
    - `index:000300`    指数成分，按 universe_members 的时点区间取（需先拍快照）
    - `hs300`/`zz500`   上面两个常用池的别名
    - `custom:600519,000001`  临时指定
    """
    alias = {"hs300": "index:000300", "zz500": "index:000905", "zz1000": "index:000852"}

    with get_db() as db:
        if universe == "custom" or universe.startswith("custom:"):
            codes = [c.strip() for c in universe.split(":", 1)[1].split(",")] if ":" in universe else []
            return [SymbolInfo(symbol=c, name=c, exchange=board_of(c)[0], board=board_of(c)[1])
                    for c in codes if c]

        if universe == "demo":
            return base_symbols("demo")

        key = alias.get(universe, universe)

        if key.startswith("index:"):
            today = date.today().isoformat()
            rows = db.execute(
                """SELECT m.symbol AS symbol, COALESCE(s.name, m.symbol) AS name,
                          COALESCE(s.exchange,'SH') AS exchange, COALESCE(s.board,'main') AS board
                   FROM universe_members m
                   LEFT JOIN symbols s ON s.market='cn' AND s.symbol=m.symbol
                   WHERE m.universe=? AND m.start_date<=? AND (m.end_date IS NULL OR m.end_date>=?)
                   ORDER BY m.symbol""",
                (key, today, today),
            ).fetchall()
            if not rows:
                raise ValueError(
                    f"标的池 {key} 还没有成分快照。请先执行 `python -m app.cli universe snapshot "
                    f"{key.split(':', 1)[1]}`（或在数据中心点「同步成分」）"
                )
            return [SymbolInfo(symbol=r["symbol"], name=r["name"],
                               exchange=r["exchange"], board=r["board"]) for r in rows]

        if key == "all":
            rows = db.execute(
                """SELECT symbol,name,exchange,board FROM symbols
                   WHERE market='cn' AND COALESCE(is_active,1)=1 ORDER BY symbol"""
            ).fetchall()
            if rows:
                return [SymbolInfo(symbol=r["symbol"], name=r["name"], exchange=r["exchange"],
                                   board=r["board"]) for r in rows]
            return base_symbols("demo")

        # 其余池名：若快照表里有同名池，按快照取；否则退回演示池
        today = date.today().isoformat()
        rows = db.execute(
            """SELECT symbol FROM universe_members
               WHERE universe=? AND start_date<=? AND (end_date IS NULL OR end_date>=?)
               ORDER BY symbol""",
            (key, today, today),
        ).fetchall()
        if rows:
            return [SymbolInfo(symbol=r["symbol"], name=r["symbol"]) for r in rows]

    # 走到这里说明池名谁都不认识。以前这里 return base_symbols("demo")，
    # 于是 "hs3000"（多打一个 0）会安静地在 30 只演示股上跑完并显示成功 ——
    # 池名拼错必须炸，不能拿演示池顶包。
    raise ValueError(
        f"未知标的池「{universe}」。可用写法：demo / all / hs300 / zz500 / zz1000 / "
        f"index:<代码>（如 index:000300）/ custom:<代码,代码>"
    )


def update_symbols_table(infos: list[SymbolInfo]) -> None:
    with get_db() as db:
        for i in infos:
            db.execute(
                """INSERT INTO symbols(market,symbol,name,exchange,board,is_active,updated_at)
                   VALUES(?,?,?,?,?,1,datetime('now'))
                   ON CONFLICT(market,symbol) DO UPDATE SET
                     -- custom 池只有代码没有名字，别把 symbols 表里已有的名称冲成股票代码
                     name=CASE WHEN excluded.name IS NULL OR excluded.name=''
                                    OR excluded.name=excluded.symbol
                               THEN symbols.name ELSE excluded.name END,
                     exchange=excluded.exchange, board=excluded.board, updated_at=excluded.updated_at""",
                (i.market, i.symbol, i.name, i.exchange, i.board),
            )


DEFAULT_START = "2018-01-01"


def run_update(ctx: TaskContext, payload: dict) -> dict:
    """【任务】拉取并落地行情。

    payload: {universe, provider, start, end, symbols?}
    """
    universe = payload.get("universe") or settings.default_universe
    provider_name = payload.get("provider") or settings.default_provider
    start = payload.get("start") or DEFAULT_START
    end = payload.get("end") or date.today().isoformat()
    sample = int(payload.get("sample_size") or settings.universe_sample_size)

    ctx.report(1, f"连接数据源 {provider_name} ...")
    prov: DataProvider = get_provider(provider_name)
    ok, msg = prov.available()
    fallback = False
    if not ok:
        ctx.log(f"数据源不可用（{msg}），降级为 synthetic 演示数据")
        from app.domains.market.providers import SyntheticProvider
        prov = SyntheticProvider()
        fallback = True

    ctx.report(3, f"解析标的池 {universe} ...")
    # 优先用本地池定义：保证"抓进来的标的"和"回测时解析出的标的"是同一份，
    # 否则会出现"抓了 300 只、回测只用 30 只"这种静默不一致。
    infos = []
    try:
        infos = resolve_universe(universe)
    except ValueError as exc:
        ctx.log(f"本地池解析失败（{exc}），改由数据源解析")
    if not infos:
        infos = prov.list_symbols(universe, sample)
    if universe == "demo":
        infos = infos[:sample]
    if not infos:
        return {"updated": 0, "message": "标的池为空"}
    update_symbols_table(infos)

    total = len(infos)
    results, failed = [], []
    for i, info in enumerate(infos, start=1):
        try:
            df = prov.fetch_daily(info.symbol, start, end)
            if df.empty:
                failed.append({"symbol": info.symbol, "reason": "无数据"})
            else:
                results.append(storage.upsert_bars("cn", "1d", info.symbol, df, prov.name))
        except Exception as exc:  # noqa: BLE001
            failed.append({"symbol": info.symbol, "reason": str(exc)[:120]})
        ctx.report(3 + 95 * i / total, f"更新 {info.symbol} {info.name}（{i}/{total}）")
        if prov.name == "akshare":
            import time
            time.sleep(0.6)  # 免费接口节流，避免被封

    return {
        "updated": len(results),
        "failed": len(failed),
        "provider": prov.name,
        "fallback": fallback,
        "rows": sum(r["rows"] for r in results),
        "details": results,
        "errors": failed[:10],
        "range": [start, end],
    }


runner.register("market.update", run_update)


def run_fundamentals(ctx: TaskContext, payload: dict) -> dict:
    """PIT 财务数据同步（按报告期拉业绩报表）。"""
    from app.domains.market import fundamentals

    start_year = int(payload.get("start_year") or 2019)
    end_year = payload.get("end_year")
    out = fundamentals.sync_range(start_year, end_year, progress=ctx.report)
    ok = [r for r in out if r.get("rows")]
    return {
        "periods": len(out),
        "ok": len(ok),
        "rows": sum(r.get("rows", 0) for r in ok),
        "errors": [r for r in out if r.get("error")][:10],
    }


runner.register("market.fundamentals", run_fundamentals)


def start_fundamentals(start_year: int = 2019, end_year: int | None = None) -> str:
    return runner.submit("market.fundamentals",
                         {"start_year": start_year, "end_year": end_year},
                         message="等待拉取财务数据")


def run_audit(ctx: TaskContext, payload: dict) -> dict:
    """行情体检：逐只票查缺口/零成交/OHLC/复权跳变，结果落 datasets。"""
    from app.domains.market import audit

    symbols = payload.get("symbols")
    out = audit.audit_all(symbols, progress=ctx.report)
    return out


runner.register("market.audit", run_audit)


def start_audit(symbols: list[str] | None = None) -> str:
    return runner.submit("market.audit", {"symbols": symbols}, message="等待体检")


def start_update(universe: str, provider: str, start: str, end: str, sample_size: int) -> str:
    return runner.submit(
        "market.update",
        {"universe": universe, "provider": provider, "start": start, "end": end,
         "sample_size": sample_size},
        message="等待执行",
    )


def providers() -> list[dict]:
    return provider_status()


def overview() -> dict:
    return {
        "coverage": storage.coverage(),
        "datasets": storage.dataset_summary(),
    }


def bars(symbol: str, start: str, end: str, market: str = "cn", freq: str = "1d") -> list[dict]:
    """单标的 K 线。market/freq/symbol 会被拼进文件路径，storage 层做白名单校验。"""
    return storage.bars_for_chart(symbol, start or "1990-01-01",
                                  end or date.today().isoformat(), market=market, freq=freq)


def latest_date() -> str | None:
    cov = storage.coverage()
    return cov.get("end")


__all__ = ["resolve_universe", "start_update", "providers", "overview", "bars", "latest_date"]
