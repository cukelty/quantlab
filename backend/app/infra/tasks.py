"""异步任务执行器。

现在是进程内线程池实现，但它是一个**可替换的端口（Port）**：
- 接口只有 submit / get / cancel / register
- 将来换成 Celery / RQ / 独立 worker 服务时，只需要实现同样接口，
  业务层（service）完全不用改。

任务状态落 SQLite 的 tasks 表，前端通过轮询 task 接口拿进度。
"""
from __future__ import annotations

import json
import threading
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from app.core.config import settings
from app.domains.auth import service as auth
from app.infra.db import get_db

logger = logging.getLogger("quantlab.tasks")

Handler = Callable[["TaskContext", dict], Any]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class TaskCancelled(Exception):
    pass


@dataclass
class TaskContext:
    task_id: str
    payload: dict
    # 谁提交的。任务线程里没有请求上下文（ContextVar 不跨线程），
    # 所以归属必须在 submit 时取到、在这里带进来；否则任务内部写出来的
    # runs / paper 记录会变成 user_id='local'，等于"无主"——成员看不到自己的
    # 回测，别人反倒能看到（local 在可见性判断里被当成公共数据）。
    owner: str | None = None
    _cancel_flag: threading.Event = field(default_factory=threading.Event)
    _last_progress: float = 0.0

    def report(self, progress: float, message: str = "") -> None:
        """上报进度（0-100），同时检查取消信号。"""
        if self._cancel_flag.is_set():
            raise TaskCancelled()
        p = max(0.0, min(100.0, progress))
        # 每 0.5% 才写库，避免高频写 SQLite
        if p - self._last_progress >= 0.5 or p in (0, 100):
            self._last_progress = p
            with get_db() as db:
                db.execute(
                    "UPDATE tasks SET progress=?, message=? WHERE id=?",
                    (p, message, self.task_id),
                )

    def cancelled(self) -> bool:
        """只查不抛：给引擎内层循环用（每根 K 线查一次，不能写库）。"""
        return self._cancel_flag.is_set()

    def log(self, message: str) -> None:
        with get_db() as db:
            db.execute("UPDATE tasks SET message=? WHERE id=?", (message, self.task_id))


# 任务类型 -> 车道。拉数和回测抢同一个池子是典型的"自己堵自己"：
# 一次全市场补数几分钟到几十分钟，期间所有回测都只能排队。
LANES = {
    "market.update": "io",
    "market.fundamentals": "io",
    "market.audit": "io",
    "backtest.run": "compute",
    "backtest.sweep": "compute",
    "backtest.walkforward": "compute",
}


