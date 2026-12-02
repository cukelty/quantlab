"""ManualBroker：本系统出清单，人在券商 APP 下单，回来回填成交。

这是三条实盘路径里风险最低的一条，也是唯一今天就能用的——不需要开户、
不需要 QMT 权限、不需要程序化交易报备，因为它**根本不碰券商接口**。

它解决的问题很具体：
小资金账户按 10 只等权，每只 5000 元，很多高价股一手都买不起；算出来的股数
在真实账户里可能根本下不进去。这些坑在纸面交易里永远撞不到，在真金白银之前
先撞一遍。

代价是人工。但人工的代价，比"程序算错一次"便宜太多。
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime

from app.domains.live.broker import Asset, OrderIntent, OrderState, Position
from app.domains.paper import service as paper

_STATUS = ("pending", "submitted", "partial", "filled", "cancelled", "rejected")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ManualBroker:
    """submit 只落库，不产生任何外部副作用。fill 由人工触发。"""

    name = "manual"

    # --- 查询：真实持仓要人工录入，所以这里读的是本系统账本 ---
    def query_asset(self, account_id: str) -> Asset:
        acc = paper.get_account(account_id)
        return Asset(cash=float(acc["cash"]), market_value=float(acc["market_value"]),
                     equity=float(acc["equity"]))

    def query_positions(self, account_id: str) -> list[Position]:
        acc = paper.get_account(account_id)
        return [Position(symbol=h["symbol"], shares=int(h["shares"]), cost=float(h.get("cost") or 0))
                for h in acc["holdings"]]

    def query_orders(self, account_id: str, since: str | None = None) -> list[OrderState]:
        return [_to_state(r) for r in list_orders(account_id, since=since)]

    # --- 写入 ---
    def submit(self, orders: list[OrderIntent]) -> list[OrderState]:
        """幂等：同 client_order_id 已存在就直接返回原状态，不重复插入。"""
        out: list[OrderState] = []
        for od in orders:
            cid = od.client_order_id or uuid.uuid4().hex[:16]
            existing = _get_order(cid)
            if existing:
                out.append(existing)
                continue
            rec = {
                "id": cid, "account_id": od.account_id, "signal_date": od.signal_date,
                "symbol": od.symbol, "side": od.side, "shares": od.shares,
                "ref_price": od.ref_price, "amount": od.amount,
                "status": "pending", "broker_order_id": None,
                "filled_shares": 0, "filled_price": None, "filled_at": None,
                "note": "", "created_at": _now(), "updated_at": _now(),
            }
            _insert_order(rec)
            out.append(OrderState(client_order_id=cid, broker_order_id=None, status="pending"))
        return out

    def cancel(self, client_order_id: str) -> None:
        _set_status(client_order_id, "cancelled", note="人工撤销")


# ---------------------------------------------------------------- 落库

def _insert_order(rec: dict) -> None:
    from app.infra.db import get_db
    with get_db() as db:
        db.execute(
            """INSERT INTO live_orders(id,account_id,signal_date,symbol,side,shares,ref_price,
                 amount,status,broker_order_id,filled_shares,filled_price,filled_at,note,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rec["id"], rec["account_id"], rec["signal_date"], rec["symbol"], rec["side"],
             rec["shares"], rec["ref_price"], rec["amount"], rec["status"],
             rec["broker_order_id"], rec["filled_shares"], rec["filled_price"],
             rec["filled_at"], rec["note"], rec["created_at"], rec["updated_at"]),
        )


def _to_state(r: dict) -> OrderState:
    return OrderState(
        client_order_id=r["id"], broker_order_id=r["broker_order_id"], status=r["status"],
        filled_shares=int(r["filled_shares"] or 0), filled_price=r["filled_price"],
        message=r.get("note") or "",
    )


def _get_order(cid: str) -> OrderState | None:
    from app.infra.db import get_db
    with get_db() as db:
        r = db.execute("SELECT * FROM live_orders WHERE id=?", (cid,)).fetchone()
    return _to_state(dict(r)) if r else None


def list_orders(account_id: str, status: str | None = None, since: str | None = None,
                limit: int = 200) -> list[dict]:
    from app.infra.db import get_db
    sql = "SELECT * FROM live_orders WHERE account_id=?"
    args: list = [account_id]
    if status:
        sql += " AND status=?"
        args.append(status)
    if since:
        sql += " AND created_at>=?"
        args.append(since)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(max(1, min(limit, 1000)))
    with get_db() as db:
        rows = db.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def _set_status(cid: str, status: str, *, note: str = "") -> None:
    from app.infra.db import get_db
    with get_db() as db:
        db.execute("UPDATE live_orders SET status=?, note=?, updated_at=? WHERE id=?",
                   (status, note, _now(), cid))


def mark_filled(cid: str, shares: int, price: float, *, actor: str | None = None) -> dict:
    """人工回填成交。支持部分成交：累计到 shares 达到委托量才算 filled。"""
    from app.infra.db import get_db
    with get_db() as db:
        r = db.execute("SELECT * FROM live_orders WHERE id=?", (cid,)).fetchone()
        if not r:
            raise ValueError(f"订单 {cid} 不存在")
        if r["status"] in ("cancelled", "rejected"):
            raise ValueError(f"订单已是 {r['status']}，不能再回填")
        if shares <= 0 or price <= 0:
            raise ValueError("成交股数和价格必须为正")
        new_shares = int(r["filled_shares"] or 0) + int(shares)
        if new_shares > int(r["shares"]):
            raise ValueError(f"累计成交 {new_shares} 股超过委托 {r['shares']} 股")

        # 加权平均成交价
        old_sh = int(r["filled_shares"] or 0)
        old_px = float(r["filled_price"] or 0)
        avg = round((old_sh * old_px + shares * price) / new_shares, 4) if new_shares else price
        status = "filled" if new_shares >= int(r["shares"]) else "partial"

        db.execute(
            """UPDATE live_orders SET filled_shares=?, filled_price=?, filled_at=?, status=?,
                 note=?, updated_at=? WHERE id=?""",
            (new_shares, avg, _now(), status, f"人工回填 {shares} 股", _now(), cid),
        )
        rec = dict(db.execute("SELECT * FROM live_orders WHERE id=?", (cid,)).fetchone())

    from app.domains.live import audit
    audit.append("fill", ref=cid, actor=actor, detail={
        "symbol": rec["symbol"], "side": rec["side"], "shares": shares, "price": price,
        "cum_shares": new_shares, "status": status,
    })
    return rec


def _csv_safe(value) -> str:
    """CSV 公式注入防护：以 = + - @ 开头的单元格在 Excel/WPS 里会被当公式执行。

    证券代码本身是数字，但自定义池的代码、订单号是可写的，导出给人工下单时
    会经过 Excel —— 一个前导单引号就能让单元格保持纯文本。
    """
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def export_csv(account_id: str) -> str:
    """导出待执行清单，供人工对照 APP 下单。"""
    rows = list_orders(account_id, status="pending", limit=1000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["证券代码", "方向", "委托数量", "参考价", "参考金额", "信号日", "订单号"])
    for r in rows:
        w.writerow([_csv_safe(r["symbol"]), "买入" if r["side"] == "buy" else "卖出", r["shares"],
                    f'{r["ref_price"]:.3f}', f'{r["amount"]:.2f}',
                    _csv_safe(r["signal_date"]), _csv_safe(r["id"])])
    return buf.getvalue()


def parse_note(note: str) -> dict:
    try:
        return json.loads(note or "{}")
    except Exception:
        return {}
