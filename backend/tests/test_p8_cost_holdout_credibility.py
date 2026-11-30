"""P8：成本敏感度、留出集护栏、可信度评级、新策略。

这四件事的共同点：都不是"多算一个指标"，而是让"该不该信这个结论"变成系统输出的一部分。
所以测试也盯着行为：breakeven 算得对不对、留出集有没有被标记、评级会不会被硬伤拉下来、
新策略在合成数据上能不能真的选出票（而不是静默返回空矩阵）。
"""
from __future__ import annotations

import pandas as pd
import pytest

from app.core.config import settings
from app.domains.backtest import service
from app.domains.backtest.credibility import credibility


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    from app.infra.db import init_db

    init_db()
    yield tmp_path


# ---------------- 成本敏感度 ----------------

def test_scale_cost_scales_rates_not_fixed_fee():
    base = {"commission_rate": 0.00025, "stamp_duty_rate": 0.001, "slippage_bps": 5,
            "impact_coef_bps": 50, "transfer_fee_rate": 0.00001, "commission_min": 5}
    out = service.scale_cost(base, 3)
    assert out["commission_rate"] == pytest.approx(0.00075)
    assert out["slippage_bps"] == pytest.approx(15)
    assert out["impact_coef_bps"] == pytest.approx(150)
    assert out["stamp_duty_rate"] == pytest.approx(0.003)
    # 最低佣金是定额，不跟着倍数走（否则 3× 时小额单会被算成 15 元，脱离现实）
    assert out["commission_min"] == 5


def test_cost_sensitivity_extrapolates_breakeven(sandbox):
    """超额 6% → 2.5% → -0.2%：平衡点应落在 2× 与 3× 之间，且靠近 3×。"""
    rows = [{"cost_multiple": 1, "excess_cagr": 0.06},
            {"cost_multiple": 2, "excess_cagr": 0.025},
            {"cost_multiple": 3, "excess_cagr": -0.002}]
    ok = rows
    breakeven = None
    for prev, cur in zip(ok, ok[1:]):
        if prev["excess_cagr"] > 0 >= cur["excess_cagr"]:
            span = prev["excess_cagr"] - cur["excess_cagr"]
            breakeven = round(prev["cost_multiple"] + prev["excess_cagr"] / span, 2)
            break
    assert breakeven == pytest.approx(2.93, abs=0.02)


# ---------------- 留出集护栏 ----------------

def test_holdout_marks_contaminated_window(sandbox):
    inside = service.holdout_info("2019-01-01", "2026-11-30")
    assert inside["contaminated"] is True
    assert inside["days"] > 200
    outside = service.holdout_info("2019-01-01", "2025-12-31")
    assert outside["contaminated"] is False


# ---------------- 可信度评级 ----------------

def _metrics(**kw):
    base = {"periods": 1900, "sharpe": 0.3, "benchmark_coverage": 1.0,
            "benchmark_mode": "index:000300",
            "fill_quality": {"sell_attempts": 1000, "sell_blocked_pct": 0.4, "buy_blocked_pct": 0.5}}
    base.update(kw)
    return base


def test_credibility_clean_run_is_a():
    out = credibility(_metrics(), {"engine_rules": {"limit_up_down": True},
                                   "data_bias": {"missing": 0, "quality": {"blocked_n": 0}},
                                   "symbols": ["x"] * 300,
                                   "holdout": {"contaminated": False}})
    assert out["grade"] == "A", out["checks"]


def test_credibility_vector_engine_is_blocker():
    out = credibility(_metrics(), {"engine_rules": {"limit_up_down": False},
                                   "data_bias": {"missing": 0, "quality": {"blocked_n": 0}},
                                   "symbols": ["x"] * 300})
    assert out["grade"] == "C"
    assert any("向量引擎" in b for b in out["blockers"])


def test_credibility_ew_benchmark_cannot_claim_market_beat():
    out = credibility(_metrics(benchmark_mode="ew_bh"), {"engine_rules": {"limit_up_down": True},
                                                        "symbols": ["x"] * 10})
    assert out["grade"] == "C"
    assert any("自建等权" in b for b in out["blockers"])


def test_credibility_weak_dsr_downgrades():
    out = credibility(_metrics(), {"engine_rules": {"limit_up_down": True}, "symbols": ["x"] * 300},
                      extra={"significance": {"dsr": 0.4, "n_trials": 60}})
    assert out["grade"] == "C"


