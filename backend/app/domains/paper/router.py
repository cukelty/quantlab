"""纸面交易接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.domains.paper import service

router = APIRouter(prefix="/api/paper", tags=["纸面交易"])


class AccountRequest(BaseModel):
    strategy_id: str
    params: dict = Field(default_factory=dict)
    universe: str = "demo"
    cash: float = Field(1_000_000.0, gt=0, le=1e12, description="初始资金（元）")


@router.get("/accounts", summary="账户列表")
def accounts():
    return service.list_accounts()


@router.post("/accounts", summary="创建纸面账户")
def create(req: AccountRequest):
    try:
        return service.create_account(req.strategy_id, req.params, req.universe, req.cash)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/accounts/{aid}", summary="账户详情（含持仓与订单）")
def detail(aid: str):
    try:
        return service.require_visible(aid)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.post("/accounts/{aid}/rebalance", summary="走一步：生成信号并按最新价模拟成交")
def rebalance(aid: str):
    try:
        service.require_visible(aid)
        return service.rebalance(aid)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/accounts/{aid}", summary="删除账户")
def delete(aid: str):
    try:
        service.require_visible(aid)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return service.delete_account(aid)
