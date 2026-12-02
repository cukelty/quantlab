"""标的池 PIT（时点成分）接口：用于消除幸存者偏差。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.domains.auth import service as auth
from app.domains.market import universe as uni

router = APIRouter(prefix="/api/universe", tags=["标的池"])


def _require_admin(action: str) -> None:
    """成分/退市数据是回测的前提，写入口只给管理员（单机模式自动放行）。"""
    if auth.auth_required() and not auth.is_admin():
        raise HTTPException(403, f"{action}需要管理员权限")


class ImportRequest(BaseModel):
    universe: str
    rows: list[dict]


class DelistRequest(BaseModel):
    rows: list[dict]


@router.get("/{name}/asof", summary="某日期的成分股（PIT）")
def asof(name: str, date: str | None = None):
    return uni.members_asof(name, date)


@router.get("/{name}/coverage", summary="PIT 覆盖度")
def coverage(name: str):
    return uni.coverage(name)


@router.post("/import", summary="导入历史成分区间")
def import_members(req: ImportRequest):
    _require_admin("导入成分区间")
    return uni.import_members(req.universe, req.rows)


@router.post("/delisted", summary="登记退市股票")
def delisted(req: DelistRequest):
    _require_admin("登记退市股票")
    return uni.mark_delisted(req.rows)
