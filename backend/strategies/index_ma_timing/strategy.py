"""指数均线择时：收盘价在均线上方就满仓，否则空仓。

只做单指数择时，不做选股。参数只有一个窗口——刻意保持简单：
它同时充当"择时到底有没有用"的标尺，和极端年份（2008/2015/2018）的压力测试。
做成多参数就失去标尺的意义了。

返回 0~1 的仓位（这里只用 0/1），由 index_engine 按"T 日收盘定仓、T+1 生效"执行。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.Series:
        px = ctx.data["close_adj"]
        s = px.iloc[:, 0].astype(float)
        n = int(ctx.params["window"])
        ma = s.rolling(n, min_periods=n).mean()
        ok = (s > ma).astype(float)
        ok[ma.isna()] = 0.0
        dates = ctx.rebalance_dates(ctx.params.get("rebalance", "daily"))
        return ok.loc[ok.index.intersection(dates)]
