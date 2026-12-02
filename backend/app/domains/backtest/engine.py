"""组合回测引擎（日频、事件驱动、逐日撮合）。

设计要点：
1. **信号与执行分离**：t 日收盘产生的信号，在 t+1 个交易日开盘执行，天然规避未来函数。
2. **估值价与成交价分离**：停牌/缺失日估值用最后有效价，否则持仓会"凭空消失"，
   净值出现假台阶，直接污染波动率与回撤。成交价仍用当日真实价格。
3. **组合层**：策略只给目标权重，引擎负责调仓、成本、约束。
4. **规则层**：T+1、涨跌停、整手、停牌、成交量约束、费用、滑点全部在 rules.py。
5. 单机日频场景，纯 Python 循环已足够（30 标的 × 10 年 < 30 秒）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.domains.backtest.context import Context
from app.domains.backtest.metrics import compute_metrics
from app.domains.backtest.rules import (
    CostConfig, buy_cost, exec_price, impact_cost, is_limit_down, is_limit_up, limit_pct_of,
    max_shares_by_volume, round_lot, sell_cost,
)

BENCHMARK_MODES = ("ew_bh", "ew_daily", "none", "index:000300", "index:000905", "index:000016")
# 基准可以是"index:xxxxxx"任意指数代码（不限于上面列出的常见几只）


@dataclass
class BacktestResult:
    metrics: dict
    timeline: list[dict]
    yearly: list[dict]
    monthly: list[dict]
    trades: list[dict]
    positions: list[dict]
    stats: dict


def _normalize_weights(raw: pd.DataFrame, symbols: list[str],
                       listed: pd.DataFrame | None = None) -> pd.DataFrame:
    """把策略输出统一成 0~1 的目标权重。

    - bool / 0-1 选股矩阵 -> 等权（满仓）
    - float 权重 -> 保留原意；若合计 > 1 则归一

    `listed`：每只标的"截至当天是否已经上市并有过行情"。没有它，池子里
    尚未上市的新股会被算进等权分母 —— 同一份 buy_hold，回测跑到 2023 和
    跑到 2025 会得到不同的权重（多出来的新股占了一份权重却没有价格），
    前缀不变性因此出现 0.7% 的差异。这不是前视，但会让"历史回测"随数据
    更新而变，同样不能接受。
    """
    raw = raw.reindex(columns=symbols)
    if raw.empty:
        return raw
    if listed is not None:
        raw = raw.where(listed.reindex_like(raw).fillna(False), other=False if
                        raw.dtypes.apply(pd.api.types.is_bool_dtype).any() else 0.0)
    if raw.dtypes.apply(pd.api.types.is_bool_dtype).any():
        mask = raw.fillna(False).astype(bool)
        n = mask.sum(axis=1).replace(0, np.nan)
        return mask.div(n, axis=0).fillna(0.0)
    w = raw.apply(pd.to_numeric, errors="coerce").fillna(0.0).clip(lower=0.0)
    total = w.sum(axis=1)
    over = total > 1
    if over.any():
        w.loc[over] = w.loc[over].div(total[over], axis=0)
    return w


def _fill_quality(fills: dict, close_px: pd.DataFrame, mark_close: pd.DataFrame,
                  days: int) -> dict:
    """把"这些单子在当时到底成不成交"量化出来。

    stale_cells 是"当日无成交但用前一有效价估值"的格子数（停牌/缺数据），
    它越大，净值曲线越平滑、回撤越好看——这一点必须让使用者看见。
    """
    sell_att = max(1, fills["sell_attempts"])
    buy_att = max(1, fills["buy_attempts"])
    stale = int((close_px.isna() & mark_close.notna()).to_numpy().sum())
    return {
        "sell_attempts": fills["sell_attempts"], "buy_attempts": fills["buy_attempts"],
        "sell_blocked_pct": round(100 * (fills["sell_blocked_suspended"]
                                         + fills["sell_blocked_limit_down"]) / sell_att, 2),
        "buy_blocked_pct": round(100 * (fills["buy_blocked_suspended"]
                                        + fills["buy_blocked_limit_up"]) / buy_att, 2),
        "sell_suspended": fills["sell_blocked_suspended"],
        "sell_limit_down": fills["sell_blocked_limit_down"],
        "buy_suspended": fills["buy_blocked_suspended"],
        "buy_limit_up": fills["buy_blocked_limit_up"],
        "skipped_small_adjust": fills["skipped_small_adjust"],
        "capped_by_volume": fills["sell_capped_by_volume"] + fills["buy_capped_by_volume"],
        "capped_by_cash": fills["buy_capped_by_cash"],
        "delisted_liquidations": fills["delisted_liquidations"],
        "stale_valuation_cells": stale,
        "stale_valuation_pct": round(100 * stale / max(1, days * max(1, close_px.shape[1])), 2),
    }


def is_index_benchmark(mode: str) -> bool:
    return mode.startswith("index:")


def _benchmark_curve(close_adj: pd.DataFrame, index: pd.DatetimeIndex,
                     initial_cash: float, mode: str = "ew_bh",
                     index_close: pd.Series | None = None) -> pd.Series:
    """基准净值。

    ew_bh     : 期初等权、此后不再平衡（真正的"等权买入持有"）
    ew_daily  : 每日再平衡的等权组合（旧口径，保留用于对照）
    none      : 现金不动
    index:xxx : 真实指数（把指数收盘归一到初始资金）。这才是"跑没跑赢大盘"的口径
    """
    if is_index_benchmark(mode):
        if index_close is None or len(index_close) == 0:
            raise ValueError(f"指数基准 {mode[6:]} 的日线未同步")
        base = index_close.reindex(index).ffill().bfill()
        if base.isna().all() or float(base.iloc[0]) == 0:
            raise ValueError(f"指数基准 {mode[6:]} 在回测区间内没有有效价格")
        return base / float(base.iloc[0]) * float(initial_cash)

    if mode == "none" or close_adj.empty:
        return pd.Series(float(initial_cash), index=index)

    px = close_adj.ffill()
    px = px.loc[:, px.notna().any()]
    if px.empty:
        return pd.Series(float(initial_cash), index=index)

    if mode == "ew_daily":
        curve = (px.pct_change().mean(axis=1).fillna(0) + 1).cumprod()
    else:
        first = px.apply(lambda s: s.dropna().iloc[0])
        curve = px.div(first).mean(axis=1)
    curve = curve * float(initial_cash)
    return curve.reindex(index).ffill()


class Cancelled(Exception):
    """回测被用户取消。service 层捕获后转成 TaskCancelled。"""


def run_backtest(
    panel: dict[str, pd.DataFrame],
    symbols: list[str],
    strategy=None,
    params: dict | None = None,
    cfg: CostConfig | None = None,
    start: str = "",
    end: str = "",
    meta: dict | None = None,
    weights: pd.DataFrame | None = None,
    benchmark: str = "ew_bh",
    benchmark_index_close: pd.Series | None = None,
    should_stop=None,
) -> BacktestResult:
    """执行一次组合回测。

    两种调用方式：
    - 传 strategy + params：引擎内部调用策略（常规路径）
    - 传 weights：使用外部已算好的权重（用于策略子进程隔离）
    """
    cfg = cfg or CostConfig()
    params = params or {}

    # 只保留真正有数据的标的，避免报告里"标的 30 只"实际只有 28 只
    close_all = panel["close"].reindex(columns=symbols)
    valid = close_all.notna().any()
    symbols = [s for s in symbols if bool(valid.get(s, False))]
    if not symbols:
        raise ValueError("所选标的在区间内没有任何行情数据")

    open_px = panel["open"].reindex(columns=symbols)
    close_px = panel["close"].reindex(columns=symbols)
    close_adj = panel["close_adj"].reindex(columns=symbols)
    volume = panel["volume"].reindex(columns=symbols)
    amount = panel["amount"].reindex(columns=symbols)

    # ---- 估值价：停牌/缺失日用最后有效价 ----
    mark_close = close_px.ffill()
    mark_open = open_px.ffill()
    # 涨跌停基准：交易所规则是"前一有效收盘"，停牌复牌日不能用 NaN 当基准
    prev_close = mark_close.shift(1)

    calendar = open_px.index

    if weights is None:
        if strategy is None:
            raise ValueError("必须提供 strategy 或 weights")
        ctx = Context(params=params, data={k: v.reindex(columns=symbols) for k, v in panel.items()},
                      calendar=calendar, start=start, end=end, meta=meta or {})
        raw = strategy.generate(ctx)
        if raw is None or len(raw) == 0:
            raise ValueError("策略未产生任何信号")
        weights = raw

    if isinstance(weights, pd.Series):
        # 指数择时类策略返回的是"仓位序列"（0~1），不是选股权重矩阵。
        # 它们只能走 /api/backtest/run-index（仓位 × 指数收益，不撮合）；
        # 从组合入口提交时，第一列是某只股票，按它择时得到的仓位没有意义。
        raise ValueError(
            "该策略返回“仓位序列”，属指数择时策略，只能通过指数回测入口提交"
            "（/api/backtest/run-index，index=000300 等）；"
            "组合入口（universe=hs300/zz500）只接受选股或权重矩阵。"
        )
    weights = weights.copy()
    weights.index = pd.to_datetime(weights.index)
    # "曾经有过行情"之后就一直算已上市（停牌日仍算持有），只用原始 close 判断，
    # 避免把停牌当成退市、把仓位强行归零。
    listed = close_px.notna().cummax()
    weights = _normalize_weights(weights, symbols, listed.reindex(weights.index))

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
    need_rebalance = False
    forced_exits = 0
    # 成交质量：回测最容易被质疑的是"这些单子在当时根本成交不了"。
    # 逐单记下被什么挡住，比在报告里写一句"已考虑涨跌停"有说服力得多。
    fills = {"sell_attempts": 0, "buy_attempts": 0,
             "sell_blocked_suspended": 0, "sell_blocked_limit_down": 0,
             "skipped_small_adjust": 0, "sell_capped_by_volume": 0,
             "buy_blocked_suspended": 0, "buy_blocked_limit_up": 0,
             "buy_capped_by_volume": 0, "buy_capped_by_cash": 0,
             "delisted_liquidations": 0, "div_adjustments": 0}
    # 持仓"断行情"计数：超过 delist_days 个交易日没有收盘价 → 视为退市，强制清算
    missing_days: dict[str, int] = {}
    last_px: dict[str, float] = {}
    delisted_value = 0.0
    # 每个标的最后一根有效 K 线：只有"再也没有后续行情"才算退出市场。
    # 少了这个判断，一次十几天的数据空洞（补数没补齐）就会被误判成退市，
    # 把还能复牌的票按旧价清掉。
    last_valid = {}
    # ST：名称先验 + 当日价格否决（名称源只有"当前简称"，见 market/names.py 说明）
    try:
        from app.domains.market import names as name_history
        st_frame = name_history.st_mask(calendar, list(symbols))
    except Exception:  # noqa: BLE001
        st_frame = pd.DataFrame(False, index=calendar, columns=list(symbols))
    # 名称只是先验：如果最近 5 个交易日的振幅都超过 5.2%，那期间限幅不可能是 5%，
    # 名称说 ST 也不能按 5% 处理（数据源给的是"当前名字"，历史并不准确）。
    # 用**过去** 5 天而不是当天全天振幅，否则就等于用当天最高/最低价决定当天开盘能不能买。
    if len(st_frame) and st_frame.to_numpy().any():
        pc_panel = close_px.shift(1)
        high_px = panel["high"].reindex(columns=symbols)
        low_px = panel["low"].reindex(columns=symbols)
        up_ex = high_px / pc_panel - 1
        dn_ex = low_px / pc_panel - 1
        room_ok = (up_ex.rolling(5, min_periods=1).max().le(0.052)
                   & dn_ex.rolling(5, min_periods=1).min().ge(-0.052))
        st_frame = st_frame & room_ok.reindex(index=st_frame.index).fillna(False)
    # 除权除息比率：adj_factor 变大 = 当天分红/送转，真实价会人为下跌。
    # 用真实价成交的引擎必须在这一天把股数补回来，否则每一笔分红都被记成亏损，
    # 高送转（10 转 6）会被记成单日腰斩、还会触发假的跌停判断。
    adj_raw = panel.get("adj_factor")
    if adj_raw is not None and len(adj_raw):
        adj_cols = adj_raw.reindex(columns=symbols).astype(float)
        div_ratio = (adj_cols / adj_cols.shift(1)).where(lambda x: (x - 1).abs() > 1e-4)
    else:
        div_ratio = pd.DataFrame(index=calendar, columns=symbols, dtype=float)
    div_events = 0

    st_days = int(st_frame.to_numpy().sum()) if len(st_frame) else 0
    default_pct = {s_: limit_pct_of(s_) for s_ in symbols}
    for s_ in close_px.columns:
        col = close_px[s_].dropna()
        last_valid[s_] = col.index[-1] if len(col) else None

    for d in calendar:
        # 每天查一次取消标志：几千根 K 线的 is_set() 开销可以忽略，
        # 但它是"点了取消真的会停"和"取消按钮是摆设"的区别。
        if should_stop is not None and should_stop():
            raise Cancelled("回测已取消")
        o = open_px.loc[d]
        mo = mark_open.loc[d]
        mc = mark_close.loc[d]
        cc = close_px.loc[d]          # 原始收盘：没有就是没有，不做 ffill
        st_row = st_frame.loc[d] if len(st_frame) else {}
        v = volume.loc[d]
        amt = amount.loc[d]
        pc = prev_close.loc[d]

        # 先补除权（用昨天的收盘价与今天的因子算，不依赖当日开盘是否有效）
        if d in div_ratio.index and positions:
            row_div = div_ratio.loc[d].dropna()
            for s_ in list(row_div.index):
                r = float(row_div[s_])
                if s_ in positions and math.isfinite(r) and r > 0:
                    positions[s_] = positions[s_] * r
                    div_events += 1

        if d in schedule:
            last_target = schedule[d]
            need_rebalance = True

        if last_target is not None and need_rebalance:
            before_fills = dict(fills)
            # 开盘估值用"最后有效价"，停牌股不会让总资产瞬间缩水
            equity_open = cash
            for s, sh in positions.items():
                p = mo.get(s)
                if p is not None and pd.notna(p):
                    equity_open += sh * float(p)
            target_w = last_target.fillna(0.0)

            # ---------- 先卖 ----------
            for s in list(positions.keys()):
                fills["sell_attempts"] += 1
                px = o.get(s)
                if px is None or not math.isfinite(float(px)) or float(px) <= 0:
                    fills["sell_blocked_suspended"] += 1   # 当日无开盘价 = 停牌/缺数据
                    continue
                px = float(px)
                vol = v.get(s, 0)
                if vol is None or not math.isfinite(float(vol)) or float(vol) <= 0:
                    fills["sell_blocked_suspended"] += 1
                    continue                      # 停牌
                pclose = pc.get(s)
                pct = 0.05 if bool(st_row.get(s, False)) else default_pct.get(s, 0.10)
                if pclose is not None and pd.notna(pclose) and is_limit_down(px, float(pclose), s, pct):
                    fills["sell_blocked_limit_down"] += 1
                    continue                      # 跌停卖不出
                w = float(target_w.get(s, 0.0))
                cur_val = positions[s] * px
                if w <= 0:
                    # 目标为 0：无条件清仓，不受最小交易金额限制，
                    # 否则小额残余会变成永远卖不掉的僵尸持仓
                    shares = positions[s]
                    forced_exits += 1
                else:
                    tgt_val = equity_open * w
                    if cur_val - tgt_val < cfg.min_trade_value:
                        # 差额太小、调仓不经济 —— 这是引擎主动跳过，不是被市场挡住
                        fills["skipped_small_adjust"] += 1
                        continue
                    shares = round_lot((cur_val - tgt_val) / px, cfg.lot_size)
                cap = max_shares_by_volume(float(vol), cfg)
                if shares > cap:
                    fills["sell_capped_by_volume"] += 1
                shares = min(shares, positions[s], cap)
                if shares <= 0:
                    continue
                ep = exec_price(px, "sell", cfg)
                gross = shares * ep
                fee = sell_cost(gross, cfg) + impact_cost(gross, amt.get(s, 0), cfg)
                cash += gross - fee
                fees_total += fee
                turnover_value += gross
                positions[s] -= shares
                if positions[s] <= 0:
                    positions.pop(s, None)
                    cost_basis.pop(s, None)
                trades.append({"date": d.strftime("%Y-%m-%d"), "symbol": s, "side": "sell",
                               "shares": round(float(shares), 2), "price": round(ep, 3),
                               "amount": round(gross, 2), "fee": round(fee, 2)})

            # ---------- 再买（按缺口大小排序）----------
            buys = []
            for s in target_w.index:
                w = float(target_w.get(s, 0.0))
                if w <= 0:
                    continue
                fills["buy_attempts"] += 1
                px = o.get(s)
                if px is None or not math.isfinite(float(px)) or float(px) <= 0:
                    fills["buy_blocked_suspended"] += 1     # 当日无开盘价 = 停牌/缺数据
                    continue
                px = float(px)
                vol = v.get(s, 0)
                if vol is None or not math.isfinite(float(vol)) or float(vol) <= 0:
                    fills["buy_blocked_suspended"] += 1
                    continue
                pclose = pc.get(s)
                pct = 0.05 if bool(st_row.get(s, False)) else default_pct.get(s, 0.10)
                if pclose is not None and pd.notna(pclose) and is_limit_up(px, float(pclose), s, pct):
                    fills["buy_blocked_limit_up"] += 1
                    continue                      # 涨停买不进
                gap = equity_open * w - positions.get(s, 0) * px
                if gap >= cfg.min_trade_value:
                    buys.append((gap, s))
            buys.sort(reverse=True)

            for gap, s in buys:
                px = float(o[s])
                vol = float(v.get(s, 0) or 0)
                cap_by_vol = max_shares_by_volume(vol, cfg)
                raw_want = round_lot(gap / px, cfg.lot_size)
                if raw_want > cap_by_vol:
                    fills["buy_capped_by_volume"] += 1
                want = min(raw_want, cap_by_vol)
                if want <= 0:
                    continue
                ep = exec_price(px, "buy", cfg)
                # 现金约束：把费用也算进去
                shares = want
                while shares >= cfg.lot_size:
                    gross = shares * ep
                    if gross + buy_cost(gross, cfg) <= cash:
                        break
                    shares -= cfg.lot_size
                if shares < cfg.lot_size:
                    fills["buy_capped_by_cash"] += 1
                    continue
                if shares < want:
                    fills["buy_capped_by_cash"] += 1
                gross = shares * ep
                fee = buy_cost(gross, cfg) + impact_cost(gross, amt.get(s, 0), cfg)
                cash -= gross + fee
                fees_total += fee
                turnover_value += gross
                old_sh = positions.get(s, 0)
                old_cost = cost_basis.get(s, 0.0) * old_sh
                positions[s] = old_sh + shares
                cost_basis[s] = (old_cost + gross) / positions[s]
                trades.append({"date": d.strftime("%Y-%m-%d"), "symbol": s, "side": "buy",
                               "shares": round(float(shares), 2), "price": round(ep, 3),
                               "amount": round(gross, 2), "fee": round(fee, 2)})

            # 只在信号日调仓，且只补没做完的部分：
            # 信号日一次做不完（涨跌停/停牌/现金不足）→ 明天接着试；
            # 做完了就不再动。以前是"只要 last_target 存在就每天对齐权重"，
            # 于是月度策略被偷换成"每月定目标 + 每天再平衡"，换手虚增十几倍，
            # 也让"买入持有"这种策略无法表达。
            need_rebalance = any(
                fills[k] != before_fills.get(k, 0)
                for k in ("sell_blocked_suspended", "sell_blocked_limit_down",
                          "buy_blocked_suspended", "buy_blocked_limit_up", "buy_capped_by_cash")
            )

        # ---------- 断行情的持仓：冻结在最后一个价格上等于假装它没跌 ----------
        for s in list(positions.keys()):
            p = cc.get(s)
            if p is None or not pd.notna(p):
                missing_days[s] = missing_days.get(s, 0) + 1
                lv = last_valid.get(s)
                ends_here = lv is None or d > lv
                if missing_days[s] >= cfg.delist_days and ends_here:
                    sh = positions.pop(s)
                    cost_basis.pop(s, None)
                    px = float(last_px.get(s, 0.0))
                    gross = sh * px
                    fee = sell_cost(gross, cfg)
                    cash += gross - fee
                    fees_total += fee
                    turnover_value += gross
                    fills["delisted_liquidations"] += 1
                    delisted_value += gross
                    missing_days.pop(s, None)
                    trades.append({"date": d.strftime("%Y-%m-%d"), "symbol": s, "side": "sell",
                                   "shares": round(float(sh), 2), "price": round(px, 3),
                                   "amount": round(gross, 2), "fee": round(fee, 2),
                                   "note": "退市/断行情清算（按最后有效价）"})
            else:
                missing_days[s] = 0
                last_px[s] = float(p)

        # ---------- 收盘估值 ----------
        equity = cash
        for s, sh in positions.items():
            p = mc.get(s)
            if p is not None and pd.notna(p):
                equity += sh * float(p)
        timeline.append({"date": d.strftime("%Y-%m-%d"), "equity": round(equity, 2),
                         "cash": round(cash, 2), "positions": len(positions)})

    # ---------- 绩效 ----------
    eq = pd.Series([t["equity"] for t in timeline], index=pd.to_datetime([t["date"] for t in timeline]))
    bench = _benchmark_curve(close_adj, eq.index, cfg.initial_cash, benchmark,
                             index_close=benchmark_index_close)
    metrics = compute_metrics(eq, bench, turnover_value, len(trades), fees_total, cfg)
    metrics["fill_quality"] = _fill_quality(fills, close_px, mark_close, len(calendar))
    metrics["benchmark_mode"] = benchmark
    # 同口径基准：不管用户选了哪个基准，都再算一条"同池等权买入持有"。
    # 等权组合去比市值加权指数，2019–2026 天然多出约 12pp/年，那是口径差不是 alpha
    # （实测见 docs/12 + scripts/bias_ceiling.py）。所以两个超额都要给。
    _bench_ew = _benchmark_curve(close_adj, eq.index, cfg.initial_cash, "ew_bh")
    _m_ew = compute_metrics(eq, _bench_ew, turnover_value, len(trades), fees_total, cfg)
    metrics["benchmark_ew_cagr"] = _m_ew.get("benchmark_cagr")
    metrics["excess_cagr_vs_ew"] = _m_ew.get("excess_cagr")
    metrics["rule_notes"] = {"st_price_limit": "主板 ST 按 5% 涨跌停（按名称历史 PIT 判定）",
                             "st_cell_days": st_days}
    metrics.setdefault("engine", "loop")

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
        # 基准的分年基期必须和策略一致：都用"上年末净值"。
        # 原来用年内首日收盘，漏掉了"上年末 → 年内首日"这一天，
        # 逐年对比时基准侧永远少一段涨跌。
        prev_bench = bench[bench.index.year < y]
        b_base = float(prev_bench.iloc[-1]) if len(prev_bench) else cfg.initial_cash
        yearly.append({"year": int(y), "ret": round(float(g.iloc[-1] / base - 1), 4),
                       "benchmark": round(float(by.iloc[-1] / b_base - 1), 4) if len(by) else 0.0,
                       "maxdd": round(float(dd), 4)})

    last = timeline[-1]
    last_row = mark_close.iloc[-1]
    pos_rows = []
    for s, sh in positions.items():
        px = last_row.get(s)
        px = float(px) if px is not None and pd.notna(px) else 0.0
        pos_rows.append({"symbol": s, "shares": round(float(sh), 2), "price": round(px, 2),
                         "value": round(sh * px, 2),
                         "weight": round(sh * px / last["equity"], 4) if last["equity"] else 0})

    return BacktestResult(
        metrics=metrics, timeline=timeline_out, yearly=yearly, monthly=monthly,
        trades=trades[-3000:], positions=sorted(pos_rows, key=lambda x: -x["value"]),
        stats={"trade_count": len(trades), "fees": round(fees_total, 2),
               "turnover_value": round(turnover_value, 2),
               "start": start, "end": end, "symbols": len(symbols),
               "forced_exits": forced_exits,
               "delisted_liquidations": fills["delisted_liquidations"],
               "delisted_value": round(delisted_value, 2),
               "div_adjustments": div_events},
    )
