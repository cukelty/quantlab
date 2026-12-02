"""异常换手（关注度冲击，反向）：成交量相对自身常态突然放大者后续跑输。

与 mom_lowturn 的区别：那个用换手「水平」辅助动量选股；这里衡量的是
volume / mean(volume, lookback) 相对自身历史常态的突变。放量往往对应消息
冲击或散户扎堆关注，情绪退潮后股价回落，因此比值越高越差，反向打分。

基准均值用 t 日之前 lookback 日的成交量（shift(1)），今天的量不进自己的基准，
避免比值被当天放量抬高后又自我参照。前视约束：全部统计量只用到 t 日及以前。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        vol = ctx.data["volume"]
        amt = ctx.data["amount"]
        n = int(ctx.params["lookback"])
        floor = float(ctx.params.get("min_amount") or 0.0)

        base = vol.rolling(n, min_periods=max(10, n // 2)).mean().shift(1)
        shock = vol / base.replace(0, pd.NA)
        score = -shock  # 放量越极端越差

        if floor > 0:
            liq = amt.rolling(n, min_periods=max(10, n // 2)).mean()
            score = score.where(liq >= floor)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        return score.loc[idx].rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
