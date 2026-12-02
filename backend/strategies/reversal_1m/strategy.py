"""一月反转：跌得多的，下个月更容易反弹。

这个策略存在的理由不是"另一个赚钱的办法"，而是**负相关**。
策略库里已经有七个动量/趋势的变体，它们在同一个风险因子上下注，
一起回撤的时候没有任何东西能顶住。反转提供的是另一种时间结构：
它买的正是动量刚刚卖掉的东西。

两个必须写清的取舍：

1. 流动性。A 股的短期反转很大一部分活在小市值、低流动性的票里，
   而那种收益不可交易。所以默认加 3000 万的日均成交额下限。
   想知道原始效应有多强，把 min_amount 设成 0 再跑一遍——
   两个结果的差，就是这个异象里"你吃不到"的那部分。

2. 与 rsi_reversal 的区别。那个是技术指标（RSI 超卖），
   这个是纯粹的区间收益排序。指标会引入额外的窗口平滑，
   在检验"反转本身有没有效"这件事上反而是噪声。要证伪就用这个干净的版本。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        amt = ctx.data["amount"]
        n = int(ctx.params["lookback"])
        floor = float(ctx.params.get("min_amount") or 0.0)

        ret = px.pct_change(n, fill_method=None)
        score = -ret                                    # 跌得越多，分数越高

        if floor > 0:
            liq = amt.rolling(n, min_periods=max(5, n // 2)).mean()
            score = score.where(liq >= floor)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        return score.loc[idx].rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
