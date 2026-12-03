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
- 链**自身**证明不了"末尾没被截掉"：删掉最后几条，剩下的链依然自洽。
  所以每次管理员 verify 会把当时的链头 (seq, hash) 追加到一个独立的锚定文件
  （data/meta/live_audit_anchor.txt，不进 SQLite）。下次 verify 时比对：
  锚定过 seq=100，现在只剩 98 条，就是被截了。代价是"两次 verify 之间"的截断
  仍然只能靠频率去覆盖——所以 `verify()` 会在返回里明说 `anchored_at`。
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


def _anchor_file():
    """锚定文件跟库放在同一个目录，但**不在库里**——库被整份回滚/替换时它不跟着变。

    刻意用 db_path.parent 而不是 data_dir：测试里只要 monkeypatch db_path，
    锚定文件就自动跟着隔离，不会有跨测试串味。
    """
    from app.core.config import settings

    return settings.db_path.parent / "live_audit_anchor.txt"


def read_anchors() -> list[dict]:
    """读锚定记录（每行 `ts\tseq\thash`）。文件不存在 = 还没锚定过。"""
    f = _anchor_file()
    if not f.exists():
        return []
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        try:
            out.append({"ts": parts[0], "seq": int(parts[1]), "hash": parts[2]})
        except ValueError:
            continue
    return out


def write_anchor(seq: int, head_hash: str) -> None:
    f = _anchor_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(f"{_now()}\t{seq}\t{head_hash}\n")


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


def verify(*, anchor: bool = True) -> dict:
    """从创世重算整条链，再跟锚定文件比对一次。返回第一处断点，没有则 ok=True。

    anchor=True 时把当前链头追加进锚定文件（只有管理员能触发这条路径），
    这样下一次 verify 就有参照物，能发现"末尾被删"。
    """
    with get_db() as db:
        rows = db.execute("SELECT * FROM live_audit ORDER BY seq").fetchall()
    prev = GENESIS
    for i, r in enumerate(rows):
        body = _canonical(r["ts"], r["actor"], r["action"], r["ref"], json.loads(r["detail"] or "{}"))
        expect = _digest(prev, body)
        if r["prev_hash"] != prev or r["hash"] != expect:
            return {"ok": False, "checked": i, "broken_at": r["seq"],
                    "expected": expect[:16], "actual": (r["hash"] or "")[:16],
                    "reason": "链内条目被改过或被插过"}
        prev = r["hash"]

    anchors = read_anchors()
    truncated = None
    if anchors:
        last = anchors[-1]
        if last["seq"] > len(rows):
            truncated = {"anchored_seq": last["seq"], "anchored_at": last["ts"],
                         "now_rows": len(rows)}
        elif last["seq"] >= 1:
            # 锚定过的那一条必须还在原位、且 hash 一致
            row = rows[last["seq"] - 1]
            if row["hash"] != last["hash"]:
                truncated = {"anchored_seq": last["seq"], "anchored_at": last["ts"],
                             "now_rows": len(rows), "note": "锚定位置的 hash 已不是当初的值"}

    head = {"seq": len(rows), "hash": prev}
    if truncated:
        return {"ok": False, "checked": len(rows), "broken_at": truncated["anchored_seq"],
                "reason": "尾部被截断：锚定过更长的链", "truncated": truncated,
                "anchors": len(anchors), "head": head}

    if anchor and rows:
        write_anchor(head["seq"], head["hash"])
    return {"ok": True, "checked": len(rows), "broken_at": None,
            "head": head, "anchors": len(anchors) + (1 if anchor and rows else 0),
            "anchored_to": str(_anchor_file()) if anchor and rows else None}