class TaskRunner:
    def __init__(self, max_workers: int | None = None) -> None:
        self._handlers: dict[str, Handler] = {}
        self._pools: dict[str, ThreadPoolExecutor] = {
            "io": ThreadPoolExecutor(max_workers=settings.max_workers_market,
                                     thread_name_prefix="task-io"),
            "compute": ThreadPoolExecutor(max_workers=(max_workers or settings.max_workers_backtest),
                                          thread_name_prefix="task-cpu"),
        }
        self._default_pool = ThreadPoolExecutor(max_workers=settings.max_workers or 2,
                                                thread_name_prefix="task")
        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    # ---- 注册 ----
    def register(self, task_type: str, handler: Handler) -> None:
        self._handlers[task_type] = handler

    def handlers(self) -> list[str]:
        return sorted(self._handlers)

    # ---- 提交 ----
    def submit(self, task_type: str, payload: dict, message: str = "") -> str:
        if task_type not in self._handlers:
            raise ValueError(f"未注册的任务类型: {task_type}")
        task_id = uuid.uuid4().hex[:12]
        # 归属在提交线程里取（任务线程里没有请求上下文）。单机模式为 None。
        from app.domains.auth import service as auth

        owner = auth.current_user_id()
        with get_db() as db:
            db.execute(
                """INSERT INTO tasks(id,type,status,progress,message,payload,owner_id,created_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (task_id, task_type, "queued", 0, message,
                 json.dumps(payload, ensure_ascii=False), owner, _now()),
            )
        flag = threading.Event()
        with self._lock:
            self._cancel_flags[task_id] = flag
        lane = LANES.get(task_type)
        pool = self._pools.get(lane) if lane else None
        (pool or self._default_pool).submit(self._run, task_id, task_type, payload, flag)
        return task_id

    def lanes(self) -> dict:
        """给前端/排障用：每个车道几个线程、排了多少。"""
        return {
            "io": {"workers": settings.max_workers_market, "types": [k for k, v in LANES.items() if v == "io"]},
            "compute": {"workers": settings.max_workers_backtest,
                        "types": [k for k, v in LANES.items() if v == "compute"]},
        }

    # ---- 执行 ----
    def _run(self, task_id: str, task_type: str, payload: dict, flag: threading.Event) -> None:
        with get_db() as db:
            row = db.execute("SELECT owner_id FROM tasks WHERE id=?", (task_id,)).fetchone()
        owner_id = row["owner_id"] if row else None
        # 从库里读而不是从 submit 传：任务可能排队几秒，期间以库为准最不容易错。
        ctx = TaskContext(task_id=task_id, payload=payload, owner=owner_id, _cancel_flag=flag)

        # 线程里没有请求上下文（ContextVar 不跨线程），而任务内部到处在用
        # `auth.current_user_id()` 做权限/归属判断——最典型的是解析策略路径：
        # 成员把自己上传的策略顶到私有仓库（strategies/u_xxxx/），任务线程里
        # 认不出"我是谁"，就会去共享仓库找，抛 `FileNotFoundError: uat_rev5`。
        # 所以这里按任务 owner 把登录态恢复出来，任务结束再清掉（线程会复用，
        # 不清就会把上一个人的身份带进下一个任务）。
        with get_db() as db:
            ureq = db.execute("SELECT id, username, role FROM users WHERE id=?", (owner_id,)).fetchone() \
                if owner_id else None
        # 用户行可能已被删（删用户不级联是已知 backlog），但任务归属还在：
        # 认不出角色就按最小权限 member 走，至少让"这活是谁的"不丢。
        auth.set_current_user(dict(ureq) if ureq
                              else ({"id": owner_id, "username": owner_id, "role": "member"}
                                    if owner_id else None))

        with get_db() as db:
            db.execute("UPDATE tasks SET status=?, started_at=? WHERE id=?", ("running", _now(), task_id))
        try:
            result = self._handlers[task_type](ctx, payload)
            with get_db() as db:
                db.execute(
                    """UPDATE tasks SET status=?, progress=100, finished_at=?, result=?
                       WHERE id=?""",
                    ("success", _now(), json.dumps(result, ensure_ascii=False, default=str), task_id),
                )
        except TaskCancelled:
            with get_db() as db:
                db.execute("UPDATE tasks SET status=?, finished_at=? WHERE id=?",
                           ("cancelled", _now(), task_id))
        except Exception as exc:  # noqa: BLE001
            # 用户只该看到一句人话。traceback 进日志，不进 API 响应 ——
            # 前端弹出的 "失败：..." 里塞 2000 字堆栈，等于什么都没说。
            logger.exception("任务 %s(%s) 失败", task_id, task_type)
            with get_db() as db:
                db.execute("UPDATE tasks SET status=?, finished_at=?, error=? WHERE id=?",
                           ("failed", _now(), str(exc) or exc.__class__.__name__, task_id))
        finally:
            auth.set_current_user(None)          # 线程要复用，身份不能带到下一个任务
            with self._lock:
                self._cancel_flags.pop(task_id, None)

    # ---- 查询 / 取消 ----
    def get(self, task_id: str, owner: str | None = None, see_all: bool = False) -> dict | None:
        """owner/see_all：成员只能看自己的任务；管理员或单机模式不限。

        owner=None 且 see_all=False 表示"单机/无账号"，行为与以前一致（不过滤）。
        """
        with get_db() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if owner and not see_all and d.get("owner_id") != owner:
            return None
        for k in ("payload", "result"):
            if d.get(k):
                try:
                    d[k] = json.loads(d[k])
                except json.JSONDecodeError:
                    pass
        return d

    def list(self, limit: int = 50, owner: str | None = None,
             see_all: bool = False) -> list[dict]:
        sql = "SELECT * FROM tasks"
        args: list = []
        if owner and not see_all:
            sql += " WHERE owner_id=?"
            args.append(owner)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with get_db() as db:
            rows = db.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def cancel(self, task_id: str, owner: str | None = None, see_all: bool = False) -> bool:
        """取消任务。看不到的任务一律返回 False，不区分"不存在"和"不是你的"。"""
        if owner and not see_all:
            with get_db() as db:
                row = db.execute("SELECT owner_id FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row or row["owner_id"] != owner:
                return False
        with self._lock:
            flag = self._cancel_flags.get(task_id)
        if flag is None:
            return False
        flag.set()
        return True

    def purge(self, statuses: tuple[str, ...] = ("failed", "cancelled"),
              owner: str | None = None, see_all: bool = False) -> int:
        """删掉指定状态的历史任务记录。

        只允许删已结束的：queued/running 删了会让前端轮询到 404，还会把活着的任务变成孤儿。
        成员只清自己的；管理员清所有（含 owner 为空的历史记录）。
        """
        allowed = {"success", "failed", "cancelled"}
        targets = tuple(s_ for s_ in statuses if s_ in allowed)
        if not targets:
            return 0
        ph = ",".join("?" * len(targets))
        sql = f"DELETE FROM tasks WHERE status IN ({ph})"
        args: list = list(targets)
        if owner and not see_all:
            sql += " AND owner_id=?"
            args.append(owner)
        with get_db() as db:
            cur = db.execute(sql, args)
            return int(cur.rowcount or 0)

    def recover_stale(self) -> None:
        """进程重启时，把上次遗留的 running 任务标记为失败。"""
        with get_db() as db:
            db.execute(
                "UPDATE tasks SET status='failed', error='进程重启，任务中断' WHERE status IN ('queued','running')"
            )


runner = TaskRunner()
