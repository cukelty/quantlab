"""低波动组合（截面选股）。

低波异象：波动最低的一批股票，长期风险调整后收益不输高波动组，回撤还更小。
和动量的差别在于它买的是"没人追捧但稳"的票，所以两者相关性低，
合在一起才有真正的分散价值 —— 这也是把它单独做成一个策略的原因。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        ret = px.pct_change(fill_method=None)
        n = int(ctx.params["window"])
        vol = ret.rolling(n, min_periods=int(ctx.params.get("min_days") or max(10, n // 2))).std()

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = vol.loc[vol.index.intersection(dates)]
        # 波动越低越好：升序排名取前 top_n；停牌/样本不足的 NaN 自动落榜
        return s.rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
