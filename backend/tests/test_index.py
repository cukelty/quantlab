"""单指数回测的单元测试。

全部用合成数据，不依赖网络和本地 parquet（一条例外：起点校验需要真实指数，
缺数据时自动跳过）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domains.backtest.context import Context
from app.domains.backtest.index_engine import run_index_backtest
from app.domains.backtest.rules import CostConfig


def _prepared(px: pd.Series, code: str = "TEST") -> dict:
    panel = {k: px.to_frame(code) for k in
             ("open", "high", "low", "close", "close_adj", "volume", "amount")}
    ctx = Context(params={}, data=panel, calendar=px.index)
    return {"code": code, "meta": {"name": "测试指数", "market": "cn"},
            "px": px, "panel": panel, "ctx": ctx, "dates": px.index}


def _run(px: pd.Series, w: pd.Series, cost_rate: float = 0.0) -> dict:
    prep = _prepared(px)
    start, end = px.index[0].strftime("%Y-%m-%d"), px.index[-1].strftime("%Y-%m-%d")
    return run_index_backtest("TEST", {}, start, end, weights=w, prepared=prep,
                              cfg=CostConfig(initial_cash=1_000_000), cost_rate=cost_rate)


def test_full_weight_matches_buy_and_hold_when_cost_free():
    """w≡1 且不收费时，净值必须精确等于买入持有。

    这条是净值的锚：算错一天、算错复利、把仓位当金额用，都会在这里露出来。
    """
    idx = pd.bdate_range("2020-01-02", periods=200)
    px = pd.Series(np.linspace(100.0, 150.0, len(idx)), index=idx)
    w = pd.Series(1.0, index=idx)

    res = _run(px, w, cost_rate=0.0)
    # 策略在首日收盘就给满仓，所以第 2 天起就吃收益：终值 = 首日买入持有
    expect = 1_000_000 * float(px.iloc[-1] / px.iloc[0])
    assert res["timeline"][-1]["equity"] == pytest.approx(expect, rel=1e-9)
    assert res["metrics"]["excess_cagr"] == pytest.approx(0.0, abs=0.02)


def test_signal_takes_effect_next_day_only():
    """信号出现在"已经涨完"的那天收盘，收益一天都不能提前。

    构造：前 3 天平盘，第 4 天涨到 110 后不再动；信号在第 4 天收盘才给。
    正确实现拿不到那根阳线；提前一天生效会凭空多出 10%。
    """
    idx = pd.bdate_range("2020-01-02", periods=5)
    px = pd.Series([100.0, 100.0, 100.0, 110.0, 110.0], index=idx)
    w = pd.Series(0.0, index=idx)
    w.iloc[3] = 1.0                      # 第 4 天（涨完那天）收盘才转多

    res = _run(px, w, cost_rate=0.0)
    assert res["timeline"][-1]["equity"] == pytest.approx(1_000_000, rel=1e-9)


def test_cost_charged_on_weight_change():
    """0→1 换仓按 |Δ仓位| × 净值 × 费率收费，且只收一次。"""
    idx = pd.bdate_range("2020-01-02", periods=6)
    px = pd.Series([100.0] * len(idx), index=idx)   # 价格不动，只看费用
    # 只在第 2 天给一次目标仓位；用"单点"而不是"全序列改一个值"——
    # 全序列里那些 0 是显式指令（= 卖出），不是"没说话"
    w = pd.Series([1.0], index=[idx[1]])

    res = _run(px, w, cost_rate=0.001)
    assert res["timeline"][-1]["equity"] == pytest.approx(999_000.0, rel=1e-9)
    assert res["stats"]["fees"] == pytest.approx(1_000.0, rel=1e-6)
    assert res["stats"]["trade_count"] == 1


def test_partial_weight_is_supported():
    """0.5 仓要能吃一半涨跌——净值公式不能只认 0/1。"""
    idx = pd.bdate_range("2020-01-02", periods=4)
    px = pd.Series([100.0, 100.0, 110.0, 110.0], index=idx)
    w = pd.Series(0.5, index=idx)

    res = _run(px, w, cost_rate=0.0)
    assert res["timeline"][-1]["equity"] == pytest.approx(1_050_000.0, rel=1e-9)


def test_weight_above_one_is_rejected():
    idx = pd.bdate_range("2020-01-02", periods=5)
    px = pd.Series([100.0] * len(idx), index=idx)
    w = pd.Series(2.0, index=idx)        # 2 倍杠杆 / 或者把 200% 写成 2
    with pytest.raises(ValueError, match="0~1"):
        _run(px, w)


def test_start_before_index_history_raises():
    """起点早于指数上市时，必须明确报错，不能返回一条空净值。"""
    from app.domains.market import index_sync

    if not index_sync.has_index("000688"):
        pytest.skip("本地未同步 000688，跳过"
                    )
    with pytest.raises(ValueError, match="太早"):
        from app.domains.backtest.index_engine import load_index_panel
        load_index_panel("000688", "2019-01-01", "2021-01-01", {})
