"""20 日动量轮动（截面选股）"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        mom = px.pct_change(int(ctx.params["lookback"]), fill_method=None)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        score = mom.loc[mom.index.intersection(dates)]
        return score.rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
