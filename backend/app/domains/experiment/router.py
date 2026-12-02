"""实验对比：把几次回测放到同一张表里比。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.domains.auth import service as auth
from app.domains.backtest import service as bt
from app.infra.db import get_db

router = APIRouter(prefix="/api/experiment", tags=["实验对比"])

METRIC_KEYS = ["annual_return", "sharpe", "sortino", "max_drawdown", "calmar",
               "annual_vol", "excess_cagr", "excess_cagr_vs_ew", "information_ratio",
               "annual_turnover", "win_rate_daily", "total_fees"]


def _owner_filter() -> str | None:
    """实验归属：单机不设限；管理员看全部；成员只看自己的。"""
    uid = auth.current_user_id()
    if not uid or auth.is_admin():
        return None
    return uid


class SaveRequest(BaseModel):
    name: str
    note: str = ""
    run_ids: list[str] = Field(default_factory=list)


@router.get("/compare", summary="对比多次回测")
def compare(run_ids: str):
    ids = [x for x in run_ids.split(",") if x]
    rows = []
    navs: dict[str, dict[str, float]] = {}
    for rid in ids:
        d = bt.get_run(rid)
        if not d:
            continue
        res = d.get("result") or {}
        m = d.get("metrics") or {}
        rows.append({
            "run_id": rid,
            "strategy": (res.get("strategy") or {}).get("name") or d.get("strategy_id"),
            "params": d.get("params"),
            "start": d.get("start_date"),
            "end": d.get("end_date"),
            # 同图对比必须先看清前提：池子/基准/成本/引擎不同，曲线本来就不可比
            "universe": d.get("universe") or res.get("universe"),
            "benchmark": res.get("benchmark"),
            "engine": res.get("engine"),
            "cost": res.get("cost") or d.get("cost_config"),
            **{k: m.get(k) for k in METRIC_KEYS},
        })
        tl = res.get("timeline") or []
        if not tl:
            continue
        base = float(tl[0]["equity"]) or 1.0
        # 归一到首日 1.0：不同起点/初始资金的曲线才能放在同一张图上比"形状"
        navs[rid] = {t["date"]: float(t["equity"]) / base for t in tl}

    dates = sorted({d for c in navs.values() for d in c})
    curves = {rid: [{"date": d, "nav": c.get(d), "equity": c.get(d)} for d in dates]
              for rid, c in navs.items()}
    return {"rows": rows, "curves": curves, "dates": dates, "metric_keys": METRIC_KEYS}


@router.get("/saved", summary="已保存的实验")
def saved():
    owner = _owner_filter()
    sql = "SELECT * FROM experiments"
    args: list = []
    if owner:
        sql += " WHERE owner_id=?"
        args.append(owner)
    sql += " ORDER BY created_at DESC"
    with get_db() as db:
        rows = db.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


@router.post("/saved", summary="保存一次对比")
def save(req: SaveRequest):
    # 秒级时间戳在同一秒内保存两次会撞主键（前端连点两下就复现），加随机后缀
    eid = datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4]
    with get_db() as db:
        db.execute(
            "INSERT INTO experiments(id,name,note,run_ids,owner_id,created_at)"
            " VALUES(?,?,?,?,?,datetime('now'))",
            (eid, req.name, req.note, json.dumps(req.run_ids), auth.current_user_id() or "local"),
        )
    return {"id": eid}
