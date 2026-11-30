"""回测业务层：提交、执行、落盘、查询。"""
from __future__ import annotations

import hashlib
import itertools
import json
import uuid
from datetime import date, datetime

import pandas as pd

from app.core.config import settings
from app.domains.backtest.engine import run_backtest
from app.domains.backtest.rules import CostConfig
from app.domains.market import service as market_service
from app.domains.market import storage
from app.domains.strategy import service as strategy_service
from app.infra.db import get_db
from app.infra.tasks import TaskContext, runner


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def data_snapshot_id() -> str:
    cov = storage.coverage()
    raw = f"{cov['symbols']}|{cov['rows']}|{cov['start']}|{cov['end']}"
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def compute_run_id(sid: str, version: str, params: dict, universe: str,
                   start: str, end: str, cost: dict) -> str:
    payload = json.dumps(
        {"s": sid, "v": version, "p": params, "u": universe, "a": start, "b": end,
         "c": cost, "d": data_snapshot_id()},
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def _instantiate(strategy, params: dict):
    import inspect

    cls = getattr(strategy, "Strategy", None)
    if cls is None:
        raise ValueError("策略文件缺少 Strategy 类")
    try:
        sig = inspect.signature(cls.__init__)
        if len(list(sig.parameters)) > 1:  # 除了 self 还接收参数
            return cls(params)
    except (ValueError, TypeError):
        pass
    return cls()


def _load_data(symbols: list[str], start: str, end: str) -> dict[str, pd.DataFrame]:
    panel = storage.load_panel(symbols, start, end)
    if not panel:
        raise ValueError("本地无行情数据，请先在【数据中心】执行一次数据更新")
    # 剔除完全无数据的标的
    valid = panel["close"].dropna(how="all", axis=1).columns.tolist()
    return {k: v[valid] for k, v in panel.items()}


def run_backtest_task(ctx: TaskContext, payload: dict) -> dict:
    sid = payload["strategy_id"]
    params = payload.get("params") or {}
    universe = payload.get("universe") or "demo"
    start = payload.get("start") or "2018-01-01"
    end = payload.get("end") or date.today().isoformat()
    cost = CostConfig(**{**CostConfig.from_settings().to_dict(), **(payload.get("cost") or {})})

    ctx.report(5, "校验参数 ...")
    meta = strategy_service.get_strategy(sid)
    errors = strategy_service.validate_params(meta.get("params_schema") or {}, params).get("errors", [])
    if errors:
        raise ValueError("参数校验失败: " + "; ".join(errors))

    version = meta.get("version", "untracked")
    run_id = compute_run_id(sid, version, params, universe, start, end, cost.to_dict())

    with get_db() as db:
        row = db.execute("SELECT * FROM runs WHERE id=? AND status='success'", (run_id,)).fetchone()
    if row:
        result_path = row["result_path"]
        if result_path and (settings.run_dir / result_path).exists():
            ctx.report(100, "命中相同配置的历史回测，直接复用")
            return {"run_id": run_id, "reused": True}

    ctx.report(15, "加载行情 ...")
    sym_infos = market_service.resolve_universe(universe)
    symbols = [s.symbol for s in sym_infos]
    panel = _load_data(symbols, start, end)
    calendar = panel["open"].index
    if len(calendar) < 60:
        raise ValueError("可用交易区间不足 60 个交易日")

    ctx.report(35, "执行策略信号 ...")
    module = strategy_service.load_module(sid)
    strat = _instantiate(module, params)

    with get_db() as db:
        db.execute(
            """INSERT INTO runs(id,strategy_id,strategy_version,params,universe,start_date,end_date,
                 cost_config,data_snapshot,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET status='running', created_at=excluded.created_at""",
            (run_id, sid, version, json.dumps(params, ensure_ascii=False), universe, start, end,
             json.dumps(cost.to_dict()), data_snapshot_id(), "running", _now()),
        )

    ctx.report(50, f"回测 {len(symbols)} 只标的，{len(calendar)} 个交易日 ...")
    result = run_backtest(panel, symbols, strat, params, cost, start, end,
                          meta={"strategy": sid, "run_id": run_id, "version": version})

    ctx.report(85, "生成报告 ...")
    rel = f"{run_id}/result.json"
    out_dir = settings.run_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    payload_out = {
        "run_id": run_id,
        "strategy": {"id": sid, "name": meta.get("name"), "version": version},
        "params": params,
        "universe": universe,
        "symbols": [{"symbol": s.symbol, "name": s.name} for s in sym_infos],
        "start": start, "end": end,
        "cost": cost.to_dict(),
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
           cost: dict | None = None) -> str:
    return runner.submit(
        "backtest.run",
        {"strategy_id": strategy_id, "params": params, "universe": universe,
         "start": start, "end": end, "cost": cost or {}},
        message="等待执行",
    )


def run_sweep_task(ctx: TaskContext, payload: dict) -> dict:
    """参数扫描：对参数网格逐组回测，输出参数平原数据。"""
    grid = payload.get("param_grid") or {}
    base = payload.get("params") or {}
    sid = payload["strategy_id"]
    universe = payload.get("universe") or "demo"
    start = payload.get("start")
    end = payload.get("end")

    keys = list(grid.keys())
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
                 "start": start, "end": end, "cost": payload.get("cost") or {}},
            )
            m = res.get("metrics") or {}
            rows.append({"params": params, "run_id": res["run_id"],
                         "annual_return": m.get("annual_return"),
                         "sharpe": m.get("sharpe"),
                         "max_drawdown": m.get("max_drawdown")})
        except Exception as exc:  # noqa: BLE001
            rows.append({"params": params, "error": str(exc)[:200]})
        ctx.report(5 + 90 * i / len(combos), f"扫描 {i}/{len(combos)}")

    return {"rows": rows, "keys": keys}


runner.register("backtest.sweep", run_sweep_task)


def submit_sweep(strategy_id: str, params: dict, param_grid: dict, universe: str,
                 start: str, end: str, cost: dict | None = None) -> str:
    return runner.submit(
        "backtest.sweep",
        {"strategy_id": strategy_id, "params": params, "param_grid": param_grid,
         "universe": universe, "start": start, "end": end, "cost": cost or {}},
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
