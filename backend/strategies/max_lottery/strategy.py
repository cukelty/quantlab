"""MAX 彩票偏好（反向）：过去 N 日单日最大涨幅越低越好。

Bali, Cakici & Whitelaw (2011) 的 MAX 效应：近期出现过极端单日暴涨的股票
带有彩票属性，被偏好赌博的资金追逐推高价格，后续收益反而更差。本策略取
过去 lookback 日日收益的最大值 MAX，反向打分：MAX 越低得分越高，调仓日取前 top_n。

与库内动量类的区别：动量看区间平均涨幅，MAX 看右尾单日极端值；
一只票区间平均没涨过、但某一天涨停，MAX 会把它识别出来，两者信息源不同。

前视约束：rolling 只用到 t 日及以前；停牌/样本不足的格子为 NaN，自动落榜。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        amt = ctx.data["amount"]
        n = int(ctx.params["lookback"])
        floor = float(ctx.params.get("min_amount") or 0.0)

        ret = px.pct_change(fill_method=None)
        max_ret = ret.rolling(n, min_periods=max(5, n // 2)).max()
        score = -max_ret  # MAX 越低越好：负号后分数越高

        if floor > 0:
            liq = amt.rolling(n, min_periods=max(5, n // 2)).mean()
            score = score.where(liq >= floor)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        return score.loc[idx].rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
