"""绩效指标。所有定义都写清楚，避免"我的夏普和你的夏普不是一个东西"。"""
from __future__ import annotations

import numpy as np
import pandas as pd


TRADING_DAYS = 252


def _annualized_return(eq: pd.Series) -> float:
    if len(eq) < 2 or eq.iloc[0] <= 0:
        return 0.0
    days = (eq.index[-1] - eq.index[0]).days
    if days <= 0:
        return 0.0
    return float((eq.iloc[-1] / eq.iloc[0]) ** (365.0 / days) - 1)


def _max_drawdown(eq: pd.Series) -> tuple[float, int]:
    peak = eq.cummax()
    dd = eq / peak - 1
    mdd = float(dd.min())
    # 最长回撤持续（天）
    longest = cur = 0
    for v in dd.values:
        if v < 0:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 0
    return mdd, longest


def compute_metrics(eq: pd.Series, bench: pd.Series, turnover_value: float,
                    trade_count: int, fees: float, cfg) -> dict:
    ret = eq.pct_change().dropna()
    if len(ret) < 2:
        return {"error": "样本不足"}
    ann_ret = _annualized_return(eq)
    ann_vol = float(ret.std() * np.sqrt(TRADING_DAYS))
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0.0
    downside = ret[ret < 0].std() * np.sqrt(TRADING_DAYS)
    sortino = ann_ret / downside if downside and downside > 0 else 0.0
    mdd, mdd_days = _max_drawdown(eq)
    calmar = ann_ret / abs(mdd) if mdd < 0 else 0.0
    total_ret = float(eq.iloc[-1] / eq.iloc[0] - 1)
    years = max((eq.index[-1] - eq.index[0]).days / 365.0, 1e-9)
    ann_turnover = turnover_value / cfg.initial_cash / years

    bench_ret = bench.pct_change().dropna()
    bench_total = float(bench.iloc[-1] / bench.iloc[0] - 1)
    bench_cagr = _annualized_return(bench)
    excess = ann_ret - bench_cagr
    # 超额收益的波动（简化信息比率）
    active = (ret - bench_ret.reindex(ret.index).fillna(0))
    ir = float(active.mean() / active.std() * np.sqrt(TRADING_DAYS)) if active.std() > 0 else 0.0

    # 显著性校正（DSR）要用到收益分布形状与样本长度
    skew = float(ret.skew()) if len(ret) > 3 else 0.0
    kurt = float(ret.kurt()) if len(ret) > 3 else 0.0

    return {
        "periods": int(len(ret)),
        "daily_skew": round(skew if np.isfinite(skew) else 0.0, 3),
        "daily_kurt_excess": round(kurt if np.isfinite(kurt) else 0.0, 3),
        "total_return": round(total_ret, 4),
        "annual_return": round(ann_ret, 4),
        "annual_vol": round(ann_vol, 4),
        "sharpe": round(float(sharpe), 3),
        "sortino": round(float(sortino), 3),
        "max_drawdown": round(mdd, 4),
        "max_dd_duration": int(mdd_days),
        "calmar": round(float(calmar), 3),
        "win_rate_daily": round(float((ret > 0).mean()), 4),
        "benchmark_return": round(bench_total, 4),
        "benchmark_cagr": round(bench_cagr, 4),
        "excess_cagr": round(excess, 4),
        "information_ratio": round(ir, 3),
        "annual_turnover": round(float(ann_turnover), 2),
        "trade_count": int(trade_count),
        "total_fees": round(float(fees), 2),
        "final_equity": round(float(eq.iloc[-1]), 2),
    }
