"""因子分析接口。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.domains.factor import library, service

router = APIRouter(prefix="/api/factors", tags=["因子分析"])


class AnalyzeRequest(BaseModel):
    factor: str = "mom_20"
    factors: list[str] | None = Field(None, description="多因子等权合成，传入后忽略 factor")
    universe: str = "demo"
    start: str = "2019-01-01"
    end: str | None = None
    horizon: int = 5
    groups: int = 5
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
