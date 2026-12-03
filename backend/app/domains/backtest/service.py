"""回测业务层：提交、执行、落盘、查询。"""
from __future__ import annotations

import hashlib
import itertools
import json
import logging
import os
import re
import shutil
from datetime import date, datetime

import pandas as pd

from app.core.config import settings
from app.domains.backtest import CALC_ERA, ENGINE_VERSION
from app.domains.backtest.engine import BENCHMARK_MODES, Cancelled as EngineCancelled, run_backtest
from app.domains.backtest.rules import CostConfig
from app.domains.market import service as market_service
from app.domains.market import storage
from app.domains.strategy import loader

from app.domains.auth import service as auth
from app.domains.strategy import service as strategy_service

from app.infra.db import get_db
from app.infra.tasks import TaskCancelled, TaskContext, runner

logger = logging.getLogger("quantlab.backtest")


def _write_json_atomic(path, payload) -> None:
    """先写临时文件再 replace：进程被 kill 也不会留下半截 JSON。

    和 parquet / findings 的写法保持一致；回测结果文件动辄几 MB，
    直接 write_text 中途失败会把"一份完整的历史结论"变成无法解析的垃圾。
    """
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def validate_window(start: str, end: str) -> str | None:
    """提交时就拦掉明显错的区间。

    以前这些情况会被当成正常任务排队，跑完才在后台报"本地 0 只行情，去拉数据吧"——
    用户照着提示抓了半小时数据，回来发现是自己把起止日期写反了。
    """
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        return f"日期必须是 YYYY-MM-DD（收到 {start} ~ {end}）"
    if s > e:
        return f"开始日期 {start} 晚于结束日期 {end}"
    if s > date.today():
        return f"开始日期 {start} 在未来，没有行情可回测"
    if (e - s).days < 90:
        return f"区间只有 {(e - s).days} 天：引擎要求至少 60 个交易日，请拉到 90 天以上"
    return None


def precheck(universe: str, benchmark: str) -> str | None:
    """池名和基准口径在提交时就判 —— 这两样错了，后台跑再久也不会对。"""
    from app.domains.market import service as market_service

    try:
        market_service.resolve_universe(universe)
    except ValueError as exc:
        return str(exc)
    if benchmark in BENCHMARK_MODES or benchmark.startswith("index:"):
        return None
    return (f"未知基准口径「{benchmark}」。可用：ew_bh / ew_daily / none / index:<代码>"
            f"（如 index:000300）")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _dividend_adjust(benchmark: str, metrics: dict, *, same_side: bool = False) -> dict | None:
    """把"基准是价格指数"这件事量化出来。

    策略净值按 adj_factor 补了股数（含分红），基准是价格指数（不含分红）。
    两边差的就是这只指数的股息率，所以 `excess_cagr` 系统性高估了这么多。
    不是估计值：股息率取自中证官方估值表（科创50 0.26% / 沪深300 2.94% / 上证50 3.44%）。

    对 `excess_cagr_vs_ew` 不做修正——那个基准是同一批股票、同一套 adj_factor，
    口径本来就一致，动了反而会引入新偏差。

    `same_side=True` 用于指数回测：策略持有的就是这条价格指数，
    买卖两边都不含分红，超额口径一致，不能扣（扣了等于凭空减掉收益）。
    """
    if not str(benchmark).startswith("index:"):
        return None
    from app.domains.market import index_sync

    code = str(benchmark).split(":", 1)[1]
    y = index_sync.div_yield(code)
    if not y:
        return None
    raw = metrics.get("excess_cagr")
    adj = None
    if raw is not None:
        adj = round(float(raw), 4) if same_side else round(float(raw) - float(y), 4)
    return {
        "index": code,
        "yield": round(float(y), 6),
        "excess_raw": None if raw is None else round(float(raw), 4),
        "excess_adj": adj,
        "same_side": same_side,
        "source": "中证指数官方估值表（股息率1，最近一次同步）",
    }


def data_snapshot_id() -> str:
    """行情内容指纹（不是元数据哈希）。见 storage.data_fingerprint。"""
    return storage.data_fingerprint()


def compute_run_id(sid: str, version: str, params: dict, universe: str,
                   start: str, end: str, cost: dict, benchmark: str = "ew_bh",
                   engine: str = "auto", owner: str | None = None) -> str:
    """run_id = 配置内容哈希。

    owner 只在多用户模式（鉴权开启、有归属）下进哈希：两个人的相同配置是两次
    独立的回测，不能共用一条记录——否则 B 会命中 A 的缓存、直接看到 A 的结果，
    而这条记录的归属还是 A。单机模式（owner 为 None）不进哈希，历史 id 不变。
    """
    body = {"e": ENGINE_VERSION, "s": sid, "v": version, "p": params, "u": universe,
            "a": start, "b": end, "c": cost, "m": benchmark, "d": data_snapshot_id(),
            "g": engine}
    if owner:
        body["o"] = owner
    payload = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def resolve_benchmark(benchmark: str, start: str, end: str):
    """基准口径校验 + 指数序列加载。

    指数基准必须真的有一份日线，否则宁可报错也不要偷偷退回 ew_bh ——
    那会让"跑赢沪深300"这句话变成假话。
    """
    from app.domains.backtest.engine import is_index_benchmark
    from app.domains.market import index_sync

    if is_index_benchmark(benchmark):                     # 先判指数，再判内置口径
        code = benchmark.split(":", 1)[1]
        series = index_sync.index_close(code, start, end)
        if series.empty:
            raise ValueError(
                f"基准指数 {code} 还没有本地日线。先同步："
                f"`python -m app.cli index {code}` 或 POST /api/market/index/sync?code={code}"
            )
        return series
    if benchmark in BENCHMARK_MODES:
        return None
    raise ValueError(f"未知基准口径: {benchmark}")


def _pick_engine(requested: str | None, n_symbols: int) -> str:
    """引擎选择：auto 一律走逐日引擎（loop）。

    历史上 auto 在标的数 ≥300 时切向量引擎"提速"，但向量引擎不模拟整手/停牌/
    涨跌停/成交量上限，印花税与冲击成本也是近似式 —— 用它给 hs300/zz500 出
    "策略有效/无效"的结论，等于把不可成交的收益算进净值。
    实测 loop 在 300 只 × 8 年约 1 秒，并没有慢到需要这个近似。

    因此：vector 只在显式请求（engine="vector"）时使用，结果里标 approximate，
    并明确"不可用于策略有效性判定"。
    """
    return "vector" if requested == "vector" else "loop"


