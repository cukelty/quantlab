"""P7：ST 涨跌停口径、数据体检验收、多重检验惩罚。

三件事的共同点：都不是"算错一个数"，而是"把不该信的结论当成了真的"。
- ST 用错口径 → 5% 跌停当成 10%，跌停卖不掉的单子被当成能卖掉；
- 数据没体检 → 未复权断层被当成 -40% 的暴利机会；
- 不做多重检验 → 60 组参数里挑出的最高夏普，被当成策略能力。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.core.config import settings
from app.domains.backtest import engine
from app.domains.backtest.rules import CostConfig, is_limit_down, limit_pct_of
from app.domains.backtest.significance import deflated_sharpe, pbo_from_folds


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    from app.infra.db import init_db

    init_db()
    yield tmp_path


def _panel(close: pd.DataFrame):
    panel = {k: close.copy() for k in ("open", "high", "low", "close")}
    panel["volume"] = pd.DataFrame(1e8, index=close.index, columns=close.columns)
    panel["amount"] = pd.DataFrame(1e9, index=close.index, columns=close.columns)
    panel["adj_factor"] = pd.DataFrame(1.0, index=close.index, columns=close.columns)
    panel["close_adj"] = close.copy()
    return panel


# ---------------- ST 涨跌停 ----------------

def test_st_limit_pct_only_affects_main_board():
    assert limit_pct_of("600000", is_st=True) == pytest.approx(0.05)
    assert limit_pct_of("600000", is_st=False) == pytest.approx(0.10)
    # 注册制后创业板/科创板 ST 仍是 20%，北交所 30%
    assert limit_pct_of("300001", is_st=True) == pytest.approx(0.20)
    assert limit_pct_of("688001", is_st=True) == pytest.approx(0.20)
    assert limit_pct_of("830001", is_st=True) == pytest.approx(0.30)


def test_limit_down_uses_given_pct():
    # 10% 口径下 -5% 不算跌停；5% 口径下就是跌停（卖不掉）
    assert not is_limit_down(95.0, 100.0, "600000")
    assert is_limit_down(95.0, 100.0, "600000", 0.05)


def test_st_stock_is_blocked_on_5pct_rise_while_normal_stock_trades(sandbox):
    """同一根 +5.1% 的阳线：ST 是涨停（买不进），非 ST 还没到 10%（能买）。

    这就是口径的意义 —— 不区分 ST，引擎会以为自己在涨停板上买到了货。
    """
    from app.domains.market import names

    names.upsert_names([("600000", "2021-12-01", "*ST 测试")])

    idx = pd.bdate_range("2022-01-03", periods=10)
    cols = ["600000", "600001"]
    close = pd.DataFrame(100.0, index=idx, columns=cols)
    opn = close.copy()
    high = close.copy()
    low = close.copy()
    # 第 6 天（idx[5]）开盘就在 +5.1%，全天振幅没超过 ±5.2%
    for df in (close, opn, high, low):
        df.loc[idx[5]:, :] = 105.1
    panel = _panel(close)
    panel["open"], panel["high"], panel["low"] = opn, high, low

    w = pd.DataFrame(0.4, index=[idx[4]], columns=cols)   # 第 5 天发指令 → 第 6 天开盘执行
    result = engine.run_backtest(
        panel, cols, params={}, cfg=CostConfig(),
        start=str(idx[0].date()), end=str(idx[-1].date()), meta={"strategy": "t"}, weights=w,
    )
    fills = result.metrics["fill_quality"]
    assert fills["buy_limit_up"] >= 1, "ST 的 +5.1% 应该按涨停挡住"
    d6 = idx[5].strftime("%Y-%m-%d")
    bought_d6 = {t["symbol"] for t in result.trades if t["side"] == "buy" and t["date"] == d6}
    assert "600001" in bought_d6, "非 ST 同一天 +5.1% 不该被挡"
    assert "600000" not in bought_d6, "ST 当天 +5.1% 已经是涨停，不该成交"
    assert result.metrics["rule_notes"]["st_cell_days"] > 0


# ---------------- 数据体检 ----------------

def test_audit_flags_extreme_move_and_duplicates():
    from app.domains.market.audit import audit_frame

    idx = pd.bdate_range("2022-01-03", periods=120)
    close = pd.Series(10.0, index=idx)
    close.iloc[60] = 5.0                      # -50%：只可能是未复权/脏数据
    df = pd.DataFrame({"close": close, "open": close, "high": close, "low": close,
                       "volume": 1e6, "adj_factor": 1.0})
    out = audit_frame(df)
    assert out["grade"] == "broken"
    assert any("复权后单日涨跌" in i for i in out["issues"])


def test_audit_ignores_split_explained_by_adj_factor():
    """原始收盘 -67% 但复权因子正好 ×3：这是转增，不是数据错，不该判 broken。"""
    from app.domains.market.audit import audit_frame

    idx = pd.bdate_range("2022-01-03", periods=200)
    close = pd.Series(300.0, index=idx)
    close.iloc[100:] = 100.0
    adj = pd.Series(1.0, index=idx)
    adj.iloc[100:] = 3.0
    df = pd.DataFrame({"close": close, "open": close, "high": close * 1.01,
                       "low": close * 0.99, "volume": 1e6, "adj_factor": adj})
    out = audit_frame(df)
    assert out["grade"] == "ok"
    assert out["stats"]["corp_actions"] == 1


def test_audit_clean_data_is_ok():
    from app.domains.market.audit import audit_frame

    idx = pd.bdate_range("2022-01-03", periods=200)
    close = pd.Series(np.linspace(10, 12, 200), index=idx)
    df = pd.DataFrame({"close": close, "open": close, "high": close * 1.01,
                       "low": close * 0.99, "volume": 1e6, "adj_factor": 1.0})
    assert audit_frame(df)["grade"] == "ok"


def test_gate_blocks_broken_keeps_warn(sandbox):
    from app.domains.market import audit
    from app.infra.db import get_db

    with get_db() as db:
        for sym, grade, issues in [("600000", "ok", []), ("600001", "warn", ["行情缺口 2 段"]),
                                   ("600002", "broken", ["单日涨跌超 45% 共 3 次"])]:
            db.execute(
                """INSERT INTO datasets(market,freq,symbol,quality,issues,rows,updated_at)
                   VALUES('cn','1d',?,?,?,?,?)""",
                (sym, grade, str(issues).replace("'", '"'), 100, "2026-01-01"),
            )
    allowed, blocked, warns, _ignored = audit.gate(["600000", "600001", "600002"])
    assert allowed == ["600000", "600001"]
    assert blocked == ["600002"]
    assert warns and warns[0]["symbol"] == "600001"


# ---------------- 多重检验 ----------------

def test_deflated_sharpe_punishes_more_trials():
    one = deflated_sharpe(1.2, n_trials=1, periods=1500, skew=-0.2, kurt_excess=3)
    many = deflated_sharpe(1.2, n_trials=60, periods=1500, skew=-0.2, kurt_excess=3)
    assert one["dsr"] > many["dsr"]
    assert many["sr0_ann"] > one["sr0_ann"]


def test_deflated_sharpe_needs_enough_sample():
    assert deflated_sharpe(2.0, n_trials=10, periods=10)["dsr"] is None


def test_pbo_high_when_train_best_is_oos_worst():
    folds = [
        {"best_label": "a", "test_scores": {"a": 0.1, "b": 1.0, "c": 0.5}},
        {"best_label": "b", "test_scores": {"a": 1.2, "b": 0.2, "c": 0.6}},
    ]
    out = pbo_from_folds(folds)
    assert out["pbo"] == 1.0                 # 两次训练最优都在样本外垫底
    good = [{"best_label": "a", "test_scores": {"a": 1.0, "b": 0.2}}]
    assert pbo_from_folds(good)["pbo"] == 0.0
