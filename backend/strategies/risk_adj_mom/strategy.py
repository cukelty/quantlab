"""风险调整动量（动量 / 波动率）。

纯动量只看涨幅，会把"又急又抖"的票排在前面；加上波动率做分母以后，
同样的涨幅下越稳的票得分越高 —— 这是 A 股里比较实用的一种改良。
"""
import numpy as np
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        ret = px.pct_change(fill_method=None)
        mom = px.pct_change(int(ctx.params["lookback"]), fill_method=None)
        vol = ret.rolling(int(ctx.params["vol_window"]), min_periods=20).std()

        score = mom / vol.replace(0, np.nan) * np.sqrt(252)
        floor = float(ctx.params.get("min_mom") or 0.0)
        ok = mom > floor

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        s = score.loc[idx].where(ok.loc[idx])
        return s.rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
