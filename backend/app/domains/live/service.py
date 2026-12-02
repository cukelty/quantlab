"""实盘编排：预览 → 风控 → 落单 → 人工回填 → 审计。

这一层的全部职责是把四件事按顺序串起来，并且**每一步都留审计**。
预览也要审计——"我曾经看到过这份清单"本身就是重要信息，
事后复盘时要能回答"当时系统建议买什么、我为什么没买"。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from app.domains.live import audit
from app.domains.live.broker import OrderIntent
from app.domains.live.manual import ManualBroker, list_orders, mark_filled
from app.domains.live.risk import RiskContext, RiskLimits, check
from app.domains.paper import service as paper
from app.infra.db import get_db

BROKER = ManualBroker()


def _today() -> str:
    return date.today().isoformat()


def current_limits() -> RiskLimits:
    return RiskLimits()


def _account_of_order(client_order_id: str) -> str:
    with get_db() as db:
        row = db.execute("SELECT account_id FROM live_orders WHERE id=?",
                         (client_order_id,)).fetchone()
    if not row:
        raise ValueError("订单不存在")
    return row["account_id"]


def visible_account_ids() -> list[str] | None:
    """当前会话能看的实盘账户；None 表示不受限（单机/管理员）。"""
    from app.domains.auth import service as auth

    if not auth.auth_required() or auth.is_admin():
        return None
    return [a["id"] for a in paper.list_accounts()]


def visible_refs() -> list[str] | None:
    """审计日志的可见 ref：自己的账户 + 这些账户的订单。None = 全量。"""
    ids = visible_account_ids()
    if ids is None:
        return None
    if not ids:
        return []
    ph = ",".join("?" for _ in ids)
    with get_db() as db:
        orders = [r["id"] for r in db.execute(
            f"SELECT id FROM live_orders WHERE account_id IN ({ph})", ids)]
    return ids + orders


def preview(account_id: str, *, persist: bool = False, actor: str | None = None) -> dict:
    """算清单 + 过风控。persist=True 时落库成待执行订单（幂等键=日期+账户+代码+方向）。"""
    acc = paper.require_visible(account_id)
    raw_orders, meta = paper.plan_target(account_id)

    intents = [
        OrderIntent(
            account_id=account_id, symbol=o["symbol"], side=o["side"], shares=o["shares"],
            ref_price=o["price"], signal_date=meta["signal_date"],
            client_order_id=f"{_today()}-{account_id[:6]}-{o['symbol']}-{o['side']}",
        )
        for o in raw_orders
    ]

    positions = {h["symbol"]: int(h["shares"]) for h in acc["holdings"]}
    latest = {o["symbol"]: o["price"] for o in raw_orders}
    today_orders = [r for r in list_orders(account_id, since=_today(), limit=1000)
                    if r["status"] not in ("cancelled", "rejected")]
    ctx = RiskContext(
        equity=meta["equity"], cash=meta["cash"], positions=positions, latest_price=latest,
        daily_submitted_value=sum(float(r["amount"] or 0) for r in today_orders),
        daily_order_count=len(today_orders),
    )

    passed, rejected = check(intents, ctx, current_limits())

    states = []
    if persist and passed:
        states = BROKER.submit(passed)

    audit.append(
        "preview", ref=account_id, actor=actor,
        detail={
            "persist": persist, "signal_date": meta["signal_date"],
            "stale_days": meta["stale_days"],
            "passed": [{"symbol": o.symbol, "side": o.side, "shares": o.shares, "price": o.ref_price}
                       for o in passed],
            "rejected": [{"symbol": r["order"].symbol, "reasons": r["reasons"]} for r in rejected],
            "warnings": meta["warnings"],
        },
    )
    if persist and passed:
        audit.append("submit", ref=account_id, actor=actor, detail={
            "count": len(passed),
            "client_order_ids": [s.client_order_id for s in states],
            "total_value": round(sum(o.amount for o in passed), 2),
        })

    return {
        "account_id": account_id,
        "signal_date": meta["signal_date"],
        "stale_days": meta["stale_days"],
        "equity": meta["equity"],
        "cash": meta["cash"],
        "lot_size": meta["lot_size"],
        "orders": [
            {"client_order_id": (states[i].client_order_id if i < len(states) else ""),
             "symbol": o.symbol, "side": o.side, "shares": o.shares,
             "ref_price": o.ref_price, "amount": o.amount}
            for i, o in enumerate(passed)
        ],
        "rejected": [{"symbol": r["order"].symbol, "side": r["order"].side,
                      "shares": r["order"].shares, "amount": r["order"].amount,
                      "reasons": r["reasons"]} for r in rejected],
        "warnings": meta["warnings"],
        "persisted": bool(states),
        "limits": current_limits().__dict__,
    }


def fill(client_order_id: str, shares: int, price: float, *, actor: str | None = None) -> dict:
    paper.require_visible(_account_of_order(client_order_id))
    return mark_filled(client_order_id, shares, price, actor=actor)


def cancel(client_order_id: str, *, actor: str | None = None) -> None:
    paper.require_visible(_account_of_order(client_order_id))
    BROKER.cancel(client_order_id)
    audit.append("cancel", ref=client_order_id, actor=actor, detail={})


def orders(account_id: str, status: str | None = None, limit: int = 200) -> list[dict]:
    paper.require_visible(account_id)
    return list_orders(account_id, status=status, limit=limit)


def reconcile(account_id: str, actual: dict[str, int], *, actor: str | None = None) -> dict:
    """对账：本地账本 vs 人工录入的实际持仓。

    P0 阶段"实际持仓"需要人工填——这不是偷懒，是因为还没有券商接口。
    但即使人工填，也比完全不核对强：能发现"我以为买了、其实废单了"。
    """
    local = {h["symbol"]: int(h["shares"]) for h in paper.require_visible(account_id)["holdings"]}
    symbols = sorted(set(local) | set(actual))
    diffs = [{"symbol": s, "local": local.get(s, 0), "actual": actual.get(s, 0),
              "diff": actual.get(s, 0) - local.get(s, 0)} for s in symbols
             if local.get(s, 0) != actual.get(s, 0)]
    audit.append("reconcile", ref=account_id, actor=actor,
                 detail={"diffs": diffs, "checked": len(symbols)})
    return {"ok": not diffs, "checked": len(symbols), "diffs": diffs,
            "at": datetime.now().isoformat(timespec="seconds")}


def new_client_id() -> str:
    return uuid.uuid4().hex[:16]
