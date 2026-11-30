"""实验对比：把几次回测放到同一张表里比。"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.domains.backtest import service as bt
from app.infra.db import get_db

router = APIRouter(prefix="/api/experiment", tags=["实验对比"])

METRIC_KEYS = ["annual_return", "sharpe", "sortino", "max_drawdown", "calmar",
               "annual_vol", "excess_cagr", "information_ratio", "annual_turnover",
               "win_rate_daily", "total_fees"]


class SaveRequest(BaseModel):
    name: str
    note: str = ""
    run_ids: list[str] = Field(default_factory=list)


@router.get("/compare", summary="对比多次回测")
def compare(run_ids: str):
    ids = [x for x in run_ids.split(",") if x]
    rows = []
    curves = {}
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
            **{k: m.get(k) for k in METRIC_KEYS},
        })
        tl = res.get("timeline") or []
        curves[rid] = [{"date": t["date"], "equity": t["equity"]} for t in tl]
    return {"rows": rows, "curves": curves, "metric_keys": METRIC_KEYS}


@router.get("/saved", summary="已保存的实验")
def saved():
    with get_db() as db:
        rows = db.execute("SELECT * FROM experiments ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


@router.post("/saved", summary="保存一次对比")
def save(req: SaveRequest):
    eid = datetime.now().strftime("%Y%m%d%H%M%S")
    with get_db() as db:
        db.execute("INSERT INTO experiments(id,name,note,run_ids,created_at) VALUES(?,?,?,?,datetime('now'))",
                   (eid, req.name, req.note, json.dumps(req.run_ids)))
    return {"id": eid}
