"""每日定时任务：让平台"自己往前跑"，而不是每次都要人点。

一个日终任务做四件事（顺序有讲究）：
1. 增量更新行情（近 7 天，upsert 合并，成本很低）
2. 拍成分快照（PIT 只能靠每天累积，这是唯一"必须每天做"的动作）
3. 所有纸面账户走一步（这才叫纸面交易，手动点等于回测）
4. 落一条 job_runs 记录，前端能看到"昨天跑没跑、结果如何"

刻意不引入 APScheduler：单机、单进程、一天一次，用 asyncio 睡到点即可，
少一个依赖也少一处版本冲突。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta

from app.core.config import settings
from app.infra.db import get_db

logger = logging.getLogger("quantlab.scheduler")

JOB_NAME = "daily"
INDEXES = ("000300", "000905")          # 每天快照的指数成分


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _record(status: str, detail: dict) -> None:
    import json

    with get_db() as db:
        db.execute(
            """INSERT INTO job_runs(job, run_date, status, detail, created_at)
               VALUES(?,?,?,?,?)
               ON CONFLICT(job, run_date) DO UPDATE SET status=excluded.status,
                 detail=excluded.detail, created_at=excluded.created_at""",
            (JOB_NAME, date.today().isoformat(), status, json.dumps(detail, ensure_ascii=False), _now()),
        )


def last_run() -> dict | None:
    import json

    with get_db() as db:
        row = db.execute(
            "SELECT * FROM job_runs WHERE job=? ORDER BY run_date DESC LIMIT 1", (JOB_NAME,)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["detail"] = json.loads(d.get("detail") or "{}")
    except Exception:  # noqa: BLE001
        pass
    return d


def run_daily(universe: str | None = None, force: bool = False) -> dict:
    """日终任务。幂等：同一天重复跑只会覆盖当天记录，行情是 upsert。"""
    universe = universe or settings.daily_universe
    today = date.today()

    if not force:
        prev = last_run()
        if prev and prev["run_date"] == today.isoformat() and prev["status"] == "success":
            return {"skipped": True, "reason": "今日已成功执行", "last": prev}

    out: dict = {"universe": universe, "started_at": _now()}
    errors: list[str] = []

    # ---- 1. 增量行情 ----
    try:
        from app.domains.market import service as market
        from app.infra.tasks import TaskContext

        start = (today - timedelta(days=7)).isoformat()
        res = market.run_update(TaskContext(task_id="scheduler", payload={}), {
            "universe": universe, "provider": "akshare",
            "start": start, "end": today.isoformat(),
        })
        out["bars"] = {"updated": res.get("updated"), "failed": res.get("failed"),
                       "range": res.get("range")}
    except Exception as exc:  # noqa: BLE001
        errors.append(f"行情更新: {exc}")
        logger.exception("日终任务-行情更新失败")

    # ---- 2. 成分快照 ----
    snaps = {}
    try:
        from app.domains.market import universe_sync

        for idx in INDEXES:
            try:
                r = universe_sync.snapshot_index(idx)
                snaps[idx] = {"members": r["members"], "added": r["added_count"],
                              "removed": r["removed_count"]}
            except Exception as exc:  # noqa: BLE001
                errors.append(f"成分快照 {idx}: {exc}")
        out["snapshots"] = snaps
    except Exception as exc:  # noqa: BLE001
        errors.append(f"成分快照: {exc}")

    # ---- 3. 纸面账户走一步 ----
    try:
        from app.domains.paper import service as paper

        done, failed = [], []
        for acc in paper.list_accounts():
            try:
                r = paper.rebalance(acc["id"])
                done.append({"account": acc["id"], "equity": r.get("equity"),
                             "stale_days": r.get("stale_days")})
            except Exception as exc:  # noqa: BLE001
                failed.append({"account": acc["id"], "error": str(exc)[:120]})
        out["paper"] = {"rebalanced": done, "failed": failed}
    except Exception as exc:  # noqa: BLE001
        errors.append(f"纸面交易: {exc}")

    out["errors"] = errors
    out["finished_at"] = _now()
    _record("success" if not errors else "partial", out)
    logger.info("日终任务完成：行情 %s，快照 %s，纸面 %s，错误 %d",
                out.get("bars", {}).get("updated"), len(snaps),
                len(out.get("paper", {}).get("rebalanced", [])), len(errors))
    return out


def minutes_until(hhmm: str, now: datetime | None = None) -> float:
    """距离下一个 hh:mm 还有多少分钟（已过则算到明天）。"""
    now = now or datetime.now()
    h, m = (int(x) for x in hhmm.split(":"))
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds() / 60.0


async def loop() -> None:
    """常驻协程：睡到点就跑。按分钟粒度轮询，便于外部改配置后当日生效。"""
    logger.info("定时任务已启动，每日 %s 执行（周末跳过）", settings.daily_job_time)
    while True:
        try:
            remaining = minutes_until(settings.daily_job_time)
            if remaining > 1:
                await asyncio.sleep(min(remaining * 60, 300))
                continue

            today = date.today()
            if today.weekday() >= 5:                 # 周末不跑
                logger.info("周末，跳过日终任务")
            else:
                await asyncio.to_thread(run_daily)
            await asyncio.sleep(61)                  # 跨过这一分钟，避免重复触发
        except asyncio.CancelledError:
            logger.info("定时任务已停止")
            raise
        except Exception:  # noqa: BLE001
            logger.exception("定时任务异常，60 秒后重试")
            await asyncio.sleep(60)
