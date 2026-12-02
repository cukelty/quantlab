"""盈利加速：增速在改善的公司。

后视镜里最容易犯的错，是拿"增速高"当"增速在变好"。两者不是一回事：
一个 30% 增速但从 60% 掉下来的公司，景气是在往下走的。
这里用的是**二阶变化**——本季净利润同比 减去 上一季净利润同比。

实现上有一个必须绕开的陷阱：财务面板是按日展开的，一次季报公布后
同一个值会连续几十上百天不变。直接 `shift(1)` 拿到的是"昨天的值"，
和今天一模一样，加速度恒为 0。必须先按"值发生变化的点"切段，
再取上一段的数值，才真的是"上一期财报"。

单季同比 vs 累计同比：免费源给的是累计口径，所以这里的"加速"
是累计同比的二阶差分，会混入基期效应。它比单季口径脏，
但对"景气在改善还是恶化"这个方向判断仍然是有效的——
如果连这个方向都测不出来，说明这个信号在 A 股不值得做。
"""
import pandas as pd


def _prev_published(df: pd.DataFrame) -> pd.DataFrame:
    """每个交易日对应的"上一次公布"的数值（不是昨天的值）。"""
    out = {}
    for col in df.columns:
        s = df[col]
        grp = s.ne(s.shift()).cumsum()      # 值不变的日子归为同一段
        runs = s.groupby(grp).first()       # 每段的取值
        out[col] = grp.map(runs.shift(1))   # 映射回"上一段"的取值
    return pd.DataFrame(out, index=df.index)


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        yoy = ctx.data["fund_profit_yoy"]
        rev = ctx.data["fund_revenue_yoy"]

        accel = yoy - _prev_published(yoy)
        floor = float(ctx.params.get("min_revenue_yoy") or 0.0)
        # 营收同向确认：利润加速但营收缩水，通常是费用或一次性损益，不是景气
        live = accel.notna() & rev.notna() & (rev > floor)

        score = accel.where(live)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        return score.loc[idx].rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
