"""数据门禁的窗口语义：过去的数据问题不该否决未来的回测。

但"过去"要算上预热期——MA250 需要一年的历史，窗口外的异动会顺着预热
带进窗口内。所以这里的边界都比直觉更保守一点。
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from app.core.config import settings
from app.domains.market import audit


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "gate.db")
    from app.infra.db import init_db

    init_db()
    yield


def _put(symbol: str, grade: str, spans: list[dict], issues: list[str] | None = None) -> None:
    from app.infra.db import get_db

    with get_db() as db:
        db.execute(
            """INSERT INTO datasets(market,freq,symbol,quality,issues,issue_spans,rows,updated_at)
               VALUES('cn','1d',?,?,?,?,?,?)""",
            (symbol, grade, json.dumps(issues or ["测试"], ensure_ascii=False),
             json.dumps(spans, ensure_ascii=False), 1000, "2026-01-01"),
        )


def test_broken_inside_window_is_blocked(sandbox):
    _put("600001", "broken", [{"kind": "extreme_move", "start": "2021-08-10",
                               "end": "2021-08-10", "severity": "broken"}])
    allowed, blocked, _, ignored = audit.gate(["600001"], "2020-01-01", "2023-12-31")
    assert blocked == ["600001"] and not allowed and not ignored


def test_broken_outside_window_is_allowed(sandbox):
    _put("600001", "broken", [{"kind": "extreme_move", "start": "2021-08-10",
                               "end": "2021-08-10", "severity": "broken"}])
    # 2024 年起的回测，预热只回到 2022 年中，够不到 2021 年的异动
    allowed, blocked, _, ignored = audit.gate(["600001"], "2024-01-01", "2026-11-30")
    assert allowed == ["600001"] and not blocked
    assert ignored and ignored[0]["symbol"] == "600001"


def test_no_warmup_window_2022_is_allowed(sandbox):
    """引擎只加载 [start,end]，2022 年起的回测不会读 2021 年的异动。"""
    _put("600001", "broken", [{"kind": "extreme_move", "start": "2021-08-10",
                               "end": "2021-08-10", "severity": "broken"}])
    allowed, blocked, _, _ = audit.gate(["600001"], "2022-01-01", "2026-11-30")
    assert allowed == ["600001"] and not blocked


def test_legacy_broken_without_spans_stays_blocked(sandbox):
    _put("600002", "broken", [])
    _, blocked, _, _ = audit.gate(["600002"], "2024-01-01", "2026-11-30")
    assert blocked == ["600002"]


def test_warn_outside_window_is_silent(sandbox):
    _put("600003", "warn", [{"kind": "gap", "start": "2020-02-03",
                             "end": "2021-08-10", "severity": "warn"}])
    allowed, blocked, warns, _ = audit.gate(["600003"], "2024-01-01", "2026-11-30")
    assert allowed == ["600003"] and not blocked and not warns


def test_audit_frame_records_gap_and_extreme_spans():
    idx = pd.bdate_range("2020-01-02", periods=120).append(pd.bdate_range("2021-01-04", periods=120))
    close = pd.Series(10.0, index=idx)
    close.iloc[120] = 40.0                     # 复权后单日 +300%
    df = pd.DataFrame({
        "open": close, "high": close, "low": close, "close": close,
        "volume": 1000.0,
    }, index=idx)
    out = audit.audit_frame(df, "TEST")
    kinds = {s["kind"] for s in out["spans"]}
    assert "gap" in kinds and "extreme_move" in kinds
    assert out["grade"] == "broken"


def test_resumption_jump_is_event_not_data_error():
    """长停牌后放量复牌：+300% 是真实价格，应记 warn 而不是 broken。"""
    idx = pd.bdate_range("2019-01-02", periods=300).append(pd.bdate_range("2021-01-04", periods=20))
    close = pd.Series(10.0, index=idx)
    close.iloc[300:] = 40.0
    vol = pd.Series(1000.0, index=idx)
    vol.iloc[300] = 50000.0
    df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close,
                       "volume": vol}, index=idx)
    out = audit.audit_frame(df, "RESUME")
    assert out["grade"] == "warn"
    kinds = [s["kind"] for s in out["spans"]]
    assert "resumption" in kinds and "extreme_move" not in kinds


def test_listing_first_days_are_not_data_error():
    """新股上市前 5 日无涨跌幅限制，+100% 属正常，不应判 broken。"""
    idx = pd.bdate_range("2026-01-05", periods=80)
    close = pd.Series(50.0, index=idx)
    close.iloc[2] = 100.0
    close.iloc[4] = 180.0
    close.iloc[5:] = 180.0
    df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close,
                       "volume": 1e6}, index=idx)
    out = audit.audit_frame(df, "NEW")
    assert out["grade"] == "warn"
    assert "extreme_move" not in {s["kind"] for s in out["spans"]}
