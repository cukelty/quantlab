"""RSI 超卖反转"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        n = int(ctx.params["window"])
        delta = px.diff()
        up = delta.clip(lower=0).rolling(n).mean()
        down = (-delta.clip(upper=0)).rolling(n).mean()
        rs = up / down.replace(0, pd.NA)
        rsi = 100 - 100 / (1 + rs)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = rsi.loc[rsi.index.intersection(dates)]
        return s.rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
