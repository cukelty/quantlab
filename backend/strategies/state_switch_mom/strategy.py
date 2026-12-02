"""状态切换动量：牛市持有动量前 N，熊市空仓，均线附近不动。

为什么要有缓冲：200 日均线附近指数会反复穿越。没有缓冲时，一次假突破
就是一次满仓→空仓→满仓，双边换手 20 只票；缓冲带（默认 ±3%）的作用是
把"擦着均线来回"的那些天全部忽略掉，只在真正离开带子时才动作。

为什么信号是"稀疏"的：只在状态翻转日返回一行。引擎的语义是
"没有信号的日期不调仓"，所以这里返回 3 行还是 300 行，
持仓在两次翻转之间都不会被拉回目标权重。

口径提醒：空仓期间收益是 0，不是无风险利率。归因时 rf 会扣掉 1.8%/年，
所以"躲开下跌"不会被算成 alpha，但净值曲线本身会低估空仓期的机会成本。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        idx = ctx.index_close()
        if idx is None or not len(idx):
            raise ValueError(
                "本策略需要沪深300 指数日线，但引擎没有注入。"
                "检查 meta.json 的 index 声明，以及【数据中心 → 指数日线】是否已同步"
            )

        p = ctx.params
        lookback = int(p.get("lookback", 20))
        top_n = int(p.get("top_n", 10))
        ma_w = int(p.get("ma_window", 200))
        buf = float(p.get("buffer", 0.03))
        pick = str(p.get("pick", "momentum"))
        always_on = bool(p.get("always_on", False))

        cal = ctx.calendar

        # 指数按自己的日历算，再对齐到回测日历。先 union 再 ffill：
        # 直接用 reindex 会把指数缺失日变成 NaN，滚动均值跟着断。
        idx = idx.sort_index()
        idx = idx.reindex(idx.index.union(cal)).ffill().reindex(cal)

        ma = idx.rolling(ma_w, min_periods=ma_w).mean()
        above = idx > ma * (1.0 + buf)
        below = idx < ma * (1.0 - buf)

        # 0 = 空仓，1 = 持仓。缓冲带内为 NaN，由 ffill 保持上一次的状态。
        raw = pd.Series(np.nan, index=idx.index, dtype=float)
        raw[above] = 1.0
        raw[below] = 0.0
        # 还没有任何有效状态时（回测第一天），用不带缓冲的裸判断兜底，
        # 否则策略会一直空仓到第一次真正穿越。
        seed = (idx > ma).astype(float).where(ma.notna())
        state = raw.ffill().fillna(seed)

        prev = state.shift(1)
        flip = state.ne(prev) & state.notna() & prev.notna()

        # fill_method=None：停牌缺口就该是 NaN，不能前向填充。
        # 默认的 pad 会把"跨停牌的价格变化"抹成 0，和库里其它策略口径不一致。
        mom = px.pct_change(lookback, fill_method=None)
        # 起点：状态和动量都第一次可用的那天。早于它的日子没法判断，
        # 也不能假装"空仓"——那是把预热期算成了策略决策。
        ready = state.notna() & mom.notna().any(axis=1)
        if not ready.any():
            raise ValueError(f"区间内没有任何一天同时具备 {ma_w} 日均线与 {lookback} 日动量数据")
        start_day = ready[ready].index[0]

        days = cal[cal >= start_day]
        if always_on:
            # 对照组：强制常开，按月度滚动调仓 —— 这就是"纯选股"，
            # 用来把择时的贡献从总收益里剥出来。
            state = pd.Series(1.0, index=idx.index)
            signal_days = list(ctx.rebalance_dates("monthly").intersection(days))
            if not signal_days:
                raise ValueError("常开模式下区间内没有月度调仓日")
        else:
            flips = [d for d in days[1:] if bool(flip.reindex([d]).fillna(False).iloc[0])]
            signal_days = [days[0]] + flips

        rows: dict[pd.Timestamp, pd.Series] = {}
        for d in signal_days:
            s = float(state.loc[d]) if pd.notna(state.loc[d]) else 0.0
            if s >= 0.5:
                row = pd.Series(False, index=px.columns)
                if pick == "all":
                    # 对照组的另一头：不做选股，上行期全池等权。
                    row[:] = True
                else:
                    m = mom.loc[d].dropna()
                    if len(m):
                        row[m.nlargest(min(top_n, len(m))).index] = True
                rows[d] = row
            else:
                rows[d] = pd.Series(False, index=px.columns)

        if not rows:
            raise ValueError("策略没有产生任何调仓信号")

        out = pd.DataFrame(rows).T.reindex(columns=px.columns).fillna(False)
        out.index = pd.to_datetime(out.index)
        return out
