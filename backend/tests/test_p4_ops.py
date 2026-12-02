"""标的域 / 定时任务 / 分享链接的回归测试。

这三块都属于"看起来能跑，但边界很容易错"的部分：
- 标的池解析错一个分支，回测就在错误的股票集合上给出漂亮的夏普
- 定时任务漏了幂等，一天会跑两遍、纸面账户走两步
- 分享链接只校验"有 token"不校验"token 对应这份 run"，等于全网可读
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.core.config import settings
from app.domains.backtest import share
from app.infra import scheduler


# ---------------- 标的池解析 ----------------

def test_resolve_demo_is_fixed_pool_not_whole_table():
    """demo 必须是固定的演示池，不能随着 symbols 表同步到 5000 只而膨胀。"""
    from app.domains.market.service import resolve_universe

    pool = resolve_universe("demo")
    assert len(pool) <= 60


def test_resolve_unknown_index_without_snapshot_raises():
    from app.domains.market.service import resolve_universe

    with pytest.raises(ValueError):
        resolve_universe("index:399999")


def test_resolve_custom():
    from app.domains.market.service import resolve_universe

    syms = resolve_universe("custom:600519,000001")
    assert {getattr(x, "symbol", x) for x in syms} == {"600519", "000001"}


# ---------------- 定时任务 ----------------

def test_minutes_until_wraps_to_next_day():
    now = datetime(2026, 11, 30, 18, 0)          # 18:00，已过 17:30
    assert scheduler.minutes_until("17:30", now) == pytest.approx(23 * 60 + 30, abs=1)


def test_minutes_until_same_day():
    now = datetime(2026, 11, 30, 9, 0)
    assert scheduler.minutes_until("17:30", now) == pytest.approx(8 * 60 + 30, abs=1)


def test_run_daily_is_idempotent_by_date(monkeypatch):
    """同一天已经 success，再调一次必须直接返回 skipped，不能重复动账户。"""
    calls = {"n": 0}
    monkeypatch.setattr(scheduler, "_record", lambda status, detail: calls.__setitem__("n", 1))
    monkeypatch.setattr(
        scheduler, "last_run",
        lambda: {"run_date": datetime.now().date().isoformat(), "status": "success", "detail": {}},
    )
    out = scheduler.run_daily(force=False)
    assert out.get("skipped") is True
    assert calls["n"] == 0                       # 没有写新记录


def test_catch_up_has_cooldown_after_failed_attempt(monkeypatch):
    """今天跑过但没成功：一小时内不重复补跑，避免"重启一次跑一遍"。"""
    now = datetime(2026, 12, 2, 18, 0)
    fake_now = {"v": now}

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now["v"]

    monkeypatch.setattr(scheduler, "datetime", _DT)
    monkeypatch.setattr(scheduler, "last_run", lambda: {
        "run_date": "2026-12-02", "status": "partial",
        "created_at": (now - timedelta(minutes=10)).isoformat(timespec="seconds"),
    })
    assert scheduler.needs_catch_up() is False

    monkeypatch.setattr(scheduler, "last_run", lambda: {
        "run_date": "2026-12-02", "status": "partial",
        "created_at": (now - timedelta(hours=2)).isoformat(timespec="seconds"),
    })
    assert scheduler.needs_catch_up() is True


# ---------------- 分享链接 ----------------

@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """分享链接测试必须跑在临时库：建到真实库里会往 share_links 塞假 run。"""
    monkeypatch.setattr(settings, "db_path", tmp_path / "share.db")
    from app.infra.db import init_db

    init_db()
    yield



def test_share_token_bound_to_its_run(sandbox):
    s = share.create("runA", 7)
    assert share.check(s["token"], "runA")
    assert share.check(s["token"], "runB") is None       # 换个 run 就不行
    assert share.check("not-a-token", "runA") is None
    assert share.check(None, "runA") is None


def test_share_expiry(sandbox):
    s = share.create("runC", ttl_days=-1)                # 已经过期
    assert share.check(s["token"], "runC") is None


def test_share_revoke(sandbox):
    s = share.create("runD", 7)
    share.revoke(s["token"])
    assert share.check(s["token"], "runD") is None


def test_share_counts_views(sandbox):
    s = share.create("runE", 7)
    share.check(s["token"], "runE")
    share.check(s["token"], "runE")
    rows = [r for r in share.for_run("runE") if r["token"] == s["token"]]
    assert rows and rows[0]["views"] == 2


def test_purge_only_removes_finished_tasks(sandbox):
    """清理历史任务不能碰 queued/running：删了它们前端轮询 404，活着的任务变孤儿。"""
    from app.infra.db import get_db
    from app.infra.tasks import runner

    for st, tid in [("failed", "t1"), ("cancelled", "t2"), ("success", "t3"), ("running", "t4")]:
        with get_db() as db:
            db.execute("INSERT INTO tasks(id,type,status,progress,created_at) VALUES(?,?,?,?,?)",
                       (tid, "backtest.run", st, 0, "2026-01-01T00:00:00"))

    removed = runner.purge(("failed", "cancelled"))
    assert removed == 2
    left = {t["id"] for t in runner.list(50)}
    assert "t4" in left and "t3" in left, "运行中/成功的记录被误删了"

    # 传 running 也不能删
    assert runner.purge(("running",)) == 0


def test_provider_status_is_cached_not_reprobed(monkeypatch, tmp_path):
    """数据源探测要 40–60 秒，不能每次请求都探一遍。

    首页把它当普通请求调，一次 await 就把"最近表现"整块卡成空白（真实踩过）。
    这里锁住：TTL 内只探一次。
    """
    from app.domains.market import providers as prov

    calls = {"n": 0}

    def fake_probe():
        calls["n"] += 1
        return [{"name": "synthetic", "available": True, "message": "ok"}]

    monkeypatch.setattr(prov, "_probe", fake_probe)
    monkeypatch.setattr(prov, "_status_memo", {"at": 0.0, "items": []})
    monkeypatch.setattr(prov, "_status_file", lambda: tmp_path / "ps.json")

    first = prov.provider_status()
    prov.provider_status()
    prov.provider_status()
    assert calls["n"] == 1, f"重复探测了 {calls['n']} 次"
    assert first[0]["name"] == "synthetic"
    assert (tmp_path / "ps.json").exists(), "探测结果要落盘，重启后首次请求才能秒回"
