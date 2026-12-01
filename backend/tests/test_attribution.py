"""收益归因：财务可知日、因子构造、回归、判定。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domains.backtest import attribution as at
from app.domains.factor import fundamentals as fund


def test_known_date_uses_statutory_deadline():
    # 一季度 4-30、半年报 8-31、三季报 10-31、年报次年 4-30。
    # 用法定截止日而不是 announce_date，是因为库里那个字段在历史季度上系统性晚 12-16 个月。
    assert fund.known_date("2024-03-31") == pd.Timestamp("2024-04-30")
    assert fund.known_date("2024-06-30") == pd.Timestamp("2024-08-31")
    assert fund.known_date("2024-09-30") == pd.Timestamp("2024-10-31")
    assert fund.known_date("2024-12-31") == pd.Timestamp("2025-04-30")


def test_known_date_is_never_earlier_than_report_period():
    # 保守性：任何报告期的"可知日"都必须晚于报告期本身，否则就是前视。
    for rp in ("2019-03-31", "2021-09-30", "2026-12-31"):
        assert fund.known_date(rp) > pd.Timestamp(rp)


def test_shares_from_profit_over_eps():
    # 市值靠 profit/eps 反推股本（两者分母是同一股本），不做外部抓取。
    df = pd.DataFrame({
        "report_period": ["2024-09-30"] * 2,
        "symbol": ["600519", "600519"],
        "item": ["profit", "eps"],
        "value": [6.46e10, 51.53],
    })
    wide = df.pivot_table(index=["report_period", "symbol"], columns="item",
                          values="value", aggfunc="last").reset_index()
    shares = wide["profit"] / wide["eps"]
    assert 1.2e9 < float(shares.iloc[0]) < 1.3e9      # 茅台 12.5 亿股


def test_labels_split_into_three_groups():
    idx = [f"{i:06d}" for i in range(90)]
    s = pd.Series(np.arange(90.0), index=idx)
    lab = at._labels(s, n=3)
    assert lab.nunique() == 3
    assert lab.value_counts().max() - lab.value_counts().min() <= 2


def test_regress_recovers_known_betas():
    # 用合成因子造一个"真值已知"的策略，回归必须还原出来。
    rng = np.random.default_rng(7)
    n = 60
    idx = pd.date_range("2020-01-31", periods=n, freq="ME")
    f = pd.DataFrame({
        "date": idx,
        "mkt": rng.normal(0.01, 0.05, n),
        "smb": rng.normal(0.005, 0.03, n),
        "hml": rng.normal(0.0, 0.03, n),
        "mom": rng.normal(0.0, 0.03, n),
    })
    true = {"mkt": 1.0, "smb": 0.5, "hml": -0.2, "mom": 0.1}
    y = (0.002 + true["mkt"] * f["mkt"] + true["smb"] * f["smb"]
         + true["hml"] * f["hml"] + true["mom"] * f["mom"]
         + rng.normal(0, 0.005, n))
    r = pd.Series(y.to_numpy(), index=idx.to_period("M"))
    res = at.regress(r, f)
    assert res["applicable"]
    for k, v in true.items():
        assert abs(res["betas"][k] - v) < 0.06, k
    assert res["r2"] > 0.9


def test_regress_needs_enough_months():
    idx = pd.date_range("2024-01-31", periods=10, freq="ME")
    f = pd.DataFrame({"date": idx, "mkt": 0.01, "smb": 0.0, "hml": 0.0, "mom": 0.0})
    r = pd.Series(0.01, index=idx.to_period("M"))
    res = at.regress(r, f)
    assert not res["applicable"] and "少于" in res["reason"]


def test_no_excess_is_not_alpha():
    # 和同池等权打平（超额≈0）时，绝不能因为 α 的 t 值大就判"真 alpha"。
    rng = np.random.default_rng(3)
    n = 60
    idx = pd.date_range("2020-01-31", periods=n, freq="ME")
    f = pd.DataFrame({"date": idx, "mkt": rng.normal(0.01, 0.05, n),
                      "smb": rng.normal(0, 0.02, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    r = pd.Series((0.01 + 1.0 * f["mkt"]).to_numpy(), index=idx.to_period("M"))
    res = at.regress(r, f, excess_vs_ew=0.0001)
    assert res["verdict"] == "无超额可归因"


def test_verdict_size_beta_when_alpha_insignificant():
    rng = np.random.default_rng(11)
    n = 60
    idx = pd.date_range("2020-01-31", periods=n, freq="ME")
    f = pd.DataFrame({"date": idx, "mkt": rng.normal(0.01, 0.04, n),
                      "smb": rng.normal(0.01, 0.03, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    # 只吃 size beta、没有自己的 alpha
    r = pd.Series((0.8 * f["smb"] + rng.normal(0, 0.02, n)).to_numpy(), index=idx.to_period("M"))
    res = at.regress(r, f, excess_vs_ew=0.05)
    assert res["betas"]["smb"] > 0.5
    assert res["verdict"] in ("size beta 复刻", "分不清")


def test_contrib_sums_to_strategy_return():
    rng = np.random.default_rng(5)
    n = 48
    idx = pd.date_range("2021-01-31", periods=n, freq="ME")
    f = pd.DataFrame({"date": idx, "mkt": rng.normal(0.008, 0.04, n),
                      "smb": rng.normal(0.004, 0.025, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    r = pd.Series((0.01 + 0.9 * f["mkt"] + 0.3 * f["smb"]).to_numpy(), index=idx.to_period("M"))
    res = at.regress(r, f)
    total = sum(res["contrib_annual"].values())
    assert abs(total - float((1 + r.mean()) ** 12 - 1)) < 0.02


def test_index_runs_are_not_attributed():
    # 指数回测是择时，四因子模型不适用，必须显式说明而不是硬套。
    blk = at.attribution_block([], universe="idx:000300", excess_vs_ew=None, is_index=True)
    assert blk["applicable"] is False and "指数" in blk["reason"]


def test_monthly_returns_from_timeline():
    tl = [{"date": "2024-01-31", "equity": 100.0}, {"date": "2024-02-29", "equity": 110.0},
          {"date": "2024-03-29", "equity": 99.0}]
    r = at.monthly_returns(tl)
    assert len(r) == 2
    assert pytest.approx(float(r.iloc[0]), abs=1e-9) == 0.10
    assert pytest.approx(float(r.iloc[1]), abs=1e-9) == -0.10


def test_ew_monthly_is_equal_weight_normalized(monkeypatch):
    # 同池等权买入持有：每只股票归一到自己第一个有效价，再横截面平均。
    # 两只都翻倍时，等权曲线也翻倍；一只翻倍一只不动时，只有 +50%。
    from app.domains.market import storage

    idx = pd.date_range("2024-01-31", periods=3, freq="ME")
    px = pd.DataFrame({"A": [10.0, 20.0, 40.0], "B": [20.0, 40.0, 80.0]}, index=idx)
    monkeypatch.setattr(storage, "load_panel",
                        lambda *a, **k: {"close": px, "adj_factor": px * 0 + 1.0})
    r = at.ew_monthly(["A", "B"], "2024-01-01", "2024-03-31")
    assert len(r) == 2
    assert float(r.iloc[0]) == pytest.approx(1.0)     # 双双翻倍
    assert float(r.iloc[1]) == pytest.approx(1.0)


def test_ew_monthly_handles_single_stock(monkeypatch):
    from app.domains.market import storage

    idx = pd.date_range("2024-01-31", periods=3, freq="ME")
    px = pd.DataFrame({"A": [10.0, 20.0, 5.0]}, index=idx)
    monkeypatch.setattr(storage, "load_panel",
                        lambda *a, **k: {"close": px, "adj_factor": px * 0 + 1.0})
    r = at.ew_monthly(["A"], "2024-01-01", "2024-03-31")
    assert float(r.iloc[1]) == pytest.approx(-0.75)   # 20 -> 5


def test_excess_regression_does_not_deduct_rf_twice():
    # 相对超额 = 策略 - 同池等权，两边都含 rf，相减已抵消。
    # 如果代码里再减一次 1.8%，α 会系统性偏低。
    rng = np.random.default_rng(9)
    n = 60
    idx = pd.date_range("2020-01-31", periods=n, freq="ME").to_period("M")
    f = pd.DataFrame({"date": idx.to_timestamp("M"), "mkt": rng.normal(0.01, 0.04, n),
                      "smb": rng.normal(0, 0.02, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    bench = pd.Series(rng.normal(0.005, 0.01, n), index=idx)
    r = pd.Series((bench + 0.004).to_numpy(), index=idx)   # 每月稳定跑赢 0.4%
    res = at.regress(r, f, bench_returns=bench)
    # 0.4%/月 ≈ 4.9%/年，不该被 rf 拉低到 3% 以下
    assert res["alpha_excess_annual"] == pytest.approx(0.049, abs=0.006)
    assert res["verdict_vs_ew"] in ("同池超额里仍有 alpha", "同池超额也分不清")


def test_relative_alpha_absent_without_bench():
    rng = np.random.default_rng(13)
    n = 48
    idx = pd.date_range("2021-01-31", periods=n, freq="ME")
    f = pd.DataFrame({"date": idx, "mkt": rng.normal(0.01, 0.04, n),
                      "smb": rng.normal(0, 0.02, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    r = pd.Series(rng.normal(0.01, 0.04, n), index=idx.to_period("M"))
    res = at.regress(r, f)
    assert "alpha_excess_annual" not in res


def test_mde_matches_two_standard_errors():
    # 检出下限必须能从已有的 α 和 t 反推出来：se = α/t，MDE = 2·se·12。
    # 这条守住"卡片上的检出下限不是另算一套数"。
    rng = np.random.default_rng(21)
    n = 72
    idx = pd.date_range("2019-01-31", periods=n, freq="ME").to_period("M")
    f = pd.DataFrame({"date": idx.to_timestamp("M"), "mkt": rng.normal(0.01, 0.04, n),
                      "smb": rng.normal(0, 0.02, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    r = pd.Series(rng.normal(0.012, 0.05, n), index=idx)
    res = at.regress(r, f)
    se_m = res["alpha_monthly"] / res["alpha_t"]
    assert res["alpha_mde"] == pytest.approx((1 + se_m * 2) ** 12 - 1, rel=1e-3)


def test_excess_mde_present_and_positive():
    # 相对 α 的检出下限必须一并产出，否则卡片上只有 t 值、看不出"测不出来"。
    rng = np.random.default_rng(22)
    n = 60
    idx = pd.date_range("2020-01-31", periods=n, freq="ME").to_period("M")
    f = pd.DataFrame({"date": idx.to_timestamp("M"), "mkt": rng.normal(0.01, 0.04, n),
                      "smb": rng.normal(0, 0.02, n), "hml": rng.normal(0, 0.02, n),
                      "mom": rng.normal(0, 0.02, n)})
    bench = pd.Series(rng.normal(0.005, 0.01, n), index=idx)
    r = pd.Series((bench.to_numpy() + rng.normal(0.002, 0.03, n)), index=idx)
    res = at.regress(r, f, bench_returns=bench)
    assert "alpha_excess_mde" in res
    assert res["alpha_excess_mde"] > 0
    # 观测值落在检出下限之内时，只是"测不出来"，不能读成"没有"
    se_m = res["alpha_excess_monthly"] / res["alpha_excess_t"]
    assert res["alpha_excess_mde"] == pytest.approx((1 + se_m * 2) ** 12 - 1, rel=1e-3)