def _load_data(symbols: list[str], start: str, end: str,
               universe: str = "") -> tuple[dict[str, pd.DataFrame], list[str], dict]:
    """加载行情的唯一入口。

    报错必须能指导下一步操作：用户看到"本地无行情数据"根本不知道是缺 500 只、
    缺哪几只、要跑多久。这里把池子名、缺多少、缺了谁、怎么补一次说清。
    """
    from app.domains.market import audit

    # 数据质量门禁：体检判 broken 的标的直接拦下（它们的"价格"本身就不可信），
    # warn 放行但把问题带进结果 —— 让人知道自己读的结论建立在什么数据上。
    # 门禁按回测窗口判定：窗口之外的数据问题不否决这次回测
    allowed, blocked, warns, ignored = audit.gate(symbols, start, end)
    if blocked:
        logger.warning("数据体检未通过，已排除 %d 只：%s", len(blocked), ",".join(blocked[:8]))
    if not allowed:
        raise ValueError(
            f"池「{universe or 'custom'}」的 {len(symbols)} 只标的全部未通过数据体检（broken）："
            f"{','.join(blocked[:8])}。先重拉这些标的的行情："
            f"`python -m app.cli fetch --universe {universe or 'demo'} --provider akshare "
            f"--start {start} --end {end}`，或到【数据中心 → 数据体检】看具体问题。"
        )
    symbols = allowed

    total = len(symbols)
    panel = storage.load_panel(symbols, start, end)
    with_bars = set()
    if panel:
        valid = panel["close"].notna().any()
        with_bars = {s for s in symbols if bool(valid.get(s, False))}

    if not with_bars:
        raise ValueError(
            f"池「{universe or 'custom'}」共 {total} 只成分，本地 0 只有 {start}~{end} 的行情。"
            f"先在【数据中心 → 更新行情数据】选这个池拉一次，"
            f"或 `python -m app.cli fetch --universe {universe or 'demo'} --provider akshare "
            f"--start {start} --end {end}`（约 {max(1, total // 28)} 分钟）。"
        )

    missing = [s for s in symbols if s not in with_bars]
    keep = [s for s in symbols if s in with_bars]
    bias = _universe_bias(missing, start, end)
    # 池子原始规模：walk-forward / 扫描的 summary 结果里没有 symbols 列表，
    # 可信度检查要拿它当分母，否则"排除 1 只"会被算成 100%。
    bias["universe_n"] = total
    # 成分口径必须声明：指数成分存的是"拍快照那一天"的名单，却要回溯到 start。
    # 期间新纳入的票在它们进池之前也被当成候选，这是幸存者偏差里最难量化的一块，
    # 只能显式标记（docs/09 已列为"已声明的已知限制"，不做伪成分重建）。
    bias.update(_snapshot_flag(universe, start))
    if blocked or warns or ignored:
        bias["quality"] = {
            "blocked": blocked[:20], "blocked_n": len(blocked),
            "warn_n": len(warns), "warn_examples": warns[:5],
            "window_scoped": True,
            "ignored_outside_window": ignored[:20],
            "ignored_n": len(ignored),
            "note": (f"{len(blocked)} 只因数据体检不通过被排除" if blocked else "")
                    + (f"；{len(warns)} 只带告警放行（缺口/零成交等）" if warns else "")
                    + (f"；{len(ignored)} 只的体检问题在窗口外，已放行" if ignored else ""),
        }
    # ST 口径是近似的：名称表是"抓取当时的简称"，不是 PIT（docs/09 第 3 条已决定不追历史）。
    # 池里确实含 ST 时才提示，别让人以为 5% 涨跌停是精确的。
    try:
        from app.domains.market.names import is_st_name, name_frame
        nf = name_frame(pd.DatetimeIndex([pd.Timestamp(end)]), keep)
        st_hit = [c for c in nf.columns if is_st_name(nf[c].iloc[0])] if not nf.empty else []
    except Exception:
        st_hit = []
    if st_hit:
        q = bias.setdefault("quality", {"blocked": [], "blocked_n": 0,
                                        "warn_n": 0, "warn_examples": [], "note": ""})
        q["st_hint"] = (f"池内有 {len(st_hit)} 只当前简称带 ST（如 {', '.join(st_hit[:3])}）；"
                        f"5% 涨跌停是近似口径：简称取自抓取当时，非历史 PIT")

    if missing and len(missing) / total > 0.2:
        logger.warning("池「%s」缺 %d/%d 只行情（%s…），本次只用有数据的 %d 只；"
                       "缺得多会让结论偏向「活到今天的股票」",
                       universe or "custom", len(missing), total, ",".join(missing[:5]), len(keep))
    return {k: v[keep] for k, v in panel.items()}, keep, bias


_UNIVERSE_ALIAS = {"hs300": "index:000300", "zz500": "index:000905", "zz1000": "index:000852"}


def _snapshot_flag(universe: str, start: str) -> dict:
    """这个池的成分是历史 PIT，还是"今天拍的快照"？后者要明说。"""
    key = _UNIVERSE_ALIAS.get(universe, universe)
    if not universe or not key.startswith("index:"):
        return {}
    try:
        with get_db() as db:
            row = db.execute(
                """SELECT COUNT(*) n,
                          SUM(CASE WHEN end_date IS NOT NULL THEN 1 ELSE 0 END) hist,
                          MIN(start_date) mn
                   FROM universe_members WHERE universe=?""", (key,)).fetchone()
    except Exception:
        return {}
    n, hist, mn = (row["n"] or 0), (row["hist"] or 0), (row["mn"] or "")
    if not n:
        return {}
    if hist:
        return {"universe_is_current_snapshot": False,
                "universe_note": f"成分取自 universe_members（{n} 条，含历史区间）"}
    return {"universe_is_current_snapshot": True,
            "universe_note": (f"成分是 {mn} 的单日快照（{n} 只），按今天的名单回溯到 {start}；"
                              f"期间新纳入的成分在进池前也被当成候选，结论偏乐观")}


def holdout_info(start: str, end: str) -> dict:
    """留出集护栏：最后这段区间一旦被回测用过，就不再是干净的样本外。

    不拦你跑（研究要自由），但结果里会写清楚"这一段已经被看过"，
    评可信度时也会扣分 —— 否则"最后一年的表现"迟早变成第二个调参目标。
    """
    h = settings.holdout_start
    if not h or str(end) < h:
        return {"start": h, "used": False, "contaminated": False, "days": 0}
    lo = max(str(start), h)
    days = 0
    try:
        days = int(len(pd.bdate_range(lo, str(end))))
    except Exception:  # noqa: BLE001
        days = 0
    return {"start": h, "used": True, "contaminated": True, "days": days,
            "note": f"本区间包含留出集 {lo}~{end}（{days} 个交易日），这段之后不再干净"}


def _universe_bias(missing: list[str], start: str, end: str) -> dict:
    """把"缺了哪些、缺的是不是退市股"说清楚。

    幸存者偏差不是一句口号：如果回测区间内本来存在、后来退市的票一只都没有行情，
    那么所有"活下来"的票都被保留了，结论必然偏乐观。这里不假装能修好数据，
    至少把缺口量化出来，让人知道自己在读什么。
    """
    if not missing:
        return {"missing": 0, "missing_delisted": 0, "delisted_after_start": 0,
                "note": ""}
    placeholders = ",".join("?" for _ in missing)
    with get_db() as db:
        rows = db.execute(
            f"""SELECT symbol, delisted_date FROM symbols
                WHERE market='cn' AND symbol IN ({placeholders})""",
            missing,
        ).fetchall()
    delisted = {r["symbol"]: r["delisted_date"] for r in rows if r["delisted_date"]}
    in_window = [s for s, d in delisted.items() if d and d >= start]
    note = ""
    if in_window:
        note = (f"本池有 {len(in_window)} 只在回测区间内退市的标的没有本地行情"
                f"（如 {', '.join(in_window[:3])}），它们缺席会让结果偏乐观")
        logger.warning("幸存者偏差：%s", note)
    return {"missing": len(missing), "missing_delisted": len(delisted),
            "delisted_after_start": len(in_window), "note": note,
            "examples": in_window[:5]}


def _attach_fundamentals(panel: dict, meta: dict, symbols: list[str]) -> dict:
    """策略在 meta 里声明了 `fundamentals: ["roe", ...]` 才挂载 PIT 财务面板。

    刻意做成"显式声明"而不是"总是加载"：财务面板每多一个字段就多一次查库 + 多一份
    300×2000 的 DataFrame 进子进程 pickle，没人用的字段不值得付这个代价。
    """
    items = (meta or {}).get("fundamentals") or []
    if not items:
        return panel
    from app.domains.market import fundamentals as fund

    ctx_items = [i for i in items if i in fund.ITEMS]
    if not ctx_items:
        return panel
    return fund.attach(panel, ctx_items, symbols)


