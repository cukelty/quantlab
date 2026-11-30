"""显著性校正：Deflated Sharpe Ratio（DSR）与 PBO 近似。

问题很朴素：如果你试了 60 组参数，挑出夏普最高的那组，这个"最高"本身就带运气成分。
试得越多，运气上限越高。不做校正，"我找到了夏普 1.8 的策略"这句话就没法证伪。

DSR（Bailey & López de Prado, 2014）做的正是这件事：给定试验次数 N、样本长度 T、
收益的偏度与峰度，算出"在 N 次独立试验里，随机也能拿到的最好夏普"这个门槛，
再看你的夏普显著超过它的概率。概率低 = 大概率是挑出来的，不是真的。
"""
from __future__ import annotations

import math
from statistics import NormalDist

_N = NormalDist()
EULER = 0.5772156649015329


def expected_max_sharpe(sr_std: float, n_trials: int) -> float:
    """N 次独立试验下，夏普估计值的期望最大值（单位：与 sr_std 一致，通常为"每期"）。"""
    if n_trials <= 1 or sr_std <= 0:
        return 0.0
    a = _N.inv_cdf(1 - 1.0 / n_trials)
    b = _N.inv_cdf(1 - 1.0 / (n_trials * math.e))
    return sr_std * ((1 - EULER) * a + EULER * b)


def deflated_sharpe(sharpe_ann: float, *, n_trials: int, periods: int,
                    skew: float = 0.0, kurt_excess: float = 0.0,
                    trial_sharpe_std_ann: float | None = None,
                    periods_per_year: int = 252) -> dict:
    """返回 {dsr, sr0_ann, prob_sr_positive, note}。

    sharpe_ann: 年化夏普。periods: 日收益样本数。
    trial_sharpe_std_ann: 同一批试验里夏普的横截面标准差（有就最准）；
    没有时退化为"假设真实夏普为 0 时估计量的标准差"≈ sqrt(1/T) 年化。
    """
    if periods < 30:
        return {"dsr": None, "note": "样本不足 30 个交易日，无法做显著性校正"}
    sr_p = sharpe_ann / math.sqrt(periods_per_year)      # 每期夏普
    if trial_sharpe_std_ann and trial_sharpe_std_ann > 0:
        sr_std_p = trial_sharpe_std_ann / math.sqrt(periods_per_year)
        basis = "trial-spread"
    else:
        sr_std_p = math.sqrt(1.0 / periods)              # 零假设下的估计误差
        basis = "analytic"

    sr0_p = expected_max_sharpe(sr_std_p, max(int(n_trials), 1))
    # 收益非正态时的方差修正：γ4 用非超额峰度（= 超额+3）
    denom = 1 - skew * sr_p + (kurt_excess + 3 - 1) / 4.0 * sr_p ** 2
    denom = max(denom, 1e-9)
    z = (sr_p - sr0_p) * math.sqrt(max(periods - 1, 1)) / math.sqrt(denom)
    dsr = _N.cdf(z)
    return {
        "dsr": round(dsr, 4),
        "sr0_ann": round(sr0_p * math.sqrt(periods_per_year), 3),
        "sharpe_ann": round(sharpe_ann, 3),
        "n_trials": int(n_trials),
        "periods": int(periods),
        "skew": round(skew, 3),
        "kurt_excess": round(kurt_excess, 3),
        "trial_std_basis": basis,
        "note": _verdict(dsr),
    }


def _verdict(dsr: float) -> str:
    if dsr >= 0.95:
        return "显著：在试验次数下仍站得住"
    if dsr >= 0.8:
        return "边缘：勉强，别只看这一个数字"
    if dsr >= 0.5:
        return "不显著：和随机挑一组差别不大"
    return "可疑：更像是从很多次尝试里挑出来的"


def pbo_from_folds(folds: list[dict]) -> dict:
    """PBO 近似：每个窗口里"训练段最优的参数"在样本外的分位排名。

    真正 PBO（CSCV）要在多个时间切分上重排组合，这里用滚动窗口直接近似：
    统计训练最优组合在样本外排在后 50% 的比例。比例高 = 参数选择过拟合。
    """
    ranks = []
    for f in folds:
        scores = f.get("test_scores") or {}
        best = f.get("best_label")
        if not scores or best is None or best not in scores:
            continue
        ordered = sorted(scores.items(), key=lambda kv: (kv[1] is None, -(kv[1] or 0)))
        labels = [k for k, _ in ordered]
        pos = labels.index(best)
        ranks.append(pos / max(len(labels) - 1, 1))
    if not ranks:
        return {"pbo": None, "n_folds": 0, "note": "窗口不足或组合未全部在样本外估值"}
    bad = sum(1 for r in ranks if r > 0.5)
    pbo = bad / len(ranks)
    return {
        "pbo": round(pbo, 3),
        "n_folds": len(ranks),
        "mean_oos_rank": round(sum(ranks) / len(ranks), 3),
        "note": ("样本外排名靠后的比例。" + ("偏高：训练段选参很可能在拟合噪声" if pbo > 0.3
                                             else "尚可：选参有一定延续性")),
    }
