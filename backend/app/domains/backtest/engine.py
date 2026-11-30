"""组合回测引擎（日频、事件驱动、逐日撮合）。

设计要点：
1. **信号与执行分离**：t 日收盘产生的信号，在 t+1 个交易日开盘执行，天然规避未来函数。
2. **组合层**：策略只给目标权重，引擎负责调仓、成本、约束。
3. **规则层**：T+1、涨跌停、整手、停牌、成交量约束、费用、滑点全部在 rules.py。
4. 单机日频场景，纯 Python 循环已足够（30 标的 × 10 年 < 30 秒）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.domains.backtest.context import Context
from app.domains.backtest.metrics import compute_metrics
from app.domains.backtest.rules import (
    CostConfig, buy_cost, exec_price, is_limit_down, is_limit_up,
    max_shares_by_volume, round_lot, sell_cost,
)


@dataclass
class BacktestResult:
    metrics: dict
    timeline: list[dict]
    yearly: list[dict]
    monthly: list[dict]
    trades: list[dict]
    positions: list[dict]
    stats: dict


def _normalize_weights(raw: pd.DataFrame, symbols: list[str]) -> pd.DataFrame:
    """把策略输出统一成 0~1 的目标权重。

    - bool / 0-1 选股矩阵 -> 等权（满仓）
    - float 权重 -> 保留原意；若合计 > 1 则归一
    """
    raw = raw.reindex(columns=symbols)
    if raw.empty:
        return raw
    if raw.dtypes.apply(lambda t: t == bool or str(t) == "boolean").any():
        mask = raw.fillna(False).astype(bool)
        n = mask.sum(axis=1).replace(0, np.nan)
        return mask.div(n, axis=0).fillna(0.0)
    w = raw.apply(pd.to_numeric, errors="coerce").fillna(0.0).clip(lower=0.0)
    total = w.sum(axis=1)
    over = total > 1
    if over.any():
        w.loc[over] = w.loc[over].div(total[over], axis=0)
    return w


def run_backtest(
    panel: dict[str, pd.DataFrame],
    symbols: list[str],
    strategy,
    params: dict,
    cfg: CostConfig,
    start: str,
    end: str,
    meta: dict | None = None,
) -> BacktestResult:
    open_px = panel["open"].reindex(columns=symbols)
    close_px = panel["close"].reindex(columns=symbols)
    close_adj = panel["close_adj"].reindex(columns=symbols)
    volume = panel["volume"].reindex(columns=symbols)
    calendar = open_px.index
    prev_close = close_px.shift(1)

    ctx = Context(params=params, data={k: v.reindex(columns=symbols) for k, v in panel.items()},
                  calendar=calendar, start=start, end=end, meta=meta or {})
    raw = strategy.generate(ctx)
    if raw is None or len(raw) == 0:
        raise ValueError("策略未产生任何信号")
    raw.index = pd.to_datetime(raw.index)
    weights = _normalize_weights(raw, symbols)

    # 信号日 -> 执行日（下一个交易日）
    schedule: dict[pd.Timestamp, pd.Series] = {}
    for ts, row in weights.iterrows():
        pos = calendar.searchsorted(ts, side="right")
        if pos >= len(calendar):
            continue
        schedule[calendar[int(pos)]] = row

    cash = float(cfg.initial_cash)
    positions: dict[str, int] = {}
    cost_basis: dict[str, float] = {}
    timeline, trades = [], []
    turnover_value = 0.0
    fees_total = 0.0
    last_target: pd.Series | None = None
    last_signal_date = None

    for d in calendar:
        o = open_px.loc[d]
        c = close_px.loc[d]
        v = volume.loc[d]
        pc = prev_close.loc[d]

        if d in schedule:
            last_target = schedule[d]
            last_signal_date = d

        if last_target is not None:
            equity_open = cash + sum(sh * float(o.get(s, 0) or 0) for s, sh in positions.items() if pd.notna(o.get(s)))
            target_w = last_target.fillna(0.0)

            # ---------- 先卖 ----------
            for s in list(positions.keys()):
                px = float(o.get(s, np.nan))
                if not np.isfinite(px) or px <= 0:
                    continue
                if float(v.get(s, 0) or 0) <= 0:      # 停牌
                    continue
                pclose = pc.get(s, np.nan)
                if pd.notna(pclose) and is_limit_down(px, float(pclose), s):
                    continue
                w = float(target_w.get(s, 0.0))
                cur_val = positions[s] * px
                tgt_val = equity_open * w
                if cur_val - tgt_val < cfg.min_trade_value:
                    continue
                shares = round_lot((cur_val - tgt_val) / px, cfg.lot_size)
                shares = min(shares, positions[s], max_shares_by_volume(float(v.get(s, 0)), cfg))
                if shares <= 0:
                    continue
                ep = exec_price(px, "sell", cfg)
                gross = shares * ep
                fee = sell_cost(gross, cfg)
                cash += gross - fee
                fees_total += fee
                turnover_value += gross
                positions[s] -= shares
                if positions[s] <= 0:
                    positions.pop(s)
                    cost_basis.pop(s, None)
                trades.append({"date": d.strftime("%Y-%m-%d"), "symbol": s, "side": "sell",
                               "shares": int(shares), "price": round(ep, 3),
                               "amount": round(gross, 2), "fee": round(fee, 2)})

            # ---------- 再买（按缺口大小排序）----------
            buys = []
            for s in target_w[target_w > 0].index:
                px = float(o.get(s, np.nan))
                if not np.isfinite(px) or px <= 0:
                    continue
                if float(v.get(s, 0) or 0) <= 0:
                    continue
                pclose = pc.get(s, np.nan)
                if pd.notna(pclose) and is_limit_up(px, float(pclose), s):
                    continue
                cur_val = positions.get(s, 0) * px
                gap = equity_open * float(target_w[s]) - cur_val
                if gap >= cfg.min_trade_value:
                    buys.append((gap, s))
            buys.sort(reverse=True)

            for gap, s in buys:
                px = float(o[s])
                cap_by_vol = max_shares_by_volume(float(v.get(s, 0) or 0), cfg)
                want = min(round_lot(gap / px, cfg.lot_size), cap_by_vol)
                if want <= 0:
                    continue
                ep = exec_price(px, "buy", cfg)
                # 现金约束：把费用也算进去
                shares = want
                while shares >= cfg.lot_size:
                    gross = shares * ep
                    fee = buy_cost(gross, cfg)
                    if gross + fee <= cash:
                        break
                    shares -= cfg.lot_size
                if shares < cfg.lot_size:
                    continue
                gross = shares * ep
                fee = buy_cost(gross, cfg)
                cash -= gross + fee
                fees_total += fee
                turnover_value += gross
                old_sh = positions.get(s, 0)
                old_cost = cost_basis.get(s, 0.0) * old_sh
                positions[s] = old_sh + shares
                cost_basis[s] = (old_cost + gross) / positions[s]
                trades.append({"date": d.strftime("%Y-%m-%d"), "symbol": s, "side": "buy",
                               "shares": int(shares), "price": round(ep, 3),
                               "amount": round(gross, 2), "fee": round(fee, 2)})

        equity = cash + sum(sh * float(c.get(s, 0) or 0) for s, sh in positions.items()
                            if pd.notna(c.get(s)))
        timeline.append({"date": d.strftime("%Y-%m-%d"), "equity": round(equity, 2),
                         "cash": round(cash, 2), "positions": len(positions)})

    # ---------- 绩效 ----------
    eq = pd.Series([t["equity"] for t in timeline], index=pd.to_datetime([t["date"] for t in timeline]))
    bench = (close_adj.ffill().pct_change().mean(axis=1).fillna(0) + 1).cumprod() * cfg.initial_cash
    bench = bench.reindex(eq.index).ffill()
    metrics = compute_metrics(eq, bench, turnover_value, len(trades), fees_total, cfg)

    timeline_out = []
    peak = -np.inf
    for t, e, b in zip(timeline, eq.values, bench.values):
        peak = max(peak, e)
        dd = e / peak - 1 if peak > 0 else 0
        timeline_out.append({**t, "benchmark": round(float(b), 2),
                             "drawdown": round(float(dd), 4)})

    daily_ret = eq.pct_change().fillna(0)
    monthly = []
    for (y, m), r in daily_ret.groupby([eq.index.year, eq.index.month]):
        monthly.append({"year": int(y), "month": int(m),
                        "ret": round(float((1 + r).prod() - 1), 4)})
    yearly = []
    for y, g in eq.groupby(eq.index.year):
        prev = eq[eq.index.year < y]
        base = prev.iloc[-1] if len(prev) else cfg.initial_cash
        dd = (g / g.cummax() - 1).min()
        by = bench[bench.index.year == y]
        yearly.append({"year": int(y), "ret": round(float(g.iloc[-1] / base - 1), 4),
                       "benchmark": round(float(by.iloc[-1] / by.iloc[0] - 1), 4) if len(by) > 1 else 0.0,
                       "maxdd": round(float(dd), 4)})

    last = timeline[-1]
    pos_rows = []
    for s, sh in positions.items():
        px = float(close_px[s].iloc[-1])
        pos_rows.append({"symbol": s, "shares": int(sh), "price": round(px, 2),
                         "value": round(sh * px, 2),
                         "weight": round(sh * px / last["equity"], 4) if last["equity"] else 0})

    return BacktestResult(
        metrics=metrics, timeline=timeline_out, yearly=yearly, monthly=monthly,
        trades=trades[-3000:], positions=sorted(pos_rows, key=lambda x: -x["value"]),
        stats={"trade_count": len(trades), "fees": round(fees_total, 2),
               "turnover_value": round(turnover_value, 2),
               "start": start, "end": end, "symbols": len(symbols)},
    )
