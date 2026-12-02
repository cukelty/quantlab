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
import threading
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


_RUNNING = threading.Lock()


def run_daily(universe: str | None = None, force: bool = False) -> dict:
    """日终任务。幂等：同一天重复跑只会覆盖当天记录，行情是 upsert。

    加了进程内互斥：手动补跑和启动补跑撞一起时，第二个直接返回 skipped，
    而不是两条线程同时往 300 只票的 parquet 里写。
    """
    if not _RUNNING.acquire(blocking=False):
        return {"skipped": True, "reason": "日终任务正在运行中"}
    try:
        return _run_daily_locked(universe=universe, force=force)
    finally:
        _RUNNING.release()


def is_running() -> bool:
    """给接口用：判断日终任务是否正在跑，避免界面上重复点。"""
    return _RUNNING.locked()


def _run_daily_locked(universe: str | None = None, force: bool = False) -> dict:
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

    # ---- 2.5 指数日线（基准要用，顺手一起更新）----
    try:
        from app.domains.market import index_sync

        idx_done = {}
        for code in INDEXES:
            try:
                r = index_sync.sync_index(code)
                idx_done[code] = {"rows": r["rows"], "end": r["end"]}
            except Exception as exc:  # noqa: BLE001
                errors.append(f"指数 {code}: {str(exc)[:120]}")
        out["indexes"] = idx_done
    except Exception as exc:  # noqa: BLE001
        errors.append(f"指数日线: {exc}")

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


def needs_catch_up(now: datetime | None = None) -> bool:
    """今天该跑、还没跑、并且已经过点了？—— 服务刚起来时用它判断要不要立刻补。

    为什么必须有：这台机器是笔记本，17:30 关机/睡眠太常见。没有补跑，
    一天的成分快照和纸面账户就永久缺一天，而且没人会发现。
    """
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    h, m = (int(x) for x in settings.daily_job_time.split(":"))
    if now < now.replace(hour=h, minute=m, second=0, microsecond=0):
        return False
    last = last_run()
    if not last or last.get("run_date") != now.date().isoformat():
        return True
    if last.get("status") == "success":
        return False
    # 今天跑过但没成功（partial/failed）：允许重试，但不能"每重启一次就全量重跑"。
    # 一小时冷却，既避免重启风暴，又给网络抖动留了自愈机会。
    try:
        age = now - datetime.fromisoformat(last["created_at"])
    except (KeyError, TypeError, ValueError):
        return True
    return age > timedelta(hours=1)


async def loop() -> None:
    """常驻协程：睡到点就跑；启动时先看要不要补跑。按分钟粒度轮询。"""
    logger.info("定时任务已启动，每日 %s 执行（周末跳过）", settings.daily_job_time)
    if needs_catch_up():
        logger.warning("今天 %s 已过点且没有成功记录，立即补跑一次日终任务",
                       settings.daily_job_time)
        try:
            await asyncio.to_thread(run_daily, None, False)
        except Exception:  # noqa: BLE001
            logger.exception("启动补跑失败，等下一个时间窗")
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
