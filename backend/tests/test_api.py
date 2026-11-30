"""API 层测试：用 TestClient 走真实路由，覆盖鉴权、因子、报告的契约。

这层测试的价值在于：单元测试保证算法对，接口测试保证"接得上"——
前端改字段、路由前缀写错、鉴权漏放行，都能在这里被拦住。
"""
from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.domains.system.router import router as _system_router  # noqa: F401
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _auth_header(user="quantlab", pwd="secret"):
    token = base64.b64encode(f"{user}:{pwd}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_health_is_public(client):
    r = client.get("/api/system/health")
    assert r.status_code == 200
    assert r.json()["app"] == settings.app_name


def test_factor_list_contract(client):
    r = client.get("/api/factors")
    assert r.status_code == 200
    items = r.json()["factors"]
    assert len(items) >= 10
    for it in items:
        assert {"name", "label", "category", "desc", "params"} <= set(it)


def test_factor_analyze_validates_unknown_factor(client):
    r = client.post("/api/factors/analyze", json={"factor": "not_exist"})
    assert r.status_code == 400


def test_market_registry_and_pit(client):
    assert client.get("/api/market/markets").status_code == 200
    assert client.get("/api/market/pit/coverage").status_code == 200
    assert client.get("/api/universe/demo/coverage").status_code == 200


def test_report_404_for_missing_run(client):
    assert client.get("/report/does-not-exist").status_code == 404


def test_paper_account_lifecycle(client):
    created = client.post("/api/paper/accounts", json={
        "strategy_id": "mom_20d", "params": {}, "universe": "demo", "cash": 100000,
    })
    assert created.status_code == 200
    aid = created.json()["id"]

    detail = client.get(f"/api/paper/accounts/{aid}")
    assert detail.status_code == 200
    assert detail.json()["cash"] == 100000

    assert client.delete(f"/api/paper/accounts/{aid}").status_code == 200
    assert client.get(f"/api/paper/accounts/{aid}").status_code == 404


def test_paper_account_rejects_unknown_strategy(client):
    r = client.post("/api/paper/accounts", json={
        "strategy_id": "no_such_strategy", "universe": "demo", "cash": 100000,
    })
    assert r.status_code == 400


def test_basic_auth_blocks_and_allows(client, monkeypatch):
    monkeypatch.setattr(settings, "auth_password", "secret")

    assert client.get("/api/system/health").status_code == 200      # 健康检查放行
    assert client.get("/api/factors").status_code == 401            # 其余拦下
    assert client.get("/api/factors", headers=_auth_header()).status_code == 200
    assert client.get("/api/factors", headers=_auth_header(pwd="wrong")).status_code == 401
