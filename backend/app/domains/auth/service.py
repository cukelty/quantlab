"""账户系统（B 档）：多用户、会话、数据隔离。

定位先说清楚：这是**一个人在自己电脑上招呼三五个人用**的账户系统，不是互联网产品的
账号体系。所以刻意做了这些取舍：

- 密码用标准库 pbkdf2_hmac(sha256, 20 万轮) + 每用户随机盐，不引入 passlib/bcrypt 依赖。
  本地单机、登录频率极低，20 万轮足够；盐存在 hash 里（`pbkdf2$轮数$盐$摘要`）。
- 会话是服务端存表的随机 token，不是 JWT。理由：要能"踢人下线"、要能看谁在线，
  JWT 的免状态优势在这里没用，而撤销能力很值钱。
- 只有两种角色：`admin` 和 `member`。admin 能建用户、能看所有人的回测；
  member 只能看自己的。够用，不做细粒度权限。
- 没人的时候不锁门：`users` 表为空时系统完全开放（等同单机模式），
  一旦建了第一个用户，立刻进入需要登录的模式。这样老用户升级不被打断。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from contextvars import ContextVar
from datetime import datetime, timedelta

from app.infra.db import get_db

SESSION_TTL_HOURS = 24 * 7
PBKDF2_ROUNDS = 200_000
ROLES = ("admin", "member")

# 请求级上下文：由中间件写入，服务层直接读取，避免每个路由都加 request 参数
_current_user: ContextVar[dict | None] = ContextVar("current_user", default=None)


# ---------------------------------------------------------------- 上下文

def set_current_user(user: dict | None) -> None:
    _current_user.set(user)


def current_user() -> dict | None:
    return _current_user.get()


def current_user_id() -> str | None:
    u = _current_user.get()
    return u["id"] if u else None


def current_username() -> str:
    u = _current_user.get()
    return u["username"] if u else "local"


def is_admin() -> bool:
    u = _current_user.get()
    return bool(u and u.get("role") == "admin")


# ---------------------------------------------------------------- 密码

def hash_password(password: str) -> str:
    if len(password) < 6:
        raise ValueError("密码至少 6 位")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ROUNDS).hex()
    return f"pbkdf2${PBKDF2_ROUNDS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt, digest = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2":
        return False
    calc = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
    return hmac.compare_digest(calc, digest)


# ---------------------------------------------------------------- 用户

def count_users() -> int:
    with get_db() as db:
        return int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def auth_required() -> bool:
    """表里有人才需要登录。"""
    return count_users() > 0


def create_user(username: str, password: str, role: str = "member",
                display_name: str | None = None) -> dict:
    username = (username or "").strip().lower()
    if not username or len(username) < 2:
        raise ValueError("用户名至少 2 个字符")
    if role not in ROLES:
        raise ValueError(f"角色必须是 {ROLES}")
    first_user = count_users() == 0
    if first_user:
        role = "admin"                       # 第一个用户必然是管理员
    uid = "u_" + secrets.token_hex(6)
    with get_db() as db:
        exists = db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
        if exists:
            raise ValueError(f"用户名已存在：{username}")
        db.execute(
            """INSERT INTO users(id, username, display_name, password_hash, role, created_at)
               VALUES(?,?,?,?,?,?)""",
            (uid, username, display_name or username, hash_password(password), role,
             datetime.now().isoformat(timespec="seconds")),
        )
        if first_user:
            # 建号前是"单机模式"：所有历史数据没有归属。第一个管理员就是这台机器的主人，
            # 把 runs/paper_accounts 的 local/NULL 记录划给他——否则这些记录会对所有成员可见。
            db.execute("UPDATE runs SET user_id=? WHERE user_id IS NULL OR user_id='local'", (uid,))
            db.execute(
                "UPDATE paper_accounts SET owner_id=? WHERE owner_id IS NULL OR owner_id='local'",
                (uid,),
            )
            # 任务与实验同理：任务 payload/result、实验备注都是研究内容，
            # 老记录（owner 为空）归首个管理员，成员看不到。
            db.execute("UPDATE tasks SET owner_id=? WHERE owner_id IS NULL", (uid,))
            db.execute("UPDATE experiments SET owner_id=? WHERE owner_id IS NULL", (uid,))
    return {"id": uid, "username": username, "role": role,
            "display_name": display_name or username}


def get_user(uid: str) -> dict | None:
    with get_db() as db:
        r = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d.pop("password_hash", None)
    return d


def list_users() -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            """SELECT id, username, display_name, role, created_at FROM users
               ORDER BY created_at"""
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["runs"] = int(db.execute(
                "SELECT COUNT(*) FROM runs WHERE user_id=?", (d["id"],)).fetchone()[0])
            out.append(d)
    return out


def update_profile(uid: str, display_name: str | None = None) -> dict:
    """改自己的显示名。空串按"清掉"处理，回退到用户名。"""
    with get_db() as db:
        row = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
        if not row:
            raise ValueError("用户不存在")
        name = (display_name or "").strip() or row["username"]
        db.execute("UPDATE users SET display_name=? WHERE id=?", (name, uid))
    return get_user(uid) or {}


def change_password(uid: str, old_password: str, new_password: str) -> None:
    """本人改密码：必须验旧密码。

    管理员走 set_password 重置；本人走这里 —— 少了旧密码校验，
    任何拿到已登录会话的人都能直接改掉密码把号锁死。
    """
    if not new_password or len(new_password) < 6:
        raise ValueError("新密码至少 6 位")
    with get_db() as db:
        r = db.execute("SELECT password_hash FROM users WHERE id=?", (uid,)).fetchone()
        if not r:
            raise ValueError("用户不存在")
        if not verify_password(old_password or "", r["password_hash"]):
            raise ValueError("旧密码不正确")
        db.execute("UPDATE users SET password_hash=? WHERE id=?",
                   (hash_password(new_password), uid))
    # 改密码后作废所有会话（包括当前这个以外的地方登着的），让别人手里的 token 立即失效
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


def set_password(uid: str, password: str, revoke_sessions: bool = True) -> None:
    """管理员重置密码。

    重置后必须吊销该用户的全部会话：否则管理员"帮他改回密码"之后，
    之前拿到会话的人仍然在线 —— 重置就只是改了下次登录的密码而已。
    """
    if not password or len(password) < 6:
        raise ValueError("新密码至少 6 位")
    with get_db() as db:
        db.execute("UPDATE users SET password_hash=? WHERE id=?",
                   (hash_password(password), uid))
    if revoke_sessions:
        with get_db() as db:
            db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


def delete_user(uid: str) -> None:
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        db.execute("DELETE FROM users WHERE id=?", (uid,))


def ensure_admin(username: str, password: str) -> dict:
    """启动时兜底：如果表里没人但配置了账号密码，就用它建第一个管理员。"""
    if count_users() > 0:
        return {}
    if not (username and password):
        return {}
    try:
        return create_user(username, password, "admin")
    except ValueError:
        return {}


# ---------------------------------------------------------------- 登录限流

_attempts: dict[str, list[float]] = {}
MAX_ATTEMPTS = 5
WINDOW_SECONDS = 60


def throttle_key(ip: str, username: str) -> str:
    return f"{ip}|{(username or '').strip().lower()}"


def check_throttle(key: str) -> int:
    """返回还需等待的秒数；0 表示可以尝试。纯内存、进程级，够本机用。"""
    import time

    now = time.time()
    hits = [t for t in _attempts.get(key, []) if now - t < WINDOW_SECONDS]
    _attempts[key] = hits
    if len(hits) >= MAX_ATTEMPTS:
        return int(WINDOW_SECONDS - (now - hits[0])) + 1
    return 0


def record_failure(key: str) -> None:
    import time

    _attempts.setdefault(key, []).append(time.time())


def clear_attempts(key: str) -> None:
    _attempts.pop(key, None)


# ---------------------------------------------------------------- 会话

def login(username: str, password: str) -> dict:
    with get_db() as db:
        r = db.execute("SELECT * FROM users WHERE username=?",
                       ((username or "").strip().lower(),)).fetchone()
        if not r or not verify_password(password, r["password_hash"]):
            raise ValueError("用户名或密码错误")
        token = secrets.token_urlsafe(24)
        expires = datetime.now() + timedelta(hours=SESSION_TTL_HOURS)
        db.execute(
            "INSERT INTO sessions(token, user_id, created_at, expires_at) VALUES(?,?,?,?)",
            (token, r["id"], datetime.now().isoformat(timespec="seconds"),
             expires.isoformat(timespec="seconds")),
        )
    return {"token": token, "expires_at": expires.isoformat(timespec="seconds"),
            "user": {"id": r["id"], "username": r["username"], "role": r["role"],
                     "display_name": r["display_name"]}}


def resolve_session(token: str | None) -> dict | None:
    if not token:
        return None
    now = datetime.now().isoformat(timespec="seconds")
    with get_db() as db:
        r = db.execute(
            """SELECT u.id,u.username,u.display_name,u.role,s.expires_at
               FROM sessions s JOIN users u ON u.id=s.user_id
               WHERE s.token=? AND s.expires_at > ?""",
            (token, now),
        ).fetchone()
    return dict(r) if r else None


def logout(token: str | None) -> None:
    if not token:
        return
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (token,))


def purge_expired() -> int:
    with get_db() as db:
        cur = db.execute("DELETE FROM sessions WHERE expires_at <= ?",
                         (datetime.now().isoformat(timespec="seconds"),))
        return cur.rowcount or 0
