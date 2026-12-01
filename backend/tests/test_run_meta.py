"""收藏 / 主题标签：只动两列，不能影响回测结果与口径。"""
import pytest

from app.core.config import settings
from app.domains.backtest import service
from app.infra.db import get_db, init_db


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "meta.db")
    init_db()
    with get_db() as db:
        for rid in ("r1", "r2", "r3"):
            db.execute("INSERT INTO runs(id,strategy_id,status,created_at,calc_era) "
                       "VALUES(?,?,?,?,?)", (rid, "s", "success", "2026-12-02T00:00:00", "1.6"))
    yield


def test_set_favorite_and_tags(sandbox):
    out = service.set_run_meta("r1", favorite=True, tags=["状态切换", "动量"])
    assert out["favorite"] is True
    assert out["tags"] == ["动量", "状态切换"]      # 排序去重，落库稳定


def test_tags_are_trimmed_and_deduped(sandbox):
    out = service.set_run_meta("r1", tags=[" 动量 ", "动量", "", "  "])
    assert out["tags"] == ["动量"]


def test_partial_update_keeps_other_field(sandbox):
    service.set_run_meta("r1", favorite=True, tags=["a"])
    out = service.set_run_meta("r1", tags=["b"])
    assert out["favorite"] is True                   # 只传 tags 不该清掉收藏
    assert out["tags"] == ["b"]


def test_empty_tags_clears(sandbox):
    service.set_run_meta("r1", tags=["a"])
    assert service.set_run_meta("r1", tags=[])["tags"] == []


def test_filter_by_tag_and_favorite(sandbox):
    service.set_run_meta("r1", favorite=True, tags=["状态切换"])
    service.set_run_meta("r2", tags=["状态切换"])
    service.set_run_meta("r3", tags=["动量"])
    assert {r["id"] for r in service.list_runs(tag="状态切换")} == {"r1", "r2"}
    assert {r["id"] for r in service.list_runs(favorite_only=True)} == {"r1"}
    # 标签必须整段匹配：mom 不能命中 momentum
    service.set_run_meta("r3", tags=["momentum"])
    assert service.list_runs(tag="mom") == []


def test_unknown_run_raises(sandbox):
    with pytest.raises(ValueError):
        service.set_run_meta("nope", favorite=True)
