"""P2 能力边界测试：向量化引擎一致性、PIT 时点视图、多市场注册表。

纸面交易没有放进这里 —— 它依赖真实行情库，属于联调项（见 README 验收清单）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domains.backtest.engine import run_backtest
from app.domains.backtest.engine_vec import run_backtest_fast
from app.domains.backtest.rules import CostConfig


def _panel(n=250, k=10, seed=11):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2021-01-01", periods=n)
    cols = [f"S{i:02d}" for i in range(k)]
    px = 10 * np.cumprod(1 + rng.normal(0.0004, 0.012, size=(n, k)), axis=0)
    df = pd.DataFrame(px, index=idx, columns=cols)
    vol = pd.DataFrame(1e6, index=idx, columns=cols)     # 成交量要给的足够大，否则会被成交量约束卡死
    out = {f: df.copy() for f in ["open", "high", "low", "close", "close_adj"]}
    # adj_factor 是"后复权因子"，不是价格：合成数据里没分红，就应该是 1。
    # 以前这里误填成价格序列，等于每天都有 1.2% 的"除权"，引擎的分红复投逻辑会被整段打乱。
    out["adj_factor"] = pd.DataFrame(1.0, index=df.index, columns=df.columns)
    out["volume"] = vol.copy()
    out["amount"] = (df * vol).copy()
    return out


def _weights(panel, k):
    idx = panel["open"].index
    cols = list(panel["close_adj"].columns)
    w = pd.DataFrame(False, index=idx, columns=cols)
    for i, d in enumerate(idx):
        pick = cols[(i * 3) % k:(i * 3) % k + 3] or cols[:3]
        w.loc[d, pick] = True
    return w


def test_vector_engine_matches_loop_engine():
    """两套引擎在同一组权重上不应该差出量级：年化差 < 3pp，相关性 > 0.95。"""
    panel = _panel()
    cols = list(panel["close_adj"].columns)
    w = _weights(panel, len(cols))
    cfg = CostConfig(initial_cash=1e6, slippage_bps=0, commission_rate=0,
                     commission_min=0, impact_coef_bps=0.0, stamp_duty_rate=0.0,
                     transfer_fee_rate=0.0)

    loop = run_backtest(panel, cols, weights=w, cfg=cfg, start="2021-01-01", end="2022-01-01", meta={})
    vec = run_backtest_fast(panel, cols, w, cfg, "2021-01-01", "2022-01-01")

    e1 = pd.Series([t["equity"] for t in loop.timeline]).pct_change().dropna()
    e2 = pd.Series([t["equity"] for t in vec.timeline]).pct_change().dropna()
    n = min(len(e1), len(e2))
    assert e1.iloc[:n].corr(e2.iloc[:n]) > 0.95
    assert abs(loop.metrics["annual_return"] - vec.metrics["annual_return"]) < 0.03


def test_vector_engine_never_leverages():
    """布尔权重矩阵必须归一成满仓，不能变成 3 倍杠杆。"""
    panel = _panel(k=10)
    cols = list(panel["close_adj"].columns)
    w = _weights(panel, len(cols))
    cfg = CostConfig(initial_cash=1e6, slippage_bps=0, commission_rate=0,
                     commission_min=0, impact_coef_bps=0.0)
    res = run_backtest_fast(panel, cols, w, cfg, "2021-01-01", "2022-01-01")
    total_w = sum(p["weight"] for p in res.positions)
    assert total_w <= 1.02


def test_engine_auto_selection():
    """auto 一律 loop：大池也不再"自动降级成近似撮合"。

    以前 300 只以上会切 vector，而 vector 不判涨跌停/整手/停牌/量能 ——
    用它的数字给策略定"有效/无效"，等于把不可成交的收益算进净值。
    """
    from app.domains.backtest.service import _pick_engine

    assert _pick_engine(None, 30) == "loop"
    assert _pick_engine(None, 5000) == "loop"
    assert _pick_engine("loop", 5000) == "loop"
    assert _pick_engine("vector", 10) == "vector"       # 显式请求仍可用，但结果标注 approximate


def test_universe_asof_degrades_explicitly(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.domains.market import universe as uni

    monkeypatch.setattr(settings, "db_path", tmp_path / "t.db", raising=False)
    from app.infra.db import init_db
    init_db()

    # 无 PIT 数据时必须明确标记 pit=False，而不是假装准确
    out = uni.members_asof("demo", "2021-06-30")
    assert out["pit"] is False
    assert "幸存者偏差" in out["note"]

    uni.import_members("demo", [
        {"symbol": "600519", "start_date": "2019-01-01", "end_date": "2022-12-31"},
        {"symbol": "000001", "start_date": "2021-01-01", "end_date": None},
    ])
    hit = uni.members_asof("demo", "2021-06-30")
    assert hit["pit"] is True and set(hit["symbols"]) == {"600519", "000001"}

    # 2023 年时 600519 已调出
    later = uni.members_asof("demo", "2023-06-30")
    assert later["symbols"] == ["000001"]


def test_pit_fundamentals_respect_announce_date(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.domains.market import pit

    monkeypatch.setattr(settings, "db_path", tmp_path / "t.db", raising=False)
    from app.infra.db import init_db
    init_db()

    pit.upsert("cn", "600519", "2022-12-31", "2023-04-15", {"roe": 30.0})
    # 2023-03-01 时年报尚未公告 —— 必须查不到，否则就是未来函数
    assert pit.asof("600519", "roe", "2023-03-01") is None
    assert pit.asof("600519", "roe", "2023-05-01")["value"] == 30.0


def test_market_registry_flags_unavailable():
    from app.domains.market import registry

    reg = {m["market"]: m for m in registry.list_markets()}
    assert reg["cn"]["enabled"] is True
    assert reg["us"]["enabled"] is False
    with pytest.raises(ValueError):
        registry.require("us")
