"""pytest 全局设置。

**不要删这两行**：以前跑一次全量测试，lifespan 会真的把日终任务跑一遍，
往生产库 job_runs 里写 partial 记录、还会拉行情/推纸面账户。测试不该有这种副作用。
"""
from __future__ import annotations

import os

# 必须在任何测试模块 import app 之前设置：Settings 是 import 时实例化的
os.environ.setdefault("SCHEDULER_ENABLED", "0")

# ---- 测试库隔离 ----
# 测试以前直接读写开发机上的真实库 data/meta/quantlab.db：INSERT runs/tasks/
# paper_accounts 是真的落进这份库的，跑完留一堆 stuck001 之类脏记录。
# 而且只要库里有账号，鉴权就打开，所有没登录的接口一律 401 —— 被测代码一行没改，
# 测试从全绿变 7 红。这不是测试该依赖的状态。
#
# 做法：拷一份库到临时目录、清空 sessions/users、把 DB_PATH 指过去。
# 数据（runs/bars/fundamentals）都还在，但不再污染开发库，也不受"本机建过账号"影响；
# 要测鉴权的用例自己在拷贝里建账号。
import shutil
import sqlite3
import tempfile
from pathlib import Path

_REAL_DB = Path(__file__).resolve().parents[2] / "data" / "meta" / "quantlab.db"

if _REAL_DB.exists() and not os.environ.get("DB_PATH"):
    _tmp = Path(tempfile.mkdtemp(prefix="ql_test_"))
    _copy = _tmp / "quantlab.db"
    shutil.copy2(_REAL_DB, _copy)
    with sqlite3.connect(_copy) as _conn:
        for _t in ("sessions", "users"):
            try:
                _conn.execute(f"DELETE FROM {_t}")
            except sqlite3.OperationalError:
                pass
    os.environ["DB_PATH"] = str(_copy)

# ---- 策略目录隔离 ----
# 同一类问题：单机模式下"新建策略"直接落在 backend/strategies/ 里，跑一次测试
# 就多出几个 g0a134b 之类的目录，`test_applicability` 会拿它们当内置策略检查
# 适用域标注，测试从全绿变红。策略目录也拷到临时目录再指过去。
# 注意拷的是整棵树（内置 18 个 + 用户目录），否则依赖内置策略的用例会找不到文件。
_REAL_STRAT = Path(__file__).resolve().parents[1] / "strategies"

if _REAL_STRAT.exists() and not os.environ.get("STRATEGY_DIR"):
    _sroot = Path(tempfile.mkdtemp(prefix="ql_test_strat_")) / "strategies"
    shutil.copytree(_REAL_STRAT, _sroot)
    os.environ["STRATEGY_DIR"] = str(_sroot)
