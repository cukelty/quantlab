"""PIT 质量+成长：ROE 与利润增速双排序"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        roe = ctx.data["fund_roe"]
        yoy = ctx.data["fund_profit_yoy"]

        # 财务面板已按公告日 ffilled：每一格都只含"那天已经公布"的数字。
        # 没财报的格子是 NaN，不猜不填，直接排除。
        ok = roe.notna() & yoy.notna() & (roe >= float(ctx.params["min_roe"]))
        score = roe.rank(axis=1, ascending=False) + yoy.rank(axis=1, ascending=False)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = score.loc[score.index.intersection(dates)]
        m = ok.loc[ok.index.intersection(dates)]
        s = s.where(m)
        return s.rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
