"""财务因子构造的口径测试。

真实数据里"TTM 对不对"没法直接断言，但可以用人造的累计序列验证公式——
这是最容易错的一步（累计当单季用，Q3 会变成三倍）。
"""
import numpy as np
import pandas as pd

from scripts.build_fundamental_signals import add_ttm


def _row(sym: str, period: str, profit: float, bps: float = 10.0) -> dict:
    return {"symbol": sym, "report_period": period, "profit": profit, "bps": bps}


def test_ttm_from_cumulative_is_rolling_four_quarters():
    # 单季利润：Q1=1, Q2=2, Q3=3, Q4=4（单位：亿）
    # 累计就是 1, 3, 6, 10
    rows = [
        _row("000001", "20190331", 1.0), _row("000001", "20190630", 3.0),
        _row("000001", "20190930", 6.0), _row("000001", "20191231", 10.0),
        _row("000001", "20200331", 2.0), _row("000001", "20200630", 5.0),
    ]
    d = add_ttm(pd.DataFrame(rows))
    got = d.set_index("report_period")["profit_ttm"]
    assert got["20191231"] == 10.0                       # 年报本身就是 TTM
    assert got["20200331"] == 2.0 + 10.0 - 1.0           # 2 + 去年年报 − 去年同期 = 11
    assert got["20200630"] == 5.0 + 10.0 - 3.0           # 12


def test_ttm_is_nan_when_prior_year_missing():
    # 只有当年数据时，TTM 不能凭空猜出来
    rows = [_row("000002", "20200331", 2.0), _row("000002", "20200630", 5.0)]
    d = add_ttm(pd.DataFrame(rows))
    assert d["profit_ttm"].isna().all()


def test_growth_uses_four_quarters_back():
    rows = []
    for y, base in ((2019, 1.0), (2020, 2.0)):
        for md, cum in (("0331", 1), ("0630", 3), ("0930", 6), ("1231", 10)):
            rows.append(_row("000003", f"{y}{md}", base * cum))
    d = add_ttm(pd.DataFrame(rows)).sort_values("report_period")
    g = (d["profit_ttm"] / d["profit_ttm_prev4"] - 1).dropna()
    # 2020 各期 TTM 正好是 2019 同期的两倍 → 增速 100%
    assert np.allclose(g.to_numpy(), 1.0)
