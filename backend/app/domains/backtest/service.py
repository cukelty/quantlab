"""回测业务层：提交、执行、落盘、查询。"""
from __future__ import annotations

import hashlib
import itertools
import json
from datetime import date, datetime

import pandas as pd

from app.core.config import settings
from app.domains.backtest import ENGINE_VERSION
from app.domains.backtest.engine import BENCHMARK_MODES, run_backtest
from app.domains.backtest.rules import CostConfig
from app.domains.market import service as market_service
from app.domains.market import storage
from app.domains.strategy import loader
from app.domains.strategy import service as strategy_service
from app.infra.db import get_db
from app.infra.tasks import TaskContext, runner


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def data_snapshot_id() -> str:
    """行情内容指纹（不是元数据哈希）。见 storage.data_fingerprint。"""
    return storage.data_fingerprint()


def compute_run_id(sid: str, version: str, params: dict, universe: str,
                   start: str, end: str, cost: dict, benchmark: str = "ew_bh") -> str:
    payload = json.dumps(
        {"e": ENGINE_VERSION, "s": sid, "v": version, "p": params, "u": universe,
         "a": start, "b": end, "c": cost, "m": benchmark, "d": data_snapshot_id()},
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def _load_data(symbols: list[str], start: str, end: str) -> tuple[dict[str, pd.DataFrame], list[str]]:
    panel = storage.load_panel(symbols, start, end)
    if not panel:
        raise ValueError("本地无行情数据，请先在【数据中心】执行一次数据更新")
    valid = panel["close"].notna().any()
    keep = [s for s in symbols if bool(valid.get(s, False))]
    if not keep:
        raise ValueError("所选标的在该区间内没有任何数据")
    return {k: v[keep] for k, v in panel.items()}, keep


def _generate(panel, symbols, sid, params, ctx: TaskContext):
    """在子进程里算信号（带超时与内存上限）。"""
    if settings.strategy_isolation:
        from app.domains.backtest.sandbox import generate_weights

        ctx.report(38, "策略在隔离子进程中计算信号 ...")
        return generate_weights(panel, sid, params)

    ctx.report(38, "策略计算信号（未隔离模式）...")
    from app.domains.backtest.context import Context

    module = loader.load_module(strategy_service.repo_path(sid), sid)
    strat = loader.instantiate(module, params)
    return strat.generate(Context(params=params, data=panel, calendar=panel["open"].index))


def run_backtest_task(ctx: TaskContext, payload: dict) -> dict:
    sid = payload["strategy_id"]
    params = payload.get("params") or {}
    universe = payload.get("universe") or "demo"
    start = payload.get("start") or "2018-01-01"
    end = payload.get("end") or date.today().isoformat()
    benchmark = payload.get("benchmark") or "ew_bh"
    if benchmark not in BENCHMARK_MODES:
        raise ValueError(f"未知基准口径: {benchmark}")
    cost = CostConfig(**{**CostConfig.from_settings().to_dict(), **(payload.get("cost") or {})})

    ctx.report(5, "校验参数 ...")
    meta = strategy_service.get_strategy(sid)
    errors = strategy_service.validate_params(meta.get("params_schema") or {}, params).get("errors", [])
    if errors:
        raise ValueError("参数校验失败: " + "; ".join(errors))

    version = meta.get("version", "untracked")
    run_id = compute_run_id(sid, version, params, universe, start, end, cost.to_dict(), benchmark)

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
    panel, symbols = _load_data(symbols, start, end)
    if len(panel["open"].index) < 60:
        raise ValueError("可用交易区间不足 60 个交易日")

    with get_db() as db:
        db.execute(
            """INSERT INTO runs(id,strategy_id,strategy_version,engine_version,params,universe,
                 start_date,end_date,cost_config,data_snapshot,status,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET status='running', created_at=excluded.created_at""",
            (run_id, sid, version, ENGINE_VERSION, json.dumps(params, ensure_ascii=False),
             universe, start, end, json.dumps(cost.to_dict()), data_snapshot_id(), "running", _now()),
        )

    weights = _generate(panel, symbols, sid, params, ctx)

    ctx.report(55, f"撮合 {len(symbols)} 只标的，{len(panel['open'].index)} 个交易日 ...")
    result = run_backtest(panel, symbols, params=params, cfg=cost, start=start, end=end,
                          meta={"strategy": sid, "run_id": run_id, "version": version},
                          weights=weights, benchmark=benchmark)

    ctx.report(85, "生成报告 ...")
    rel = f"{run_id}/result.json"
    out_dir = settings.run_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    name_map = {s.symbol: s.name for s in sym_infos}
    payload_out = {
        "run_id": run_id,
        "engine_version": ENGINE_VERSION,
        "strategy": {"id": sid, "name": meta.get("name"), "version": version},
        "params": params,
        "universe": universe,
        "symbols": [{"symbol": s, "name": name_map.get(s, s)} for s in symbols],
        "start": start, "end": end,
        "cost": cost.to_dict(),
        "benchmark": benchmark,
        "data_snapshot": data_snapshot_id(),
        "metrics": result.metrics,
        "timeline": result.timeline,
        "yearly": result.yearly,
        "monthly": result.monthly,
        "trades": result.trades,
        "positions": result.positions,
        "stats": result.stats,
    }
    (out_dir / "result.json").write_text(json.dumps(payload_out, ensure_ascii=False), encoding="utf-8")

    with get_db() as db:
        db.execute(
            "UPDATE runs SET status='success', metrics=?, result_path=?, finished_at=? WHERE id=?",
            (json.dumps(result.metrics, ensure_ascii=False), rel, _now(), run_id),
        )
    return {"run_id": run_id, "metrics": result.metrics, "reused": False}


runner.register("backtest.run", run_backtest_task)


def submit(strategy_id: str, params: dict, universe: str, start: str, end: str,
           cost: dict | None = None, benchmark: str = "ew_bh") -> str:
    return runner.submit(
        "backtest.run",
        {"strategy_id": strategy_id, "params": params, "universe": universe,
         "start": start, "end": end, "cost": cost or {}, "benchmark": benchmark},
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
        try:
            res = run_backtest_task(
                TaskContext(task_id=ctx.task_id, payload=payload, _cancel_flag=ctx._cancel_flag),
                {"strategy_id": sid, "params": params, "universe": universe,
                 "start": start, "end": end, "cost": payload.get("cost") or {},
                 "benchmark": payload.get("benchmark") or "ew_bh"},
            )
            m = res.get("metrics") or {}
            rows.append({"params": params, "run_id": res["run_id"],
                         "annual_return": m.get("annual_return"),
                         "sharpe": m.get("sharpe"),
                         "max_drawdown": m.get("max_drawdown"),
                         "excess_cagr": m.get("excess_cagr")})
        except Exception as exc:  # noqa: BLE001
            rows.append({"params": params, "error": str(exc)[:200]})
        ctx.report(5 + 90 * i / len(combos), f"扫描 {i}/{len(combos)}")

    return {"rows": rows, "keys": keys, "base_params": base}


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


def list_runs(limit: int = 50, strategy_id: str | None = None) -> list[dict]:
    q = "SELECT * FROM runs "
    args: list = []
    if strategy_id:
        q += "WHERE strategy_id=? "
        args.append(strategy_id)
    q += "ORDER BY created_at DESC LIMIT ?"
    args.append(limit)
    with get_db() as db:
        rows = db.execute(q, args).fetchall()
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
    return out


def get_run(run_id: str) -> dict | None:
    with get_db() as db:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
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
        d["result"] = json.loads(path.read_text(encoding="utf-8"))
    return d


def delete_run(run_id: str) -> bool:
    with get_db() as db:
        db.execute("DELETE FROM runs WHERE id=?", (run_id,))
    d = settings.run_dir / run_id
    if d.exists():
        for f in d.iterdir():
            f.unlink()
        d.rmdir()
    return True


# ---------------------------------------------------------------- 成本敏感性

def cost_sensitivity(run_id: str) -> dict:
    """同一次回测在 1×/2×/3× 成本下重跑，回答"成本翻倍策略还活着吗"。"""
    d = get_run(run_id)
    if not d:
        raise ValueError("回测不存在")
    base_cost = d.get("cost_config") or {}
    bench = (d.get("result") or {}).get("benchmark", "ew_bh")
    rows = []
    for mult in (1.0, 2.0, 3.0):
        cost = dict(base_cost)
        cost["commission_rate"] = float(base_cost.get("commission_rate", 0.00025)) * mult
        cost["slippage_bps"] = float(base_cost.get("slippage_bps", 5)) * mult
        cost["stamp_duty_rate"] = float(base_cost.get("stamp_duty_rate", 0.001)) * mult
        try:
            res = run_backtest_task(
                TaskContext(task_id=f"cost-{run_id}-{mult}", payload={}),
                {"strategy_id": d["strategy_id"], "params": d.get("params") or {},
                 "universe": d.get("universe"), "start": d["start_date"], "end": d["end_date"],
                 "cost": cost, "benchmark": bench},
            )
            m = res.get("metrics") or {}
            rows.append({"cost_multiple": mult, "run_id": res["run_id"],
                         "annual_return": m.get("annual_return"),
                         "sharpe": m.get("sharpe"),
                         "excess_cagr": m.get("excess_cagr")})
        except Exception as exc:  # noqa: BLE001
            rows.append({"cost_multiple": mult, "error": str(exc)[:200]})
    d1 = next((r.get("annual_return") for r in rows if r["cost_multiple"] == 1.0), None)
    d2 = next((r.get("annual_return") for r in rows if r["cost_multiple"] == 2.0), None)
    decay = None
    if d1 is not None and d2 is not None and abs(d1) > 1e-9:
        decay = round((d2 - d1) / abs(d1), 4)
    return {"rows": rows, "return_decay_1x_to_2x": decay}
