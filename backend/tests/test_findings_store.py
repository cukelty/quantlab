"""结论墙：JSON 存储 + 增删改。结论是会变的研究资产，不该写死在前端。"""
import json

import pytest

from app.core.config import settings
from app.domains.system import findings_store as fs


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "meta" / "quantlab.db")
    yield tmp_path / "meta" / "findings.json"


def test_first_read_seeds_defaults(store):
    data = fs.list_findings()
    assert len(data["items"]) == 18
    assert store.exists()                                  # 首次读就落盘，方便用户手改
    verdicts = {x["verdict"] for x in data["items"]}
    assert verdicts == {"yes", "no", "open"}


def test_every_default_has_evidence_and_doc(store):
    for item in fs.list_findings()["items"]:
        assert item["claim"] and item["evidence"] and item["doc"]


def test_create_update_delete(store):
    fs.list_findings()
    new = fs.create_finding({"verdict": "open", "claim": "新假设", "evidence": "t=2.1",
                             "doc": "docs/27"})
    assert len(fs.list_findings()["items"]) == 19

    updated = fs.update_finding(new["id"], {"verdict": "no", "claim": "新假设",
                                            "evidence": "t=2.1 但 R²=0.2", "doc": "docs/27"})
    assert updated["verdict"] == "no"
    assert updated["id"] == new["id"]

    fs.delete_finding(new["id"])
    assert len(fs.list_findings()["items"]) == 18
    with pytest.raises(KeyError):
        fs.delete_finding(new["id"])


def test_rejects_missing_evidence(store):
    fs.list_findings()
    with pytest.raises(ValueError):
        fs.create_finding({"verdict": "yes", "claim": "没有数字的结论", "evidence": "  ",
                           "doc": "docs/1"})
    with pytest.raises(ValueError):
        fs.create_finding({"verdict": "maybe", "claim": "x", "evidence": "y", "doc": "z"})


def test_corrupt_file_is_not_silently_rebuilt(store):
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        fs.list_findings()
    assert store.read_text(encoding="utf-8") == "{not json"   # 坏文件原样保留，别覆盖用户数据


def test_written_file_is_readable_json(store):
    fs.list_findings()
    data = json.loads(store.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["updated_at"]


def test_delete_archives_before_removing(store):
    fs.list_findings()
    fs.delete_finding("s01")
    log = store.with_name("findings_deleted.jsonl")
    assert log.exists()
    row = json.loads(log.read_text(encoding="utf-8").strip())
    assert row["item"]["id"] == "s01"
    assert row["deleted_at"]


def test_export_renders_markdown(store, tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "PROJECT_DIR", tmp_path)
    (tmp_path / "docs").mkdir()
    out = fs.export_markdown()
    assert out["count"] == 18
    text = (tmp_path / "docs" / "findings.md").read_text(encoding="utf-8")
    # 顺序必须是 证伪 → 成立 → 待定
    assert text.index("## ✕ 证伪") < text.index("## ✓ 成立") < text.index("## ? 待定")
    assert "docs/26" in text
    assert "scripts/state_split.py --ma 200" in text
