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

import json
import logging
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd

from app.core.config import BACKEND_DIR, settings

logger = logging.getLogger(__name__)


def generate_weights(
    panel: dict[str, pd.DataFrame],
    sid: str,
    params: dict,
    timeout: int | None = None,
    index_series: pd.Series | None = None,
    strategy_path: Path | None = None,
) -> Any:
    """在独立子进程里跑策略，返回权重矩阵。超时即强杀。

    传输走临时文件（panel 进、weights 出），不走管道：300 只 × 8 年的 panel
    序列化后远超管道缓冲，之前的 mp.Queue 版本在真实数据量下会双方互等卡死。

    `index_series` 单独一个文件：指数只有几千行，和 panel 混在一起反而要求
    调用方在每个 DataFrame 上分清"哪些键是行情"，容易出错。
    """
    timeout = int(timeout or settings.task_timeout_seconds)
    with tempfile.TemporaryDirectory(prefix="ql_sbx_") as tmp:
        panel_path = Path(tmp) / "panel.pkl"
        out_path = Path(tmp) / "out.pkl"
        with open(panel_path, "wb") as f:
            pickle.dump(panel, f, protocol=pickle.HIGHEST_PROTOCOL)

        idx_path = Path(tmp) / "index.pkl"
        if index_series is not None and len(index_series):
            with open(idx_path, "wb") as f:
                pickle.dump(index_series, f, protocol=pickle.HIGHEST_PROTOCOL)

        cmd = [sys.executable, "-m", "app.domains.backtest.worker",
               str(panel_path), sid, str(out_path), json.dumps(params, ensure_ascii=False)]
        if idx_path.exists():
            cmd.append(str(idx_path))
        else:
            cmd.append("")
        if strategy_path is not None:
            # 策略目录由父进程解析好再传进来：成员把自己的策略放在私有仓库
            # (strategies/u_xxxx/)，子进程里没有登录态，自己 resolve 只会
            # 去共享目录找 → FileNotFoundError。父进程知道"这活是谁的"。
            cmd += ["--dir", str(strategy_path)]
        try:
            proc = subprocess.run(
                cmd, cwd=str(BACKEND_DIR), capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError(
                f"策略执行超过 {timeout} 秒，已强制终止（可能是死循环或数据量过大）"
            ) from None

        if not out_path.exists():
            tail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(
                f"策略进程异常退出（exitcode={proc.returncode}）：{tail or '无输出'}，"
                "通常是内存不足或策略代码在 import 阶段就报错"
            )

        with open(out_path, "rb") as f:
            payload = pickle.load(f)

    if not payload.get("ok"):
        raise RuntimeError(f"策略执行失败：{payload.get('error')}\n{payload.get('traceback', '')}")
    return payload["result"]


def isolation_available() -> tuple[bool, str]:
    """快速自检：空 panel 也能跑通，说明子进程链路是好的。"""
    import numpy as np

    idx = pd.bdate_range("2024-01-01", periods=30)
    panel = {k: pd.DataFrame(np.ones((30, 1)), index=idx, columns=["600519"])
             for k in ("open", "high", "low", "close", "close_adj", "volume", "amount")}
    try:
        generate_weights(panel, "buy_hold", {}, timeout=60)
        return True, "子进程隔离可用"
    except Exception as exc:  # noqa: BLE001
        return False, f"子进程隔离不可用: {exc}"
