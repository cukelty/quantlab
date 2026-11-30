"""P1 方法论层的回归测试：因子 IC、分层无前视、冲击成本、walk-forward 窗口隔离。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domains.backtest import walkforward as wf
from app.domains.backtest.rules import CostConfig, impact_cost
from app.domains.factor import analysis


def _panel(n=300, k=20, seed=7, drift=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n)
    cols = [f"S{i:02d}" for i in range(k)]
    rets = rng.normal(drift, 0.01, size=(n, k))
    px = 10 * np.cumprod(1 + rets, axis=0)
    df = pd.DataFrame(px, index=idx, columns=cols)
    return {f: df.copy() for f in
            ["open", "high", "low", "close", "close_adj", "volume", "amount", "adj_factor"]}


def test_forward_return_has_no_lookahead():
    panel = _panel(50)
    fwd = analysis.forward_return(panel["close_adj"], 5)
    assert fwd.iloc[-5:].isna().all().all()
    assert fwd.iloc[-6].notna().all()


def test_ic_detects_perfect_signal():
    """因子值 = 下一期收益时，Rank IC 应接近 +1。"""
    panel = _panel(120)
    px = panel["close_adj"]
    fwd1 = analysis.forward_return(px, 1)
    ic = analysis.ic_series(fwd1, px, horizon=1)
    assert ic.mean() > 0.95


def test_layered_portfolio_uses_signal_next_day():
    """用"次日收益"当因子：若当天就生效（前视），分组几乎无差异。"""
    panel = _panel(200, k=20)
    px = panel["close_adj"]
    perfect = analysis.forward_return(px, 1)          # 次日收益
    out = analysis.layered_portfolio(perfect, px, groups=5, horizon=1)
    top = out["group_returns"]["Q5"]["annual_return"]
    assert top > 1.0, "分层没吃到信号，说明信号日与收益日错位"


def test_impact_cost_behaviour():
    cfg = CostConfig(impact_coef_bps=50.0)
    small = impact_cost(1e4, 1e8, cfg)
    big = impact_cost(1e7, 1e8, cfg)
    assert 0 < small < big
    # 1% 参与率 ≈ 5bp
    assert impact_cost(1e6, 1e8, cfg) / 1e6 == pytest.approx(0.0005, rel=0.02)
    assert impact_cost(1e6, 1e8, CostConfig(impact_coef_bps=0.0)) == 0.0
    assert impact_cost(1e6, 0.0, cfg) == 0.0


def test_build_windows_no_overlap_and_advances():
    ws = wf.build_windows("2019-01-01", "2026-12-31", n_splits=4,
                          train_months=24, test_months=6)
    assert len(ws) == 4
    for a, b in zip(ws, ws[1:]):
        assert a["test_end"] < b["test_start"]
        # 训练段随测试段同步前移一个测试步长（滑窗，而不是原地不动）
        assert pd.Timestamp(b["train_start"]) > pd.Timestamp(a["train_start"])
    assert ws[0]["train_start"] == "2019-01-01"


def test_walkforward_curve_only_covers_test_windows():
    """回归：面板没按窗口裁剪时，OOS 曲线会覆盖全区间。"""
    panel = _panel(300, k=8)
    idx = panel["open"].index
    weights = pd.DataFrame(True, index=idx, columns=panel["close_adj"].columns)
    start, end = idx[0].strftime("%Y-%m-%d"), idx[-1].strftime("%Y-%m-%d")
    windows = wf.build_windows(start, end, n_splits=2, train_months=6, test_months=3)
    cfg = CostConfig(initial_cash=1e6, slippage_bps=0, commission_rate=0,
                     commission_min=0, impact_coef_bps=0.0)
    out = wf.walk_forward(panel, list(weights.columns), {"base": weights},
                          windows, cfg, "ew_bh")
    n_test_days = sum(
        len(pd.bdate_range(w["test_start"], w["test_end"])) for w in windows)
    assert len(out["oos_curve"]) <= n_test_days + 5
    assert len(out["oos_curve"]) < len(idx) * 0.8
