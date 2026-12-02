"""只读分享链接：把某次回测报告发给别人看，而不用把密码告诉他。

设计取舍：
- 单条记录只绑**一个 run**，不是"整个站点"。分享出去的是结论，不是系统。
- token 用 secrets 生成，带过期时间（默认 7 天）和访问计数。
- 只放行 `/report/{run_id}` 这一条读路径；API、策略代码、任务列表一律不开放。
- 报告页渲染时带上"只读分享"角标，避免对方以为自己看的是实时系统。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta

from app.infra.db import get_db

DEFAULT_TTL_DAYS = 7


def _now() -> datetime:
    return datetime.now()


def create(run_id: str, ttl_days: int = DEFAULT_TTL_DAYS, created_by: str | None = None) -> dict:
    token = secrets.token_urlsafe(16)
    expires = _now() + timedelta(days=ttl_days)
    with get_db() as db:
        db.execute(
            """INSERT INTO share_links(token, run_id, created_at, expires_at, created_by, views)
               VALUES(?,?,?,?,?,0)""",
            (token, run_id, _now().isoformat(timespec="seconds"),
             expires.isoformat(timespec="seconds"), created_by),
        )
    return {
        "token": token,
        "run_id": run_id,
        "url": f"/report/{run_id}?t={token}",
        "expires_at": expires.isoformat(timespec="seconds"),
        "ttl_days": ttl_days,
    }


def check(token: str | None, run_id: str) -> dict | None:
    """校验 token 是否可看这份报告。返回记录（含 views 自增），否则 None。"""
    if not token:
        return None
    with get_db() as db:
        row = db.execute("SELECT * FROM share_links WHERE token=?", (token,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d["run_id"] != run_id:
            return None
        if d.get("expires_at") and d["expires_at"] < _now().isoformat(timespec="seconds"):
            return None
        db.execute("UPDATE share_links SET views=COALESCE(views,0)+1 WHERE token=?", (token,))
    d["views"] = int(d.get("views") or 0) + 1
    return d


def get(token: str) -> dict | None:
    with get_db() as db:
        row = db.execute("SELECT * FROM share_links WHERE token=?", (token,)).fetchone()
    return dict(row) if row else None


def for_run(run_id: str) -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            """SELECT token,created_at,expires_at,created_by,views FROM share_links
               WHERE run_id=? ORDER BY created_at DESC""",
            (run_id,),
        ).fetchall()
    return [{**dict(r), "url": f"/report/{run_id}?t={r['token']}"} for r in rows]


def revoke(token: str) -> dict:
    with get_db() as db:
        db.execute("DELETE FROM share_links WHERE token=?", (token,))
    return {"revoked": token}
