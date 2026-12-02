"""因子有效性分析：IC / IR / 分层净值 / 单调性。

为什么要有这一层：回测只告诉你"这套参数在这段历史上赚钱了"，
IC 和分层分析才告诉你"这个信号本身有没有预测力、是不是只在某一头有效"。
两者缺一，策略就很容易是拟合噪声。
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

MIN_CROSS_SECTION = 5          # 横截面样本少于这个数，当天 IC 不计算（没有统计意义）


def forward_return(close_adj: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """未来 horizon 日收益，最后 horizon 行为 NaN（不可知）。"""
    return close_adj.shift(-horizon) / close_adj - 1.0


def ic_series(factor: pd.DataFrame, close_adj: pd.DataFrame, horizon: int = 5) -> pd.Series:
    """每日截面 Spearman 秩相关（Rank IC），对异常值和量纲都更稳健。"""
    fwd = forward_return(close_adj, horizon)
    idx = factor.index.intersection(fwd.index)
    rows = {}
    fv = factor.loc[idx]
    rv = fwd.loc[idx]
    for dt in idx:
        a, b = fv.loc[dt], rv.loc[dt]
        mask = a.notna() & b.notna()
        if mask.sum() < MIN_CROSS_SECTION:
            continue
        rows[dt] = a[mask].rank().corr(b[mask].rank())
    return pd.Series(rows, dtype=float).dropna()


def newey_west_t(ic: pd.Series, lag: int) -> float | None:
    """Newey-West 调整的 t 值。

    为什么必须调整：horizon=5 时，t 日的 IC 用"t→t+5"的收益，t+1 日的 IC 用
    "t+1→t+6"，两者重叠 4 天。IC 序列因此强自相关（实测 lag1 ≈ 0.72），
    而 t = IR·√n 假设样本独立，会把显著性高估最多 √h 倍。

    mom_20 在 hs300 上就是例子：naive t = −2.58（"显著"），NW(lag4) t = −1.48（不显著）。
    """
    if lag <= 0 or len(ic) < 3:
        return None
    x = ic.to_numpy(dtype=float)
    n = x.size
    m = float(x.mean())
    d = x - m
    gamma0 = float(d @ d) / n
    # 常数序列的残差是浮点噪声，不是信号——直接拒掉，别算出 3.2 这种假 t
    if gamma0 <= 1e-24 or float(np.std(x)) < 1e-12:
        return None
    acc = gamma0
    for k in range(1, min(lag, n - 1) + 1):
        w = 1.0 - k / (lag + 1.0)
        acc += 2.0 * w * float(d[k:] @ d[:-k]) / n
    if acc <= 0:
        return None
    se = math.sqrt(acc / n)
    return m / se if se > 0 else None


def summarize_ic(ic: pd.Series, horizon: int = 1) -> dict:
    if ic.empty:
        return {"days": 0, "ic_mean": None, "ic_std": None, "ir": None,
                "t_stat": None, "t_stat_nw": None, "nw_lag": horizon - 1,
                "positive_ratio": None, "ic_decay_note": None}
    mean, std = float(ic.mean()), float(ic.std(ddof=1) or 0.0)
    ir = mean / std if std > 0 else 0.0
    n = len(ic)
    t_nw = newey_west_t(ic, horizon - 1)
    return {
        "days": n,
        "ic_mean": round(mean, 4),
        "ic_std": round(std, 4),
        "ir": round(ir, 3),
        # t_stat 保留原口径（t = IR·√n），只用于和旧结果对照，别单独拿它下结论
        "t_stat": round(ir * np.sqrt(n), 2),
        "t_stat_nw": round(t_nw, 2) if t_nw is not None else None,
        "nw_lag": horizon - 1,
        "positive_ratio": round(float((ic > 0).mean()), 3),
    }


def ic_monthly(ic: pd.Series) -> list[dict]:
    """按月聚合 IC 均值，给热力图用。

    为什么要按月看：IC 均值把七年压成一个数，看不出"信号是在哪几年活的"。
    mom_20 就是典型——全样本均值接近 0，但拆开看是少数几个年份在贡献，
    其余年份在拖。按月看才知道该不该在这个市场状态里用它。
    """
    if ic.empty:
        return []
    idx = pd.DatetimeIndex(ic.index)
    tab: dict[int, dict[int, float]] = {}
    for (y, m), v in ic.groupby([idx.year, idx.month]).mean().items():
        tab.setdefault(int(y), {})[int(m)] = round(float(v), 4)
    rows = []
    for y in sorted(tab):
        row: dict = {"year": y}
        for m in range(1, 13):
            row[f"m{m}"] = tab[y].get(m)
        vals = list(tab[y].values())
        row["avg"] = round(sum(vals) / len(vals), 4) if vals else None
        rows.append(row)
    return rows


def ic_histogram(ic: pd.Series, bins: int = 21) -> dict:
    """IC 的分布形状。

    均值单独看会骗人：动量类因子是典型右偏+肥左尾（崩盘日 IC 极负），
    均值被拖成负的，但中位数接近 0、分层照样单调。直方图把这个说清楚。
    """
    if ic.empty:
        return {"bins": [], "mean": None, "median": None, "skew": None}
    v = ic.to_numpy(dtype=float)
    counts, edges = np.histogram(v, bins=bins)
    return {
        "bins": [{"lo": round(float(edges[i]), 3), "hi": round(float(edges[i + 1]), 3),
                  "count": int(counts[i])} for i in range(len(counts))],
        "mean": round(float(v.mean()), 4),
        "median": round(float(np.median(v)), 4),
        "skew": round(float(pd.Series(v).skew()), 2) if v.size > 2 else None,
        "positive_ratio": round(float((v > 0).mean()), 3),
    }


def ic_decay(factor: pd.DataFrame, close_adj: pd.DataFrame,
             horizons: tuple[int, ...] = (1, 3, 5, 10, 20)) -> list[dict]:
    """不同持有期的 IC，用来看"信号多久失效"。"""
    out = []
    for h in horizons:
        s = summarize_ic(ic_series(factor, close_adj, h), h)
        out.append({"horizon": h, **s})
    return out


def layered_portfolio(factor: pd.DataFrame, close_adj: pd.DataFrame,
                      groups: int = 5, horizon: int = 5) -> dict:
    """按因子值分 groups 层，每 horizon 日调仓、等权持有，返回各层累计净值。

    刻意做成"真实调仓"而不是"用前瞻收益拼曲线"：
    后者会把同一段收益重复计入 H 次，净值虚高。
    """
    px = close_adj.dropna(how="all")
    ret = px.pct_change(fill_method=None).fillna(0.0)
    dates = factor.index.intersection(ret.index).sort_values()
    if len(dates) <= horizon + 1:
        raise ValueError("区间过短，无法做分层分析")

    curves = {i: [] for i in range(groups)}
    curve_idx = []
    current: dict[int, list[str]] = {}
    last_rebalance = 0

    def _rebalance(dt):
        row = factor.loc[dt].dropna()
        row = row[row.index.isin(ret.columns)]
        if len(row) < groups * 2:
            return {}
        ranked = row.rank(method="first")
        q = pd.qcut(ranked, groups, labels=False, duplicates="drop")
        return {g: list(row.index[q == g]) for g in range(groups)}

    current = _rebalance(dates[0])          # 第 0 日收盘出信号，第 1 日才建仓
    for i in range(1, len(dates)):
        date_ret = ret.loc[dates[i]]        # 先结算"昨天之前就持有"的仓位
        curve_idx.append(dates[i])
        for g in range(groups):
            members = current.get(g, [])
            curves[g].append(float(date_ret[members].mean()) if members else 0.0)
        if i - last_rebalance >= horizon:   # 收盘后再换仓，影响从次日开始
            new = _rebalance(dates[i])
            if new:
                current = new
                last_rebalance = i

    nav = {}
    for g in range(groups):
        s = pd.Series(curves[g], index=curve_idx).fillna(0.0)
        nav[g] = (1.0 + s).cumprod()

    df = pd.DataFrame({f"Q{g + 1}": nav[g] for g in range(groups)})
    long_short = df[f"Q{groups}"] / df["Q1"]        # 多空（不做空也能看信号是不是单调）
    mono = _monotonicity(df)
    return {
        "nav": df,
        "long_short": long_short,
        "group_returns": {f"Q{g + 1}": _stats(nav[g], curves[g]) for g in range(groups)},
        "monotonicity": mono,
    }


def _stats(nav: pd.Series, daily: list[float]) -> dict:
    if nav.empty:
        return {}
    r = pd.Series(daily)
    ann = float(nav.iloc[-1] ** (252 / max(len(nav), 1)) - 1)
    vol = float(r.std(ddof=1) * np.sqrt(252)) if len(r) > 2 else 0.0
    dd = float((nav / nav.cummax() - 1).min())
    return {
        "total_return": round(float(nav.iloc[-1] - 1), 4),
        "annual_return": round(ann, 4),
        "annual_vol": round(vol, 4),
        "sharpe": round(ann / vol, 3) if vol > 0 else None,
        "max_drawdown": round(dd, 4),
    }


def _monotonicity(df: pd.DataFrame) -> dict:
    """各层年化收益的秩相关：接近 ±1 说明信号单调，接近 0 说明分层无效。"""
    finals = df.iloc[-1].values
    ranks = pd.Series(finals).rank()
    order = pd.Series(np.arange(1, len(finals) + 1), dtype=float)
    # 秩相关 = 对秩做 Pearson（不依赖 scipy，本机没装）
    rho = float(ranks.corr(order))
    spread = float(finals[-1] - finals[0])
    return {
        "rank_corr": round(rho, 3),
        "top_minus_bottom": round(spread, 4),
        "verdict": ("单调" if rho >= 0.8 else
                    "基本单调" if rho >= 0.5 else
                    "反向单调" if rho <= -0.5 else "分层无效"),
    }
