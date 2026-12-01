"""筛查脚本的核心是「分数越大越好 + 单调性判断」这两件事，用合成数据钉住。

真实数据里信号和收益的关系未知，没法当断言；这里构造已知单调性的面板，
验证判定方向没错、反向信号能被识别出来。
"""
import numpy as np
import pandas as pd

from scripts.signal_screen import screen


def _panel(n_month: int, n_sym: int, signal_on_return: float, seed: int = 0):
    """构造一个月末 × 股票的收益面板，收益与信号强度成线性关系。"""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2020-01-31", periods=n_month, freq="ME")
    syms = [f"{i:06d}" for i in range(n_sym)]
    sig = pd.DataFrame(rng.normal(size=(n_month, n_sym)), index=dates, columns=syms)
    noise = rng.normal(0, 0.02, size=(n_month, n_sym))
    fwd = pd.DataFrame(sig.to_numpy() * signal_on_return + noise,
                       index=dates, columns=syms)
    ew = fwd.mean(axis=1)
    return sig, dates, fwd, ew


def test_positive_signal_is_flagged_forward():
    sig, dates, fwd, ew = _panel(48, 200, signal_on_return=0.01, seed=1)
    r = screen(sig, dates, fwd, ew, k=5)
    assert r["ok"]
    assert r["rho"] > 0.8
    assert r["tag"] == "强分离·正向"
    assert r["t_spread"] > 2


def test_negative_signal_is_flagged_reversed():
    # 分数越高、未来收益越低：分离度应该一样强，但方向必须是「反向」，
    # 不能因为 |ρ| 大就报「可用」——那正是 low_vol 踩过的坑。
    sig, dates, fwd, ew = _panel(48, 200, signal_on_return=-0.01, seed=2)
    r = screen(sig, dates, fwd, ew, k=5)
    assert r["ok"]
    assert r["rho"] < -0.8
    assert r["tag"] == "强分离·反向"
    assert r["t_spread"] < -2


def test_verdict_is_consistent_with_statistics():
    # 纯噪声也有约 5% 概率碰巧显著，所以不能断言「噪声一定不显著」。
    # 能断言的是判定必须由 ρ 和 t 决定，不能出现统计量强、判定却写「不单调」这种。
    for seed in range(6):
        sig, dates, fwd, ew = _panel(48, 200, signal_on_return=0.0, seed=10 + seed)
        r = screen(sig, dates, fwd, ew, k=5)
        assert r["ok"]
        strong = abs(r["rho"]) >= 0.8 and abs(r["t_spread"]) >= 2
        if strong:
            assert r["tag"] in ("强分离·正向", "强分离·反向")
            assert (r["tag"] == "强分离·正向") == (r["rho"] > 0)
        elif abs(r["rho"]) >= 0.8:
            assert r["tag"] == "单调但不显著"
        elif abs(r["rho"]) < 0.5:
            assert r["tag"] == "不单调"


def test_screen_skips_months_with_too_few_names():
    # 某个月只有 10 只股票时分不出 5 组，应该整月跳过而不是报错
    rng = np.random.default_rng(4)
    dates = pd.date_range("2021-01-31", periods=6, freq="ME")
    syms = [f"{i:06d}" for i in range(100)]
    sig = pd.DataFrame(rng.normal(size=(6, 100)), index=dates, columns=syms)
    fwd = pd.DataFrame(rng.normal(0, 0.02, size=(6, 100)), index=dates, columns=syms)
    fwd.loc[dates[2], syms[20:]] = np.nan
    ew = fwd.mean(axis=1)
    r = screen(sig, dates, fwd, ew, k=5)
    assert r["ok"]
    assert r["months"] == 5          # 那一月被跳过
