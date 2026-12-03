"""回测 HTTP 接口。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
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
    engine: str = Field("auto", description="auto | loop | vector")


class IndexRunRequest(BaseModel):
    strategy_id: str
    index: str = Field(..., description="指数代码，如 000300 / 000688 / NDX")
    params: dict = Field(default_factory=dict)
    start: str = "2015-01-01"
    end: str | None = None
    cost_rate: float | None = Field(None, description="单边换仓费率，默认 0.0008")
    cost: dict = Field(default_factory=dict)


class RunMetaRequest(BaseModel):
    favorite: bool | None = None
    tags: list[str] | None = Field(None, description="整体覆盖；空列表表示清空标签")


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
    bad = service.validate_window(req.start, end) or service.precheck(req.universe, req.benchmark)
    if bad:
        raise HTTPException(400, bad)
    task_id = service.submit(req.strategy_id, req.params, req.universe, req.start, end,
                             req.cost, req.benchmark, req.engine)
    return {"task_id": task_id, "status": "queued"}


@router.post("/run-index", summary="提交单指数回测（异步；仓位×指数收益，不撮合）")
def submit_index(req: IndexRunRequest):
    from app.domains.market import index_sync

    code = req.index.strip().lstrip(".")
    if not index_sync.has_index(code):
        raise HTTPException(400, f"指数 {code} 尚未同步，请先在数据中心同步")
    end = req.end or date.today().isoformat()
    bad = service.validate_window(req.start, end)
    if bad:
        raise HTTPException(400, bad)
    task_id = service.submit_index(req.strategy_id, code, req.params, req.start, end,
                                   req.cost_rate, req.cost)
    return {"task_id": task_id, "status": "queued"}


@router.post("/sweep", summary="提交参数扫描（异步）")
def sweep(req: SweepRequest):
    end = req.end or date.today().isoformat()
    bad = service.validate_window(req.start, end) or service.precheck(req.universe, req.benchmark)
    if bad:
        raise HTTPException(400, bad)
    if not req.param_grid:
        raise HTTPException(400, "参数网格为空：至少给一个参数和候选值")
    task_id = service.submit_sweep(req.strategy_id, req.params, req.param_grid,
                                   req.universe, req.start, end, req.cost, req.benchmark)
    return {"task_id": task_id, "status": "queued"}


class WalkForwardRequest(BaseModel):
    strategy_id: str
    params: dict = Field(default_factory=dict)
    param_grid: dict = Field(default_factory=dict, description="参数名 -> 候选值列表")
    universe: str = "demo"
    start: str = "2018-01-01"
    end: str | None = None
    cost: dict = Field(default_factory=dict)
    benchmark: str = "ew_bh"
    mode: str = Field("walkforward", description="walkforward | holdout")
    n_splits: int = 4
    train_months: int = 24
    test_months: int = 6
    split_ratio: float = 0.7
    objective: str = Field("sharpe", description="训练段择优指标")


@router.post("/walkforward", summary="提交样本外验证（异步）")
def walkforward(req: WalkForwardRequest):
    end = req.end or date.today().isoformat()
    bad = service.validate_window(req.start, end) or service.precheck(req.universe, req.benchmark)
    if bad:
        raise HTTPException(400, bad)
    task_id = service.submit_walkforward(
        req.strategy_id, req.params, req.param_grid, req.universe, req.start, end,
        req.cost, req.benchmark, req.mode, req.n_splits, req.train_months,
        req.test_months, req.split_ratio, req.objective)
    return {"task_id": task_id, "status": "queued"}


report_router = APIRouter(tags=["报告"])


@report_router.get("/report/{run_id}", response_class=HTMLResponse, summary="可打印回测报告")
def report(run_id: str, t: str | None = None):
    from app.domains.auth import service as _auth
    from app.domains.backtest import report as rpt
    from app.domains.backtest import share

    shared = None
    # 这里原来判的是 auth_password（遗留 Basic 模式）——账号模式（users 表非空、
    # auth_password 为空）下等于不设门：知道 run_id 就能看报告。
    # 门控应对齐"系统是否要求登录"，而不是"有没有配 Basic 密码"。
    if _auth.auth_required():
        shared = share.check(t, run_id)

    # 有效分享链接是"一次性通行证"，不再叠加归属过滤；否则把链接发给同事，
    # 对方登录自己的账号反而 404。
    d = service.get_run(run_id, enforce=not bool(shared))
    if not d:
        # 区分"没登录"和"登录了但这条不是你的"：前者 401（去登录），后者 404。
        # 混成 401 会让已登录的成员以为自己掉线了。
        if _auth.auth_required() and not shared and not _auth.current_user_id():
            raise HTTPException(401, "需要登录，或使用有效的分享链接")
        raise HTTPException(404, "回测不存在")

    result = d.get("result") or {}
    return HTMLResponse(rpt.render(d, d.get("metrics") or {}, result, shared=bool(shared)))


@router.post("/runs/{run_id}/share", summary="生成只读分享链接")
def create_share(run_id: str, ttl_days: int = 7):
    from app.domains.backtest import share

    if not service.get_run(run_id):
        raise HTTPException(404, "回测不存在")
    return share.create(run_id, ttl_days)


@router.get("/runs/{run_id}/shares", summary="该回测已生成的分享链接")
def list_shares(run_id: str):
    from app.domains.backtest import share

    # 拿到一条分享链接的人知道 run_id，但不能因此看到/撤销这份回测的其它链接
    if not service.get_run(run_id):
        raise HTTPException(404, "回测不存在")
    return share.for_run(run_id)


@router.delete("/share/{token}", summary="撤销分享链接")
def revoke_share(token: str):
    from app.domains.backtest import share

    link = share.get(token)
    if not link or not service.get_run(link["run_id"]):
        raise HTTPException(404, "分享链接不存在")
    return share.revoke(token)


@router.get("/runs/{run_id}/capacity", summary="容量分析（资金规模放大后重跑）")
def capacity(run_id: str):
    try:
        return service.capacity_analysis(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get("/runs/{run_id}/cost-sensitivity", summary="成本敏感性（1x/2x/3x 重跑）")
def cost_sensitivity(run_id: str):
    try:
        return service.cost_sensitivity(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get("/multiple-testing", summary="库级多重检验（试了多少次、校正后几条还显著）")
def multiple_testing(alpha: float = Query(0.05, gt=0, le=0.5)):
    from app.domains.backtest import multiple_testing as mt

    return mt.library_summary(alpha)


@router.get("/holdout-status", summary="留出集花费情况（holdout 还是不是干净的样本外）")
def holdout_status():
    from app.domains.backtest import multiple_testing as mt

    return mt.holdout_status()


@router.get("/runs", summary="回测列表")
def runs(limit: int = Query(50, le=500), strategy_id: str | None = None,
         include_derived: bool = Query(False, description="是否包含成本敏感度等派生的临时回测"),
         era: str | None = Query(None, description="口径世代，如 1.6 / pre1.6"),
         engine: str | None = Query(None, description="引擎版本，如 1.5.0"),
         q: str | None = Query(None, description="关键词：策略/参数/区间/run_id"),
         tag: str | None = Query(None, description="按标签精确筛选"),
         favorite_only: bool = Query(False, description="只看收藏")):
    return service.list_runs(limit, strategy_id, include_derived, era, engine, q, tag, favorite_only)


@router.patch("/runs/{run_id}/meta", summary="改收藏与标签（不动回测结果）")
def patch_run_meta(run_id: str, req: RunMetaRequest):
    try:
        return service.set_run_meta(run_id, req.favorite, req.tags)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/runs/{run_id}/attribution", summary="重算收益归因（不重跑回测）")
def recompute_attribution_endpoint(run_id: str):
    from app.domains.backtest.service import recompute_attribution

    # 先过可见性：这个接口会原地改写 result.json，和"读详情"不是同一类风险。
    # 少了这一步，成员拿别人的 run_id 就能覆盖对方的归因与可信度段。
    if not service.get_run(run_id):
        raise HTTPException(404, "回测不存在")
    try:
        return recompute_attribution(run_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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
