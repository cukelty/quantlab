"""实盘接口。

所有写操作都会落审计，包括"只是看了一眼清单"。这不是过度设计——
实盘事后复盘最常问的一句话是"当时系统让你买什么，你为什么没买"。

归属：实盘单挂在纸面账户上，所以权限直接复用账户 owner——
成员能操作自己的账户，管理员能看全部；全链校验是系统级动作，只给管理员。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.domains.auth import service as auth
from app.domains.live import audit as audit_store
from app.domains.live import service
from app.domains.paper import service as paper

router = APIRouter(prefix="/api/live", tags=["live"])


def _require_admin() -> None:
    if auth.auth_required() and not auth.is_admin():
        raise HTTPException(403, "仅管理员可用")


class PreviewRequest(BaseModel):
    account_id: str
    persist: bool = False


class FillRequest(BaseModel):
    shares: int = Field(gt=0)
    price: float = Field(gt=0)


class ReconcileRequest(BaseModel):
    account_id: str
    actual: dict[str, int]


@router.post("/preview")
def post_preview(req: PreviewRequest) -> dict:
    try:
        return service.preview(req.account_id, persist=req.persist)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/orders")
def get_orders(account_id: str, status: str | None = None, limit: int = 200) -> list[dict]:
    return service.orders(account_id, status=status, limit=limit)


@router.post("/orders/{client_order_id}/fill")
def post_fill(client_order_id: str, req: FillRequest) -> dict:
    try:
        return service.fill(client_order_id, req.shares, req.price)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/orders/{client_order_id}/cancel")
def post_cancel(client_order_id: str) -> dict:
    try:
        service.cancel(client_order_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@router.get("/orders/{account_id}/export")
def get_export(account_id: str) -> dict:
    from app.domains.live.manual import export_csv

    paper.require_visible(account_id)
    return {"csv": export_csv(account_id)}


@router.get("/audit")
def get_audit(limit: int = 200, action: str | None = None) -> list[dict]:
    # 非管理员只看自己账户（及其订单）的条目；过滤在 SQL 里做，不受 LIMIT 影响
    return audit_store.list_entries(limit=limit, action=action, accounts=service.visible_account_ids())


@router.get("/audit/verify")
def get_audit_verify() -> dict:
    _require_admin()
    return audit_store.verify()


@router.post("/reconcile")
def post_reconcile(req: ReconcileRequest) -> dict:
    try:
        return service.reconcile(req.account_id, req.actual)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/limits")
def get_limits() -> dict:
    return service.current_limits().__dict__
