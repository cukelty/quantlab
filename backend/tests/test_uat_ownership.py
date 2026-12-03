"""UAT 发现的两条归属/隔离缺陷的回归测试（docs/41）。

背景（都是实测出来的，不是推测）：
- 成员 A 在页面上跑完一次回测，接口返回了 run_id，但 A 自己的列表里**看不到它**；
- 成员 B 拿这个 run_id 能直接 `GET` 到 A 的结果（200），还能 `PATCH` 改 A 的标签（200）。

根因两条，互相叠加：
1. run 行是在**任务线程**里写的，那里没有请求上下文（ContextVar 不跨线程），
   `auth.current_user_id()` 返回 None → `user_id='local'`；
2. 可见性判断把 `'local'` 当成"公共老数据"放行 —— 于是任何成员都能读写它。

修法：
- `TaskContext.owner` 在任务启动时从 `tasks.owner_id` 带进来，run 落库用它；
- run_id 的配置哈希在多用户模式里带上 owner（两个人相同配置是两次独立回测，
  不能共用一条记录，否则 B 会命中 A 的缓存）；
- 去掉 `'local'` 豁免（老数据在首个管理员建号时已经被划走，不再需要这条）。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest

from app.core.config import settings
from app.domains.auth import service as auth
from app.infra.tasks import TaskContext, TaskRunner


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(settings, "run_dir", tmp_path / "runs")
    (tmp_path / "runs").mkdir()
    from app.infra.db import init_db

    init_db()
    auth.set_current_user(None)
    yield tmp_path
    auth.set_current_user(None)


def _as(uid: str, role: str = "member") -> None:
    auth.set_current_user({"id": uid, "username": uid, "role": role})


def _load_script(name: str):
    """仓库根的 scripts/ 不在 backend 的 sys.path 里，按路径直接加载。"""
    import importlib.util

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(name, root / "scripts" / "audit" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sqlite3_connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _insert_run(rid: str, owner: str) -> None:
    from app.infra.db import get_db

    d = settings.run_dir / rid
    d.mkdir(parents=True, exist_ok=True)
    (d / "result.json").write_text(json.dumps({"metrics": {}, "timeline": []}), encoding="utf-8")
    with get_db() as db:
        db.execute(
            """INSERT INTO runs(id,strategy_id,strategy_version,params,universe,start_date,end_date,
                 cost_config,status,result_path,created_at,user_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rid, "buy_hold", "1.0", "{}", "demo", "2024-01-01", "2024-12-31",
             "{}", "success", f"{rid}/result.json", "2026-01-01T00:00:00", owner),
        )


# ---------------- 1. run_id 在多用户模式下按 owner 分开 ----------------

def test_run_id_is_per_user_when_owner_known(monkeypatch):
    from app.domains.backtest import service

    monkeypatch.setattr(service, "data_snapshot_id", lambda: "snap")
    base = dict(sid="mom_20d", version="v1", params={"lookback": 20}, universe="demo",
                start="2024-01-01", end="2026-11-30", cost={})

    assert service.compute_run_id(**base) == service.compute_run_id(**base), "同配置同归属必须稳定"
    a = service.compute_run_id(**base, owner="u_alice")
    b = service.compute_run_id(**base, owner="u_bob")
    assert a != b, "两个人相同配置共用一个 run_id，等于 B 命中 A 的缓存并继承 A 的归属"
    assert a == service.compute_run_id(**base, owner="u_alice")


def test_run_id_unchanged_for_single_machine(monkeypatch):
    """单机模式（owner=None）不进哈希：历史 run_id 不能因为这次改动全部失效。"""
    from app.domains.backtest import service

    monkeypatch.setattr(service, "data_snapshot_id", lambda: "snap")
    base = dict(sid="mom_20d", version="v1", params={"lookback": 20}, universe="demo",
                start="2024-01-01", end="2026-11-30", cost={})
    assert service.compute_run_id(**base, owner=None) == service.compute_run_id(**base)
    assert service.compute_run_id(**base, owner="") == service.compute_run_id(**base)


# ---------------- 2. 任务线程要带上 owner ----------------

