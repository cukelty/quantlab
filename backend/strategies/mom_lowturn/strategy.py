"""动量轮动 · 低换手版（缓冲带 + 可调频）

和 mom_20d 的差别只有一条：**跌出前 N 名不立刻卖，跌出前 N×(1+buffer) 才卖**。
动量策略的换手来自"排名在第 5 名上下晃"——名次在临界点附近来回，每调一次仓就买卖一次，
而这些交易对收益几乎没贡献，费用却是真的。

buffer=0 时与 mom_20d 完全等价（保留集条件退化成 rank<=top_n），可直接做 A/B 对照。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        lookback = int(ctx.params["lookback"])
        top_n = max(1, int(ctx.params["top_n"]))
        buffer = float(ctx.params.get("buffer", 0.0) or 0.0)
        cap = top_n * (1.0 + max(0.0, buffer))

        mom = px.pct_change(lookback, fill_method=None)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        days = mom.index.intersection(dates)

        hold: set[str] = set()
        rows: list[pd.Series] = []
        cols = px.columns
        for d in days:
            s = mom.loc[d].dropna()
            if s.empty:
                rows.append(pd.Series(False, index=cols))
                continue
            rank = s.rank(ascending=False, method="first")

            # 1) 现有持仓：只有跌出缓冲带才卖
            keep = {sym for sym in hold if sym in rank.index and rank[sym] <= cap}
            # 2) 空出的仓位，用当前排名最靠前的非持仓补上
            need = top_n - len(keep)
            if need > 0:
                cand = rank[(rank <= top_n) & (~rank.index.isin(keep))].sort_values()
                keep |= set(cand.index[:need])
            hold = keep
            rows.append(pd.Series({c: c in hold for c in cols}))

        if not rows:
            return pd.DataFrame(False, index=days[:0], columns=cols)
        return pd.DataFrame(rows, index=days, columns=cols)
