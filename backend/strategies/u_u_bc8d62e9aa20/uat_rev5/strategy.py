"""5 日反转（截面选股，B 角色 UAT 自建）。

买入过去 lookback 日跌得最多的 top_n 只，月度调仓；
可叠加 n 日日均成交额下限过滤低流动性小票。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        amt = ctx.data["amount"]
        n = int(ctx.params["lookback"])
        floor = float(ctx.params.get("min_amount") or 0.0)

        ret = px.pct_change(n, fill_method=None)
        score = -ret  # 跌得越多，分数越高

        if floor > 0:
            liq = amt.rolling(n, min_periods=max(5, n // 2)).mean()
            score = score.where(liq >= floor)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        return score.loc[idx].rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))

# 破坏性验证：仅加一行注释，确认代码指纹/版本变化
