"""策略业务层。"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path

from app.domains.strategy import repository as repo
from app.domains.strategy.templates import TEMPLATES

DEFAULT_STRATEGIES = ["mom_20d", "multi_factor", "dual_ma", "rsi_reversal", "buy_hold"]


def seed_defaults() -> None:
    """首次启动时写入内置模板策略。"""
    existing = {s["id"] for s in repo.list_all()}
    for key in DEFAULT_STRATEGIES:
        if key in existing:
            continue
        tpl = TEMPLATES[key]
        meta = {
            "id": key,
            "name": tpl["name"],
            "description": tpl["description"],
            "market": "cn",
            "freq": "1d",
            "author": "system",
            "tags": ["template"],
            "params_schema": tpl["params_schema"],
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        repo.create(key, meta, tpl["code"])


def list_strategies() -> list[dict]:
    out = []
    for m in repo.list_all():
        m["version"] = repo.head_version(m["id"])
        out.append(m)
    return out


def get_strategy(sid: str) -> dict:
    meta = repo.read_meta(sid)
    meta["id"] = sid
    meta["code"] = repo.read_code(sid)
    meta["version"] = repo.head_version(sid)
    meta["history"] = repo.history(sid)
    return meta


def create_strategy(sid: str, name: str, template: str, description: str = "") -> dict:
    if template not in TEMPLATES:
        raise ValueError(f"未知模板: {template}")
    tpl = TEMPLATES[template]
    meta = {
        "id": sid,
        "name": name or tpl["name"],
        "description": description or tpl["description"],
        "market": "cn",
        "freq": "1d",
        "author": "local",
        "tags": [template],
        "params_schema": tpl["params_schema"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    repo.create(sid, meta, tpl["code"])
    repo.commit_strategy(sid, f"strategy({sid}): 新建策略（模板 {template}）")
    return get_strategy(sid)


def save_code(sid: str, code: str, message: str = "") -> dict:
    compile(code, f"{sid}/strategy.py", "exec")  # 语法检查
    repo.write_code(sid, code)
    version = repo.commit_strategy(sid, message or f"strategy({sid}): 更新策略代码")
    meta = get_strategy(sid)
    meta["version"] = version or meta["version"]
    return meta


def save_params_schema(sid: str, schema: dict) -> dict:
    meta = repo.read_meta(sid)
    meta["params_schema"] = schema
    repo.write_meta(sid, meta)
    repo.commit_strategy(sid, f"strategy({sid}): 更新参数 schema")
    return get_strategy(sid)


def set_params_meta(sid: str, name: str, description: str) -> dict:
    meta = repo.read_meta(sid)
    meta["name"] = name or meta.get("name")
    meta["description"] = description or meta.get("description")
    repo.write_meta(sid, meta)
    repo.commit_strategy(sid, f"strategy({sid}): 更新策略描述")
    return get_strategy(sid)


def versions(sid: str) -> list[dict]:
    return repo.history(sid)


def file_at(sid: str, commit: str) -> str | None:
    return repo.file_at_commit(sid, commit)


def diff(sid: str) -> str:
    return repo.diff_against_head(sid)


def validate_params(schema: dict, params: dict) -> dict:
    """按 JSON Schema 做最小校验（required / type / enum / 范围）。"""
    errors = []
    props = (schema or {}).get("properties", {})
    for key in (schema or {}).get("required", []):
        if key not in params:
            errors.append(f"缺少参数 {key}")
    for key, val in params.items():
        spec = props.get(key)
        if not spec:
            continue
        t = spec.get("type")
        if t == "integer" and not (isinstance(val, int) and not isinstance(val, bool)):
            errors.append(f"{key} 应为整数")
        if t == "number" and not isinstance(val, (int, float)):
            errors.append(f"{key} 应为数字")
        if "enum" in spec and val not in spec["enum"]:
            errors.append(f"{key} 取值必须在 {spec['enum']} 中")
        if "minimum" in spec and isinstance(val, (int, float)) and val < spec["minimum"]:
            errors.append(f"{key} 不得小于 {spec['minimum']}")
        if "maximum" in spec and isinstance(val, (int, float)) and val > spec["maximum"]:
            errors.append(f"{key} 不得大于 {spec['maximum']}")
    return {"valid": not errors, "errors": errors}


def load_module(sid: str):
    """动态加载策略模块（供回测 worker 使用）。"""
    path = Path(repo.path_of(sid)) / "strategy.py"
    mod_name = f"quantlab_strategy_{sid}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载策略 {sid}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def defaults_from_schema(schema: dict) -> dict:
    out = {}
    for k, v in (schema or {}).get("properties", {}).items():
        if "default" in v:
            out[k] = v["default"]
    return out


def meta_json(sid: str) -> str:
    return json.dumps(repo.read_meta(sid), ensure_ascii=False)
