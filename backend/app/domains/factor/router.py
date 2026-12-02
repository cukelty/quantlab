"""因子分析接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.domains.factor import library, service

router = APIRouter(prefix="/api/factors", tags=["因子分析"])


class AnalyzeRequest(BaseModel):
    factor: str = "mom_20"
    factors: list[str] | None = Field(None, max_length=20, description="多因子等权合成，传入后忽略 factor")
    universe: str = "demo"
    start: str = "2019-01-01"
    end: str | None = None
    # 边界写进 schema：horizon/groups 越界以前会在 qcut/range 里抛 500，
    # 参数错误应该是 400，不是"服务器炸了"。
    horizon: int = Field(5, ge=1, le=60)
    groups: int = Field(5, ge=2, le=20)
    params: dict = Field(default_factory=dict)


@router.get("", summary="因子库清单")
def list_factors():
    return {"factors": library.describe_all()}


@router.post("/analyze", summary="IC 与分层分析")
def analyze(req: AnalyzeRequest):
    from datetime import date

    end = req.end or date.today().isoformat()
    try:
        return service.analyze(req.factor, req.start, end, req.universe,
                               req.horizon, req.groups, req.params, req.factors)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
