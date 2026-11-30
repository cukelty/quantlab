"""双均线趋势（时序 + 等权）"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        fast = px.rolling(int(ctx.params["fast"])).mean()
        slow = px.rolling(int(ctx.params["slow"])).mean()
        ok = (fast > slow) & (px > slow)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        return ok.loc[ok.index.intersection(dates)]
