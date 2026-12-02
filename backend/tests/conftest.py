"""pytest 全局设置。

**不要删这两行**：以前跑一次全量测试，lifespan 会真的把日终任务跑一遍，
往生产库 job_runs 里写 partial 记录、还会拉行情/推纸面账户。测试不该有这种副作用。
"""
from __future__ import annotations

import os

# 必须在任何测试模块 import app 之前设置：Settings 是 import 时实例化的
os.environ.setdefault("SCHEDULER_ENABLED", "0")
