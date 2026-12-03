"""UAT 两位测试者暴露的阻断级缺陷（P0）回归测试。

A（实盘/交易台）实测踩到两处，都会让"结论可信"这件事直接站不住：

1. **报告页匿名可读**。`/report/{run_id}` 在启用账号后仍能匿名 200——拿到（或猜到）
   一个 run_id 就能看别人的净值曲线、持仓、成交。分享链接的门控形同虚设，
   撤销也没意义。根因是 `_visible_owner()` 把"没登录"和"管理员"都返回 None。
2. **指数择时策略进不了纸面/实盘**。`plan_target()` 构造策略 Context 时没注入
   `index_data`，声明了 `index` 的策略（state_switch_mom 等）一律 400/500，
   而这类策略恰好是跨池最稳的一类——等于把"实盘可用"的策略全挡在纸面门外。
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from app.core.config import settings
from app.domains.auth import service as auth


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")
    monkeypatch.setattr(settings, "strategy_dir", tmp_path / "strategies")
    monkeypatch.setattr(settings, "run_dir", tmp_path / "runs")
    (tmp_path / "strategies").mkdir()
    (tmp_path / "runs").mkdir()
    from app.infra.db import init_db

    init_db()
    auth.set_current_user(None)
    yield tmp_path
    auth.set_current_user(None)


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


# ---------------- P0-A2：报告页不能匿名读 ----------------

def test_report_page_anonymous_is_denied_once_accounts_exist(sandbox):
    """账号模式下一律 401。以前这里 200，等于知道 id 就能看别人的业绩。"""
    from fastapi.testclient import TestClient

    from app.main import app

    auth.create_user("owner1", "secret123")
    owner = auth.list_users()[0]["id"]
    _insert_run("alice0001", owner)

    with TestClient(app) as c:
        c.cookies.clear()
        r = c.get("/report/alice0001")
        assert r.status_code == 401, "匿名能打开报告页 = 分享链接的门控是假的"


def test_report_page_works_for_owning_member_and_for_share_token(sandbox):
    from fastapi.testclient import TestClient

    from app.domains.backtest import service, share
    from app.main import app

    auth.create_user("owner2", "secret123")     # 第一个 = admin
    admin = auth.list_users()[0]
    member = auth.create_user("m1", "secret123")
    _insert_run("memberrun1", member["id"])

    with TestClient(app) as c:
        c.cookies.clear()
        c.post("/api/auth/login", json={"username": "m1", "password": "secret123"})
        assert c.get("/report/memberrun1").status_code == 200

        # 匿名 + 有效分享链接 = 通行证
        token = share.create("memberrun1", ttl_days=7)["token"]
        c.cookies.clear()
        assert c.get(f"/report/memberrun1?t={token}").status_code == 200

        # 错 token 仍然 401
        assert c.get("/report/memberrun1?t=deadbeef").status_code == 401

        # 撤销之后，原链接立刻失效（含匿名访问）
        share.revoke(token)
        assert c.get(f"/report/memberrun1?t={token}").status_code == 401

        # 已登录但不是自己的：404（不是 401，否则成员以为自己掉线了）
        auth.create_user("m2", "secret123")
        c.cookies.clear()
        c.post("/api/auth/login", json={"username": "m2", "password": "secret123"})
        assert c.get("/report/memberrun1").status_code == 404
        # 管理员看得到全库
        auth.set_current_user(admin)
        assert service.get_run("memberrun1") is not None

    auth.set_current_user(admin)


def test_list_runs_is_empty_for_anonymous_when_accounts_exist(sandbox):
    """列表同样不能因为"没登录"就变成"看全库"。"""
    from app.domains.backtest import service

    auth.create_user("owner3", "secret123")
    owner = auth.list_users()[0]["id"]
    _insert_run("privrun001", owner)

    auth.set_current_user(None)
    assert service.list_runs() == []
    assert service.get_run("privrun001") is None

    auth.set_current_user({"id": owner, "username": "owner3", "role": "admin"})
    assert service.get_run("privrun001") is not None


def test_single_machine_mode_still_sees_everything(sandbox):
    """没建账号（单机）时不该被这次收紧误伤：本机只有一个人，过滤没有意义。"""
    from app.domains.backtest import service

    _insert_run("solo000001", "local")
    assert auth.auth_required() is False
    auth.set_current_user(None)
    assert service.get_run("solo000001") is not None
    assert [r["id"] for r in service.list_runs()] == ["solo000001"]


# ---------------- P0-A3：指数策略要能进纸面 ----------------

def _write_strategy(root, sid: str, index_code: str | None, body: str) -> None:
    d = root / sid
    d.mkdir(parents=True, exist_ok=True)
    meta = {"id": sid, "name": sid, "version": "1.0", "params_schema": {"properties": {}}}
    if index_code:
        meta["index"] = index_code
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (d / "strategy.py").write_text(body, encoding="utf-8")


def test_paper_plans_index_strategy_with_index_data(sandbox, monkeypatch):
    """纸面计划和回测必须喂同一份上下文。少一个 index_data，指数择时策略直接调不动。"""
    from app.domains import paper
    from app.domains.backtest import service as bt
    from app.domains.market import service as mkt

    body = '''
import pandas as pd


class Strategy:
    def __init__(self, params=None):
        self.params = params or {}

    def generate(self, ctx):
        idx = ctx.index_close()
        seen_ok["has_index"] = idx is not None
        cols = list(ctx.data["close_adj"].columns)[:2]
        return pd.DataFrame([[1.0, 1.0]], index=[ctx.data["open"].index[-1]], columns=cols)
'''
    _write_strategy(settings.strategy_dir, "fakeidx", "000300", body)

    dates = pd.date_range("2024-01-01", periods=5, freq="B")
    panel = {k: pd.DataFrame(1.0, index=dates, columns=["600000", "600001"])
             for k in ("open", "high", "low", "close", "close_adj", "volume", "amount")}
    monkeypatch.setattr(bt, "_load_data", lambda *a, **k: (panel, ["600000", "600001"], {}))
    monkeypatch.setattr(bt, "_load_index_series", lambda sid, panel: pd.Series(1.0, index=dates))
    monkeypatch.setattr(mkt, "resolve_universe",
                        lambda u: [type("S", (), {"symbol": "600000"})(),
                                   type("S", (), {"symbol": "600001"})()])

    # 让策略模块能回写断言结果：把 dict 挂到模块全局里
    mod = {}
    from app.domains.strategy import loader
    orig_load = loader.load_module

    def load_and_patch(path, sid):
        m = orig_load(path, sid)
        m.seen_ok = mod
        return m

    monkeypatch.setattr(loader, "load_module", load_and_patch)

    acc = {"id": "accidx", "strategy_id": "fakeidx", "params": {}, "universe": "demo",
           "cash": 1000000.0, "equity": 1000000.0, "holdings": []}
    monkeypatch.setattr(paper.service, "get_account", lambda aid: acc)

    orders, meta = paper.service.plan_target("accidx")
    assert mod.get("has_index") is True, "策略里的 ctx.index_close() 是 None —— index_data 没注入"
    assert orders, "目标权重 1.0×2 只，应当算出买单"
    assert meta["signal_date"] == dates[-1].date().isoformat()


def test_paper_account_completes_defaults_and_rejects_bad_universe():
    """建纸面账户：缺参用 schema 默认值补，池名拼错 400，不再 500/照单全收。

    UAT-A 实测：只传策略 id → `KeyError: window` 500；`universe="=evil"` 被建号
    成功，第一次调仓才炸。
    """
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        r = c.post("/api/paper/accounts", json={"strategy_id": "reversal_1m"})
        assert r.status_code == 200, r.text
        acc = r.json()
        assert acc["params"], "缺参必须按 schema 默认值补齐"
        assert acc["universe"] == "demo"

        bad = c.post("/api/paper/accounts",
                     json={"strategy_id": "reversal_1m", "universe": "=evil"})
        assert bad.status_code == 400 and "池" in bad.text

        wrong_type = c.post("/api/paper/accounts",
                            json={"strategy_id": "reversal_1m", "params": {"lookback": "abc"}})
        assert wrong_type.status_code == 400, wrong_type.text


def test_strategy_guide_route_roundtrip():
    """自建策略说明书有录入入口，且参数说明必须与 schema 对齐。

    UAT-B 实测：guide 只能在 meta.json 里手写，详情页永远报"缺说明"。
    """
    import uuid

    from fastapi.testclient import TestClient

    from app.main import app

    sid = "g" + uuid.uuid4().hex[:6]
    with TestClient(app) as c:
        assert c.post("/api/strategy", json={"id": sid, "name": sid,
                                             "description": "d"}).status_code == 200
        schema = {"type": "object",
                  "properties": {"lookback": {"type": "integer", "default": 5}}}
        assert c.put(f"/api/strategy/{sid}/schema",
                     json={"params_schema": schema}).status_code == 200

        # 少写参数说明 → 400，并指名缺哪个参数
        bad = c.put(f"/api/strategy/{sid}/guide", json={"guide": {
            "thesis": "短期超跌后价格回摆，反转因子在 A 股散户结构下长期有效。",
            "logic": "按过去 lookback 日收益率排序，买跌得最多的一批、等权持有，"
                     "每隔 rebalance_days 重新排一次，用满仓多头表达反转暴露。",
            "works_when": "震荡市与快速修复的下跌段，个股分化明显时信号最干净。",
            "fails_when": "单边下跌趋势里买的是继续下跌的股票，会持续跑输等权基准。",
            "risks": "下跌中途接刀，回撤可能比基准更深；小盘股流动性差，换手成本高。",
            "params": {}}})
        assert bad.status_code == 400 and "lookback" in bad.text

        good = {"thesis": "短期超跌后价格回摆，反转因子在 A 股散户结构下长期有效。",
                "logic": "按过去 lookback 日收益率排序，买跌得最多的一批、等权持有，"
                         "每隔 rebalance_days 重新排一次，用满仓多头表达反转暴露。",
                "works_when": "震荡市与快速修复的下跌段，个股分化明显时信号最干净。",
                "fails_when": "单边下跌趋势里买的是继续下跌的股票，会持续跑输等权基准。",
                "risks": "下跌中途接刀，回撤可能比基准更深；小盘股流动性差，换手成本高。",
                "params": {"lookback": "回看多少个交易日的收益率"}}
        r = c.put(f"/api/strategy/{sid}/guide", json={"guide": good})
        assert r.status_code == 200, r.text
        assert r.json()["guide_issues"] == []
        assert r.json()["guide"]["params"]["lookback"].startswith("回看")
