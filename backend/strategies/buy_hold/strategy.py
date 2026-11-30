"""等权买入持有（基准策略）

只输出**首个交易日**一行的全选信号：引擎会把这一行当成目标权重，
之后不再产生新信号，就一直持有到期末（last_target 保持）。

以前的写法是每天返回全 True，等于「每日等权再平衡」——名字叫买入持有，
实际每年多换手 1.7 倍、多付 0.3% 成本，拿它当基准策略会自己先吃掉一段超额。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        first = ctx.calendar[:1]
        return pd.DataFrame(True, index=first, columns=px.columns)
