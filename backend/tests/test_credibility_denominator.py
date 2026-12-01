"""可信度评级的分母口径。

walk-forward / 参数扫描的结果里没有 symbols 列表（它只存 summary + windows），
于是"体检排除 1 只"曾经被算成 gap/1 = 100%，直接判 C。
每次扫描都会中招，属于系统性误判，不是个别数据问题。
"""
from app.domains.backtest.credibility import credibility


def _base(**kw):
    m = {"periods": 900, "annual_return": 0.1, "sharpe": 1.0, "max_drawdown": -0.2,
         "benchmark_mode": "index:000300", "trade_count": 120}
    m.update(kw)
    return m


def test_excluded_one_of_300_is_not_a_blocker():
    res = {"symbols": [], "data_bias": {"universe_n": 300,
                                        "quality": {"blocked_n": 1, "warn_n": 20}},
           "engine_rules": {"fills": True}}
    got = credibility(_base(), res)
    hit = [c for c in got["checks"] if "占池子" in c["text"]]
    assert hit, got
    assert "0.3%" in hit[0]["text"]
    assert got["grade"] != "C" or not any("占池子" in b for b in got.get("blockers", []))


def test_excluded_one_of_three_still_blocks():
    res = {"symbols": [], "data_bias": {"universe_n": 3,
                                        "quality": {"blocked_n": 1, "warn_n": 0}},
           "engine_rules": {"fills": True}}
    got = credibility(_base(), res)
    hit = [c for c in got["checks"] if "占池子" in c["text"]]
    assert "33.3%" in hit[0]["text"], hit


def test_symbols_list_wins_over_universe_n():
    res = {"symbols": ["A", "B", "C", "D"], "data_bias": {"universe_n": 999,
                                                          "quality": {"blocked_n": 1}}}
    got = credibility(_base(), res)
    hit = [c for c in got["checks"] if "占池子" in c["text"]]
    assert "25.0%" in hit[0]["text"], hit


def test_high_alpha_low_r2_is_not_endorsed():
    """t 值够但模型没解释力：不能打勾说"超额可归因"。

    实盘例子：state_switch_mom α=37%、t=3.53、R²=0.39（一半时间空仓，β 时变）。
    旧逻辑只看 t，直接打勾，等于拿假 alpha 给人背书。
    """
    res = {"symbols": [], "data_bias": {"universe_n": 300, "quality": {"blocked_n": 0}},
           "attribution": {"applicable": True, "alpha_annual": 0.37, "alpha_t": 3.53,
                           "r2": 0.387, "months": 81, "verdict": "真 alpha + size 暴露"}}
    got = credibility({"periods": 1900, "annual_return": 0.28, "sharpe": 1.0,
                       "max_drawdown": -0.28, "benchmark_mode": "index:000300"}, res)
    hit = [c for c in got["checks"] if "不能当 alpha 用" in c["text"]]
    assert hit, [c["text"] for c in got["checks"]]
    assert hit[0]["ok"] is False


def test_high_alpha_high_r2_is_endorsed():
    res = {"symbols": [], "data_bias": {"universe_n": 300, "quality": {"blocked_n": 0}},
           "attribution": {"applicable": True, "alpha_annual": 0.12, "alpha_t": 2.8,
                           "r2": 0.72, "months": 81, "verdict": "真 alpha"}}
    got = credibility({"periods": 1900, "annual_return": 0.2, "sharpe": 1.0,
                       "max_drawdown": -0.15, "benchmark_mode": "index:000300"}, res)
    hit = [c for c in got["checks"] if "超额可归因" in c["text"]]
    assert hit and hit[0]["ok"] is True
