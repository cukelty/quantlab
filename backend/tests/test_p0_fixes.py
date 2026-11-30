"""P0 修复的回归测试：停牌估值、基准口径、僵尸持仓、内容指纹、超时。

这些用例的共同目的：锁住"会让回测数字失真"的行为，
以后任何人改动引擎，只要碰到这几条就会立刻红。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domains.backtest.engine import _benchmark_curve, run_backtest
from app.domains.backtest.rules import CostConfig


def _panel(opens, closes, volumes=None):
    idx = pd.bdate_range("2021-01-01", periods=len(closes))
    closes = pd.Series(closes, index=idx, dtype=float)
    opens = pd.Series(opens, index=idx, dtype=float)
    vol = pd.Series(volumes if volumes is not None else [1e6] * len(closes), index=idx, dtype=float)
    df = lambda s: pd.DataFrame({"X": s})  # noqa: E731
    return {
        "open": df(opens), "high": df(closes * 1.01), "low": df(closes * 0.99),
        "close": df(closes), "close_adj": df(closes), "volume": df(vol),
        "amount": df(closes * vol), "adj_factor": df(pd.Series(1.0, index=idx)),
    }


class _HoldFromStart:
    """从第一个交易日满仓，之后不动。"""

    def __init__(self, start_pos=0):
        self.start_pos = start_pos

    def generate(self, ctx):
        idx = ctx.calendar[self.start_pos:]
        return pd.DataFrame(True, index=idx, columns=ctx.data["close_adj"].columns)


class _ExitLater:
    """先满仓，指定日期后清空。"""

    def __init__(self, exit_from):
        self.exit_from = exit_from

    def generate(self, ctx):
        idx = ctx.calendar
        w = pd.DataFrame(True, index=idx, columns=ctx.data["close_adj"].columns)
        w.loc[idx[self.exit_from:]] = False
        return w


def test_suspended_stock_does_not_vanish_from_equity():
    """停牌期间净值不能掉台阶（旧实现会把整笔市值剔除）。"""
    n = 60
    closes = [10.0] * n
    opens = [10.0] * n
    volumes = [1e6] * n
    for i in range(25, 35):          # 第 25~34 天停牌
        closes[i] = np.nan
        opens[i] = np.nan
        volumes[i] = 0.0

    panel = _panel(opens, closes, volumes)
    cfg = CostConfig(initial_cash=1_000_000, slippage_bps=0, commission_rate=0, commission_min=0)
    res = run_backtest(panel, ["X"], _HoldFromStart(), {}, cfg, "2021-01-01", "2022-01-01")

    eq = pd.Series([t["equity"] for t in res.timeline])
    suspend_window = eq.iloc[26:34]
    assert suspend_window.min() > cfg.initial_cash * 0.95, "停牌期间净值出现了假下跌"
    assert suspend_window.std() < cfg.initial_cash * 0.01, "停牌期间净值不应波动"


def test_zombie_position_gets_cleared():
    """市值低于最小交易金额时，目标为 0 也必须清仓。"""
    n = 60
    closes = [10.0] * 30 + [4.0] * 30      # 第 30 天跌到 4 → 持仓市值 4000
    opens = list(closes)
    panel = _panel(opens, closes)

    cfg = CostConfig(initial_cash=10_000, min_trade_value=5_000,
                     slippage_bps=0, commission_rate=0, commission_min=0)
    res = run_backtest(panel, ["X"], _ExitLater(30), {}, cfg, "2021-01-01", "2022-01-01")

    assert res.positions == [], "小市值仓位没有被清掉，形成僵尸持仓"
    assert res.stats["forced_exits"] >= 1


def test_benchmark_is_buy_and_hold_not_daily_rebalance():
    """等权买入持有：一涨一平，末期应为初始资金的 1.5 倍。"""
    idx = pd.bdate_range("2021-01-01", periods=100)
    a = pd.Series(np.linspace(10, 20, 100), index=idx)
    b = pd.Series(np.linspace(10, 10, 100), index=idx)
    close_adj = pd.DataFrame({"A": a, "B": b})

    bh = _benchmark_curve(close_adj, idx, 1000.0, "ew_bh")
    dr = _benchmark_curve(close_adj, idx, 1000.0, "ew_daily")

    assert bh.iloc[-1] == pytest.approx(1500.0, rel=1e-6)
    assert abs(dr.iloc[-1] - bh.iloc[-1]) > 1.0, "两种口径不应重合，否则说明没区分开"


def test_content_fingerprint_reacts_to_value_change(tmp_path, monkeypatch):
    """指纹必须对内容变化敏感，否则会错误复用旧回测。"""
    from app.domains.market import storage

    monkeypatch.setattr(type(storage.settings), "bars_dir",
                        property(lambda self: tmp_path), raising=False)
    d = tmp_path / "market=cn" / "freq=1d"
    d.mkdir(parents=True)

    idx = pd.bdate_range("2021-01-01", periods=10)
    idx.name = "date"
    df = pd.DataFrame({"open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0,
                       "volume": 1000.0, "amount": 1e4, "adj_factor": 1.0}, index=idx)
    df["symbol"] = "000001"
    df.to_parquet(d / "000001.parquet")

    fp1 = storage.data_fingerprint()
    df["close"] = 10.0
    df.loc[idx[3], "close"] = 10.5        # 只改一个价，行数/区间都不变
    df.to_parquet(d / "000001.parquet")
    fp2 = storage.data_fingerprint()

    assert fp1 != "empty"
    assert fp1 != fp2, "改了价格但指纹没变，会导致错误命中缓存"


@pytest.mark.skipif(not __import__("importlib").util.find_spec("multiprocessing"),
                    reason="no multiprocessing")
def test_run_id_changes_with_engine_version(monkeypatch):
    """引擎版本必须进入 run_id（改引擎后不能复用旧结果）。"""
    from app.domains.backtest import service

    base = dict(sid="mom_20d", version="v1", params={"a": 1}, universe="demo",
                start="2019-01-01", end="2026-01-01", cost={})
    monkeypatch.setattr(service, "data_snapshot_id", lambda: "snap")
    id1 = service.compute_run_id(**base)

    monkeypatch.setattr(service, "ENGINE_VERSION", "9.9.9")
    id2 = service.compute_run_id(**base)
    assert id1 != id2