def _load_index_series(sid: str, panel) -> "pd.Series | None":
    """给声明了 `index` 的策略加载指数日线，并往前带预热。

    为什么必须预热：回测窗口只有 N 天，策略在第一天就要算 200 日均线。
    只在窗口内加载，前 200 天全是 NaN，策略会假装"没有状态"——
    这不是数据缺失，是我自己把数据切掉了。往前多取 500 个自然日（约 340 个交易日）。
    """
    meta = strategy_service.get_strategy(sid)
    code = (meta or {}).get("index")
    if not code:
        return None
    cal = panel["open"].index
    if not len(cal):
        return None
    from app.domains.market import index_sync

    start = (cal[0] - pd.Timedelta(days=500)).date().isoformat()
    end = cal[-1].date().isoformat()
    series = index_sync.index_close(str(code), start, end)
    if series is None or not len(series):
        raise ValueError(
            f"策略声明了基准指数 {code}，但本地没有它的日线。"
            f"先到【数据中心 → 指数日线】同步，或 `python -m app.cli index {code}`"
        )
    return series.astype(float)


def _generate(panel, symbols, sid, params, ctx: TaskContext):
    """在子进程里算信号（带超时与内存上限）。"""
    index_series = _load_index_series(sid, panel)
    if settings.strategy_isolation:
        from app.domains.backtest.sandbox import generate_weights

        ctx.report(38, "策略在隔离子进程中计算信号 ...")
        return generate_weights(panel, sid, params, index_series=index_series,
                                strategy_path=strategy_service.resolved_dir(sid))

    ctx.report(38, "策略计算信号（未隔离模式）...")
    from app.domains.backtest.context import Context

    module = loader.load_module(strategy_service.repo_path(sid), sid)
    strat = loader.instantiate(module, params)
    return strat.generate(Context(params=params, data=panel, calendar=panel["open"].index,
                                  index_data=index_series))


def _abort_run(run_id: str) -> None:
    """取消/中断时清掉半成品。

    只在 INSERT 之后、结果落盘之前调用。留一条永远 status='running' 的记录，
    列表就会一直显示"正在跑"，而它其实永远不会结束。
    """
    with get_db() as db:
        db.execute("DELETE FROM runs WHERE id=? AND status='running'", (run_id,))
    shutil.rmtree(settings.run_dir / run_id, ignore_errors=True)


def run_backtest_task(ctx: TaskContext, payload: dict) -> dict:
    sid = payload["strategy_id"]
    params = payload.get("params") or {}
    universe = payload.get("universe") or "demo"
    start = payload.get("start") or "2018-01-01"
    end = payload.get("end") or date.today().isoformat()
    benchmark = payload.get("benchmark") or "ew_bh"
    bench_index = resolve_benchmark(benchmark, start, end)
    cost = CostConfig(**{**CostConfig.from_settings().to_dict(), **(payload.get("cost") or {})})

    ctx.report(5, "校验参数 ...")
    meta = strategy_service.get_strategy(sid)
    # 没传的参数用 schema 默认值补齐 —— 参数扫描一直是这么做的，单次回测漏了，
    # 结果同一个策略"扫描能跑、直接跑报错"。
    params = {**strategy_service.defaults_from_schema(meta.get("params_schema") or {}), **params}
    errors = strategy_service.validate_params(meta.get("params_schema") or {}, params).get("errors", [])
    if errors:
        raise ValueError("参数校验失败: " + "; ".join(errors))

    version = meta.get("version", "untracked")
    engine_req = payload.get("engine") or "auto"
    # 先把"请求的引擎"解析成"实际引擎"，再算 run id：
    # 以前 run id 里存的是 auto，而 auto 会按标的数切到 vector —— 同一份配置
    # 在阈值改过之后会命中"另一次撮合方式"的缓存，数字悄悄不是同一套。
    engine_actual = _pick_engine(engine_req, 0)
    owner = ctx.owner or auth.current_user_id() or None
    run_id = compute_run_id(sid, version, params, universe, start, end,
                            cost.to_dict(), benchmark, engine_actual, owner)
    # 记在 ctx 上，任务是"半路炸了"时由外层 guard 把 runs 行改成 failed，
    # 否则列表会永远显示"正在跑"。
    ctx.run_id = run_id

    with get_db() as db:
        row = db.execute("SELECT * FROM runs WHERE id=? AND status='success'", (run_id,)).fetchone()
    if row and row["result_path"] and (settings.run_dir / row["result_path"]).exists():
        ctx.report(100, "命中相同配置的历史回测，直接复用")
        try:
            cached = json.loads(row["metrics"] or "{}")
        except json.JSONDecodeError:
            cached = {}
        return {"run_id": run_id, "reused": True, "metrics": cached}

    ctx.report(15, "加载行情 ...")
    sym_infos = market_service.resolve_universe(universe)
    symbols = [s.symbol for s in sym_infos]
    panel, symbols, bias = _load_data(symbols, start, end, universe)
    panel = _attach_fundamentals(panel, meta, symbols)
    if len(panel["open"].index) < 60:
        raise ValueError("可用交易区间不足 60 个交易日")

    with get_db() as db:
        db.execute(
            """INSERT INTO runs(id,strategy_id,strategy_version,engine_version,calc_era,params,universe,
                 start_date,end_date,cost_config,data_snapshot,status,created_at,user_id,purpose)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET status='running', created_at=excluded.created_at,
                 calc_era=excluded.calc_era""",
            (run_id, sid, version, ENGINE_VERSION, CALC_ERA, json.dumps(params, ensure_ascii=False),
             universe, start, end, json.dumps(cost.to_dict()), data_snapshot_id(), "running", _now(),
             owner or "local", payload.get("purpose") or "manual"),
        )

    try:
        weights = _generate(panel, symbols, sid, params, ctx)
    except TaskCancelled:
        _abort_run(run_id)
        raise

    engine = engine_actual
    ctx.report(55, f"撮合 {len(symbols)} 只标的，{len(panel['open'].index)} 个交易日（{engine} 引擎）...")
    if engine == "vector":
        from app.domains.backtest.engine_vec import run_backtest_fast
        result = run_backtest_fast(panel, symbols, weights, cost, start, end, benchmark,
                                   benchmark_index_close=bench_index)
    else:
        try:
            result = run_backtest(panel, symbols, params=params, cfg=cost, start=start, end=end,
                                  meta={"strategy": sid, "run_id": run_id, "version": version},
                                  weights=weights, benchmark=benchmark,
                                  benchmark_index_close=bench_index,
                                  should_stop=ctx.cancelled)
        except EngineCancelled as exc:      # 引擎里发现的取消，转成任务层的取消状态
            _abort_run(run_id)
            raise TaskCancelled(str(exc)) from exc

    ctx.report(85, "生成报告 ...")
    rel = f"{run_id}/result.json"
    out_dir = settings.run_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    name_map = {s.symbol: s.name for s in sym_infos}
    payload_out = {
        "run_id": run_id,
        "engine_version": ENGINE_VERSION,
        # 哪个引擎跑的必须留痕：loop 和 vector 的成交假设略有差别，数字不能"来源不明"
        "engine": engine,
        "strategy": {"id": sid, "name": meta.get("name"), "version": version},
        "params": params,
        "universe": universe,
        "symbols": [{"symbol": s, "name": name_map.get(s, s)} for s in symbols],
        "start": start, "end": end,
        "cost": cost.to_dict(),
        "benchmark": benchmark,
        "benchmark_is_index": benchmark.startswith("index:"),
        "benchmark_dividend": _dividend_adjust(benchmark, result.metrics),
        # 数据缺口本身也是结论的一部分：缺了多少、缺的是不是退市股
        "data_bias": bias,
        # 哪个撮合引擎、用了哪些规则，必须写在结果里 ——
        # 向量引擎不判涨跌停/整手/停牌，和逐日引擎不是同一套规则
        "holdout": holdout_info(start, end),
        "engine_rules": ({"limit_up_down": True, "lot_size": True, "suspension": True,
                          "st_limit": True, "note": "逐日逐单撮合，A 股规则完整"}
                         if engine != "vector" else
                         {"limit_up_down": False, "lot_size": False, "suspension": False,
                          "st_limit": False,
                          "note": "向量引擎按权重换仓，不模拟涨跌停/整手/停牌，只适合筛苗子"}),
        # 一句话口径说明：跨结果对比时先看这一行，再看数字。
        # auto 现在一律走 loop；带 approximate 的记录是显式选了 vector 的，
        # 不能和逐日撮合的结果放在一张表里排名。
        "engine_note": ("逐日逐单撮合：含涨跌停/整手/停牌/T+1/量能上限，可用于结论"
                        if engine != "vector" else
                        "向量近似撮合：未模拟涨跌停/整手/停牌/量能，成本为一阶近似，"
                        "仅用于筛苗子，不得作为策略有效性结论"),
        "engine_approximate": engine == "vector",
        "data_snapshot": data_snapshot_id(),
        "metrics": result.metrics,
        "timeline": result.timeline,
        "yearly": result.yearly,
        "monthly": result.monthly,
        "trades": result.trades,
        "positions": result.positions,
        "stats": result.stats,
    }
    # 收益归因：把"跑赢多少"拆成市场/规模/价值/动量四个 beta 加残差。
    # 算不出来（样本不足、指数回测）不影响回测本身，attribution 段里会写明原因。
    from app.domains.backtest.attribution import attribution_block

    payload_out["attribution"] = attribution_block(
        result.timeline, universe=universe,
        excess_vs_ew=result.metrics.get("excess_cagr_vs_ew"), is_index=False,
        symbols=symbols, start=start, end=end,
    )
    # 评级必须在落盘之前算 —— 否则接口读回来的 result.json 里没有它，
    # 详情页的检查表永远是空的（这个顺序踩过一次坑）。
    from app.domains.backtest.credibility import credibility

    payload_out["credibility"] = credibility(result.metrics, payload_out)
    _write_json_atomic(out_dir / "result.json", payload_out)
    with get_db() as db:
        db.execute(
            "UPDATE runs SET status='success', metrics=?, result_path=?, finished_at=? WHERE id=?",
            (json.dumps(result.metrics, ensure_ascii=False), rel, _now(), run_id),
        )
    return {"run_id": run_id, "metrics": result.metrics, "reused": False}