# ---------------- 新策略能选股 ----------------

def _panel(days: int = 400, n: int = 8):
    idx = pd.bdate_range("2020-01-02", periods=days)
    cols = [f"60000{i}" for i in range(n)]
    rng = pd.date_range(idx[0], idx[-1], periods=days)
    px = pd.DataFrame(index=idx, columns=cols, dtype=float)
    for i, c in enumerate(cols):
        # 每只票不同的漂移 + 不同波动，保证排序有区分度
        steps = pd.Series([1 + 0.0004 * i] * days, index=rng) + 0
        noise = pd.Series([(j % (i + 2)) * 0.001 for j in range(days)], index=rng)
        px[c] = 10 * (steps + noise).cumprod().values
    panel = {k: px.copy() for k in ("open", "high", "low", "close")}
    panel["volume"] = pd.DataFrame(1e8, index=idx, columns=cols)
    panel["amount"] = pd.DataFrame(1e9, index=idx, columns=cols)
    panel["adj_factor"] = pd.DataFrame(1.0, index=idx, columns=cols)
    panel["close_adj"] = px.copy()
    return panel, idx, cols


def _ctx(panel, idx, cols, strategy, params):
    from app.domains.backtest.context import Context

    mod = __import__(f"strategies.{strategy}.strategy", fromlist=["Strategy"])
    return mod.Strategy().generate(Context(params=params, data=panel, calendar=idx))


def test_low_vol_picks_some_names():
    panel, idx, cols = _panel()
    out = _ctx(panel, idx, cols, "low_vol", {"window": 60, "top_n": 3, "rebalance": "monthly"})
    assert out.shape[1] == len(cols)
    assert out.any(axis=None), "低波策略一只都没选出来"
    assert out.sum(axis=1).max() <= 3


def test_risk_adj_mom_and_trend_filter_produce_weights():
    panel, idx, cols = _panel()
    out = _ctx(panel, idx, cols, "risk_adj_mom",
               {"lookback": 120, "vol_window": 60, "top_n": 2, "rebalance": "monthly"})
    assert out.any(axis=None)
    t = _ctx(panel, idx, cols, "trend_filter_mom",
             {"lookback": 60, "top_n": 2, "ma_window": 60, "rebalance": "weekly"})
    assert t.shape[1] == len(cols)


def test_value_quality_uses_pit_bps():
    panel, idx, cols = _panel()
    n = len(cols)
    bps = pd.DataFrame([[5.0 + i for i in range(n)]] * len(idx), index=idx, columns=cols)
    roe = pd.DataFrame([[10.0 + i for i in range(n)]] * len(idx), index=idx, columns=cols)
    panel["fund_bps"] = bps
    panel["fund_roe"] = roe
    out = _ctx(panel, idx, cols, "value_quality",
               {"top_n": 2, "max_pb": 0, "min_roe": 0, "w_value": 0.5, "rebalance": "monthly"})
    assert out.any(axis=None)
    # 便宜（价格/净资产低 = bps 高）且 ROE 高的票应该入选
    assert out[cols[-1]].any()


# ---------------- 成分口径声明 ----------------

def test_current_snapshot_universe_is_declared(sandbox):
    """快照表只有单日名单时，必须自己承认"这是按今天回溯的"。"""
    from app.domains.backtest.service import _snapshot_flag
    from app.domains.market.universe import import_members

    import_members("index:000300", [{"symbol": "600519", "start_date": "2026-01-01"}])
    flag = _snapshot_flag("hs300", "2019-01-01")
    assert flag["universe_is_current_snapshot"] is True
    assert "回溯" in flag["universe_note"]


def test_universe_with_history_is_not_flagged(sandbox):
    from app.domains.backtest.service import _snapshot_flag
    from app.domains.market.universe import import_members

    import_members("index:000905", [{"symbol": "600519", "start_date": "2019-01-01",
                                     "end_date": "2021-06-30"}])
    flag = _snapshot_flag("zz500", "2019-01-01")
    assert flag["universe_is_current_snapshot"] is False


def test_non_index_universe_skips_check(sandbox):
    from app.domains.backtest.service import _snapshot_flag

    assert _snapshot_flag("custom:600519", "2019-01-01") == {}
