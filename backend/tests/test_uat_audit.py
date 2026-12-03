"""UAT 审计缺口的回归测试（docs/41 §审计）。

两条都是实测出来的：
- **G1** 哈希链证明不了"末尾没被删"。删掉最后两条，剩下的链依然自洽，
  verify() 照样返回 ok —— 这等于"事后把不利的记录抹掉"是可行的。
  修法：管理员每次 verify 把链头 (seq, hash) 追加进一个独立锚定文件，
  下次 verify 比对长度与 hash。
- **G2** 实盘 preview 的审计 detail 里只有"买了什么"，没有"凭什么"：
  缺 strategy/params/池，回答不了"当时那个建议是哪份策略哪组参数拍的"。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.domains.auth import service as auth


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "run_dir", tmp_path / "runs")
    (tmp_path / "data").mkdir()
    (tmp_path / "runs").mkdir()
    from app.infra.db import init_db

    init_db()
    auth.set_current_user(None)
    yield tmp_path
    auth.set_current_user(None)


# ---------------- G1：尾部截断 ----------------

def _seed(n: int = 5) -> None:
    from app.domains.live import audit

    for i in range(n):
        audit.append("preview", ref="acc1", detail={"i": i}, actor="u_alice")


def _truncate_tail(k: int) -> None:
    from app.infra.db import get_db

    with get_db() as db:
        db.execute("DELETE FROM live_audit WHERE seq >= (SELECT MAX(seq) - ? + 1 FROM live_audit)", (k,))


def test_verify_detects_tail_truncation_after_anchor(sandbox):
    from app.domains.live import audit

    _seed(5)
    first = audit.verify()
    assert first["ok"] is True and first["checked"] == 5
    assert audit.read_anchors(), "verify 之后必须留下锚定记录，否则下次没有参照物"

    _truncate_tail(2)
    second = audit.verify()
    assert second["ok"] is False, "删了尾部 2 条还报 ok，等于审计链可被事后抹掉"
    assert second["truncated"]["anchored_seq"] == 5
    assert second["truncated"]["now_rows"] == 3
    assert "截断" in second["reason"]


def test_verify_detects_tampered_middle_entry(sandbox):
    from app.domains.live import audit
    from app.infra.db import get_db

    _seed(5)
    audit.verify()
    with get_db() as db:
        db.execute("UPDATE live_audit SET detail=? WHERE seq=3",
                   (json.dumps({"i": 99}, sort_keys=True),))
    res = audit.verify()
    assert res["ok"] is False and res["broken_at"] == 3


def test_verify_without_anchor_does_not_write_anchor(sandbox):
    from app.domains.live import audit

    _seed(2)
    res = audit.verify(anchor=False)
    assert res["ok"] is True and res["checked"] == 2
    assert not audit.read_anchors()


# ---------------- G2：审计里的"依据" ----------------

def test_preview_audit_records_strategy_and_nav(sandbox, monkeypatch):
    from app.domains.live import service

    acc = {"id": "acc1", "strategy_id": "state_switch_mom",
           "params": {"lookback": 20, "buffer": 0.03}, "universe": "hs300",
           "cash": 500000.0, "holdings": []}
    monkeypatch.setattr(service.paper, "require_visible", lambda aid: acc)
    monkeypatch.setattr(service.paper, "plan_target", lambda aid: (
        [{"symbol": "600000", "side": "buy", "shares": 100, "price": 10.0}],
        {"signal_date": "2026-12-02", "stale_days": 1, "equity": 500000.0, "cash": 500000.0,
         "lot_size": 100, "warnings": []},
    ))
    monkeypatch.setattr(service, "list_orders", lambda *a, **k: [])
    monkeypatch.setattr(service, "check", lambda intents, ctx, limits: (intents, []))
    monkeypatch.setattr(service, "current_limits", lambda: SimpleNamespace(
        max_position_pct=0.2, max_daily_orders=50, max_daily_value=1e9, min_cash_pct=0.0))

    service.preview("acc1", persist=False, actor="u_alice")

    from app.domains.live import audit

    entries = audit.list_entries(limit=10)
    detail = entries[0]["detail"]
    assert detail["strategy"]["id"] == "state_switch_mom"
    assert detail["strategy"]["params"]["lookback"] == 20
    assert detail["strategy"]["universe"] == "hs300"
    assert detail["nav"]["equity"] == 500000.0
    assert detail["persist"] is False, "预览也要留痕：看过什么、算出了什么"
