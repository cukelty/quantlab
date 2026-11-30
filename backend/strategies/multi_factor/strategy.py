"""三因子打分（动量 + 反转 + 低波）"""
import pandas as pd


def _z(df: pd.DataFrame) -> pd.DataFrame:
    mu = df.mean(axis=1)
    sd = df.std(axis=1).replace(0, pd.NA)
    return df.sub(mu, axis=0).div(sd, axis=0)


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        ret = px.pct_change(fill_method=None)
        mom = px.pct_change(60, fill_method=None)
        rev = -px.pct_change(5, fill_method=None)
        vol = ret.rolling(20).std()
        score = (_z(mom) * float(ctx.params["w_mom"])
                 + _z(rev) * float(ctx.params["w_rev"])
                 - _z(vol) * float(ctx.params["w_vol"]))
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = score.loc[score.index.intersection(dates)]
        return s.rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
