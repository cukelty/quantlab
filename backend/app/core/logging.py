"""日志：控制台 + 文件双写，文件按大小滚动。

单机部署时最常被忽略的一件事：进程被 launchd/nohup 拉起后，stdout 不落盘，
出了问题只能靠"重启看看还在不在"。所以这里直接把日志写到 data/logs/。
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)s %(name)s | %(message)s"


def setup(log_dir: Path, level: int = logging.INFO, max_bytes: int = 5 * 1024 * 1024,
          backups: int = 3) -> None:
    root = logging.getLogger()
    if getattr(root, "_quantlab_configured", False):
        return

    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(FORMAT)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = RotatingFileHandler(log_dir / "quantlab.log", maxBytes=max_bytes,
                                       backupCount=backups, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    root.setLevel(level)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # 第三方网络库的 DEBUG 对排障没帮助，只会把跑批日志淹掉
    for noisy in ("urllib3", "charset_normalizer", "akshare", "requests", "matplotlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._quantlab_configured = True  # type: ignore[attr-defined]
    root.info("日志已启用：%s", log_dir / "quantlab.log")
