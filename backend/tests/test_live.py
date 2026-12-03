"""实盘 P0：审计链、风控、幂等、部分成交。

这批测试的重点不是"功能能跑"，而是"出错时能查"：
审计链断了要能发现，风控漏了要能拦，重复提交不能变两笔。
"""
import pytest

from app.core.config import settings
from app.domains.live import audit, manual
from app.domains.live.broker import OrderIntent
from app.domains.live.risk import RiskContext, RiskLimits, check
from app.infra import db as dbm


@pytest.fixture
def live_db(tmp_path, monkeypatch):
    (tmp_path / "meta").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "db_path", tmp_path / "meta" / "quantlab.db")
    dbm.init_db()
    return tmp_path


def _order(symbol="600519", side="buy", shares=100, px=10.0):
    return OrderIntent(account_id="acc1", symbol=symbol, side=side, shares=shares,
                       ref_price=px, signal_date="2026-12-01")


def _ctx(**kw):
    base = dict(equity=1_000_000.0, cash=500_000.0,
                positions={"600519": 0}, latest_price={"600519": 10.0})
    base.update(kw)
    return RiskContext(**base)


# ---------------------------------------------------------------- 审计链

def test_audit_chain_intact(live_db):
    audit.append("preview", ref="acc1", detail={"n": 1})
    audit.append("submit", ref="acc1", detail={"n": 1})
    audit.append("fill", ref="o1", detail={"shares": 100})
    r = audit.verify()
    assert r["ok"] and r["checked"] == 3


def test_tamper_breaks_chain(live_db):
    audit.append("preview", ref="acc1", detail={"n": 1})
    audit.append("submit", ref="acc1", detail={"n": 1})
    # 直接改库里的 detail：这是攻击者最可能做的手脚
    with dbm.get_db() as db:
        db.execute("UPDATE live_audit SET detail='{\"n\": 999}' WHERE seq=1")
    r = audit.verify()
    assert not r["ok"]
    assert r["broken_at"] == 1


def test_genesis_when_empty(live_db):
    r = audit.verify()
    assert r["ok"] is True and r["checked"] == 0 and r["broken_at"] is None
    assert audit.read_anchors() == [], "空链不该留锚定记录"


def test_list_entries_newest_first(live_db):
    audit.append("preview", detail={"i": 1})
    audit.append("submit", detail={"i": 2})
    rows = audit.list_entries()
    assert rows[0]["action"] == "submit"
    assert len(rows[0]["hash_short"]) == 12


# ---------------------------------------------------------------- 风控

def test_reject_oversized_order(live_db):
    passed, rejected = check([_order(shares=10_000)], _ctx(), RiskLimits(max_order_value=50_000))
    assert not passed
    assert any("单笔金额" in r for r in rejected[0]["reasons"])


def test_reject_sell_more_than_held(live_db):
    passed, rejected = check([_order(side="sell", shares=500)], _ctx(positions={"600519": 100}),
                             RiskLimits())
    assert not passed
    assert any("超过持仓" in r for r in rejected[0]["reasons"])


def test_reject_buy_without_cash(live_db):
    passed, rejected = check([_order(shares=10_000, px=10.0)], _ctx(cash=1_000.0),
                             RiskLimits(max_order_value=200_000))
    assert not passed
    assert any("可用资金" in r for r in rejected[0]["reasons"])


def test_reject_price_deviation(live_db):
    passed, rejected = check([_order(px=10.0)], _ctx(latest_price={"600519": 13.0}),
                             RiskLimits(max_price_deviation=0.03))
    assert not passed
    assert any("偏离" in r for r in rejected[0]["reasons"])


def test_daily_cap_accumulates(live_db):
    """三笔各自 4 万都不超单笔，但累计会撞上 10 万的日限额。"""
    orders = [_order(shares=4000, px=10.0) for _ in range(3)]
    passed, rejected = check(orders, _ctx(), RiskLimits(max_order_value=50_000, max_daily_value=100_000))
    assert len(passed) == 2 and len(rejected) == 1
    assert any("累计金额" in r for r in rejected[0]["reasons"])


def test_cash_consumed_sequentially(live_db):
    """两笔各 30 万，现金只有 50 万——第一笔通过后第二笔必须被拦。"""
    orders = [_order(shares=30_000, px=10.0), _order(shares=30_000, px=10.0)]
    # 集中度放宽，否则两笔都被 20% 单票上限拦掉，测不到现金递减
    passed, rejected = check(orders, _ctx(cash=500_000.0),
                             RiskLimits(max_order_value=400_000, max_daily_value=1_000_000,
                                        max_position_pct=1.0))
    assert len(passed) == 1 and len(rejected) == 1


def test_within_limits_passes(live_db):
    passed, rejected = check([_order(shares=100, px=10.0)], _ctx(), RiskLimits())
    assert len(passed) == 1 and not rejected


# ---------------------------------------------------------------- 幂等与成交

def test_submit_is_idempotent(live_db):
    od = _order()
    od = OrderIntent(**{**od.__dict__, "client_order_id": "cid-1"})
    a = manual.ManualBroker().submit([od])
    b = manual.ManualBroker().submit([od])
    assert a[0].client_order_id == b[0].client_order_id == "cid-1"
    assert len(manual.list_orders("acc1")) == 1


def test_partial_then_full_fill(live_db):
    od = OrderIntent(**{**_order(shares=300).__dict__, "client_order_id": "cid-2"})
    manual.ManualBroker().submit([od])
    r1 = manual.mark_filled("cid-2", 100, 10.0)
    assert r1["status"] == "partial"
    r2 = manual.mark_filled("cid-2", 200, 10.5)
    assert r2["status"] == "filled"
    assert r2["filled_shares"] == 300
    # 加权均价 (100*10 + 200*10.5)/300
    assert abs(r2["filled_price"] - 10.3333) < 1e-3


def test_overfill_rejected(live_db):
    od = OrderIntent(**{**_order(shares=100).__dict__, "client_order_id": "cid-3"})
    manual.ManualBroker().submit([od])
    with pytest.raises(ValueError, match="超过委托"):
        manual.mark_filled("cid-3", 200, 10.0)


def test_fill_writes_audit(live_db):
    od = OrderIntent(**{**_order(shares=100).__dict__, "client_order_id": "cid-4"})
    manual.ManualBroker().submit([od])
    manual.mark_filled("cid-4", 100, 10.0)
    actions = [r["action"] for r in audit.list_entries()]
    assert "fill" in actions


def test_export_csv_has_header_and_rows(live_db):
    od = OrderIntent(**{**_order(shares=100).__dict__, "client_order_id": "cid-5"})
    manual.ManualBroker().submit([od])
    csv_text = manual.export_csv("acc1")
    assert "证券代码" in csv_text
    assert "600519" in csv_text
