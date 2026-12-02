"""第二轮专家评审（安全/后端 + 前端方法论）的回归测试。

每条对应一个实测过的洞或口径 bug，测试名里写清"为什么需要这条"，
避免下次重构又把门去掉：
- 归因重算可改他人 run（A-H1）
- 报告页门控误用遗留 auth_password（A-M3）
- 本人重置密码旁路旧密码、不清会话（A-M5）
- /bars 路径穿越（A-M6）
- 任务/实验无归属（A-M1 / A-M2）
- 数据同步端点不限管理员（A-M4）
- result.json 非原子写 + 解析无兜底（A-L4）
- 任务失败后 runs 悬挂 running（A-L5）
- quality_value 声明 quarterly 但引擎不实现（B-H1）
- dual_ma 未约束 fast<slow、value_quality w_value 无边界（B-L2 / B-L3）
- walk-forward 取错换手键（B-M1）
- 扫描 DSR 的形状统计量取错行（B-M2）
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.domains.auth import service as auth


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(settings, "strategy_dir", tmp_path / "strategies")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "run_dir", tmp_path / "data" / "runs")
    (tmp_path / "strategies").mkdir()
    (tmp_path / "data" / "runs").mkdir(parents=True)
    from app.infra.db import init_db

    init_db()
    auth.set_current_user(None)
    yield tmp_path
    auth.set_current_user(None)


def _as(uid: str, role: str = "member") -> None:
    auth.set_current_user({"id": uid, "username": uid, "role": role})


def _insert_run(rid: str, owner: str, payload: dict | None = None) -> None:
    from app.infra.db import get_db

    d = settings.run_dir / rid
    d.mkdir(parents=True, exist_ok=True)
    (d / "result.json").write_text(json.dumps(payload or {"metrics": {}, "timeline": []}),
                                   encoding="utf-8")
    with get_db() as db:
        db.execute(
            """INSERT INTO runs(id,strategy_id,strategy_version,params,universe,start_date,end_date,
                 cost_config,status,result_path,created_at,user_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (rid, "buy_hold", "1.0", "{}", "demo", "2024-01-01", "2024-12-31",
             "{}", "success", f"{rid}/result.json", "2026-01-01T00:00:00", owner),
        )


# ---------------- A-H1：归因重算不能改别人的 run ----------------

def test_attribution_rejects_other_users_run(sandbox):
    from app.domains.backtest import router as bt_router

    _insert_run("abcdef1234", "u_admin", {"timeline": [{"date": "2024-01-02", "equity": 1e6}]})
    _as("u_bob")
    with pytest.raises(HTTPException) as ei:
        bt_router.recompute_attribution_endpoint("abcdef1234")
    assert ei.value.status_code == 404
    # 目标文件没被改写：只有原始 timeline，没有 attribution 段
    data = json.loads((settings.run_dir / "abcdef1234" / "result.json").read_text())
    assert "attribution" not in data


def test_attribution_rejects_path_traversal(sandbox):
    from app.domains.backtest import service

    with pytest.raises(RuntimeError):
        service.recompute_attribution("../../etc")


def test_attribution_writes_atomically(sandbox):
    from app.domains.backtest import service

    _insert_run("abcdef5678", "u_admin", {"timeline": [
        {"date": "2024-01-02", "equity": 1e6}, {"date": "2024-01-03", "equity": 1.01e6}]})
    _as("u_admin", "admin")
    service.recompute_attribution("abcdef5678")
    d = settings.run_dir / "abcdef5678"
    assert json.loads((d / "result.json").read_text())["attribution"]
    assert not list(d.glob("*.tmp")), "临时文件没清干净，原子写在原地留了垃圾"


# ---------------- A-M3：报告页必须跟"是否要求登录"走 ----------------

def test_report_requires_login_without_share_token(sandbox):
    from fastapi.testclient import TestClient

    from app.main import app

    auth.create_user("alice", "secret123")          # → 账号模式，auth_required() 为真
    _insert_run("rpt00001", auth.current_user_id() or "alice")
    with TestClient(app) as c:
        c.cookies.clear()
        r = c.get("/api/report/rpt00001")
        assert r.status_code == 401, "账号模式下匿名应该拿不到报告"


