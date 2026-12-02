"""实盘审计：链式哈希日志。

为什么不是普通日志表：
普通表能改、能删、能补插，出了纠纷说不清。实盘操作要能证明"这个决定是那一刻
做的、依据是什么、之后没被人动过"。所以每条记录的 hash 里带上一条的 hash，
串成链——改任何一条，后面全部对不上。

代价是吞吐低（每条要读上一条的 hash），但实盘一天几十条，完全无所谓。

约定：
- 只 append，不 update、不 delete
- detail 用 sort_keys 序列化，保证同样的内容永远算出同样的 hash
- verify() 从创世条目重算整条链，返回第一个断点
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime

from app.domains.auth import service as auth
from app.infra.db import get_db

GENESIS = "0" * 64
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _canonical(ts: str, actor: str | None, action: str, ref: str | None, detail: dict | None) -> str:
    return json.dumps(
        {"ts": ts, "actor": actor, "action": action, "ref": ref, "detail": detail or {}},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )


def _digest(prev_hash: str, body: str) -> str:
    return hashlib.sha256(f"{prev_hash}|{body}".encode()).hexdigest()


def append(action: str, *, ref: str | None = None, detail: dict | None = None,
           actor: str | None = None) -> dict:
    """写一条审计。actor 缺省取当前登录用户，取不到就记 'system'。"""
    if actor is None:
        actor = auth.current_user_id() or "system"
    with _LOCK:
        with get_db() as db:
            row = db.execute("SELECT hash FROM live_audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev_hash = row["hash"] if row else GENESIS
            ts = _now()
            body = _canonical(ts, actor, action, ref, detail)
            h = _digest(prev_hash, body)
            cur = db.execute(
                """INSERT INTO live_audit(ts, actor, action, ref, detail, prev_hash, hash)
                   VALUES(?,?,?,?,?,?,?)""",
                (ts, actor, action, ref, json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
                 prev_hash, h),
            )
            seq = cur.lastrowid
    return {"seq": seq, "ts": ts, "actor": actor, "action": action, "ref": ref,
            "detail": detail or {}, "prev_hash": prev_hash, "hash": h}


def list_entries(limit: int = 200, action: str | None = None,
                 accounts: list[str] | None = None) -> list[dict]:
    """accounts=None 表示全量（管理员）；否则只取这些账户及其订单的条目。

    过滤必须发生在 LIMIT 之前，否则成员看到的可能是一页全被滤掉的空列表。
    账户数量很小，用子查询而不是把订单 id 全展开成占位符——订单上千条时会撞上
    SQLite 的参数上限，也没必要把 id 搬进内存。
    """
    sql = "SELECT * FROM live_audit"
    where, args = [], []
    if action:
        where.append("action=?")
        args.append(action)
    if accounts is not None:
        if not accounts:
            return []
        ph = ",".join("?" for _ in accounts)
        where.append(
            "(ref IN (SELECT id FROM paper_accounts WHERE id IN (" + ph + "))"
            " OR ref IN (SELECT id FROM live_orders WHERE account_id IN (" + ph + ")))"
        )
        args.extend(accounts)
        args.extend(accounts)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY seq DESC LIMIT ?"
    args.append(max(1, min(limit, 1000)))
    with get_db() as db:
        rows = db.execute(sql, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["detail"] = json.loads(d.get("detail") or "{}")
        d["hash_short"] = (d.get("hash") or "")[:12]
        out.append(d)
    return out


def verify() -> dict:
    """从创世重算整条链。返回第一处断点，没有断点则 ok=True。"""
    with get_db() as db:
        rows = db.execute("SELECT * FROM live_audit ORDER BY seq").fetchall()
    prev = GENESIS
    for r in rows:
        body = _canonical(r["ts"], r["actor"], r["action"], r["ref"], json.loads(r["detail"] or "{}"))
        expect = _digest(prev, body)
        if r["prev_hash"] != prev or r["hash"] != expect:
            return {"ok": False, "checked": rows.index(r), "broken_at": r["seq"],
                    "expected": expect[:16], "actual": (r["hash"] or "")[:16]}
        prev = r["hash"]
    return {"ok": True, "checked": len(rows), "broken_at": None}