def test_task_context_carries_owner_into_worker(sandbox):
    """任务线程里没有 ContextVar；owner 必须从 tasks 表读进 TaskContext。"""
    from app.infra.db import get_db

    runner = TaskRunner(max_workers=1)
    seen = {}

    def handler(ctx: TaskContext, payload: dict) -> dict:
        seen["owner"] = ctx.owner
        return {"ok": True}

    runner.register("backtest.run", handler)
    _as("u_alice")
    task_id = runner.submit("backtest.run", {"x": 1})
    runner._run(task_id, "backtest.run", {"x": 1}, runner._cancel_flags.get(task_id) or __import__("threading").Event())
    assert seen["owner"] == "u_alice"
    with get_db() as db:
        row = db.execute("SELECT owner_id FROM tasks WHERE id=?", (task_id,)).fetchone()
    assert row["owner_id"] == "u_alice"


# ---------------- 3. 'local' 不再是公共数据 ----------------

def test_local_run_is_not_public_for_members(sandbox):
    """user_id='local' 的老记录（迁移前/无主）不能被任何成员直接读到。"""
    from app.domains.backtest import service, router as bt_router
    from fastapi import HTTPException

    _insert_run("localrun01", "local")
    _as("u_bob")
    assert service.get_run("localrun01") is None
    with pytest.raises(HTTPException) as ei:
        bt_router.patch_run_meta("localrun01", bt_router.RunMetaRequest(tags=["x"]))
    assert ei.value.status_code == 404


def test_member_cannot_read_or_tag_other_members_run(sandbox):
    from app.domains.backtest import service, router as bt_router
    from app.domains.backtest.router import RunMetaRequest
    from fastapi import HTTPException

    _insert_run("alicerun01", "u_alice")
    _as("u_bob")
    assert service.get_run("alicerun01") is None
    with pytest.raises(HTTPException) as ei:
        bt_router.patch_run_meta("alicerun01", RunMetaRequest(tags=["stolen"]))
    assert ei.value.status_code == 404

    _as("u_alice")
    assert service.get_run("alicerun01") is not None
    assert [r["id"] for r in service.list_runs()] == ["alicerun01"]


# ---------------- 4. 历史 'local' 行的归属补回（有证据才补） ----------------

def test_backfill_owner_only_from_task_evidence(sandbox):
    bf = _load_script("backfill_run_owner")

    from app.infra.db import get_db

    _insert_run("has_task01", "local")
    _insert_run("no_task001", "local")
    with get_db() as db:
        db.execute(
            "INSERT INTO tasks(id,type,status,payload,result,owner_id,created_at) VALUES(?,?,?,?,?,?,?)",
            ("t1", "backtest.run", "success", "{}",
             json.dumps({"run_id": "has_task01"}), "u_alice", "2026-01-01T00:00:00"),
        )

    fixable, orphans = bf.plan(sqlite3_connect(settings.db_path))
    assert [r["run_id"] for r in fixable] == ["has_task01"]
    assert fixable[0]["to"] == "u_alice"
    assert [r["run_id"] for r in orphans] == ["no_task001"], "没有任务证据的行不能瞎猜归属"

    assert bf.main(["--db", str(settings.db_path), "--apply"]) == 0
    with get_db() as db:
        rows = dict(db.execute("SELECT id, user_id FROM runs").fetchall())
    assert rows["has_task01"] == "u_alice"
    assert rows["no_task001"] == "local"


# ---------------- 5. 用户私有策略目录的命名 ----------------

def test_private_strategy_root_is_user_id_and_migrates_legacy(sandbox, monkeypatch, tmp_path):
    """目录名必须是 u_xxxx 本身：以前写成 f"u_{uid}" 落出 u_u_9cc…，跟"u_ 前缀
    是用户私有"的判定撞车，契约检查也差点把它当内置策略。"""
    from app.domains.strategy import repository as repo

    monkeypatch.setattr(settings, "strategy_dir", tmp_path / "strategies")
    assert repo.root_for("u_alice") == tmp_path / "strategies" / "u_alice"

    legacy = tmp_path / "strategies" / "u_u_alice" / "my_mom"
    legacy.mkdir(parents=True)
    (legacy / "strategy.py").write_text("# 老目录里的策略\n", encoding="utf-8")

    d = repo.root_for("u_alice")
    assert (d / "my_mom" / "strategy.py").exists(), "老目录要就地搬家，不能把用户上传的策略丢掉"
    assert not (tmp_path / "strategies" / "u_u_alice").exists()


# ---------------- 6. 任务线程必须认得"我是谁"（成员私有策略能跑） ----------------

