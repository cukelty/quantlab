"""等权买入持有（基准策略）"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        return pd.DataFrame(True, index=ctx.calendar, columns=px.columns)
