"""适用域标注：字段完整性 + 池子匹配。

这里守的不是"代码能跑"，而是**结论不能脱离前提到处走**：
每个内置策略都得说清楚自己在哪验证过，换池子要能判出来是外推。
"""
import json
from pathlib import Path

import pytest

from app.domains.strategy.applicability import VERDICTS, matches_pool, normalize_pool

STRAT_DIR = Path(__file__).resolve().parents[1] / "strategies"


def test_all_builtin_strategies_declare_applicability():
    metas = sorted(STRAT_DIR.glob("*/meta.json"))
    assert len(metas) >= 16, "内置策略数量不对，先确认是不是误删了目录"
    for p in metas:
        m = json.loads(p.read_text(encoding="utf-8"))
        app = m.get("applicability")
        assert app, f"{m.get('id')} 缺少 applicability"
        assert app["verdict"] in VERDICTS, f"{m.get('id')} verdict 非法：{app['verdict']}"
        assert isinstance(app.get("pools"), list), f"{m.get('id')} pools 必须是列表"
        assert (app.get("summary") or "").strip(), f"{m.get('id')} 缺 summary"
        if app["verdict"] != "benchmark":
            assert app["pools"], f"{m.get('id')} 不是基准策略，却没有任何实测池子"


@pytest.mark.parametrize(
    "universe,pools,expected",
    [
        ("hs300", ["index:000300"], True),
        ("index:000300", ["hs300"], True),          # 两边别名都要归一
        ("index:000905", ["hs300", "zz500"], True),
        ("zz500", ["index:000300"], False),
        ("demo", ["index:000300"], False),
        ("custom:000001,000002", ["index:000300"], False),  # 子集不是同一个池子
        ("idx:000300", ["index:000300"], False),    # 指数模式不能和股票池混
        ("hs300", [], True),                        # 空 = 不限制
        (None, ["index:000300"], False),
    ],
)
def test_matches_pool(universe, pools, expected):
    assert matches_pool(universe, pools) is expected


def test_normalize_pool_keeps_unknown_names():
    assert normalize_pool("custom:600519") == "custom:600519"
    assert normalize_pool("") == ""
    assert normalize_pool(None) == ""


def test_applicability_attached_to_run(monkeypatch):
    from app.domains.backtest import service as bt
    from app.domains.strategy import repository as repo

    meta = {"applicability": {"verdict": "negative", "pools": ["index:000300"], "summary": "只在沪深300上验证过"}}
    monkeypatch.setattr(repo, "read_meta", lambda sid: meta)

    outside = bt._applicability("accrual_quality", "zz500")
    assert outside["match"] is False
    assert outside["verdict"] == "negative"

    inside = bt._applicability("accrual_quality", "hs300")
    assert inside["match"] is True


def test_applicability_missing_meta_is_not_fatal(monkeypatch):
    """策略被删/改名后，历史回测还要能打开——适用域缺失只能是 None，不能抛错。"""
    from app.domains.backtest import service as bt
    from app.domains.strategy import repository as repo

    def boom(sid):
        raise FileNotFoundError(sid)

    monkeypatch.setattr(repo, "read_meta", boom)
    assert bt._applicability("gone_strategy", "hs300") is None
    assert bt._applicability(None, "hs300") is None