def test_worker_thread_resolves_member_private_strategy(sandbox, monkeypatch):
    """B 的阻断点：成员把自己上传的策略放私有目录，任务线程里 current_user_id() 为 None
    → 只在共享目录找 → FileNotFoundError: uat_rev5，回测一提交就挂。"""
    from app.domains.strategy import repository as repo
    from app.domains.strategy import service as strat

    monkeypatch.setattr(settings, "strategy_dir", sandbox / "strategies")
    d = repo.root_for("u_bob") / "my_rev5"
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps(
        {"id": "my_rev5", "name": "5日反转", "version": "1.0",
         "params_schema": {"properties": {"lookback": {"type": "integer", "default": 5}}}},
        ensure_ascii=False), encoding="utf-8")
    (d / "strategy.py").write_text(
        "class Strategy:\n    def __init__(self, params=None):\n        self.params = params or {}\n"
        "    def generate(self, ctx):\n        raise NotImplementedError\n", encoding="utf-8")

    runner = TaskRunner(max_workers=1)
    seen = {}

    def handler(ctx: TaskContext, payload: dict) -> dict:
        seen["me"] = auth.current_user_id()
        seen["meta_id"] = strat.get_strategy("my_rev5")["id"]
        return {}

    runner.register("backtest.run", handler)
    _as("u_bob")
    task_id = runner.submit("backtest.run", {})
    runner._run(task_id, "backtest.run", {}, threading.Event())

    assert seen["me"] == "u_bob"
    assert seen["meta_id"] == "my_rev5", "任务线程认不出用户 → 只能去共享目录找，成员策略必挂"
    assert auth.current_user_id() is None, "线程是复用的，身份必须清掉，否则下一个任务冒用上一个人的权限"


def test_worker_thread_unknown_owner_leaves_no_identity(sandbox):
    """系统任务（owner 为空）不该继承任何身份。"""
    from app.infra.db import get_db

    runner = TaskRunner(max_workers=1)
    runner.register("market.update", lambda ctx, p: {})
    with get_db() as db:
        db.execute(
            "INSERT INTO tasks(id,type,status,payload,created_at) VALUES(?,?,?,?,?)",
            ("sys001", "market.update", "queued", "{}", "2026-01-01T00:00:00"),
        )
    auth.set_current_user(None)
    runner._run("sys001", "market.update", {}, threading.Event())
    assert auth.current_user_id() is None


def test_sweep_failed_combo_closes_its_running_row(monkeypatch):
    """扫描里某个组合炸了，它 INSERT 的那行 running 必须就地标 failed。

    UAT-B 实测：报错的组合在 runs 表里留了永久 running 行（968b80cd0fa469a5 等），
    界面上永远显示"正在跑"，分不清是被中断还是真卡住。
    """
    import sqlite3

    from app.core.config import settings
    from app.domains.backtest import service
    from app.infra.db import get_db
    from app.infra.tasks import TaskContext

    def boom(ctx, payload):
        rid = f"boom{payload['params']['lookback']}"
        with get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO runs (id, strategy_id, params, universe, status, user_id, created_at)"
                " VALUES (?,?,?,?,'running',?,?)",
                (rid, payload["strategy_id"], "{}", "demo", "local", service._now()),
            )
        ctx.run_id = rid
        raise RuntimeError("策略在执行期崩了")

    monkeypatch.setattr(service, "run_backtest_task", boom)
    monkeypatch.setattr("app.domains.backtest.significance.deflated_sharpe",
                        lambda *a, **k: 0.4)
    ctx = TaskContext(task_id="sweepfail1", payload={}, owner=None)
    res = service.run_sweep_task(ctx, {"strategy_id": "reversal_1m",
                                       "param_grid": {"lookback": [3, 5]},
                                       "universe": "demo"})
    assert len(res["rows"]) == 2 and all(r.get("error") for r in res["rows"])
    conn = sqlite3.connect(settings.db_path)
    # 只数本次插入的两行（测试库是真实库副本，可能带历史 running 行）
    left = conn.execute("SELECT count(*) FROM runs WHERE status='running' AND id LIKE 'boom%'").fetchone()[0]
    failed = conn.execute("SELECT count(*) FROM runs WHERE status='failed' AND id LIKE 'boom%'").fetchone()[0]
    conn.close()
    assert left == 0 and failed == 2
