"""基准、成交质量、定时补跑、登录限流的回归测试。

这几块坏掉都不会报错，只会让数字悄悄变得乐观：
- 基准退回等权自建组合，"跑赢大盘"就成了自欺
- 成交质量不统计，停牌和涨跌停的影响就被藏在净值里
- 定时任务不补跑，数据缺一天没人知道
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from app.core.config import settings
from app.domains.backtest import engine


def _panel(n=6, days=120, seed=0):
    idx = pd.bdate_range("2022-01-03", periods=days)
    rng = np.random.default_rng(seed)
    cols = [f"{600000 + i}" for i in range(n)]
    px = pd.DataFrame(100 * np.cumprod(1 + rng.normal(0.0003, 0.012, (days, n)), axis=0),
                      index=idx, columns=cols)
    panel = {k: px.copy() for k in ("open", "high", "low", "close")}
    panel["volume"] = pd.DataFrame(1e8, index=idx, columns=cols)      # 成交量给足，别被参与率卡住
    panel["amount"] = pd.DataFrame(1e9, index=idx, columns=cols)
    panel["adj_factor"] = pd.DataFrame(1.0, index=idx, columns=cols)
    # 人为制造 3 天停牌：价格缺失（真实数据就是这样），检验成交与估值统计
    panel["close"].iloc[40:43, 0] = np.nan
    panel["open"].iloc[40:43, 0] = np.nan
    panel["volume"].iloc[40:43, 0] = 0
    panel["close_adj"] = panel["close"].copy()
    return panel, cols


def test_index_benchmark_curve_matches_index_growth():
    panel, cols = _panel()
    idx = panel["close"].index
    index_close = pd.Series(np.linspace(4000, 4800, len(idx)), index=idx)
    weights = pd.DataFrame(1.0 / len(cols), index=idx[::20], columns=cols)

    res = engine.run_backtest(panel, cols, weights=weights, start="2022-01-03",
                              end=idx[-1].strftime("%Y-%m-%d"),
                              benchmark="index:000300",
                              benchmark_index_close=index_close)
    # 指数涨 20%，基准净值也应当涨 20%
    assert res.metrics["benchmark_return"] == pytest.approx(0.2, abs=0.01)
    assert res.metrics["benchmark_mode"] == "index:000300"


def test_index_benchmark_requires_series():
    panel, cols = _panel()
    idx = panel["close"].index
    weights = pd.DataFrame(1.0 / len(cols), index=idx[::20], columns=cols)
    with pytest.raises(ValueError):
        engine.run_backtest(panel, cols, weights=weights,
                            start="2022-01-03", end=idx[-1].strftime("%Y-%m-%d"),
                            benchmark="index:000300")


def test_fill_quality_counts_suspension_and_is_reported():
    panel, cols = _panel()
    idx = panel["close"].index
    # 每天全换手：制造大量委托
    weights = pd.DataFrame(0.0, index=idx, columns=cols)
    weights.iloc[:, :3] = 1 / 3
    weights.iloc[1::2, :3] = 0
    weights.iloc[1::2, 3:] = 1 / 3

    res = engine.run_backtest(panel, cols, weights=weights, start="2022-01-03",
                              end=idx[-1].strftime("%Y-%m-%d"))
    fq = res.metrics["fill_quality"]
    assert fq["sell_attempts"] > 0 and fq["buy_attempts"] > 0
    assert fq["sell_suspended"] + fq["buy_suspended"] > 0      # 构造的停牌被记到了
    assert 0 <= fq["sell_blocked_pct"] <= 100
    assert fq["stale_valuation_cells"] > 0


def test_vector_engine_marks_fill_quality_as_not_applicable():
    from app.domains.backtest.engine_vec import run_backtest_fast

    panel, cols = _panel()
    idx = panel["close"].index
    weights = pd.DataFrame(1.0 / len(cols), index=idx[::20], columns=cols)
    res = run_backtest_fast(panel, cols, weights, engine.CostConfig(),
                            "2022-01-03", idx[-1].strftime("%Y-%m-%d"))
    assert res.metrics["fill_quality"]["engine"] == "vector"


# ---------------- 定时任务补跑 ----------------

def test_needs_catch_up_logic(monkeypatch):
    from app.infra import scheduler

    monkeypatch.setattr(settings, "daily_job_time", "17:30")
    monday_evening = datetime(2026, 11, 30, 20, 0)      # 周一 20:00，已过点
    monday_morning = datetime(2026, 11, 30, 9, 0)
    saturday = datetime(2026, 12, 5, 20, 0)

    monkeypatch.setattr(scheduler, "last_run", lambda: None)
    assert scheduler.needs_catch_up(monday_evening) is True
    assert scheduler.needs_catch_up(monday_morning) is False
    assert scheduler.needs_catch_up(saturday) is False

    monkeypatch.setattr(scheduler, "last_run", lambda: {
        "run_date": "2026-11-30", "status": "success"})
    assert scheduler.needs_catch_up(monday_evening) is False

    monkeypatch.setattr(scheduler, "last_run", lambda: {
        "run_date": "2026-11-30", "status": "partial"})
    assert scheduler.needs_catch_up(monday_evening) is True     # 失败过就该重试


# ---------------- 登录限流 ----------------

def test_login_throttle_blocks_after_five_failures():
    from app.domains.auth import service as auth

    key = auth.throttle_key("127.0.0.1", "someone")
    auth.clear_attempts(key)
    assert auth.check_throttle(key) == 0
    for _ in range(auth.MAX_ATTEMPTS):
        auth.record_failure(key)
    assert auth.check_throttle(key) > 0
    auth.clear_attempts(key)
    assert auth.check_throttle(key) == 0
