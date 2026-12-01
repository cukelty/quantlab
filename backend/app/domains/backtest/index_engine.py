"""单指数回测：按目标仓位 × 指数日收益算净值，不做撮合。

为什么不复用 `engine.run_backtest`：个股引擎要处理整手（100 股）、最小交易额 1000、
涨跌停、停牌、成交量占比限制。指数没有这些概念——沪深300 点位 4000 多，
"一手 100 股"就是 40 万，100 万本金只够三手，仓位会被切得完全碎掉。
所以单独一条路径，不碰个股引擎，也不进 ENGINE_VERSION 体系。

净值公式（T 日收盘出信号，T+1 生效）：

    fee_T    = equity_{T-1} × |w_{T-1} − w_{T-2}| × cost_rate
    equity_T = (equity_{T-1} − fee_T) × (1 + w_{T-1} × r_T)

`w` 支持 0~1 连续仓位，不只是开关——净值公式天然支持，
而"个股做 0.3 仓要多麻烦"正好是指数回测的独特优势。

**口径**：这里用的是价格指数，不含分红。全收益口径要在报告层按股息率估算补。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.domains.backtest.context import Context
from app.domains.backtest.metrics import compute_metrics
from app.domains.backtest.rules import CostConfig
from app.domains.market import index_sync

ENGINE = "index"
DEFAULT_COST_RATE = 0.0008  # 单边万八，含佣金+滑点；指数无印花税
MIN_POINTS = 30


def load_index_panel(code: str, start: str, end: str, params: dict) -> dict:
    """加载指数日线并组装成策略能用的 panel/ctx。

    单独抽出来，是为了让服务层能把 panel 丢进隔离子进程算信号，
    再拿 weights 回来，避免"加载两次、两个 ctx 不一致"。
    """
    code = code.strip().lstrip(".")
    meta = index_sync.meta_of(code)
    df = index_sync.index_frame(code)
    if df.empty:
        raise ValueError(f"指数 {code}（{meta['name']}）尚未同步，请先同步指数日线")

    earliest = meta.get("earliest")
    if earliest and pd.Timestamp(start) < pd.Timestamp(earliest + "-01"):
        raise ValueError(
            f"{meta['name']}（{code}）的数据从 {earliest} 起，回测起点 {start} 太早。"
            f"实际可用起点：{df.index.min().date()}")

    px = df["close"].astype(float)
    px = px.loc[(px.index >= pd.Timestamp(start)) & (px.index <= pd.Timestamp(end))]
    if len(px) < MIN_POINTS:
        raise ValueError(
            f"{meta['name']} 在 {start} ~ {end} 只有 {len(px)} 个交易日，少于 {MIN_POINTS}，无法回测。"
            f"实际可用区间：{df.index.min().date()} ~ {df.index.max().date()}")

    dates = px.index
    panel = {
        "open": px.to_frame(code), "high": px.to_frame(code), "low": px.to_frame(code),
        "close": px.to_frame(code), "close_adj": px.to_frame(code),
        "volume": px.to_frame(code) * 0.0, "amount": px.to_frame(code) * 0.0,
    }
    ctx = Context(params=params or {}, data=panel, calendar=dates, start=start, end=end,
                  meta={"index": code, "name": meta["name"], "mode": ENGINE})
    return {"code": code, "meta": meta, "px": px, "panel": panel, "ctx": ctx, "dates": dates}


def _to_weights(sig, dates: pd.DatetimeIndex, code: str) -> pd.Series:
    """把策略返回值统一成 0~1 的目标仓位序列。"""
    if isinstance(sig, pd.DataFrame):
        if code in sig.columns:
            s = sig[code]
        elif sig.shape[1] == 1:
            s = sig.iloc[:, 0]
        else:
            raise ValueError(f"指数回测的策略只能返回单列仓位，实际 {sig.shape[1]} 列")
    elif isinstance(sig, pd.Series):
        s = sig
    else:
        raise TypeError(f"策略必须返回 Series/DataFrame，实际 {type(sig).__name__}")

    s = s.copy()
    if s.dtype == bool:
        s = s.astype(float)
    s = pd.to_numeric(s, errors="coerce").fillna(0.0)
    if len(s) and float(s.max()) > 1.0000001:
        raise ValueError(
            f"仓位必须在 0~1 之间（收到最大值 {float(s.max()):.2f}）。"
            "0.5 表示半仓；不要用 50 表示 50%，也不支持杠杆。")
    return s.clip(0.0, 1.0).loc[s.index.intersection(dates)]


def _yearly(eq: pd.Series, bench: pd.Series, initial_cash: float) -> list[dict]:
    out = []
    for y, g in eq.groupby(eq.index.year):
        prev = eq[eq.index.year < y]
        base = float(prev.iloc[-1]) if len(prev) else initial_cash
        dd = float((g / g.cummax() - 1).min())
        by = bench[bench.index.year == y]
        out.append({
            "year": int(y),
            "ret": round(float(g.iloc[-1] / base - 1), 4),
            "benchmark": round(float(by.iloc[-1] / by.iloc[0] - 1), 4) if len(by) > 1 else 0.0,
            "maxdd": round(dd, 4),
        })
    return out


def run_index_backtest(
    code: str,
    params: dict,
    start: str,
    end: str,
    weights=None,
    strategy=None,
    prepared: dict | None = None,
    cfg: CostConfig | None = None,
    cost_rate: float = DEFAULT_COST_RATE,
    should_stop=None,
) -> dict:
    """跑一次单指数回测。

    `weights` 优先：服务层在隔离子进程里算好信号后传进来；
    也可以直接给 `strategy` 让它在这里调 generate（脚本里方便）。
    """
    from app.domains.backtest.engine import Cancelled

    cfg = cfg or CostConfig()
    data = prepared or load_index_panel(code, start, end, params)
    code = data["code"]
    meta = data["meta"]
    px = data["px"]
    dates = data["dates"]

    if weights is None:
        if strategy is None:
            raise ValueError("必须给 weights 或 strategy 之一")
        weights = strategy.generate(data["ctx"])
    w_sig = _to_weights(weights, dates, code)
    # 展开到每个交易日：调仓日给目标仓位，其余日子沿用上一次的
    w_daily = w_sig.reindex(dates).ffill().fillna(0.0).clip(0.0, 1.0)

    initial = float(cfg.initial_cash)
    equity = initial
    prev_w = 0.0
    fees_total = 0.0
    turnover_value = 0.0
    trades: list[dict] = []
    timeline: list[dict] = [{"date": dates[0].strftime("%Y-%m-%d"), "equity": round(equity, 2),
                             "cash": round(equity, 2), "positions": 0, "weight": 0.0}]

    for i in range(1, len(dates)):
        if should_stop is not None and i % 250 == 0 and should_stop():
            raise Cancelled()

        w_now = float(w_daily.iloc[i - 1])           # T-1 收盘确定的目标仓位
        dw = abs(w_now - prev_w)
        fee = equity * dw * cost_rate
        r = float(px.iloc[i] / px.iloc[i - 1] - 1.0)

        if dw > 1e-9:
            gross = equity * dw
            turnover_value += gross
            fees_total += fee
            price = float(px.iloc[i - 1])
            trades.append({
                "date": dates[i].strftime("%Y-%m-%d"), "symbol": code,
                "side": "buy" if w_now > prev_w else "sell",
                "shares": round(gross / price, 2) if price > 0 else 0.0,
                "price": round(price, 3), "amount": round(gross, 2), "fee": round(fee, 2),
                "note": f"目标仓位 {prev_w:.0%} → {w_now:.0%}",
            })

        equity = (equity - fee) * (1.0 + w_now * r)
        prev_w = w_now
        timeline.append({
            "date": dates[i].strftime("%Y-%m-%d"), "equity": round(equity, 2),
            "cash": round(equity * (1.0 - w_now), 2),
            "positions": 1 if w_now > 0 else 0, "weight": round(w_now, 4),
        })

    eq = pd.Series([t["equity"] for t in timeline],
                   index=pd.to_datetime([t["date"] for t in timeline]))
    bench = (px / float(px.iloc[0]) * initial).reindex(eq.index).ffill()

    metrics = compute_metrics(eq, bench, turnover_value, len(trades), fees_total, cfg)
    metrics["engine"] = ENGINE
    metrics["benchmark_mode"] = f"index:{code}"
    # 指数模式没有"同池等权"这回事：池里只有它自己，多算一个只会得到同一个数。
    metrics["benchmark_ew_cagr"] = None
    metrics["excess_cagr_vs_ew"] = None
    metrics["price_index_only"] = True
    metrics["currency"] = "USD" if meta.get("market") == "us" else "CNY"
    metrics["rule_notes"] = {
        "mode": "指数净值模拟：按目标仓位×指数日收益，不撮合",
        "no_auction": "不含涨跌停/整手/停牌/成交量限制（指数本身没有这些概念）",
        "cost": f"换仓费按 |Δ仓位| × 净值 × {cost_rate:.4%} 计",
        "dividend": "价格指数，不含分红；全收益口径需另加股息率",
    }

    timeline_out = []
    peak = -np.inf
    for t, e, b in zip(timeline, eq.values, bench.values):
        peak = max(peak, e)
        dd = e / peak - 1 if peak > 0 else 0
        timeline_out.append({**t, "benchmark": round(float(b), 2), "drawdown": round(float(dd), 4)})

    daily_ret = eq.pct_change().fillna(0)
    monthly = [{"year": int(y), "month": int(m), "ret": round(float((1 + r).prod() - 1), 4)}
               for (y, m), r in daily_ret.groupby([eq.index.year, eq.index.month])]

    last_eq = float(eq.iloc[-1])
    last_px = float(px.iloc[-1])
    pos_rows = []
    if prev_w > 0:
        shares = last_eq * prev_w / last_px if last_px > 0 else 0.0
        pos_rows.append({"symbol": code, "shares": round(shares, 2), "price": round(last_px, 2),
                         "value": round(last_eq * prev_w, 2), "weight": round(prev_w, 4)})

    return {
        "engine": ENGINE,
        "index": code,
        "index_name": meta["name"],
        "market": meta.get("market", "cn"),
        "currency": "USD" if meta.get("market") == "us" else "CNY",
        "metrics": metrics,
        "timeline": timeline_out,
        "yearly": _yearly(eq, bench, initial),
        "monthly": monthly,
        "trades": trades[-3000:],
        "positions": pos_rows,
        "stats": {
            "trade_count": len(trades), "fees": round(fees_total, 2),
            "turnover_value": round(turnover_value, 2),
            "start": start, "end": end, "symbols": 1,
            "forced_exits": 0, "delisted_liquidations": 0, "delisted_value": 0.0,
            "div_adjustments": 0, "cost_rate": cost_rate,
            "days": int(len(eq)), "avg_weight": round(float(w_daily.mean()), 4),
        },
    }
