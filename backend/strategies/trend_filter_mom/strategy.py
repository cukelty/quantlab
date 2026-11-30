"""趋势过滤动量（横截面选股 + 时序择时）。

两层：
1. 时序层：池子等权净值在长期均线上方才允许持仓（用池子自己当"大盘"代理，不需要外部指数）；
2. 截面层：允许持仓时，买动量最强的 top_n。
择时不保证提高收益，但通常能显著压低回撤 —— 而回撤才决定这条路能不能走完。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        # 池子等权净值：每天等权持有全池的累计收益，作为"这个池子的大盘"
        pool = (1 + px.pct_change(fill_method=None).mean(axis=1).fillna(0)).cumprod()
        ma = pool.rolling(int(ctx.params["ma_window"]), min_periods=10).mean()
        regime = (pool > ma)

        mom = px.pct_change(int(ctx.params["lookback"]), fill_method=None)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = mom.index.intersection(dates)
        picked = mom.loc[idx].rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
        # 择时关闭时整列置 False（=空仓），而不是整列不出现
        gate = regime.reindex(idx).fillna(False)
        return picked.mul(gate, axis=0).astype(bool)