# ---------------- A-M5：重置密码的语义 ----------------

def test_self_password_reset_endpoint_is_admin_only(sandbox):
    from app.domains.auth.router import PasswordRequest, reset_password

    auth.create_user("alice", "secret123")
    bob = auth.create_user("bob", "secret123")
    _as(bob["id"])
    with pytest.raises(HTTPException) as ei:
        reset_password(bob["id"], PasswordRequest(password="newpass123"))
    assert ei.value.status_code == 403


def test_admin_reset_revokes_sessions(sandbox):
    auth.create_user("alice", "secret123")
    bob = auth.create_user("bob", "secret123")
    sess = auth.login("bob", "secret123")["token"]
    assert auth.resolve_session(sess)
    auth.set_password(bob["id"], "newpass123")
    assert auth.resolve_session(sess) is None, "重置密码后旧会话必须失效"


# ---------------- A-M6：bars 路径白名单 ----------------

def test_bars_rejects_path_traversal(sandbox):
    from app.domains.market import service

    with pytest.raises(ValueError):
        service.bars("../../evil", "2024-01-01", "2024-02-01")
    with pytest.raises(ValueError):
        service.bars("600519", "2024-01-01", "2024-02-01", market="../x")
    # 正常代码仍可读（文件不存在时返回空列表，不是异常）
    assert service.bars("600519", "2024-01-01", "2024-02-01") == []


# ---------------- A-M1：任务归属 ----------------

def test_tasks_are_scoped_to_owner(sandbox):
    from app.infra.db import get_db
    from app.infra.tasks import runner

    with get_db() as db:
        db.executemany(
            "INSERT INTO tasks(id,type,status,owner_id,created_at) VALUES(?,?,?,?,?)",
            [("t_admin", "backtest.run", "success", "u_admin", "2026-01-01T00:00:00"),
             ("t_bob", "backtest.run", "success", "u_bob", "2026-01-02T00:00:00")],
        )
    bob_list = [t["id"] for t in runner.list(50, owner="u_bob")]
    assert bob_list == ["t_bob"]
    assert runner.get("t_admin", owner="u_bob") is None
    assert runner.get("t_admin", owner="u_admin", see_all=True)["id"] == "t_admin"
    assert runner.cancel("t_admin", owner="u_bob") is False
    assert runner.purge(("success",), owner="u_bob") == 1
    with get_db() as db:
        left = {r["id"] for r in db.execute("SELECT id FROM tasks")}
    assert left == {"t_admin"}


# ---------------- A-M2：实验归属 ----------------

def test_experiments_are_scoped_to_owner(sandbox):
    from app.domains.experiment.router import SaveRequest, saved, save
    from app.infra.db import get_db

    _as("u_alice")
    save(SaveRequest(name="alice-exp", note="private", run_ids=["r1"]))
    _as("u_bob")
    assert saved() == [], "成员能看到别人的实验名/备注就是串数据"
    save(SaveRequest(name="bob-exp", run_ids=["r2"]))
    mine = saved()
    assert [e["name"] for e in mine] == ["bob-exp"]
    _as("u_alice", "admin")
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) n FROM experiments").fetchone()["n"] == 2


# ---------------- A-M4：数据写入端点限管理员 ----------------

def test_market_sync_requires_admin(sandbox):
    from app.domains.market.router import sync_index
    from app.domains.market.universe_router import ImportRequest, import_members

    auth.create_user("alice", "secret123")
    bob = auth.create_user("bob", "secret123")
    _as(bob["id"])
    with pytest.raises(HTTPException) as ei:
        sync_index("000300")
    assert ei.value.status_code == 403
    with pytest.raises(HTTPException):
        import_members(ImportRequest(universe="demo", rows=[]))
    _as(bob["id"], "admin")     # 管理员放行（这里只验权限判断，不真去联网拉数）
    assert import_members(ImportRequest(universe="demo", rows=[])) is not None