def _recover_run_on_failure(fn):
    """任务异常收尾：把 runs 行从 running 改成 failed。

    `TaskCancelled` 有 `_abort_run` 专门处理（删记录+清目录）；其余异常
    （数据缺失、引擎报错）以前只把 tasks 行标 failed，runs 行停在 running，
    列表里那条记录永远"正在跑"、也永远不会被复用/清理。
    """

    def wrapper(ctx, payload):
        try:
            return fn(ctx, payload)
        except Exception:
            rid = getattr(ctx, "run_id", None)
            if rid:
                with get_db() as db:
                    db.execute(
                        "UPDATE runs SET status='failed', finished_at=? WHERE id=? AND status='running'",
                        (_now(), rid),
                    )
            raise

    return wrapper


runner.register("backtest.run", _recover_run_on_failure(run_backtest_task))


def run_index_task(ctx: TaskContext, payload: dict) -> dict:
    """单指数回测：仓位 × 指数日收益，不撮合。

    和 `run_backtest_task` 刻意分成两条路径：个股引擎要做整手/最小金额/涨跌停/停牌，
    指数没有这些概念；硬塞进同一个函数，会在每一步都写 `if index` 分支。
    """
    from app.domains.backtest import index_engine

    sid = payload["strategy_id"]
    code = (payload.get("index") or "").strip().lstrip(".")
    if not code:
        raise ValueError("必须指定指数代码（如 000300 / NDX）")
    params = payload.get("params") or {}
    start = payload.get("start") or "2015-01-01"
    end = payload.get("end") or date.today().isoformat()
    cost_rate = float(payload.get("cost_rate") or index_engine.DEFAULT_COST_RATE)
    cost = CostConfig(**{**CostConfig.from_settings().to_dict(), **(payload.get("cost") or {})})

    ctx.report(5, "校验参数 ...")
    meta = strategy_service.get_strategy(sid)
    supports = meta.get("supports") or ["panel"]
    if "index" not in supports:
        raise ValueError(
            f"策略「{meta.get('name') or sid}」只支持股票池选股，不能用于单指数回测。"
            f"请选择 supports 含 index 的策略。")
    params = {**strategy_service.defaults_from_schema(meta.get("params_schema") or {}), **params}
    errors = strategy_service.validate_params(meta.get("params_schema") or {}, params).get("errors", [])
    if errors:
        raise ValueError("参数校验失败: " + "; ".join(errors))

    version = meta.get("version", "untracked")
    universe = f"idx:{code}"
    cost_payload = {**cost.to_dict(), "cost_rate": cost_rate}
    owner = ctx.owner or auth.current_user_id() or None
    run_id = compute_run_id(sid, version, params, universe, start, end,
                            cost_payload, f"index:{code}", "index", owner)

    with get_db() as db:
        row = db.execute("SELECT * FROM runs WHERE id=? AND status='success'", (run_id,)).fetchone()
    if row and row["result_path"] and (settings.run_dir / row["result_path"]).exists():
        ctx.report(100, "命中相同配置的历史回测，直接复用")
        try:
            cached = json.loads(row["metrics"] or "{}")
        except json.JSONDecodeError:
            cached = {}
        return {"run_id": run_id, "reused": True, "metrics": cached}

    ctx.report(20, "加载指数日线 ...")
    prepared = index_engine.load_index_panel(code, start, end, params)

    with get_db() as db:
        db.execute(
            """INSERT INTO runs(id,strategy_id,strategy_version,engine_version,calc_era,params,universe,
                 start_date,end_date,cost_config,data_snapshot,status,created_at,user_id,purpose)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET status='running', created_at=excluded.created_at,
                 calc_era=excluded.calc_era""",
            (run_id, sid, version, ENGINE_VERSION, CALC_ERA, json.dumps(params, ensure_ascii=False),
             universe, start, end, json.dumps(cost_payload), data_snapshot_id(), "running", _now(),
             owner or "local", payload.get("purpose") or "manual"),
        )

    try:
        ctx.report(40, "策略计算目标仓位 ...")
        # 走和个股一样的隔离：策略是用户代码，不能因为标的是一个指数就免检
        weights = _generate(prepared["panel"], [code], sid, params, ctx)
    except TaskCancelled:
        _abort_run(run_id)
        raise

    ctx.report(65, "按目标仓位模拟净值 ...")
    try:
        result = index_engine.run_index_backtest(
            code, params, start, end, weights=weights, prepared=prepared,
            cfg=cost, cost_rate=cost_rate, should_stop=ctx.cancelled)
    except EngineCancelled as exc:
        _abort_run(run_id)
        raise TaskCancelled(str(exc)) from exc

    ctx.report(85, "生成报告 ...")
    rel = f"{run_id}/result.json"
    out_dir = settings.run_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    payload_out = {
        "run_id": run_id,
        "engine_version": ENGINE_VERSION,
        "engine": "index",
        "mode": "index",
        "strategy": {"id": sid, "name": meta.get("name"), "version": version},
        "params": params,
        "universe": universe,
        "index": {"code": code, "name": prepared["meta"]["name"],
                  "market": prepared["meta"].get("market"), "currency": result["currency"]},
        "symbols": [{"symbol": code, "name": prepared["meta"]["name"]}],
        "start": start, "end": end,
        "cost": cost_payload,
        "benchmark": f"index:{code}",
        "benchmark_is_index": True,
        "benchmark_dividend": _dividend_adjust(f"index:{code}", result["metrics"],
                                               same_side=True),
        # 单指数没有"成分股缺了几只"的问题，但要显式说明，不能让读者以为漏算了
        "data_bias": {"missing": 0, "quality": {}, "delisted_after_start": 0,
                      "note": "单指数回测，无成分股缺口/幸存者偏差问题；数据是价格指数，不含分红"},
        "holdout": holdout_info(start, end),
        "engine_rules": {"limit_up_down": False, "lot_size": False, "suspension": False,
                         "st_limit": False, "index_mode": True,
                         "note": "指数净值模拟：按目标仓位×指数日收益，不撮合"},
        "data_snapshot": data_snapshot_id(),
        "metrics": result["metrics"],
        "timeline": result["timeline"],
        "yearly": result["yearly"],
        "monthly": result["monthly"],
        "trades": result["trades"],
        "positions": result["positions"],
        "stats": result["stats"],
    }
    from app.domains.backtest.credibility import credibility

    from app.domains.backtest.attribution import attribution_block as _attr

    payload_out["attribution"] = _attr(
        result["timeline"], universe=f"idx:{code}",
        excess_vs_ew=result["metrics"].get("excess_cagr_vs_ew"), is_index=True,
    )
    payload_out["credibility"] = credibility(result["metrics"], payload_out)
    (out_dir / "result.json").write_text(json.dumps(payload_out, ensure_ascii=False), encoding="utf-8")
    with get_db() as db:
        db.execute(
            "UPDATE runs SET status='success', metrics=?, result_path=?, finished_at=? WHERE id=?",
            (json.dumps(result["metrics"], ensure_ascii=False), rel, _now(), run_id),
        )
    return {"run_id": run_id, "metrics": result["metrics"], "reused": False}


