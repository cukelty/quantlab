"""P6：幸存者偏差相关的引擎行为 + PIT 财务对齐 + 任务车道。

这三个东西失效的方式都很"安静"：僵尸持仓让净值不动、PIT 对齐写错会让回测偷看未来、
车道没分开会让回测莫名排队几十分钟。所以都需要用例盯住。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.core.config import settings
from app.domains.backtest import engine
from app.domains.backtest.rules import CostConfig


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    from app.infra.db import init_db

    init_db()
    yield tmp_path


def _panel(days: int = 80, cols: list[str] | None = None):
    idx = pd.bdate_range("2022-01-03", periods=days)
    cols = cols or ["600000", "600001"]
    px = pd.DataFrame(100.0, index=idx, columns=cols)
    panel = {k: px.copy() for k in ("open", "high", "low", "close")}
    panel["volume"] = pd.DataFrame(1e8, index=idx, columns=cols)
    panel["amount"] = pd.DataFrame(1e9, index=idx, columns=cols)
    panel["adj_factor"] = pd.DataFrame(1.0, index=idx, columns=cols)
    panel["close_adj"] = px.copy()
    return panel, idx, cols


# ---------------- 僵尸持仓 ----------------

def test_position_with_missing_bars_is_liquidated_not_frozen():
    """价格永久缺失时必须清算，否则净值会一直停在最后一个价上（假的"没亏"）。"""
    panel, idx, cols = _panel()
    panel["close"].iloc[30:, 1] = np.nan
    panel["open"].iloc[30:, 1] = np.nan
    panel["volume"].iloc[30:, 1] = 0
    panel["close_adj"] = panel["close"].copy()

    w = pd.DataFrame(0.5, index=idx, columns=cols)
    res = engine.run_backtest(panel, cols, weights=w, start="2022-01-03",
                              end=idx[-1].strftime("%Y-%m-%d"))

    fq = res.metrics["fill_quality"]
    assert fq["delisted_liquidations"] >= 1
    notes = [t for t in res.trades if t.get("note")]
    assert notes and notes[0]["side"] == "sell"
    assert all(p["symbol"] != "600001" for p in res.positions)   # 已清仓，不留僵尸
    assert res.stats["delisted_liquidations"] == fq["delisted_liquidations"]


def test_short_suspension_is_not_liquidated():
    """停牌几天就复牌的，不能当退市处理 —— 阈值保护。"""
    panel, idx, cols = _panel()
    panel["close"].iloc[30:33, 1] = np.nan      # 只停 3 天 < delist_days
    panel["open"].iloc[30:33, 1] = np.nan
    panel["close_adj"] = panel["close"].copy()

    w = pd.DataFrame(0.5, index=idx, columns=cols)
    res = engine.run_backtest(panel, cols, weights=w, start="2022-01-03",
                              end=idx[-1].strftime("%Y-%m-%d"))
    assert res.metrics["fill_quality"]["delisted_liquidations"] == 0


def test_delist_days_is_configurable():
    cfg = CostConfig(delist_days=3)
    assert cfg.delist_days == 3
    assert CostConfig().delist_days == 10


# ---------------- PIT 财务 ----------------

def test_fundamentals_as_of_never_leaks_future(sandbox):
    """公告日之前必须看不到这份财报 —— 这是 PIT 的全部意义。"""
    from app.domains.market import fundamentals as fund
    from app.infra.db import get_db

    with get_db() as db:
        db.executemany(
            """INSERT INTO fundamentals(market,symbol,report_period,announce_date,item,value,source,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            [
                ("cn", "600000", "20231231", "2024-04-20", "roe", 9.5, "test", "2024-04-20"),
                ("cn", "600000", "20240630", "2024-08-25", "roe", 11.0, "test", "2024-08-25"),
            ],
        )

    # 口径已统一为"法定披露截止日"（announce_date 在库里系统性错位，
    # 见 fundamentals._known_dates）：年报截止 2024-04-30，半年报截止 2024-08-31。
    dates = pd.DatetimeIndex(["2024-03-01", "2024-04-19", "2024-04-22", "2024-04-30", "2024-09-02"])
    panel = fund.as_of("roe", ["600000"], dates)
    assert pd.isna(panel.loc[pd.Timestamp("2024-03-01"), "600000"])   # 报告期还没结束
    assert pd.isna(panel.loc[pd.Timestamp("2024-04-22"), "600000"])   # 截止日之前不"猜"已公告
    assert panel.loc[pd.Timestamp("2024-04-30"), "600000"] == 9.5     # 截止日当天可见（保守上界）
    assert panel.loc[pd.Timestamp("2024-09-02"), "600000"] == 11.0    # 新一期覆盖旧的


def test_fundamentals_attach_only_declared_items(sandbox):
    from app.domains.market import fundamentals as fund

    panel, idx, cols = _panel(days=10, cols=["600000"])
    out = fund.attach(panel, ["roe"], cols)
    assert "fund_roe" in out
    assert out["fund_roe"].shape == (len(idx), 1)
    assert bool(out["fund_roe"].isna().all().all())   # 没数据就是 NaN，不瞎填


# ---------------- 任务车道 ----------------

def test_task_lanes_separate_market_and_backtest():
    from app.infra.tasks import LANES

    assert LANES["market.update"] == "io"
    assert LANES["market.fundamentals"] == "io"
    assert LANES["backtest.run"] == "compute"
    assert LANES["backtest.walkforward"] == "compute"


# ---------------- 数据缺口提示 ----------------

def test_universe_bias_reports_delisted_gap(sandbox):
    from app.domains.backtest.service import _universe_bias
    from app.infra.db import get_db

    with get_db() as db:
        db.execute(
            """INSERT INTO symbols(market,symbol,name,exchange,board,delisted_date,is_active,updated_at)
               VALUES('cn','000033','退市新都','SZ','main','2021-05-06',0,'2021-05-06')""")

    bias = _universe_bias(["000033"], "2019-01-01", "2026-11-30")
    assert bias["missing"] == 1
    assert bias["missing_delisted"] == 1
    assert bias["delisted_after_start"] == 1
    assert "偏乐观" in bias["note"]


def test_mid_window_data_gap_is_not_treated_as_delisting():
    """十几天的数据空洞（补数没补齐）不能当成退市：后面还有行情，就只是停牌。"""
    panel, idx, cols = _panel()
    panel["close"].iloc[30:45, 1] = np.nan        # 缺 15 天 > 阈值
    panel["open"].iloc[30:45, 1] = np.nan
    panel["close_adj"] = panel["close"].copy()

    w = pd.DataFrame(0.5, index=idx, columns=cols)
    res = engine.run_backtest(panel, cols, weights=w, start="2022-01-03",
                              end=idx[-1].strftime("%Y-%m-%d"))
    assert res.metrics["fill_quality"]["delisted_liquidations"] == 0
