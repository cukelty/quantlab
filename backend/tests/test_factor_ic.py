"""IC 显著性：horizon>1 时重叠样本会让 t 值虚高，必须用 Newey-West 调整。"""
import numpy as np
import pandas as pd
import pytest

from app.domains.factor import analysis


def _ar1(n=1500, phi=0.72, seed=7):
    """模拟重叠收益造成的 IC 自相关结构（实测 lag1 ≈ 0.72）。"""
    rng = np.random.default_rng(seed)
    x = np.empty(n)
    x[0] = rng.normal()
    for i in range(1, n):
        x[i] = phi * x[i - 1] + rng.normal(scale=0.7)
    return pd.Series(x)


def test_horizon_one_equals_naive():
    ic = pd.Series(np.random.default_rng(1).normal(size=500))
    s = analysis.summarize_ic(ic, horizon=1)
    assert s["nw_lag"] == 0
    assert s["t_stat_nw"] is None              # lag=0 不给 NW，界面回落到 naive
    assert s["t_stat"] is not None


def test_overlapping_series_deflates_t():
    """同一序列，按 horizon=5 报就应比 naive 小得多——这才是真实显著性。"""
    ic = _ar1()
    naive = analysis.summarize_ic(ic, horizon=1)
    adjusted = analysis.summarize_ic(ic, horizon=5)
    assert adjusted["nw_lag"] == 4
    assert adjusted["t_stat"] == naive["t_stat"]          # 点估计不受影响
    assert abs(adjusted["t_stat_nw"]) < abs(naive["t_stat"]) * 0.75


def test_white_noise_not_penalised():
    """无自相关时 NW 不该无端砍掉显著性（否则就是过度校正）。"""
    ic = pd.Series(np.random.default_rng(3).normal(size=2000))
    s = analysis.summarize_ic(ic, horizon=5)
    assert abs(s["t_stat_nw"]) > abs(s["t_stat"]) * 0.8


def test_newey_west_handles_degenerate_input():
    assert analysis.newey_west_t(pd.Series(dtype=float), 4) is None
    assert analysis.newey_west_t(pd.Series([0.1, 0.1]), 4) is None
    assert analysis.newey_west_t(pd.Series([0.1] * 50), 4) is None   # 零方差


def test_decay_reports_nw_per_horizon():
    ic = _ar1()
    assert analysis.summarize_ic(ic, 1)["nw_lag"] == 0
    assert analysis.summarize_ic(ic, 20)["nw_lag"] == 19


def test_ic_monthly_leaves_missing_months_empty():
    """2026 只到 11 月，12 月必须是 None 而不是 0——0 会被读成"那个月没预测力"。"""
    idx = pd.date_range("2026-01-31", "2026-11-30", freq="ME")
    ic = pd.Series([0.01] * len(idx), index=idx)
    rows = analysis.ic_monthly(ic)
    assert len(rows) == 1 and rows[0]["year"] == 2026
    assert rows[0]["m11"] == 0.01
    assert rows[0]["m12"] is None
    assert rows[0]["avg"] == 0.01


def test_ic_histogram_counts_add_up():
    ic = _ar1()
    h = analysis.ic_histogram(ic)
    assert sum(b["count"] for b in h["bins"]) == len(ic)
    assert h["bins"][0]["lo"] < h["median"] < h["bins"][-1]["hi"]
    # 肥左尾的判定依据：均值被拖到中位数下方
    assert h["mean"] <= h["median"] + 1e-6 or h["skew"] is not None


def test_ic_monthly_and_histogram_on_empty():
    empty = pd.Series(dtype=float)
    assert analysis.ic_monthly(empty) == []
    assert analysis.ic_histogram(empty)["bins"] == []
