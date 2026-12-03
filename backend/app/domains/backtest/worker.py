"""策略子进程入口：`python -m app.domains.backtest.worker <panel> <sid> <out> [params.json]`

为什么单独做成模块而不是 multiprocessing：
- spawn 启动时会重新执行父进程的 `__main__`（这里是 uvicorn 的启动脚本），
  在 uvicorn 线程池里 fork/exec，实测会在 import 阶段卡死（CPU 0%、无报错）。
  子进程自己指定入口，行为可复现、出错也有 traceback。
- 大 panel 走临时文件而不是管道，避免 64KB 管道缓冲带来的"双方都在等"。
- 超时由父进程 kill，进程隔离仍然是那层可靠兜底。
"""
from __future__ import annotations

import json
import pickle
import sys
import traceback
from pathlib import Path


def main(argv: list[str]) -> int:
    panel_path, sid, out_path = argv[1], argv[2], argv[3]
    params = json.loads(argv[4]) if len(argv) > 4 else {}
    idx_path = argv[5] if len(argv) > 5 and argv[5] else None
    strategy_dir = None
    if "--dir" in argv:
        strategy_dir = argv[argv.index("--dir") + 1]

    try:
        import resource

        from app.core.config import settings

        try:
            limit = int(settings.strategy_mem_limit_mb) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except Exception:  # noqa: BLE001  macOS 上 RLIMIT_AS 支持不完整，尽力而为
            pass

        with open(panel_path, "rb") as f:
            panel = pickle.load(f)

        index_series = None
        if idx_path:
            with open(idx_path, "rb") as f:
                index_series = pickle.load(f)

        from app.domains.backtest.context import Context
        from app.domains.strategy import loader
        from app.domains.strategy.repository import resolve_path

        # 父进程给了目录就用它（成员私有策略只在那边找得到）；
        # 没给（老调用/自检）才回落到按 sid 自己解析。
        base = Path(strategy_dir) if strategy_dir else resolve_path(sid)
        module = loader.load_module(base / "strategy.py", sid)
        strat = loader.instantiate(module, params)
        ctx = Context(params=params, data=panel, calendar=panel["open"].index,
                      meta={"isolated": True}, index_data=index_series)
        result = strat.generate(ctx)

        with open(out_path, "wb") as f:
            pickle.dump({"ok": True, "result": result}, f, protocol=pickle.HIGHEST_PROTOCOL)
        return 0
    except BaseException as exc:  # noqa: BLE001  含 SystemExit / MemoryError
        payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                   "traceback": traceback.format_exc()[-2000:]}
        try:
            with open(out_path, "wb") as f:
                pickle.dump(payload, f)
        except Exception:  # noqa: BLE001
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