# ---------------- A-L4：坏 result.json 不能让接口 500 ----------------

def test_corrupt_result_json_degrades(sandbox):
    from app.domains.backtest import service

    _insert_run("corrupt01", "u_admin")
    (settings.run_dir / "corrupt01" / "result.json").write_text("{not json", encoding="utf-8")
    _as("u_admin", "admin")
    d = service.get_run("corrupt01")
    assert d is not None and d["result"] is None and d["result_corrupt"] is True


# ---------------- A-L5：任务炸了不能把 runs 留在 running ----------------

def test_failed_task_marks_run_failed(sandbox):
    from app.domains.backtest.service import _recover_run_on_failure
    from app.infra.db import get_db
    from app.infra.tasks import TaskContext

    _insert_run("stuck001", "u_admin")
    with get_db() as db:
        db.execute("UPDATE runs SET status='running' WHERE id='stuck001'")

    @_recover_run_on_failure
    def boom(ctx, payload):
        raise RuntimeError("engine exploded")

    ctx = TaskContext(task_id="t1", payload={})
    ctx.run_id = "stuck001"
    with pytest.raises(RuntimeError):
        boom(ctx, {})
    with get_db() as db:
        row = db.execute("SELECT status FROM runs WHERE id='stuck001'").fetchone()
    assert row["status"] == "failed"


# ---------------- B-H1：quarterly 调仓必须真的能跑 ----------------

def test_quarterly_rebalance_is_supported():
    from app.domains.backtest.context import Context

    cal = pd.bdate_range("2023-01-02", "2024-03-29")
    ctx = Context(params={}, data={}, calendar=cal)
    q = ctx.rebalance_dates("quarterly")
    assert len(q) == len(set(q))
    # 每个季末（3/6/9/12 月）各一个，且都是该季度最后一个交易日
    assert {d.month for d in q} <= {3, 6, 9, 12}
    assert q[0] == cal[cal <= pd.Timestamp("2023-03-31")][-1]
    assert q[3] == cal[cal <= pd.Timestamp("2023-12-31")][-1]


def test_quarterly_enum_strategies_are_runnable():
    """schema 里声明了 quarterly 的策略，选中后必须能真的跑（B-H1 的直接回归）。"""
    from app.domains.strategy import repository, service

    bad = []
    for meta in repository.list_all():
        props = (meta.get("params_schema") or {}).get("properties", {})
        for key, spec in props.items():
            if "quarterly" in (spec.get("enum") or []):
                bad.append((meta["id"], key))
    if not bad:
        pytest.skip("当前没有声明 quarterly 的策略")
    from app.domains.backtest.context import Context

    ctx = Context(params={}, data={}, calendar=pd.bdate_range("2023-01-02", "2024-03-29"))
    assert len(ctx.rebalance_dates("quarterly")) > 0
    _ = service  # 保持 import 以便将来断言 defaults 一致性


# ---------------- B-L2 / B-L3：参数边界 ----------------

def test_value_quality_weight_is_bounded():
    from app.domains.strategy import repository, service

    meta = repository.read_meta("value_quality")
    schema = meta["params_schema"]
    props = schema.get("properties", {})
    defaults = service.defaults_from_schema(schema)
    base = {k: v for k, v in defaults.items() if k != "w_value"}
    def errs(v):
        return [e for e in service.validate_params(schema, {**base, "w_value": v})["errors"]
                if "w_value" in e]
    assert errs(-0.5) and errs(1.5)
    assert props["w_value"]["minimum"] == 0 and props["w_value"]["maximum"] == 1
    assert errs(0.6) == []


def test_dual_ma_requires_fast_lt_slow():
    from app.domains.strategy import repository, service

    schema = repository.read_meta("dual_ma")["params_schema"]
    bad = service.validate_params(schema, {"fast": 60, "slow": 20, "rebalance": "weekly"})
    assert bad["valid"] is False and any("fast" in e for e in bad["errors"])
    ok = service.validate_params(schema, {"fast": 20, "slow": 60, "rebalance": "weekly"})
    assert ok["valid"] is True


