"""标的池 PIT（时点成分）接口：用于消除幸存者偏差。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.domains.market import universe as uni

router = APIRouter(prefix="/api/universe", tags=["标的池"])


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
    return uni.import_members(req.universe, req.rows)


@router.post("/delisted", summary="登记退市股票")
def delisted(req: DelistRequest):
    return uni.mark_delisted(req.rows)
