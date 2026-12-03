"""账户系统与数据隔离的回归测试。

全部在临时库 + 临时策略目录里跑，绝不碰用户的真实 `data/meta/quantlab.db`——
这里的用例会建用户，真建到线上库就等于把平台锁了。
"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.domains.auth import service as auth


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(settings, "strategy_dir", tmp_path / "strategies")
    (tmp_path / "strategies").mkdir()
    from app.infra.db import init_db

    init_db()
    auth.set_current_user(None)
    yield tmp_path
    auth.set_current_user(None)


# ---------------- 密码与会话 ----------------

def test_password_hash_is_salted_and_verifiable(sandbox):
    h1 = auth.hash_password("secret123")
    h2 = auth.hash_password("secret123")
    assert h1 != h2                                  # 随机盐，同密码不同摘要
    assert auth.verify_password("secret123", h1)
    assert not auth.verify_password("wrong", h1)
    assert not auth.verify_password("secret123", "garbage")


def test_password_too_short_rejected(sandbox):
    with pytest.raises(ValueError):
        auth.hash_password("123")


def test_first_user_becomes_admin(sandbox):
    u = auth.create_user("alice", "secret123")
    assert u["role"] == "admin"
    v = auth.create_user("bob", "secret123")
    assert v["role"] == "member"
    assert not auth.verify_password("secret123", "x")


def test_duplicate_username_rejected(sandbox):
    auth.create_user("alice", "secret123")
    with pytest.raises(ValueError):
        auth.create_user("alice", "another123")


def test_login_and_session_lifecycle(sandbox):
    auth.create_user("alice", "secret123")
    r = auth.login("alice", "secret123")
    assert auth.resolve_session(r["token"])["username"] == "alice"
    auth.logout(r["token"])
    assert auth.resolve_session(r["token"]) is None


def test_login_wrong_password(sandbox):
    auth.create_user("alice", "secret123")
    with pytest.raises(ValueError):
        auth.login("alice", "bad")


def test_expired_session_rejected(sandbox):
    auth.create_user("alice", "secret123")
    tok = "expired-token"
    from datetime import datetime, timedelta

    from app.infra.db import get_db

    uid = auth.list_users()[0]["id"]
    past = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    with get_db() as db:
        db.execute("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                   (tok, uid, past, past))
    assert auth.resolve_session(tok) is None


def test_auth_required_only_when_users_exist(sandbox):
    assert auth.auth_required() is False
    auth.create_user("alice", "secret123")
    assert auth.auth_required() is True


# ---------------- 数据隔离 ----------------

def test_current_user_context(sandbox):
    assert auth.current_user_id() is None
    auth.set_current_user({"id": "u_1", "username": "a", "role": "member"})
    assert auth.current_user_id() == "u_1"
    assert not auth.is_admin()
    auth.set_current_user({"id": "u_2", "username": "b", "role": "admin"})
    assert auth.is_admin()


def test_strategy_fork_creates_private_copy(sandbox):
    """内置策略对普通用户只读；fork 之后自己的副本可写。"""
    from app.domains.strategy import repository as repo
    from app.domains.strategy import service as strat

    auth.create_user("admin", "secret123")            # 第一个 = admin
    strat.seed_defaults()
    admin = auth.list_users()[0]

    member = auth.create_user("bob", "secret123")
    auth.set_current_user(member)

    with pytest.raises(PermissionError):
        strat.save_code("mom_20d", "# 改内置策略\n")

    forked = strat.fork_strategy("mom_20d", "my_mom")
    assert forked["id"] == "my_mom"
    # 私有策略目录名 = 用户 id（本身就是 u_xxxx），不再叠一层 "u_"
    assert (sandbox / "strategies" / member["id"] / "my_mom" / "strategy.py").exists()

    # 自己的可以改
    strat.save_code("my_mom", forked["code"] + "\n# tweak\n")
    assert "tweak" in repo.read_code("my_mom")

    # 内置那份没被污染
    auth.set_current_user(admin)
    assert "tweak" not in repo.read_code("mom_20d")


def test_strategy_list_merges_private_over_shared(sandbox):
    from app.domains.strategy import service as strat

    auth.create_user("admin", "secret123")
    strat.seed_defaults()
    admin = auth.list_users()[0]
    auth.set_current_user(admin)
    strat.fork_strategy("mom_20d", "mom_20d")          # admin 覆盖成自己的

    ids = [m["id"] for m in strat.list_strategies()]
    assert ids.count("mom_20d") == 1                   # 不重复列


# ---------------- 个人资料与改密码（P8 补的账户页面） ----------------

def test_update_display_name_falls_back_to_username(sandbox):
    u = auth.create_user("zhang", "secret123", "member", "小张")
    assert auth.update_profile(u["id"], "老张")["display_name"] == "老张"
    # 清空显示名不能留空串，回退到用户名（否则右上角会显示一片空白）
    assert auth.update_profile(u["id"], "  ")["display_name"] == "zhang"


def test_change_password_requires_old_password(sandbox):
    u = auth.create_user("li", "secret123")
    with pytest.raises(ValueError, match="旧密码"):
        auth.change_password(u["id"], "wrong-old", "newsecret")
    auth.change_password(u["id"], "secret123", "newsecret")
    with pytest.raises(ValueError):                  # 旧密码已失效
        auth.login("li", "secret123")
    assert auth.login("li", "newsecret")["token"]


def test_change_password_drops_existing_sessions(sandbox):
    u = auth.create_user("wang", "secret123")
    token = auth.login("wang", "secret123")["token"]
    assert auth.resolve_session(token)
    auth.change_password(u["id"], "secret123", "another123")
    # 改完密码，别处登着的 token 必须立刻失效 —— 否则改密码防不住已经泄出去的会话
    assert auth.resolve_session(token) is None


def test_change_password_rejects_short_new(sandbox):
    u = auth.create_user("zhao", "secret123")
    with pytest.raises(ValueError, match="6"):
        auth.change_password(u["id"], "secret123", "123")


def test_page_and_assets_not_blocked_by_auth(sandbox):
    """开鉴权后页面本身必须还能拿到：中间件只该拦 /api，不该拦 /settings 和 js/css。

    这条是真实踩过的坑——登录后刷新任何子路由，浏览器拿到的是 401 JSON；
    打包的 js 也被拦，整站白屏，用户以为"页面根本没有"。
    """
    from fastapi.testclient import TestClient
    from app.main import app

    auth.create_user("admin", "secret123", "admin")
    with TestClient(app) as c:
        assert c.get("/api/system/dashboard").status_code == 401     # 接口该拦
        r = c.get("/settings")
        assert r.status_code != 401, "SPA 路由被鉴权中间件挡了"
        assert c.get("/assets/not-exist.js").status_code != 401, "静态资源被鉴权中间件挡了"
