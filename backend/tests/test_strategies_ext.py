"""新增策略（max_lottery / turnover_shock）的合成数据回归测试。

覆盖三类约束：
1. 信号方向：构造单调关系时，入选集合与因子排序一致；
2. 截断不变性（无未来数据）：面板截到 t 之后，t 之前的信号逐日不变；
3. 参数越界被拒：schema 声明的 minimum/maximum/enum 必须拦住非法取值。

面板全部合成，不读真实库。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from app.domains.backtest.context import Context
from app.domains.strategy import loader, service

STRATEGY_DIR = Path(__file__).resolve().parents[1] / "strategies"


def _load(sid: str):
    return loader.load_module(STRATEGY_DIR / sid / "strategy.py", sid).Strategy()


def _meta(sid: str) -> dict:
    import json

    return json.loads((STRATEGY_DIR / sid / "meta.json").read_text())


def _panel(dates: pd.DatetimeIndex, symbols: list[str], prices, volumes=None, amounts=None) -> dict:
    close_adj = pd.DataFrame(prices, index=dates, columns=symbols, dtype=float)
    return {
        "close": close_adj.copy(),
        "close_adj": close_adj,
        "volume": pd.DataFrame(
            volumes if volumes is not None else 1000.0, index=dates, columns=symbols, dtype=float
        ),
        "amount": pd.DataFrame(
            amounts if amounts is not None else 1e8, index=dates, columns=symbols, dtype=float
        ),
    }


def _steady_prices(dates: pd.DatetimeIndex, symbols: list[str], drift: float = 0.001) -> pd.DataFrame:
    base = 100.0 * (1 + drift) ** pd.Series(range(len(dates)), index=dates)
    return pd.DataFrame({s: base for s in symbols})


# ---------------- max_lottery ----------------


def test_max_lottery_direction_picks_low_max():
    sid = "max_lottery"
    symbols = [f"s{i}" for i in range(6)]
    dates = pd.bdate_range("2024-01-02", periods=130)
    prices = _steady_prices(dates, symbols)

    # 尾部 20 日内分别插入 20% / 10% / 5% 的单日暴涨，其余三只平稳
    spike_day = dates[112]
    spikes = {"s5": 0.20, "s4": 0.10, "s3": 0.05}
    prev = prices.shift(1)
    for s, sp in spikes.items():
        prices.loc[spike_day, s] = prev.loc[spike_day, s] * (1 + sp)
        # 暴涨之后走平，不回补；MAX 只看单日涨幅，后续 0 收益不干扰排序
        prices.loc[dates > spike_day, s] = prices.loc[spike_day, s]

    ctx = Context(
        params={"lookback": 20, "top_n": 3, "min_amount": 0.0, "rebalance": "monthly"},
        data=_panel(dates, symbols, prices),
        calendar=dates,
    )
    out = _load(sid).generate(ctx)
    last = out.iloc[-1]

    # 暴涨幅度最大的三只必须落榜；平稳的三只进入前三
    assert not bool(last["s5"]) and not bool(last["s4"]) and not bool(last["s3"])
    picked = [s for s in symbols if bool(last[s])]
    assert set(picked) == {"s0", "s1", "s2"}


def test_max_lottery_top1_is_steady_symbol():
    sid = "max_lottery"
    symbols = [f"s{i}" for i in range(4)]
    dates = pd.bdate_range("2024-01-02", periods=130)
    prices = _steady_prices(dates, symbols)
    spike_day = dates[112]
    prices.loc[spike_day, "s3"] = prices.shift(1).loc[spike_day, "s3"] * 1.25

    ctx = Context(
        params={"lookback": 20, "top_n": 1, "min_amount": 0.0, "rebalance": "monthly"},
        data=_panel(dates, symbols, prices),
        calendar=dates,
    )
    out = _load(sid).generate(ctx)
    winner = [s for s in symbols if bool(out.iloc[-1][s])]
    assert winner == ["s0"] or set(winner) <= {"s0", "s1", "s2"}


# ---------------- turnover_shock ----------------


def test_turnover_shock_direction_picks_low_shock():
    sid = "turnover_shock"
    symbols = [f"s{i}" for i in range(6)]
    dates = pd.bdate_range("2024-01-02", periods=130)
    prices = _steady_prices(dates, symbols, drift=0.0)
    volumes = pd.DataFrame(1000.0, index=dates, columns=symbols)

    # 尾部放量：s5 5 倍、s4 3 倍、s3 2 倍，其余维持常态
    tail = dates[-10:]
    volumes.loc[tail, "s5"] = 5000.0
    volumes.loc[tail, "s4"] = 3000.0
    volumes.loc[tail, "s3"] = 2000.0

    ctx = Context(
        params={"lookback": 60, "top_n": 3, "min_amount": 0.0, "rebalance": "monthly"},
        data=_panel(dates, symbols, prices, volumes=volumes),
        calendar=dates,
    )
    out = _load(sid).generate(ctx)
    last = out.iloc[-1]

    assert not bool(last["s5"]) and not bool(last["s4"]) and not bool(last["s3"])
    picked = [s for s in symbols if bool(last[s])]
    assert set(picked) == {"s0", "s1", "s2"}


# ---------------- 截断不变性（无未来数据） ----------------


@pytest.mark.parametrize("sid", ["max_lottery", "turnover_shock"])
def test_prefix_invariance_no_lookahead(sid):
    symbols = [f"s{i}" for i in range(6)]
    dates = pd.bdate_range("2024-01-02", periods=130)
    prices = _steady_prices(dates, symbols)
    volumes = pd.DataFrame(1000.0, index=dates, columns=symbols)
    # 注入一些扰动，避免全常数面板掩盖滚动口径问题
    prices.iloc[60, 3] *= 1.08
    volumes.iloc[60, 4] = 4000.0

    params = service.defaults_from_schema(_meta(sid)["params_schema"])
    full = _panel(dates, symbols, prices, volumes=volumes)
    out_full = _load(sid).generate(Context(params=params, data=full, calendar=dates))

    cut = dates[80]
    sub_dates = dates[dates <= cut]
    sub = {k: v.loc[sub_dates] for k, v in full.items()}
    out_sub = _load(sid).generate(Context(params=params, data=sub, calendar=sub_dates))

    common = out_full.index.intersection(out_sub.index)
    assert len(common) > 0
    for d in common:
        pd.testing.assert_series_equal(
            out_full.loc[d].astype(bool), out_sub.loc[d].astype(bool), check_names=False
        )


# ---------------- 参数越界被拒 ----------------


@pytest.mark.parametrize(
    "sid,bad",
    [
        ("max_lottery", {"lookback": 1, "top_n": 0, "rebalance": "hourly", "min_amount": -1}),
        ("turnover_shock", {"lookback": 10, "top_n": 99, "rebalance": "hourly", "min_amount": -1}),
    ],
)
def test_params_out_of_range_rejected(sid, bad):
    schema = _meta(sid)["params_schema"]
    defaults = service.defaults_from_schema(schema)

    ok = service.validate_params(schema, defaults)
    assert ok["valid"] is True, ok["errors"]

    bad_params = {**defaults, **bad}
    res = service.validate_params(schema, bad_params)
    assert res["valid"] is False
    assert res["errors"]
