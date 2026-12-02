"""应计质量：利润里有多少是真现金。

Sloan(1996) 的应计异象：应计利润（没收到现金的那部分利润）占比越高，
未来收益越差。原因不神秘——应计是会计估计，现金是事实，前者更容易被后来修正。

实现上有一个坑必须处理：eps 和每股经营现金流都是**报告期内累计值**，
Q1 只有三个月、年报有十二个月，直接跨公司比大小会把"披露进度"当成"盈利质量"。
这里用两个同期流量相除，报告期长度在分子分母上抵消：

    accrual = (eps − ocf_ps) / (|eps| + |ocf_ps| + 0.01)

结果落在 [−1, 1]，跨公司、跨报告期可比。越低（越负）说明利润越有现金支撑。
分母里的 0.01 只是防除零，对正常量级没有影响。

与 value_quality 的分工：那个买"便宜的好公司"（PB 低 + ROE 高），
这个买"利润是真的"——不看估值，只看盈利的现金含量，两者可以同时成立。
"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        eps = ctx.data["fund_eps"]
        ocf = ctx.data["fund_ocf_ps"]
        min_eps = float(ctx.params.get("min_eps") or 0.0)

        acc = (eps - ocf) / (eps.abs() + ocf.abs() + 0.01)
        # 亏损股的应计比没有解释力（分母符号会翻转含义），默认排除
        live = eps.notna() & ocf.notna() & (eps > min_eps)

        score = acc.where(live)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        # 应计越低越好：升序排名取前 top_n
        return score.loc[idx].rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
