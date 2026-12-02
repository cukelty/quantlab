"""实盘接口。

所有写操作都会落审计，包括"只是看了一眼清单"。这不是过度设计——
实盘事后复盘最常问的一句话是"当时系统让你买什么，你为什么没买"。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.domains.live import audit as audit_store
from app.domains.live import service

router = APIRouter(prefix="/api/live", tags=["live"])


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
    service.cancel(client_order_id)
    return {"ok": True}


@router.get("/orders/{account_id}/export")
def get_export(account_id: str) -> dict:
    from app.domains.live.manual import export_csv
    return {"csv": export_csv(account_id)}


@router.get("/audit")
def get_audit(limit: int = 200, action: str | None = None) -> list[dict]:
    return audit_store.list_entries(limit=limit, action=action)


@router.get("/audit/verify")
def get_audit_verify() -> dict:
    return audit_store.verify()


@router.post("/reconcile")
def post_reconcile(req: ReconcileRequest) -> dict:
    return service.reconcile(req.account_id, req.actual)


@router.get("/limits")
def get_limits() -> dict:
    return service.current_limits().__dict__