runner.register("backtest.index", run_index_task)


def submit_index(strategy_id: str, index_code: str, params: dict, start: str, end: str,
                 cost_rate: float | None = None, cost: dict | None = None) -> str:
    return runner.submit(
        "backtest.index",
        {"strategy_id": strategy_id, "index": index_code, "params": params,
         "start": start, "end": end, "cost": cost or {}, "cost_rate": cost_rate},
        message="等待执行",
    )


def submit(strategy_id: str, params: dict, universe: str, start: str, end: str,
           cost: dict | None = None, benchmark: str = "ew_bh",
           engine: str = "auto") -> str:
    return runner.submit(
        "backtest.run",
        {"strategy_id": strategy_id, "params": params, "universe": universe,
         "start": start, "end": end, "cost": cost or {}, "benchmark": benchmark,
         "engine": engine},
        message="等待执行",
    )


def run_sweep_task(ctx: TaskContext, payload: dict) -> dict:
    """参数扫描：对参数网格逐组回测，输出参数平原数据。

    base params 会用策略 schema 的默认值补全 —— 否则只扫一个参数时，
    其余必填参数缺失，每一组都会失败。
    """
    grid = payload.get("param_grid") or {}
    base = payload.get("params") or {}
    sid = payload["strategy_id"]
    universe = payload.get("universe") or "demo"
    start = payload.get("start")
    end = payload.get("end")

    meta = strategy_service.get_strategy(sid)
    defaults = strategy_service.defaults_from_schema(meta.get("params_schema") or {})
    base = {**defaults, **base}

    keys = list(grid.keys())
    if not keys:
        raise ValueError("参数网格为空")
    combos = list(itertools.product(*[grid[k] for k in keys]))
    if len(combos) > 60:
        raise ValueError(f"参数组合 {len(combos)} 组，超过上限 60，请缩小网格")

    rows = []
    for i, vals in enumerate(combos, start=1):
        params = {**base, **dict(zip(keys, vals))}
        child = TaskContext(task_id=ctx.task_id, payload=payload, owner=ctx.owner,
                            _cancel_flag=ctx._cancel_flag)
        try:
            res = run_backtest_task(
                child,
                {"strategy_id": sid, "params": params, "universe": universe,
                 "start": start, "end": end, "cost": payload.get("cost") or {},
                 "benchmark": payload.get("benchmark") or "ew_bh"},
            )
            m = res.get("metrics") or {}
            rows.append({"params": params, "run_id": res["run_id"],
                         "annual_return": m.get("annual_return"),
                         "sharpe": m.get("sharpe"),
                         "max_drawdown": m.get("max_drawdown"),
                         "excess_cagr": m.get("excess_cagr"),
                         "periods": m.get("periods"),
                         "daily_skew": m.get("daily_skew"),
                         "daily_kurt_excess": m.get("daily_kurt_excess")})
        except TaskCancelled:      # 用户点了取消：不能当成"这个组合算错了"继续扫下一个
            raise
        except Exception as exc:  # noqa: BLE001
            # 这个组合炸了：它已经 INSERT 了一行 running，得就地收尾。
            # 否则扫描页会永远挂着一条"正在跑"，用户分不清是被中断还是真卡住。
            rid = getattr(child, "run_id", None)
            if rid:
                with get_db() as db:
                    db.execute(
                        "UPDATE runs SET status='failed', finished_at=? WHERE id=? AND status='running'",
                        (_now(), rid),
                    )
            rows.append({"params": params, "error": str(exc)[:200]})
        ctx.report(5 + 90 * i / len(combos), f"扫描 {i}/{len(combos)}")

    # ---- 多重检验惩罚 ----
    # 扫了 60 组、挑出最好的一组，这个"最好"必须先扣掉试验次数带来的运气。
    from app.domains.backtest.significance import deflated_sharpe

    ok_rows = [r for r in rows if r.get("sharpe") is not None]
    n_trials = len(ok_rows)
    spread = None
    if n_trials >= 3:
        vals = [float(r["sharpe"]) for r in ok_rows]
        mean = sum(vals) / len(vals)
        spread = (sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5
    best = max(ok_rows, key=lambda r: r["sharpe"]) if ok_rows else None
    sig = None
    if best:
        # 形状统计量必须取"被评判的那一条"（best），不能取遍历顺序的第一行：
        # DSR 的偏度/峰度/样本长度是收益分布的函数，张冠李戴会让 p 值不可解释。
        sig = deflated_sharpe(
            float(best["sharpe"]), n_trials=n_trials,
            periods=int(best.get("periods") or 0),
            skew=float(best.get("daily_skew") or 0.0),
            kurt_excess=float(best.get("daily_kurt_excess") or 0.0),
            trial_sharpe_std_ann=spread,
        )
        # n_trials 的口径必须写在结果里：本次只扫了这几十组，历史尝试不在其中。
        # 不写清楚，读者会把 "DSR 0.9" 当成"算上所有尝试仍然显著"。
        if isinstance(sig, dict):
            sig["n_trials_scope"] = "本次扫描的成功组合数，不含历史/其它策略的尝试"
    from app.domains.backtest.credibility import credibility as _cred

    bench_mode = payload.get("benchmark") or "ew_bh"
    cred = _cred({**(ok_rows[0] if ok_rows else {}), "benchmark_mode": bench_mode},
                 {}, extra={"significance": sig}) if sig else None
    return {"rows": rows, "keys": keys, "base_params": base,
            "credibility": cred,
            "significance": sig, "n_trials": n_trials,
            "best": ({"params": best["params"], "sharpe": best["sharpe"],
                      "run_id": best.get("run_id")} if best else None)}


runner.register("backtest.sweep", run_sweep_task)


def submit_sweep(strategy_id: str, params: dict, param_grid: dict, universe: str,
                 start: str, end: str, cost: dict | None = None,
                 benchmark: str = "ew_bh") -> str:
    return runner.submit(
        "backtest.sweep",
        {"strategy_id": strategy_id, "params": params, "param_grid": param_grid,
         "universe": universe, "start": start, "end": end, "cost": cost or {},
         "benchmark": benchmark},
        message="等待执行",
    )


# "谁都不是"：用于把"没登录"和"管理员"区分开。
# 以前 `_visible_owner()` 把"未登录"和"管理员"都返回 None（不过滤），于是
# 匿名请求按别人猜到的 run_id 就能读到别人的回测、甚至打开报告页（UAT-A 实测 200）。
_NOBODY = "\x00anonymous"


def _visible_owner() -> str | None:
    """当前会话能看谁的数据。

    - 单机模式（未启用鉴权）：None，不过滤——本机只有一个人，过滤没有意义；
    - 管理员：None，不过滤——他本来就该看全库；
    - 普通成员：自己的 uid；
    - **未登录但系统已启用鉴权**：_NOBODY，谁都匹配不上 → 一律不可见。
    """
    uid = auth.current_user_id()
    if not uid:
        return _NOBODY if auth.auth_required() else None
    if auth.is_admin():
        return None
    return uid


def list_runs(limit: int = 50, strategy_id: str | None = None,
              include_derived: bool = False, era: str | None = None,
              engine: str | None = None, q: str | None = None,
              tag: str | None = None, favorite_only: bool = False) -> list[dict]:
    """era/engine/q 是"把不可比的记录分开"用的，不是搜索便利。

    141 个 run 横跨 engine 1.0→1.5.0、参数表单 bug 前后、基准口径改过两次。
    它们在一个列表里按年化排序，等于把不同年份的体检报告混着比。
    """
    q_sql = "SELECT * FROM runs "
    where, args = [], []
    if not include_derived:
        where.append("(purpose IS NULL OR purpose='manual')")
    owner = _visible_owner()
    if owner:
        where.append("user_id=?")
        args.append(owner)
    if strategy_id:
        where.append("strategy_id=?")
        args.append(strategy_id)
    if era:
        where.append("COALESCE(calc_era,'pre1.6')=?")
        args.append(era)
    if engine:
        where.append("engine_version=?")
        args.append(engine)
    if favorite_only:
        where.append("COALESCE(favorite,0)=1")
    if tag:
        # 前后补逗号再匹配，避免 mom 命中 momentum 这类前缀误伤。
        where.append("(','||COALESCE(tags,'')||',') LIKE ?")
        args.append(f"%,{tag},%")
    if q:
        # 用户搜的通常是策略名/参数/区间，不是 run_id。都覆盖。
        like = f"%{q.strip()}%"
        where.append("(id LIKE ? OR strategy_id LIKE ? OR engine_version LIKE ? "
                     "OR COALESCE(params,'') LIKE ? OR COALESCE(universe,'') LIKE ?)")
        args.extend([like] * 5)
    if where:
        q_sql += "WHERE " + " AND ".join(where) + " "
    q_sql += "ORDER BY created_at DESC LIMIT ?"
    # 负数在 SQLite 里等于"不限量"，会把整张表吐出去；这里统一夹到 [1, 2000]
    args.append(max(1, min(int(limit), 2000)))
    with get_db() as db:
        rows = db.execute(q_sql, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("params", "cost_config", "metrics"):
            if d.get(k):
                try:
                    d[k] = json.loads(d[k])
                except json.JSONDecodeError:
                    pass
        out.append(d)
    # 列表页也要能看到"这条结论能不能信"：只用 metrics 侧信息，结果文件按需读
    from app.domains.backtest.credibility import credibility

    for d in out:
        meta = d.get("metrics") or {}
        if isinstance(meta, dict) and meta:
            d["credibility"] = credibility(meta, {"holdout": holdout_info(d.get("start_date") or "", d.get("end_date") or "")})
            # 列表也要能看出"这条是不是近似撮合"：engine 记在 metrics 里，
            # 结果文件按需读，列表不读盘。
            d["engine"] = meta.get("engine") or "loop"
            d["engine_approximate"] = d["engine"] == "vector"
            d["engine_note"] = ("向量近似撮合：未模拟涨跌停/整手/停牌/量能，仅用于筛苗子，不得作为结论"
                                if d["engine"] == "vector" else
                                "逐日逐单撮合：含涨跌停/整手/停牌/T+1/量能上限")
    return out


def set_run_meta(run_id: str, favorite: bool | None = None,
                 tags: list[str] | None = None) -> dict:
    """只改收藏与标签，不碰任何回测结果。"""
    owner = _visible_owner()
    with get_db() as db:
        row = db.execute("SELECT user_id FROM runs WHERE id=?", (run_id,)).fetchone()
        # 与 get_run 同一套可见性：看不到的回测不能改，否则就是按 id 改别人的收藏/标签
        if not row or (owner and row["user_id"] != owner):
            raise ValueError("回测不存在")
        sets, args = [], []
        if favorite is not None:
            sets.append("favorite=?")
            args.append(1 if favorite else 0)
        if tags is not None:
            clean = sorted({t.strip() for t in tags if t and t.strip()})
            sets.append("tags=?")
            args.append(",".join(clean))
        if sets:
            db.execute(f"UPDATE runs SET {', '.join(sets)} WHERE id=?", (*args, run_id))
            row = db.execute("SELECT favorite, tags FROM runs WHERE id=?", (run_id,)).fetchone()
        else:
            row = db.execute("SELECT favorite, tags FROM runs WHERE id=?", (run_id,)).fetchone()
    return {"favorite": bool(row["favorite"]), "tags": [t for t in (row["tags"] or "").split(",") if t]}


def get_run(run_id: str, enforce: bool = True) -> dict | None:
    with get_db() as db:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        return None
    owner = _visible_owner() if enforce else None
    if owner and row["user_id"] != owner:
        return None
    d = dict(row)
    for k in ("params", "cost_config", "metrics"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    path = settings.run_dir / (d.get("result_path") or "")
    if d.get("result_path") and path.exists():
        # 结果文件是"可降级"的：磁盘满、进程被 kill、手改坏都会留下半截 JSON。
        # 一个坏文件不该让详情接口 500、也不该让整个列表翻不开。
        try:
            d["result"] = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            d["result"] = None
            d["result_corrupt"] = True
            logger.warning("run %s 的 result.json 无法解析，已降级返回", run_id)
    d["applicability"] = _applicability(d.get("strategy_id"), d.get("universe"))
    return d


def _applicability(strategy_id: str | None, universe: str | None) -> dict | None:
    """把策略的适用域一并返回，并标出这次回测是否在实测范围内。

    放在后端算而不是前端：池子别名（hs300 / index:000300）的归一化只该有一份实现，
    前端各页面各写一遍迟早对不上。
    """
    if not strategy_id:
        return None
    from app.domains.strategy import repository as strategy_repo
    from app.domains.strategy.applicability import matches_pool

    try:
        meta = strategy_repo.read_meta(strategy_id)
    except Exception:  # noqa: BLE001 —— 策略被删/改名不影响历史回测的读取
        return None
    spec = meta.get("applicability")
    if not spec:
        return None
    return {**spec, "match": matches_pool(universe, spec.get("pools") or [])}


def delete_run(run_id: str) -> bool:
    run = get_run(run_id)
    if not run:
        raise PermissionError("回测不存在或无权访问")
    with get_db() as db:
        db.execute("DELETE FROM runs WHERE id=?", (run_id,))
    d = settings.run_dir / run_id
    if d.exists():
        for f in d.iterdir():
            f.unlink()
        d.rmdir()
    return True


# ---------------------------------------------------------------- 成本敏感性

# 费用敏感度：哪些成本项跟着倍数缩放（费率类都算，定额的 commission_min 不缩放）
COST_RATE_FIELDS = ("commission_rate", "stamp_duty_rate", "transfer_fee_rate",
                    "slippage_bps", "impact_coef_bps")


def scale_cost(base: dict | None, mult: float) -> dict:
    from app.domains.backtest.rules import CostConfig

    cfg = {**CostConfig.from_settings().to_dict(), **(base or {})}
    out = dict(cfg)
    for f in COST_RATE_FIELDS:
        if out.get(f) is not None:
            out[f] = float(out[f]) * mult
    return out


def _index_rerun(d: dict, cost_rate: float) -> dict:
    """同一组参数、换一个单边费率重跑指数回测。"""
    code = str(d.get("universe") or "").split(":", 1)[-1]
    base = d.get("cost_config") or {}
    payload = {
        "strategy_id": d["strategy_id"], "params": d.get("params") or {},
        "index": code, "start": d["start_date"], "end": d["end_date"],
        "cost_rate": cost_rate, "cost": {"initial_cash": base.get("initial_cash")},
        "purpose": "cost_sensitivity",
    }
    return run_index_task(
        TaskContext(task_id=f"idx-cost-{d['id']}-{cost_rate}", payload={},
                    owner=auth.current_user_id() or None),
        payload,
    )


def cost_sensitivity(run_id: str, multiples: tuple[float, ...] = (1, 2, 3, 5)) -> dict:
    """同一次回测在 1×/2×/3×/5× 成本下重跑，回答"成本翻倍策略还活着吗"。

    为什么这条比夏普更重要：换手高的策略，结论往往由费用假设决定而不是由 alpha 决定。
    费率翻倍后超额归零的位置（breakeven），才是这个策略真实能承受的摩擦上限。
    """
    d = get_run(run_id)
    if not d:
        raise ValueError("回测不存在")
    base_cost = d.get("cost_config") or {}
    bench = (d.get("result") or {}).get("benchmark", "ew_bh")
    cash = float(base_cost.get("initial_cash") or settings.initial_cash)
    years = max(((date.fromisoformat(d["end_date"]) - date.fromisoformat(d["start_date"])).days
                 / 365.0), 1e-9)

    engine = (d.get("result") or {}).get("engine")
    is_index = engine == "index"
    base_rate = float(base_cost.get("cost_rate") or 0.0008)

    rows = []
    for mult in multiples:
        try:
            if is_index:
                # 指数模式没有佣金/印花税/滑点三个旋钮，只有一个单边费率
                res = _index_rerun(d, base_rate * mult)
            else:
                res = run_backtest_task(
                    TaskContext(task_id=f"cost-{run_id}-{mult}", payload={},
                                owner=auth.current_user_id() or None),
                    {"strategy_id": d["strategy_id"], "params": d.get("params") or {},
                     "universe": d.get("universe"), "start": d["start_date"], "end": d["end_date"],
                     "cost": scale_cost(base_cost, mult), "benchmark": bench,
                     "purpose": "cost_sensitivity",
                     # 成本结论要看同一口径：原结果用哪个引擎，这里就用哪个
                     "engine": engine or "auto"},
                )
            m = res.get("metrics") or {}
            fees = float(m.get("total_fees") or 0.0)
            rows.append({
                "cost_multiple": mult, "run_id": res["run_id"],
                "annual_return": m.get("annual_return"),
                "sharpe": m.get("sharpe"),
                "excess_cagr": m.get("excess_cagr"),
                "total_fees": round(fees, 0),
                # 费用吃掉本金的百分比，以及折算成年化的拖累
                "fee_pct_of_capital": round(100 * fees / cash, 2),
                "fee_drag_annual": round(fees / cash / years, 4),
                "turnover": m.get("annual_turnover"),
            })
        except TaskCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            rows.append({"cost_multiple": mult, "error": str(exc)[:200]})

    ok = [r for r in rows if r.get("excess_cagr") is not None]
    breakeven = None
    for prev, cur in zip(ok, ok[1:]):
        if prev["excess_cagr"] > 0 >= cur["excess_cagr"]:
            span = prev["excess_cagr"] - cur["excess_cagr"]
            breakeven = round(prev["cost_multiple"] +
                              (prev["excess_cagr"] / span) * (cur["cost_multiple"] - prev["cost_multiple"]), 2)
            break
    if breakeven is None and ok and ok[-1]["excess_cagr"] > 0:
        breakeven = ">%g" % ok[-1]["cost_multiple"]
    if breakeven is None and ok and ok[0]["excess_cagr"] <= 0:
        breakeven = "<1"

    base_ex = ok[0]["excess_cagr"] if ok else None
    last_ex = ok[-1]["excess_cagr"] if ok else None
    if base_ex is None:
        verdict = "重跑失败，无法判断"
    elif base_ex <= 0:
        verdict = "基准成本下就没有超额，成本敏感度不用看 —— 策略本身不成立"
    elif isinstance(breakeven, float) and breakeven < 3:
        verdict = f"只撑到约 {breakeven}× 成本：靠高换手赚的钱，实盘摩擦一上来就没了"
    elif isinstance(breakeven, float):
        verdict = f"能撑到约 {breakeven}× 成本，对摩擦有一定耐受"
    else:
        verdict = f"{ok[-1]['cost_multiple']:g}× 成本下超额仍为正，费用不是主要风险"

    note = ("成本倍数同时缩放单边换仓费率；指数模式没有佣金/印花税/滑点这几项，"
            "只有一条 |Δ仓位| × 净值 的换仓费" if is_index else
            "成本倍数同时缩放佣金率、印花税、过户费、滑点和冲击成本；最低佣金 5 元不缩放")
    return {"rows": rows, "breakeven_multiple": breakeven,
            "excess_at_base": base_ex, "excess_at_max": last_ex,
            "verdict": verdict, "note": note}

# --------------------------------------------------------------------------
# Walk-forward / 样本内外
# --------------------------------------------------------------------------
def _build_weights_matrix(panel, sid: str, base: dict, grid: dict,
                          ctx: TaskContext) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """对参数网格里每个组合算一次全区间权重（信号只算一次，窗口复用）。"""
    import itertools as _it

    keys = list(grid.keys())
    combos = list(_it.product(*[grid[k] for k in keys])) if keys else [()]
    if len(combos) > 24:
        raise ValueError(f"参数组合 {len(combos)} 组，walk-forward 上限 24 组，请缩小网格")


    weights = {}
    for i, vals in enumerate(combos, start=1):
        params = {**base, **dict(zip(keys, vals))}
        label = ", ".join(f"{k}={v}" for k, v in zip(keys, vals)) or "default"
        w = _generate(panel, list(panel["close_adj"].columns), sid, params, ctx)
        w = w.copy()
        w.index = pd.to_datetime(w.index)
        weights[label] = w
        ctx.report(10 + 25 * i / len(combos), f"信号计算 {i}/{len(combos)}")
    return weights, keys


def run_walkforward_task(ctx: TaskContext, payload: dict) -> dict:
    from app.domains.backtest import walkforward as wf

    sid = payload["strategy_id"]
    universe = payload.get("universe") or "demo"
    start = payload["start"]
    end = payload["end"]
    benchmark = payload.get("benchmark") or "ew_bh"
    bench_index = resolve_benchmark(benchmark, start, end)
    cost = CostConfig(**{**CostConfig.from_settings().to_dict(), **(payload.get("cost") or {})})

    meta = strategy_service.get_strategy(sid)
    defaults = strategy_service.defaults_from_schema(meta.get("params_schema") or {})
    base = {**defaults, **(payload.get("params") or {})}

    symbols = [s.symbol for s in market_service.resolve_universe(universe)]
    ctx.report(8, "加载行情 ...")
    panel, symbols, bias = _load_data(symbols, start, end, universe)
    panel = _attach_fundamentals(panel, meta, symbols)

    grid = payload.get("param_grid") or {}
    weights, keys = _build_weights_matrix(panel, sid, base, grid, ctx)

    mode = payload.get("mode") or "walkforward"
    ctx.report(40, "样本外验证 ...")
    if mode == "holdout":
        first = next(iter(weights.values()))
        out = wf.split_holdout(panel, symbols, first, start, end, cost, benchmark,
                               float(payload.get("split_ratio") or 0.7),
                               bench_index=bench_index)
        out["mode"] = "holdout"
        out["data_bias"] = bias
        out["holdout"] = holdout_info(start, end)
        return out

    windows = wf.build_windows(start, end,
                               int(payload.get("n_splits") or 4),
                               int(payload.get("train_months") or 24),
                               int(payload.get("test_months") or 6))
    out = wf.walk_forward(panel, symbols, weights, windows, cost, benchmark,
                          payload.get("objective") or "sharpe",
                          bench_index=bench_index)
    out["mode"] = "walkforward"
    out["grid_keys"] = keys
    out["base_params"] = base
    out["data_bias"] = bias
    out["holdout"] = holdout_info(start, end)
    # 滚动验证本身就是最强的可信度证据：保留率 + PBO 直接进评级
    from app.domains.backtest.credibility import credibility as _cred

    out["credibility"] = _cred(
        {"periods": len(out.get("oos_curve") or []) * 1},
        {"data_bias": bias, "holdout": out["holdout"],
         "engine_rules": {"limit_up_down": True}},
        extra={"retention": out["summary"].get("retention"),
               "pbo": out["summary"].get("pbo")},
    )
    ctx.report(96, "汇总 ...")
    return out


runner.register("backtest.walkforward", run_walkforward_task)


def submit_walkforward(strategy_id: str, params: dict, param_grid: dict, universe: str,
                       start: str, end: str, cost: dict | None = None,
                       benchmark: str = "ew_bh", mode: str = "walkforward",
                       n_splits: int = 4, train_months: int = 24, test_months: int = 6,
                       split_ratio: float = 0.7, objective: str = "sharpe") -> str:
    return runner.submit(
        "backtest.walkforward",
        {"strategy_id": strategy_id, "params": params, "param_grid": param_grid,
         "universe": universe, "start": start, "end": end, "cost": cost or {},
         "benchmark": benchmark, "mode": mode, "n_splits": n_splits,
         "train_months": train_months, "test_months": test_months,
         "split_ratio": split_ratio, "objective": objective},
        message="等待执行",
    )


# --------------------------------------------------------------------------
# 容量分析：同样的策略，资金规模放大后还能不能跑
# --------------------------------------------------------------------------
def capacity_analysis(run_id: str, multiples: tuple[float, ...] = (1, 5, 20, 50)) -> dict:
    d = get_run(run_id)
    if not d:
        raise ValueError("回测不存在")
    base_cost = d.get("cost_config") or {}
    bench = (d.get("result") or {}).get("benchmark", "ew_bh")
    base_cash = float(base_cost.get("initial_cash") or settings.initial_cash)

    if (d.get("result") or {}).get("engine") == "index":
        # 指数模式按比例算净值，资金规模不改变任何结果——这里没有成交量约束可撞。
        return {"rows": [], "base_capital": base_cash, "return_decay_largest_vs_base": None,
                "applicable": False,
                "reason": "指数净值模拟不撮合、没有成交量上限，缩放资金规模不会改变任何结果。"
                          "这条只对个股撮合引擎有意义。"}

    rows = []
    for mult in multiples:
        cost = dict(base_cost)
        cost["initial_cash"] = base_cash * mult
        try:
            res = run_backtest_task(
                TaskContext(task_id=f"cap-{run_id}-{mult}", payload={},
                            owner=auth.current_user_id() or None),
                {"strategy_id": d["strategy_id"], "params": d.get("params") or {},
                 "universe": d.get("universe"), "start": d["start_date"], "end": d["end_date"],
                 "cost": cost, "benchmark": bench},
            )
            m = res.get("metrics") or {}
            rows.append({"capital": round(base_cash * mult, 0), "multiple": mult,
                         "run_id": res["run_id"],
                         "annual_return": m.get("annual_return"),
                         "sharpe": m.get("sharpe"),
                         "fees": m.get("total_fees")})
        except TaskCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            rows.append({"capital": round(base_cash * mult, 0), "multiple": mult,
                         "error": str(exc)[:200]})

    ok = [r for r in rows if r.get("annual_return") is not None]
    decay = None
    if len(ok) >= 2:
        first, last = ok[0]["annual_return"], ok[-1]["annual_return"]
        decay = round(last - first, 4)
    return {"rows": rows, "base_capital": base_cash,
            "return_decay_largest_vs_base": decay}


def recompute_attribution(run_id: str) -> dict:
    """重算某个 run 的归因并写回 result.json。

    历史 run 是在归因模块存在之前跑的，result.json 里没有 attribution 段。
    不重跑回测（那要几分钟且会改数字），只读 timeline 重算归因，然后原地补写。

    run_id 来自 URL，必须当"不可信输入"处理：先过字符白名单，再断言解析后的
    路径仍在 runs 目录内 —— 否则 `../../x` 这种 id 会读写到别处去。
    """
    from app.domains.backtest.attribution import attribution_block

    if not re.fullmatch(r"[0-9a-f]{6,32}", run_id or ""):
        raise RuntimeError(f"run {run_id} 的结果文件不存在")
    root = (settings.data_dir / "runs").resolve()
    path = (root / run_id / "result.json").resolve()
    if not path.is_relative_to(root) or not path.exists():
        raise RuntimeError(f"run {run_id} 的结果文件不存在")
    payload = json.loads(path.read_text(encoding="utf-8"))
    is_index = payload.get("engine") == "index" or str(payload.get("benchmark", "")).startswith("index:") and payload.get("strategy", {}).get("id", "").startswith("index")
    payload["attribution"] = attribution_block(
        payload.get("timeline") or [],
        universe=str(payload.get("universe") or ""),
        excess_vs_ew=(payload.get("metrics") or {}).get("excess_cagr_vs_ew"),
        is_index=bool(is_index),
        symbols=[x["symbol"] for x in (payload.get("symbols") or [])],
        start=payload.get("start"), end=payload.get("end"),
    )
    from app.domains.backtest.credibility import credibility as _cred

    payload["credibility"] = _cred(payload.get("metrics") or {}, payload)
    _write_json_atomic(path, payload)
    return payload["attribution"]