def test_validate_params_supports_exclusive_and_multiple_of():
    from app.domains.strategy.service import validate_params

    schema = {"properties": {"x": {"type": "number", "exclusiveMinimum": 0,
                                   "exclusiveMaximum": 1, "multipleOf": 0.05}}}
    assert validate_params(schema, {"x": 0})["valid"] is False
    assert validate_params(schema, {"x": 1})["valid"] is False
    assert validate_params(schema, {"x": 0.33})["valid"] is False
    assert validate_params(schema, {"x": 0.35})["valid"] is True


# ---------------- B-M1：walk-forward 的换手要取对键 ----------------

def test_walkforward_reports_turnover(monkeypatch):
    from app.domains.backtest import walkforward as wf
    from app.domains.backtest.rules import CostConfig

    idx = pd.bdate_range("2023-01-02", periods=120)
    cols = ["S1", "S2"]
    panel = {f: pd.DataFrame(1.0, index=idx, columns=cols)
             for f in ["open", "high", "low", "close", "close_adj", "volume", "amount", "adj_factor"]}
    weights = pd.DataFrame(1.0, index=idx, columns=cols)

    def fake_segment(panel_, symbols, wts, start, end_, cfg, bench, meta, bench_index=None):
        return SimpleNamespace(metrics={"sharpe": 0.5, "annual_return": 0.1,
                                        "annual_turnover": 7.25, "max_drawdown": -0.1},
                               timeline=[{"date": d.strftime("%Y-%m-%d"), "equity": 1.0}
                                         for d in pd.bdate_range(start, end_)])

    monkeypatch.setattr(wf, "_run_segment", fake_segment)
    windows = [{"train_start": idx[0].strftime("%Y-%m-%d"), "train_end": idx[40].strftime("%Y-%m-%d"),
                "test_start": idx[41].strftime("%Y-%m-%d"), "test_end": idx[80].strftime("%Y-%m-%d")}]
    out = wf.walk_forward(panel, cols, {"base": weights}, windows, CostConfig(), "ew_bh")
    assert out["windows"][0]["test_turnover"] == pytest.approx(7.25)


# ---------------- B-M2：DSR 的形状统计量必须来自最优组合 ----------------

def test_sweep_dsr_uses_best_row_stats(monkeypatch):
    from app.domains.backtest import service
    from app.domains.backtest import significance
    from app.domains.strategy import service as strategy_service
    from app.infra.tasks import TaskContext

    monkeypatch.setattr(strategy_service, "get_strategy",
                        lambda sid: {"id": sid, "version": "t", "params_schema": {"properties": {}}})
    stats = {
        "a": {"sharpe": 0.2, "periods": 100, "daily_skew": -9.0, "daily_kurt_excess": 99.0},
        "b": {"sharpe": 0.9, "periods": 250, "daily_skew": 0.11, "daily_kurt_excess": 1.5},
        "c": {"sharpe": 0.5, "periods": 150, "daily_skew": -8.0, "daily_kurt_excess": 88.0},
    }

    def fake_bt(ctx, payload):
        p = payload["params"]["x"]
        return {"run_id": f"r{p}", "metrics": dict(stats[p])}

    captured = {}

    def fake_dsr(sr, n_trials, periods, skew, kurt_excess, trial_sharpe_std_ann=None):
        captured.update(sr=sr, periods=periods, skew=skew, kurt=kurt_excess, n=n_trials)
        return {"deflated_sharpe": 0.0}

    monkeypatch.setattr(service, "run_backtest_task", fake_bt)
    monkeypatch.setattr(significance, "deflated_sharpe", fake_dsr)

    out = service.run_sweep_task(
        TaskContext(task_id="t", payload={}),
        {"strategy_id": "x", "params": {}, "param_grid": {"x": ["a", "b", "c"]},
         "universe": "demo", "start": "2024-01-01", "end": "2024-12-31"},
    )
    assert out["best"]["params"] == {"x": "b"}
    assert captured["periods"] == 250 and captured["skew"] == pytest.approx(0.11)
    assert out["significance"]["n_trials_scope"].startswith("本次扫描")


