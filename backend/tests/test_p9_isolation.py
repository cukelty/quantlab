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


# ---------------- 实盘：开了鉴权只有管理员能进 ----------------

def test_live_is_admin_only_when_auth_enabled(sandbox):
    from app.domains.live.router import _require_access

    # 单机模式（没有用户）不设门槛
    auth.set_current_user(None)
    _require_access()

    admin = auth.create_user("alice", "secret123")      # 第一个用户自动是管理员
    member = auth.create_user("bob", "secret123")
    assert admin["role"] == "admin" and member["role"] == "member"

    auth.set_current_user(member)
    with pytest.raises(HTTPException) as exc:
        _require_access()
    assert exc.value.status_code == 403

    auth.set_current_user(admin)
    _require_access()


# ---------------- 静态托管：不能靠 ../ 读 dist 之外的文件 ----------------

def test_spa_does_not_serve_files_outside_dist():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.get("/..%2F..%2Fbackend%2Fapp%2Fcore%2Fconfig.py")
        assert r.status_code == 200
        assert "全局配置" not in r.text          # 以前这里直接把源码吐出来了
        assert 'id="root"' in r.text             # 现在回落到前端入口
