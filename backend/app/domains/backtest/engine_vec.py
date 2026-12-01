"""向量化回测引擎：为全市场（数千标的）准备的快速通道。

和 engine.py 的分工：
- `engine.run_backtest`：逐日、逐标的撮合。慢，但 A 股规则完整
  （涨跌停、整手、停牌、成交量上限、T+1），是**准绳**。
- `engine_vec.run_backtest_fast`：整段权重矩阵一次算完。快一到两个数量级，
  但只保留**组合层**约束（目标权重、换手成本、滑点、冲击成本），
  不模拟单票整手/涨跌停/成交量封顶。

因此定位是"先用快的过一遍全市场，看到有苗头的再用慢的复核"，
而不是替代慢引擎。两者在同一组权重上的差异应控制在可解释范围内（见 tests）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.domains.backtest.engine import (
    BENCHMARK_MODES, BacktestResult, _benchmark_curve, _normalize_weights, is_index_benchmark,
)
from app.domains.backtest.metrics import compute_metrics
from app.domains.backtest.rules import CostConfig


def _schedule(weights: pd.DataFrame, calendar: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.Series]:
    """信号日 -> 执行日（下一个交易日），并标出哪些执行日真的有信号。

    返回值第二个是 mask：只在 mask 为 True 的日子调仓，其余日子持仓自然漂移。
    （以前是"目标权重 ffill 到每一天"，等于每天再平衡，和慢引擎语义不一致。）
    """
    rows = {}
    for ts, row in weights.iterrows():
        pos = calendar.searchsorted(ts, side="right")
        if pos >= len(calendar):
            continue
        rows[calendar[int(pos)]] = row
    if not rows:
        raise ValueError("策略未产生任何有效信号")
    sched = pd.DataFrame(rows).T.reindex(calendar).ffill().fillna(0.0)
    sig = pd.Series(False, index=calendar)
    sig.loc[sched.index.intersection(pd.DatetimeIndex(list(rows)))] = True
    return sched.clip(lower=0.0), sig


def run_backtest_fast(panel: dict[str, pd.DataFrame], symbols: list[str],
                      weights: pd.DataFrame, cfg: CostConfig | None = None,
                      start: str = "", end: str = "",
                      benchmark: str = "ew_bh",
                      benchmark_index_close=None) -> BacktestResult:
    cfg = cfg or CostConfig.from_settings()
    if benchmark not in BENCHMARK_MODES and not is_index_benchmark(benchmark):
        raise ValueError(f"未知基准口径: {benchmark}")

    open_px = panel["open"].reindex(columns=symbols)
    close_px = panel["close"].reindex(columns=symbols)
    close_adj = panel["close_adj"].reindex(columns=symbols)
    calendar = open_px.index

    # 用可交易日过滤掉从来没有行情的标的（否则组合收益会被 0 拉平）
    tradable = close_px.notna().any()
    symbols = [s for s in symbols if bool(tradable.get(s, False))]
    if not symbols:
        raise ValueError("所选标的在该区间内没有任何行情数据")
    close_adj = close_adj[symbols]

    # 策略可能输出布尔/分数矩阵，必须先归一成 0~1 的目标权重，否则会隐含杠杆
    norm = _normalize_weights(weights, symbols)
    tgt, sig = _schedule(norm, calendar)

    mark = close_adj.ffill()
    ret = mark.pct_change(fill_method=None).fillna(0.0)

    # 逐日递推持仓权重：信号日拉回目标，其余日按收益自然漂移。
    # 这一步必须真递推 —— 用「目标权重 × 当日收益」求和的写法，等价于每天再平衡，
    # 会把月频策略的收益算成日频再平衡的收益（慢引擎那次修复踩的就是这个坑）。
    tgt_arr = tgt.to_numpy(dtype=float)
    ret_arr = np.nan_to_num(ret.to_numpy(dtype=float))
    sig_arr = sig.to_numpy()
    n_days, n_sym = ret_arr.shape
    w = np.zeros((n_days + 1, n_sym))
    turnover = np.zeros(n_days)
    for t in range(n_days):
        prev = w[t]
        if sig_arr[t]:
            target = tgt_arr[t]
            turnover[t] = float(np.abs(target - prev).sum())
            w[t + 1] = target
        else:
            val = prev * (1.0 + ret_arr[t])
            ssum = float(val.sum())
            w[t + 1] = val / ssum if ssum > 1e-12 else prev
    held = pd.DataFrame(w[1:], index=calendar, columns=symbols)
    gross_ret = (held.shift(1).fillna(0.0) * ret).sum(axis=1)
    turnover = pd.Series(turnover, index=calendar)
    rebal = turnover > 1e-9

    one_way = (cfg.commission_rate + cfg.transfer_fee_rate
               + cfg.slippage_bps / 10000.0
               + cfg.stamp_duty_rate / 2.0            # 买卖各半，卖出才收
               + cfg.impact_coef_bps / 10000.0 * 0.1)  # 典型参与率下的一阶近似
    cost = turnover * one_way
    net_ret = gross_ret - cost

    equity = (1 + net_ret).cumprod() * cfg.initial_cash

    bench = _benchmark_curve(close_adj, calendar, cfg.initial_cash, benchmark,
                             index_close=benchmark_index_close)
    turnover_value = float(turnover.sum() * cfg.initial_cash)
    fees = float((cost * equity).sum())

    metrics = compute_metrics(equity, bench, turnover_value,
                              int(rebal.sum()), fees, cfg)
    metrics["benchmark_mode"] = benchmark
    _bench_ew = _benchmark_curve(close_adj, calendar, cfg.initial_cash, "ew_bh")
    _m_ew = compute_metrics(equity, _bench_ew, turnover_value,
                            int(rebal.sum()), fees, cfg)
    metrics["benchmark_ew_cagr"] = _m_ew.get("benchmark_cagr")
    metrics["excess_cagr_vs_ew"] = _m_ew.get("excess_cagr")
    metrics["fill_quality"] = {"engine": "vector",
                               "note": "向量化引擎按权重直接换仓，不逐单撮合，无成交阻断统计"}
    metrics["engine"] = "vector"

    peak = equity.cummax()
    dd = equity / peak - 1
    timeline = [{"date": d.strftime("%Y-%m-%d"), "equity": round(float(e), 2),
                 "cash": 0.0, "benchmark": round(float(b), 2),
                 "drawdown": round(float(x), 4), "positions": int((tgt.loc[d] > 0).sum())}
                for d, e, b, x in zip(calendar, equity.values, bench.values, dd.values)]

    daily_ret = equity.pct_change().fillna(0)
    monthly = [{"year": int(y), "month": int(m), "ret": round(float((1 + r).prod() - 1), 4)}
               for (y, m), r in daily_ret.groupby([equity.index.year, equity.index.month])]

    yearly = []
    for y, g in equity.groupby(equity.index.year):
        prev = equity[equity.index.year < y]
        base = prev.iloc[-1] if len(prev) else cfg.initial_cash
        by = bench[bench.index.year == y]
        yearly.append({
            "year": int(y),
            "ret": round(float(g.iloc[-1] / base - 1), 4),
            "benchmark": round(float(by.iloc[-1] / by.iloc[0] - 1), 4) if len(by) > 1 else 0.0,
            "maxdd": round(float((g / g.cummax() - 1).min()), 4),
        })

    last = tgt.iloc[-1]
    last_px = mark.iloc[-1]
    total = float(last.sum()) or 1.0
    positions = []
    for s, w in last[last > 0].items():
        px = float(last_px.get(s) or 0.0)
        positions.append({"symbol": s, "shares": 0, "price": round(px, 2),
                          "value": round(w * float(timeline[-1]["equity"]), 2),
                          "weight": round(float(w / total), 4)})

    return BacktestResult(
        metrics=metrics, timeline=timeline, yearly=yearly, monthly=monthly,
        trades=[], positions=sorted(positions, key=lambda x: -x["value"]),
        stats={"trade_count": int(rebal.sum()), "fees": round(fees, 2),
               "turnover_value": round(turnover_value, 2),
               "start": start, "end": end, "symbols": len(symbols),
               "forced_exits": 0, "engine": "vector"},
    )