# ---------------- 量化评审：库级多重检验与留出集状态 ----------------

def test_benjamini_hochberg_known_example():
    from app.domains.backtest.multiple_testing import benjamini_hochberg

    # BH 是"步进上升"：从最大的 k 往上找，找到就让前 k 个全拒
    out = benjamini_hochberg([0.001, 0.008, 0.039, 0.041, 0.042], 0.05)
    assert out["significant"] == 5          # 0.042 <= 0.05*5/5，全部拒绝
    out2 = benjamini_hochberg([0.008, 0.009, 0.5, 0.6, 0.9], 0.05)
    assert out2["significant"] == 2         # k=2 处 0.009<=0.02 成立，k=3 处 0.5>0.03 断掉
    assert out["q_values"][0] <= 0.05
    assert benjamini_hochberg([], 0.05)["significant"] == 0


def test_p_value_and_expected_max():
    from app.domains.backtest.multiple_testing import expected_max_sharpe, p_value_one_sided

    assert p_value_one_sided(0.0, 250) == pytest.approx(0.5, abs=1e-9)
    assert p_value_one_sided(2.0, 250) < 0.05   # t≈1.99 → p≈0.023
    assert p_value_one_sided(None, 250) is None
    # 试得越多，零假设下的"最好夏普"越高
    assert expected_max_sharpe(0.5, 200) > expected_max_sharpe(0.5, 10) > 0


def test_holdout_status_flags_spent(sandbox):
    from app.core.config import settings
    from app.domains.backtest.multiple_testing import holdout_status

    h = settings.holdout_start
    _insert_run("ho_pure0001", "u_admin", {"metrics": {}})
    from app.infra.db import get_db

    with get_db() as db:
        db.execute("UPDATE runs SET start_date=?, end_date=? WHERE id='ho_pure0001'", (h, "2099-01-01"))
    out = holdout_status()
    assert out["spent"] is True and out["pure_holdout_runs"] >= 1
    assert "holdout" in out["note"]


# ---------------- A-L8：CSV 公式注入 ----------------

def test_csv_export_escapes_formula_cells():
    from app.domains.live.manual import _csv_safe

    assert _csv_safe("=1+1").startswith("'")
    assert _csv_safe("@SUM(A1)").startswith("'")
    assert _csv_safe("600519") == "600519"
    assert _csv_safe(None) == ""


# ---------------- 自查新发现：指数择时策略从组合入口提交时的报错必须可读 ----------------

def test_position_series_strategy_rejected_on_portfolio_entry():
    """`index_ma_timing` 之类返回"仓位序列"的策略，从组合入口提交时报错要说人话。

    之前它会一路走到 `_normalize_weights`，抛出
    `Series.reindex() got an unexpected keyword argument 'columns'`——
    用户完全看不懂，也不知道该换哪个入口。
    """
    from app.domains.backtest import engine as engine_mod

    dates = pd.bdate_range("2023-01-03", "2023-03-31")
    syms = ["000001", "600000"]
    panel = {
        "open": pd.DataFrame(100.0, index=dates, columns=syms),
        "close": pd.DataFrame(100.0, index=dates, columns=syms),
        "close_adj": pd.DataFrame(100.0, index=dates, columns=syms),
        "high": pd.DataFrame(101.0, index=dates, columns=syms),
        "low": pd.DataFrame(99.0, index=dates, columns=syms),
        "volume": pd.DataFrame(1e6, index=dates, columns=syms),
        "amount": pd.DataFrame(1e8, index=dates, columns=syms),
    }
    weights = pd.Series(1.0, index=dates)

    with pytest.raises(ValueError) as ei:
        engine_mod.run_backtest(panel, syms, weights=weights, start="2023-01-03", end="2023-03-31")
    msg = str(ei.value)
    assert "仓位序列" in msg and "run-index" in msg
    assert "columns" not in msg  # 不再是 pandas 底层报错
