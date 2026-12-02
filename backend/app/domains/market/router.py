"""行情 HTTP 接口（薄路由，只做参数校验和 DTO 转换）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.domains.auth import service as auth
from app.domains.market import service

router = APIRouter(prefix="/api/market", tags=["行情数据"])


def _require_admin(action: str) -> None:
    """同步/写入类端点只给管理员：成员能改行情就等于能改别人的回测结论。

    单机模式（还没建账号）自动放行，行为和以前一致。
    """
    if auth.auth_required() and not auth.is_admin():
        raise HTTPException(403, f"{action}需要管理员权限")


class UpdateRequest(BaseModel):
    universe: str = Field("demo", description="标的池：demo | hs300 | custom:600519,000858")
    provider: str = Field("auto", description="auto | synthetic | baostock | akshare")
    start: str = Field("2018-01-01", description="起始日期 YYYY-MM-DD")
    end: str | None = Field(None, description="结束日期，默认今天")
    sample_size: int = Field(30, ge=1, le=300, description="标的池取样数量")


@router.get("/fundamentals/status", summary="PIT 财务数据现状")
def fundamentals_status():
    from app.domains.market import fundamentals

    return fundamentals.status()


@router.post("/fundamentals/sync", summary="同步 PIT 财务数据（按报告期，异步任务）")
def fundamentals_sync(start_year: int = 2019, end_year: int | None = None):
    _require_admin("同步财务数据")
    task_id = service.start_fundamentals(start_year, end_year)
    return {"task_id": task_id, "status": "queued", "years": [start_year, end_year]}


@router.get("/audit/summary", summary="数据体检汇总（回测门禁依据）")
def audit_summary():
    from app.domains.market import audit

    return audit.summary()


@router.post("/audit/run", summary="跑一次数据体检（异步任务）")
def audit_run(symbols: str | None = Query(None, description="逗号分隔；不传=全部已入库标的")):
    _require_admin("运行数据体检")
    syms = [x.strip() for x in symbols.split(",") if x.strip()] if symbols else None
    return {"task_id": service.start_audit(syms), "status": "queued"}


@router.post("/index/sync", summary="同步指数日线（基准/单指数回测用）")
def sync_index(code: str = "000300"):
    _require_admin("同步指数日线")
    from app.domains.market import index_sync

    try:
        return index_sync.sync_index(code)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"指数 {code} 拉取失败：{exc}") from exc


@router.post("/index/sync-many", summary="批量同步指数（单个失败不影响其它）")
def sync_index_many(codes: str | None = Query(None, description="逗号分隔；不传=默认 5 个")):
    _require_admin("批量同步指数")
    from app.domains.market import index_sync

    wanted = [c.strip() for c in codes.split(",") if c.strip()] if codes else None
    results = index_sync.sync_many(wanted)
    return {"ok": sum(1 for r in results if r.get("ok")), "total": len(results), "items": results}


@router.post("/index/sync-dividend", summary="同步指数股息率（超额口径修正用）")
def sync_index_dividend(codes: str | None = Query(None, description="逗号分隔；默认 5 个")):
    _require_admin("同步指数股息率")
    from app.domains.market import index_sync

    wanted = [c.strip() for c in codes.split(",") if c.strip()] if codes else None
    results = index_sync.sync_div_yield(wanted)
    ok = [r for r in results if r.get("ok")]
    return {"results": results, "ok": len(ok), "failed": len(results) - len(ok),
            "note": "美股指数与中证未覆盖的指数没有官方股息率，超额不做修正"}


@router.get("/index/list", summary="指数清单（含同步状态）")
def list_index():
    from app.domains.market import index_sync

    return index_sync.catalog()


@router.get("/providers", summary="数据源可用性")
def list_providers():
    return service.providers()


@router.post("/symbols/sync", summary="同步全市场标的清单与退市名单（联网，约 10 秒）")
def symbols_sync(delisted: bool = True):
    _require_admin("同步标的清单")
    from app.domains.market import universe_sync

    out = {"symbols": universe_sync.sync_symbols()}
    if delisted:
        out["delisted"] = universe_sync.sync_delisted()
    out["stats"] = universe_sync.symbol_stats()
    return out


@router.get("/symbols/stats", summary="标的域统计（在池/退市/有行情）")
def symbols_stats():
    from app.domains.market import universe_sync

    return universe_sync.symbol_stats()


@router.post("/universe/snapshot", summary="拍一张指数成分快照（累积成 PIT）")
def universe_snapshot(index_code: str = "000300", name: str | None = None):
    _require_admin("拍成分快照")
    from app.domains.market import universe_sync

    try:
        return universe_sync.snapshot_index(index_code, name)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/markets", summary="市场注册表（已接通/预留）")
def markets():
    from app.domains.market import registry

    return registry.list_markets()


@router.get("/pit/coverage", summary="PIT 财务数据覆盖度")
def pit_coverage():
    from app.domains.market import pit

    return pit.coverage()


@router.get("/overview", summary="数据覆盖概览")
def overview():
    return service.overview()


@router.get("/calendar", summary="交易日历状态")
def calendar_status():
    from app.domains.market.calendar import calendar_status as status

    return status()


@router.get("/fingerprint", summary="行情内容指纹（回测可复现性依据）")
def fingerprint():
    from app.domains.market.storage import data_fingerprint

    return {"snapshot": data_fingerprint()}


@router.get("/symbols", summary="已注册标的列表")
def symbols(universe: str = Query("demo")):
    return [
        {"symbol": i.symbol, "name": i.name, "exchange": i.exchange, "board": i.board}
        for i in service.resolve_universe(universe)
    ]


@router.get("/bars", summary="单标的 K 线")
def bars(
    symbol: str,
    start: str = Query("1990-01-01"),
    end: str = Query("2099-12-31"),
    market: str = Query("cn"),
    freq: str = Query("1d"),
):
    from datetime import date

    if end == "2099-12-31":
        end = date.today().isoformat()
    try:
        return service.bars(symbol, start, end, market=market, freq=freq)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/update", summary="触发数据更新（异步任务）")
def update(req: UpdateRequest):
    _require_admin("更新行情数据")
    from datetime import date

    end = req.end or date.today().isoformat()
    task_id = service.start_update(req.universe, req.provider, req.start, end, req.sample_size)
    return {"task_id": task_id, "status": "queued"}
