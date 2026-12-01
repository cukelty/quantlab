"""口径世代 + 分红口径修正的单元测试。

这三件事都不改变引擎，但都会改变结论，所以必须有测试钉住：
1. 超额该扣多少分红——只在"策略含分红、基准不含"时扣，不能一刀切；
2. 分红提示项只提示，不能把评级打下去（否则所有带指数基准的 run 永远拿不到 A，
   而修正后的数其实已经算给用户看了）；
3. calc_era 不参与 run_id —— 加了它 141 个历史 run 会全部失效。
"""
from __future__ import annotations

import pytest

from app.domains.backtest import CALC_ERA, ENGINE_VERSION
from app.domains.backtest.credibility import credibility
from app.domains.backtest.service import _dividend_adjust
from app.domains.market import index_sync


@pytest.fixture()
def fake_yield(monkeypatch):
    monkeypatch.setattr(index_sync, "div_yield", lambda code: 0.0294 if code == "000300" else None)


def test_dividend_is_deducted_for_stock_run(fake_yield):
    """个股策略含分红、基准是价格指数 → 超额要扣掉指数股息率。"""
    out = _dividend_adjust("index:000300", {"excess_cagr": 0.2355})
    assert out is not None
    assert out["index"] == "000300"
    assert out["yield"] == pytest.approx(0.0294)
    assert out["excess_raw"] == pytest.approx(0.2355)
    assert out["excess_adj"] == pytest.approx(0.2061, abs=1e-4)
    assert out["same_side"] is False


def test_dividend_not_deducted_for_index_run(fake_yield):
    """指数回测两边都是价格指数，口径一致——扣了等于凭空减收益。"""
    out = _dividend_adjust("index:000300", {"excess_cagr": -0.0541}, same_side=True)
    assert out["excess_adj"] == pytest.approx(-0.0541)
    assert out["same_side"] is True


def test_no_dividend_when_benchmark_is_not_index(monkeypatch):
    monkeypatch.setattr(index_sync, "div_yield", lambda code: 0.05)
    assert _dividend_adjust("ew_bh", {"excess_cagr": 0.1}) is None


def test_no_dividend_when_yield_unknown(monkeypatch):
    """美股指数没有官方股息率：不猜、不给 0，直接不修正。"""
    monkeypatch.setattr(index_sync, "div_yield", lambda code: None)
    assert _dividend_adjust("index:NDX", {"excess_cagr": 0.1}) is None


def _clean_metrics() -> dict:
    return {
        "periods": 1918,
        "benchmark_coverage": 1.0,
        "benchmark_mode": "index:000300",
        "excess_cagr": 0.2355,
        "excess_cagr_vs_ew": 0.1058,
        "fill_quality": {},
    }


def test_dividend_check_does_not_downgrade_grade():
    """分红是 info 项：出现在检查表里，但不参与 A/B/C。"""
    result = {
        "benchmark": "index:000300",
        "engine_rules": {"limit_up_down": True},
        "holdout": {"contaminated": False},
        "benchmark_dividend": {"index": "000300", "yield": 0.0294,
                               "excess_raw": 0.2355, "excess_adj": 0.2061},
    }
    cred = credibility(_clean_metrics(), result)
    assert cred["grade"] == "A", cred["checks"]
    div = [c for c in cred["checks"] if "股息率差" in c["text"]]
    assert len(div) == 1
    assert div[0]["info"] is True
    assert "20.61%" in div[0]["text"]


def test_index_run_dividend_check_is_informational():
    metrics = _clean_metrics()
    metrics["engine"] = "index"
    metrics["price_index_only"] = True
    result = {
        "engine": "index",
        "benchmark_dividend": {"index": "000300", "yield": 0.0294,
                               "excess_raw": -0.0541, "excess_adj": -0.0541,
                               "same_side": True},
    }
    cred = credibility(metrics, result)
    texts = " ".join(c["text"] for c in cred["checks"])
    assert "两边都不含分红" in texts


def test_calc_era_is_not_part_of_engine_version():
    """两个版本号必须分开：引擎没变就不该让历史 run 失效。"""
    assert CALC_ERA != ENGINE_VERSION
    assert CALC_ERA.startswith("1.")
