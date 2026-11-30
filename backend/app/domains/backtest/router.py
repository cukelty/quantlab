"""回测 HTTP 接口。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.domains.backtest import service

router = APIRouter(prefix="/api/backtest", tags=["回测"])


class RunRequest(BaseModel):
    strategy_id: str
    params: dict = Field(default_factory=dict)
    universe: str = "demo"
    start: str = "2018-01-01"
    end: str | None = None
    cost: dict = Field(default_factory=dict, description="覆盖默认成本参数")
    benchmark: str = Field("ew_bh", description="ew_bh(等权买入持有) | ew_daily | none")


class SweepRequest(BaseModel):
    strategy_id: str
    params: dict = Field(default_factory=dict)
    param_grid: dict = Field(..., description="参数名 -> 候选值列表")
    universe: str = "demo"
    start: str = "2018-01-01"
    end: str | None = None
    cost: dict = Field(default_factory=dict)
    benchmark: str = "ew_bh"


@router.post("/run", summary="提交回测（异步）")
def submit(req: RunRequest):
    end = req.end or date.today().isoformat()
    task_id = service.submit(req.strategy_id, req.params, req.universe, req.start, end,
                             req.cost, req.benchmark)
    return {"task_id": task_id, "status": "queued"}


@router.post("/sweep", summary="提交参数扫描（异步）")
def sweep(req: SweepRequest):
    end = req.end or date.today().isoformat()
    task_id = service.submit_sweep(req.strategy_id, req.params, req.param_grid,
                                   req.universe, req.start, end, req.cost, req.benchmark)
    return {"task_id": task_id, "status": "queued"}


@router.get("/runs/{run_id}/cost-sensitivity", summary="成本敏感性（1x/2x/3x 重跑）")
def cost_sensitivity(run_id: str):
    try:
        return service.cost_sensitivity(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get("/runs", summary="回测列表")
def runs(limit: int = Query(50, le=200), strategy_id: str | None = None):
    return service.list_runs(limit, strategy_id)


@router.get("/runs/{run_id}", summary="回测详情（含完整结果）")
def detail(run_id: str):
    d = service.get_run(run_id)
    if not d:
        raise HTTPException(404, "回测不存在")
    return d


@router.delete("/runs/{run_id}", summary="删除回测")
def delete(run_id: str):
    service.delete_run(run_id)
    return {"ok": True}
