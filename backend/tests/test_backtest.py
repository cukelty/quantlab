"""回测引擎与 A 股规则的单元测试。

不依赖网络：全部用合成数据，保证 CI / 换机器也能跑。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domains.backtest.engine import run_backtest
from app.domains.backtest.metrics import compute_metrics
from app.domains.backtest.rules import CostConfig, buy_cost, is_limit_up, round_lot, sell_cost
from app.domains.market.providers import DEMO_UNIVERSE, SyntheticProvider


class _BuyAndHoldOk:
    """只在每周第一天全池等权持有。"""

    def generate(self, ctx):
        px = ctx.data["close_adj"]
        dates = ctx.rebalance_dates("weekly")
        return pd.DataFrame(True, index=px.index.intersection(dates), columns=px.columns)


def _panel(n_symbols: int = 6, rows: int = 400):
    prov = SyntheticProvider()
    symbols = [s for s, _ in DEMO_UNIVERSE[:n_symbols]]
    frames = {}
    for sym in symbols:
        frames[sym] = prov.fetch_daily(sym, "2020-01-01", "2023-12-31").head(rows)
    panel = {}
    for f in ["open", "high", "low", "close", "volume", "amount", "adj_factor"]:
        panel[f] = pd.DataFrame({s: frames[s][f] for s in symbols})
    panel["close_adj"] = panel["close"] * panel["adj_factor"]
    return panel, symbols


def test_round_lot():
    assert round_lot(1234, 100) == 1200
    assert round_lot(50, 100) == 0


def test_costs():
    cfg = CostConfig()
    assert buy_cost(10_000, cfg) > 0
    # 卖出含印花税，应高于买入
    assert sell_cost(10_000, cfg) > buy_cost(10_000, cfg)
    # 小额交易触发最低佣金
    assert buy_cost(1_000, cfg) == pytest.approx(5 + 1_000 * cfg.transfer_fee_rate)


def test_limit_up_detection():
    assert is_limit_up(11.0, 10.0, "600519")          # 主板涨停
    assert not is_limit_up(10.5, 10.0, "600519")
    assert is_limit_up(12.0, 10.0, "300750")          # 创业板 20%


def test_engine_runs_and_keeps_cash_positive():
    panel, symbols = _panel()
    cfg = CostConfig(initial_cash=1_000_000)
    res = run_backtest(panel, symbols, _BuyAndHoldOk(), {}, cfg, "2020-01-01", "2021-07-01")
    assert len(res.timeline) > 100
    assert all(t["cash"] >= -1e-6 for t in res.timeline), "现金不允许为负"
    m = res.metrics
    assert m["final_equity"] > 0
    assert -1.0 < m["max_drawdown"] <= 0
    assert m["trade_count"] >= 0


def test_metrics_basic_shape():
    idx = pd.bdate_range("2020-01-01", periods=300)
    eq = pd.Series(np.cumprod(1 + np.full(300, 0.0005)), index=idx) * 1_000_000
    bench = pd.Series(np.cumprod(1 + np.full(300, 0.0003)), index=idx) * 1_000_000
    m = compute_metrics(eq, bench, 0, 0, 0, CostConfig())
    assert m["annual_return"] > 0
    assert m["max_drawdown"] == pytest.approx(0.0, abs=1e-9)
    assert m["sharpe"] > 0


def test_turnover_uses_average_nav_not_initial_cash():
    """换手率不能被"净值涨得多"放大。

    分母用初始本金时，净值从 100 万涨到 2777 万的策略换手会被算成 128 倍，
    而实际交易强度只有十几倍 —— 换手变成收益的副产品，没法跨策略比较。
    """
    idx = pd.bdate_range("2020-01-01", periods=730)
    flat = pd.Series(1_000_000.0, index=idx)
    grown = flat * np.linspace(1.0, 10.0, len(idx))
    bench = pd.Series(1_000_000.0, index=idx)
    cfg = CostConfig(initial_cash=1_000_000)

    m_flat = compute_metrics(flat, bench, 5_000_000, 10, 0, cfg)
    m_grown = compute_metrics(grown, bench, 5_000_000, 10, 0, cfg)

    years = (idx[-1] - idx[0]).days / 365.0
    assert m_flat["annual_turnover"] == pytest.approx(5_000_000 / 1_000_000 / years, abs=0.01)
    assert m_grown["annual_turnover"] == pytest.approx(5_000_000 / float(grown.mean()) / years, abs=0.01)
    assert m_grown["annual_turnover"] < m_flat["annual_turnover"]


def test_engine_stops_when_cancelled():
    """取消必须真的停下来：点了取消却把整段历史跑完，用户只能干等。"""
    from app.domains.backtest.engine import Cancelled

    panel, symbols = _panel()
    cfg = CostConfig()
    with pytest.raises(Cancelled):
        run_backtest(panel, symbols, _BuyAndHoldOk(), {}, cfg, "2020-01-01", "2023-12-31",
                     should_stop=lambda: True)

    # 不传 should_stop 时行为不变
    res = run_backtest(panel, symbols, _BuyAndHoldOk(), {}, cfg, "2020-01-01", "2021-07-01")
    assert res.metrics["periods"] > 0


def test_equal_weight_excess_always_reported():
    """不管用户选什么基准，都要给出"对同池等权"的超额——这才是 alpha 的判据。

    等权组合比市值加权指数，7 年能白捡 12pp/年，那不是能力（docs/12 实测）。
    """
    panel, symbols = _panel()
    res = run_backtest(panel, symbols, _BuyAndHoldOk(), {}, CostConfig(),
                       "2020-01-01", "2021-07-01", benchmark="ew_bh")
    m = res.metrics
    assert "excess_cagr_vs_ew" in m
    # 基准本来就是等权时，两个口径必须完全一致
    assert m["excess_cagr_vs_ew"] == pytest.approx(m["excess_cagr"], abs=1e-6)
    assert m["benchmark_ew_cagr"] == pytest.approx(m["benchmark_cagr"], abs=1e-6)
