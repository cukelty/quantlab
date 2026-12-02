"""多用户隔离与静态资源越界的回归测试。

这几条都是审计里实测出来的洞：修完之后必须留下测试，
否则下次重构路由/查询时很容易又退回去。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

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


def _user(uid: str, role: str) -> dict:
    return {"id": uid, "username": uid, "role": role}


# ---------------- 回测收藏/标签：不能按 id 改别人的 ----------------

def test_set_run_meta_rejects_other_users_run(sandbox):
    from app.domains.backtest import service
    from app.infra.db import get_db

    with get_db() as db:
        db.execute("INSERT INTO runs(id,user_id,strategy_id,status,created_at) VALUES(?,?,?,?,?)",
                   ("r1", "u_alice", "buy_hold", "success", "2026-01-01T00:00:00"))

    auth.set_current_user(_user("u_bob", "member"))
    with pytest.raises(ValueError):
        service.set_run_meta("r1", favorite=True)

    auth.set_current_user(_user("u_alice", "member"))
    assert service.set_run_meta("r1", favorite=True)["favorite"] is True

    auth.set_current_user(_user("u_admin", "admin"))
    assert service.set_run_meta("r1", tags=["x"])["tags"] == ["x"]


# ---------------- 纸面账户：按 id 读写也要过 owner ----------------

def _insert_account(aid: str, owner: str) -> None:
    from app.infra.db import get_db

    with get_db() as db:
        db.execute(
            """INSERT INTO paper_accounts(id,strategy_id,params,universe,cash,created_at,updated_at,owner_id)
               VALUES(?,?,?,?,?,?,?,?)""",
            (aid, "buy_hold", "{}", "demo", 100000, "2026-01-01", "2026-01-01", owner),
        )


def test_paper_account_requires_owner(sandbox):
    from app.domains.paper import service

    _insert_account("acc1", "u_alice")

    auth.set_current_user(_user("u_bob", "member"))
    with pytest.raises(ValueError):
        service.require_visible("acc1")
    # 列表里也不应该出现
    assert all(a["id"] != "acc1" for a in service.list_accounts())

    auth.set_current_user(_user("u_alice", "member"))
    assert service.require_visible("acc1")["id"] == "acc1"

    auth.set_current_user(_user("u_admin", "admin"))
    assert service.require_visible("acc1")["id"] == "acc1"


# ---------------- 实盘：全链校验只给管理员 ----------------

def test_audit_verify_is_admin_only(sandbox):
    from app.domains.live.router import _require_admin

    # 单机模式（没有用户）不设门槛
    auth.set_current_user(None)
    _require_admin()

    admin = auth.create_user("alice", "secret123")      # 第一个用户自动是管理员
    member = auth.create_user("bob", "secret123")
    assert admin["role"] == "admin" and member["role"] == "member"

    auth.set_current_user(member)
    with pytest.raises(HTTPException) as exc:
        _require_admin()
    assert exc.value.status_code == 403

    auth.set_current_user(admin)
    _require_admin()


# ---------------- 静态托管：不能靠 ../ 读 dist 之外的文件 ----------------

def test_spa_does_not_serve_files_outside_dist():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.get("/..%2F..%2Fbackend%2Fapp%2Fcore%2Fconfig.py")
        assert r.status_code == 200
        assert "全局配置" not in r.text          # 以前这里直接把源码吐出来了
        assert 'id="root"' in r.text             # 现在回落到前端入口


# ---------------- 实盘：按账户归属，而不是一刀切管理员 ----------------

def _insert_live_order(cid: str, account_id: str) -> None:
    from app.infra.db import get_db

    with get_db() as db:
        db.execute(
            """INSERT INTO live_orders(id,account_id,symbol,side,shares,ref_price,status,
                                      signal_date,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (cid, account_id, "600519", "buy", 100, 1500.0, "pending",
             "2026-01-01", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )


def test_live_orders_and_audit_are_owner_scoped(sandbox):
    from app.domains.live import audit as live_audit
    from app.domains.live import service as live

    auth.create_user("root", "secret123")              # 第一个用户是管理员
    alice = auth.create_user("alice", "secret123")
    bob = auth.create_user("bob", "secret123")

    _insert_account("accA", alice["id"])
    _insert_account("accB", bob["id"])
    _insert_live_order("ordA", "accA")
    _insert_live_order("ordB", "accB")
    live_audit.append("preview", ref="accA", actor=alice["id"], detail={})
    live_audit.append("fill", ref="ordA", actor=alice["id"], detail={})
    live_audit.append("preview", ref="accB", actor=bob["id"], detail={})

    auth.set_current_user(alice)
    assert live.visible_account_ids() == ["accA"]
    seen = {e["ref"] for e in live_audit.list_entries(accounts=live.visible_account_ids())}
    assert seen == {"accA", "ordA"}

    auth.set_current_user(bob)
    with pytest.raises(ValueError):
        live.orders("accA")
    with pytest.raises(ValueError):
        live.fill("ordA", 100, 1.0)

    # 管理员视角：角色为 admin 即可（用户表非空，auth_required 为真）
    auth.set_current_user({"id": "u_admin", "username": "admin2", "role": "admin"})
    assert live.visible_account_ids() is None
    refs = {e["ref"] for e in live_audit.list_entries()}
    assert {"accA", "accB"} <= refs


# ---------------- 会话：HttpOnly cookie + CSRF ----------------

def test_login_sets_httponly_cookie_and_csrf_blocks_cross_origin(sandbox):
    from fastapi.testclient import TestClient

    from app.main import app

    auth.create_user("alice", "secret123")
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "alice", "password": "secret123"})
        assert r.status_code == 200
        cookie = r.headers.get("set-cookie", "")
        assert "ql_session=" in cookie and "HttpOnly" in cookie

        # 同源写请求：放行（登出成功）
        assert c.post("/api/auth/logout", headers={"Origin": "http://testserver"}).status_code == 200

        # 重新登录后，跨站 Origin 的写请求必须被拒
        c.post("/api/auth/login", json={"username": "alice", "password": "secret123"})
        bad = c.post("/api/system/tasks/nope/cancel", headers={"Origin": "http://evil.example"})
        assert bad.status_code == 403

        # 没有 Origin 也不能靠 Sec-Fetch-Site=cross-site 蒙混过关
        bad2 = c.post("/api/system/tasks/nope/cancel", headers={"Sec-Fetch-Site": "cross-site"})
        assert bad2.status_code == 403

        # 浏览器同源写请求放行
        assert c.post("/api/auth/logout", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_first_admin_claims_legacy_rows(sandbox):
    """建号前的单机数据（owner NULL / 'local'）归第一个管理员，之后对成员不可见。"""
    from app.domains.paper import service as paper
    from app.infra.db import get_db

    with get_db() as db:
        db.execute(
            """INSERT INTO paper_accounts(id,strategy_id,params,universe,cash,created_at,updated_at,owner_id)
               VALUES('legacy','buy_hold','{}','hs300',100000,'2026-01-01','2026-01-01',NULL)"""
        )
        db.execute("INSERT INTO runs(id,user_id,strategy_id,status,created_at) VALUES(?,?,?,?,?)",
                   ("r_legacy", "local", "buy_hold", "success", "2026-01-01T00:00:00"))

    u = auth.create_user("owner", "pw12345678")
    assert u["role"] == "admin"

    with get_db() as db:
        assert db.execute("SELECT owner_id FROM paper_accounts WHERE id='legacy'").fetchone()[0] == u["id"]
        assert db.execute("SELECT user_id FROM runs WHERE id='r_legacy'").fetchone()[0] == u["id"]

    auth.set_current_user(_user("u_member", "member"))
    assert paper.list_accounts() == []
    with pytest.raises(ValueError):
        paper.require_visible("legacy")


def test_live_audit_filters_before_limit(sandbox):
    """全局 200 条之后，成员仍要能看到自己的旧条目；过滤必须下推到 SQL。"""
    from app.domains.live import audit as live_audit

    _insert_account("accA", "u_alice")
    live_audit.append("preview", ref="accA", detail={"n": 1}, actor="u_alice")
    for i in range(250):
        live_audit.append("preview", ref="other", detail={"i": i}, actor="u_other")

    rows = live_audit.list_entries(limit=50, accounts=["accA"])
    assert [r["ref"] for r in rows] == ["accA"]


def test_findings_delete_is_admin_only(sandbox):
    """共享结论允许协作编辑，但删除只给管理员。"""
    from app.domains.system.router import remove_finding

    auth.create_user("admin", "secret123")   # 第一个用户是管理员
    bob = auth.create_user("bob", "secret123")

    auth.set_current_user({"id": bob["id"], "username": "bob", "role": "member"})
    with pytest.raises(HTTPException) as exc:
        remove_finding("does-not-exist")
    assert exc.value.status_code == 403

    auth.set_current_user({"id": "u_admin", "username": "admin", "role": "admin"})
    with pytest.raises(HTTPException) as exc:
        remove_finding("does-not-exist")
    assert exc.value.status_code == 404
