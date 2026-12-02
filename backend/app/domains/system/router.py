"""系统接口：健康检查、任务、仪表盘、配置。"""
from __future__ import annotations

import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from datetime import datetime

from app.core.config import PROJECT_DIR, settings
from app.domains.auth import service as auth
from app.domains.backtest import service as bt
from app.domains.backtest.rules import CostConfig
from app.domains.market.storage import coverage
from app.domains.strategy import service as strategy
from app.domains.system import findings_store
from app.infra.db import get_db
from app.infra.tasks import runner

router = APIRouter(prefix="/api/system", tags=["系统"])


def _task_scope() -> tuple[str | None, bool]:
    """当前会话的任务可见范围：单机为 (None, False)；成员 (uid, False)；管理员 (uid, True)。"""
    return auth.current_user_id(), auth.is_admin()


def _require_admin(action: str) -> None:
    """写数据/触发外部拉取的端点必须管理员（单机模式没有账号，自动放行）。"""
    if auth.auth_required() and not auth.is_admin():
        raise HTTPException(403, f"{action}需要管理员权限")


@router.get("/health", summary="健康检查")
def health():
    return {"status": "ok", "app": settings.app_name, "version": settings.app_version}


@router.get("/config", summary="系统配置（含默认成本模型）")
def config():
    return {
        "app": settings.app_name,
        "version": settings.app_version,
        "default_universe": settings.default_universe,
        "default_provider": settings.default_provider,
        "cost": CostConfig.from_settings().to_dict(),
        "task_types": runner.handlers(),
        # 绝对路径会暴露服务器目录结构；需要排障时看日志，不从接口给
        "data_dir": settings.data_dir.name,
    }


@router.get("/jobs", summary="定时任务执行记录")
def jobs():
    from app.infra import scheduler

    return {"last": scheduler.last_run(),
            "config": {"enabled": settings.scheduler_enabled,
                       "daily_time": settings.daily_job_time,
                       "universe": settings.daily_universe}}


@router.post("/jobs/run", summary="手动触发日终任务（管理员；排障/补跑用）")
def run_job(force: bool = True, universe: str | None = None, background: bool = False):
    """默认同步跑完返回结果；`background=true` 立刻返回、结果看 GET /jobs。

    全市场增量拉数是分钟级的，同步等会让浏览器超时、用户以为没跑 ——
    前端一律用 background=true，再轮询 job_runs。
    """
    from app.infra import scheduler

    _require_admin("触发日终任务")
    if background:
        if scheduler.is_running():
            return {"started": False, "reason": "日终任务正在运行中，稍后看结果即可"}
        threading.Thread(
            target=scheduler.run_daily, kwargs={"universe": universe, "force": force},
            name="daily-job-manual", daemon=True,
        ).start()
        return {"started": True, "universe": universe or settings.daily_universe}
    return scheduler.run_daily(universe=universe, force=force)


@router.get("/dashboard", summary="首页概览")
def dashboard():
    cov = coverage()
    runs = bt.list_runs(limit=5)
    # 「最近表现」那张图默认跟最近一条成功回测走；但滚动跑实验时，最好的那条很快被
    # 一条没调好的顶掉，首页就成了随机数。所以收藏优先：收藏了就用收藏的，没有才用最新的。
    # 底部「最近回测」表仍然按时间倒序，两处口径分开，避免互相污染。
    featured = bt.list_runs(limit=1, favorite_only=True)
    strategies = strategy.list_strategies()
    with get_db() as db:
        n_runs = db.execute("SELECT COUNT(*) c FROM runs").fetchone()["c"]
        n_tasks = db.execute("SELECT COUNT(*) c FROM tasks WHERE status='running'").fetchone()["c"]
    return {
        "coverage": cov,
        "strategies": len(strategies),
        "runs": n_runs,
        "running_tasks": n_tasks,
        "recent_runs": runs,
        "featured_run": featured[0] if featured else None,
        "latest_data": cov.get("end"),
    }


@router.get("/tasks", summary="任务列表")
def tasks(limit: int = 50):
    # 列表只给状态：result 是整份回测结果，30 条加起来几十 KB，
    # 前端每 4 秒轮询一次纯属浪费。要明细请走 /tasks/{id}。
    owner, see_all = _task_scope()
    rows = runner.list(max(1, min(int(limit), 200)), owner=owner, see_all=see_all)
    return [{k: v for k, v in r.items() if k not in ("result", "payload")} for r in rows]


@router.get("/tasks/{task_id}", summary="任务详情（前端轮询用）")
def task(task_id: str):
    owner, see_all = _task_scope()
    t = runner.get(task_id, owner=owner, see_all=see_all)
    if not t:
        raise HTTPException(404, "任务不存在")
    return t


@router.post("/tasks/{task_id}/cancel", summary="取消任务")
def cancel(task_id: str):
    owner, see_all = _task_scope()
    return {"cancelled": runner.cancel(task_id, owner=owner, see_all=see_all)}


@router.delete("/tasks", summary="清理已结束的历史任务")
def purge_tasks(status: str = "failed,cancelled"):
    """默认只清失败/取消的记录；success 要显式指定（回测历史仍是证据，别手滑清空）。

    成员只清自己的；管理员清所有。
    """
    wanted = tuple(x.strip() for x in status.split(",") if x.strip())
    owner, see_all = _task_scope()
    removed = runner.purge(wanted, owner=owner, see_all=see_all)
    return {"removed": removed, "statuses": [x for x in wanted if x in ("success", "failed", "cancelled")]}


# ---------------- 结论墙 ----------------
# 数据从 data/meta/findings.json 来，页面可直接改：结论是会变的，写死在前端就得重新构建。

class FindingRequest(BaseModel):
    verdict: str = Field(..., description="yes(成立) / no(证伪) / open(待定)")
    claim: str
    evidence: str = Field(..., description="必须有可复核的数字")
    doc: str = Field(..., description="文档出处，如 docs/26")
    repro: str | None = Field(None, description="重跑命令，可选")


@router.get("/findings", summary="结论墙")
def get_findings():
    try:
        return findings_store.list_findings()
    except ValueError as exc:
        raise HTTPException(500, str(exc)) from exc


@router.post("/findings", summary="新增一条结论")
def post_finding(req: FindingRequest):
    try:
        return findings_store.create_finding(req.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/findings/{finding_id}", summary="改一条结论")
def put_finding(finding_id: str, req: FindingRequest):
    try:
        return findings_store.update_finding(finding_id, req.model_dump())
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/findings/export", summary="导出到 docs/findings.md（让结论进 git）")
def export_findings_md():
    try:
        return findings_store.export_markdown()
    except ValueError as exc:
        raise HTTPException(500, str(exc)) from exc


@router.delete("/findings/{finding_id}", summary="删一条结论")
def remove_finding(finding_id: str):
    # 结论是共享的，编辑可以协作，删除是破坏性动作——只给管理员。
    if auth.auth_required() and not auth.is_admin():
        raise HTTPException(403, "仅管理员可删除结论")
    try:
        findings_store.delete_finding(finding_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}


@router.get("/guide", summary="使用手册（Markdown 原文，给设置页渲染）")
def get_guide():
    p = PROJECT_DIR / "docs" / "25-user-guide.md"
    if not p.exists():
        raise HTTPException(404, "手册文件 docs/25-user-guide.md 不存在")
    text = p.read_text(encoding="utf-8")
    return {
        "markdown": text,
        "lines": text.count("\n") + 1,
        "updated_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
    }
