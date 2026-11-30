"""行情业务层（未来可独立成 market-service）。"""
from __future__ import annotations

from datetime import date, timedelta

from app.core.config import settings
from app.domains.market import storage
from app.domains.market.providers import (
    DEMO_UNIVERSE, DataProvider, SymbolInfo, get_provider, provider_status,
)
from app.infra.db import get_db
from app.infra.tasks import TaskContext, runner


def resolve_universe(universe: str) -> list[SymbolInfo]:
    """把标的池名称解析成标的列表（不联网，只读本地注册表）。"""
    with get_db() as db:
        if universe == "custom" or universe.startswith("custom:"):
            codes = [c.strip() for c in universe.split(":", 1)[1].split(",")] if ":" in universe else []
            return [SymbolInfo(symbol=c, name=c) for c in codes if c]
        rows = db.execute(
            "SELECT symbol,name,exchange,board FROM symbols WHERE market='cn' ORDER BY symbol"
        ).fetchall()
    if rows:
        return [SymbolInfo(symbol=r["symbol"], name=r["name"], exchange=r["exchange"],
                           board=r["board"]) for r in rows]
    return [SymbolInfo(symbol=s, name=n) for s, n in DEMO_UNIVERSE]


def update_symbols_table(infos: list[SymbolInfo]) -> None:
    with get_db() as db:
        for i in infos:
            db.execute(
                """INSERT INTO symbols(market,symbol,name,exchange,board,is_active,updated_at)
                   VALUES(?,?,?,?,?,1,datetime('now'))
                   ON CONFLICT(market,symbol) DO UPDATE SET name=excluded.name,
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
    infos = prov.list_symbols(universe, sample)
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


def bars(symbol: str, start: str, end: str) -> list[dict]:
    return storage.bars_for_chart(symbol, start or "1990-01-01", end or date.today().isoformat())


def latest_date() -> str | None:
    cov = storage.coverage()
    return cov.get("end")


__all__ = ["resolve_universe", "start_update", "providers", "overview", "bars", "latest_date"]
