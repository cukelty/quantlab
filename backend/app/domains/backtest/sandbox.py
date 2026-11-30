"""策略执行的进程隔离。

为什么必须隔离：策略是用户代码。一个 while True、一个死递归、一个把内存打满的
merge，在线程模型下会把 worker 永久占死，2 个 worker 满了平台就停止接任务，
只能重启进程。线程杀不掉，signal.alarm 只在主线程有效，所以只能上子进程。

设计取舍：
- **只隔离 signal 生成**（用户代码），引擎仍留在主进程。原因：引擎是我们自己写的、
  边界明确，而 panel 序列化成本远高于 weights 序列化。
- 子进程超时直接 terminate → kill，任务标记失败，平台继续可用。
- 内存上限尽力而为：macOS 对 RLIMIT_AS 支持不完整，进程隔离本身才是可靠的那层。
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import pickle
from typing import Any

import pandas as pd

from app.core.config import settings

logger = logging.getLogger(__name__)


def _child(panel_blob: bytes, sid: str, params: dict, out_q) -> None:
    try:
        import resource

        try:
            limit = int(settings.strategy_mem_limit_mb) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except Exception:  # noqa: BLE001
            pass                          # macOS 上可能不生效，忽略

        panel = pickle.loads(panel_blob)
        from app.domains.backtest.context import Context
        from app.domains.strategy import loader
        from app.domains.strategy.repository import path_of

        module = loader.load_module(path_of(sid) / "strategy.py", sid)
        strat = loader.instantiate(module, params)
        calendar = panel["open"].index
        ctx = Context(params=params, data=panel, calendar=calendar, meta={"isolated": True})
        result = strat.generate(ctx)
        out_q.put(("ok", result))
    except BaseException as exc:  # noqa: BLE001  含 SystemExit / MemoryError
        import traceback

        out_q.put(("err", f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-1500:]}"))


def generate_weights(
    panel: dict[str, pd.DataFrame],
    sid: str,
    params: dict,
    timeout: int | None = None,
) -> Any:
    """在独立子进程中执行策略，返回其权重矩阵。超时即强杀。"""
    timeout = int(timeout or settings.task_timeout_seconds)
    ctx_mp = mp.get_context("spawn")
    out_q = ctx_mp.Queue()
    proc = ctx_mp.Process(
        target=_child,
        args=(pickle.dumps(panel, protocol=pickle.HIGHEST_PROTOCOL), sid, params, out_q),
        daemon=True,
    )
    proc.start()
    proc.join(timeout)
    if proc.is_alive():
        proc.terminate()
        proc.join(3)
        if proc.is_alive():
            proc.kill()
            proc.join(2)
        raise TimeoutError(f"策略执行超过 {timeout} 秒，已强制终止（可能是死循环或数据量过大）")

    try:
        status, payload = out_q.get(timeout=10)
    except Exception:  # noqa: BLE001
        raise RuntimeError(f"策略进程异常退出（exitcode={proc.exitcode}），通常是内存不足")
    finally:
        out_q.close()

    if status == "err":
        raise RuntimeError(f"策略执行失败：{payload}")
    return payload


def isolation_available() -> tuple[bool, str]:
    try:
        ctx_mp = mp.get_context("spawn")
        q = ctx_mp.Queue()
        p = ctx_mp.Process(target=_noop, args=(q,), daemon=True)
        p.start()
        p.join(10)
        ok = q.get(timeout=3)
        q.close()
        return (True, "子进程隔离可用") if ok == "ok" else (False, "子进程通信异常")
    except Exception as exc:  # noqa: BLE001
        return False, f"子进程隔离不可用: {exc}"


def _noop(q) -> None:
    q.put("ok")
