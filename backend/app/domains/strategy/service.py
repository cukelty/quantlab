"""策略业务层。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from app.domains.strategy import loader
from app.domains.auth import service as auth
from app.domains.strategy import repository as repo
from app.domains.strategy.templates import TEMPLATES

DEFAULT_STRATEGIES = ["mom_20d", "multi_factor", "dual_ma", "rsi_reversal", "buy_hold",
                      "quality_value"]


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
            # 声明需要的 PIT 财务字段，回测时才会把 fund_* 面板挂到 ctx.data
            **({"fundamentals": tpl["fundamentals"]} if tpl.get("fundamentals") else {}),
        }
        repo.create(key, meta, tpl["code"])


def list_strategies() -> list[dict]:
    from app.domains.strategy.guide import summarize

    out = []
    for m in repo.list_all():
        m["version"] = repo.head_version(m["id"])
        m["version_seq"] = repo.version_seq(m["id"])   # v1 / v2，给人看
        # 列表页只要"一句话逻辑"和"有没有写说明"，整份 guide 留给详情页
        m.update(summarize(m.get("guide")))
        m.pop("guide", None)
        out.append(m)
    return out


def get_strategy(sid: str) -> dict:
    from app.domains.strategy.guide import validate_guide

    meta = repo.read_meta(sid)
    meta["id"] = sid
    meta["code"] = repo.read_code(sid)
    meta["version"] = repo.head_version(sid)
    meta["history"] = repo.history(sid)
    # 说明书是否完整也一起返回：前端详情页可以直接提示"这份说明已过期"
    meta["guide_issues"] = validate_guide(meta)
    return meta


def _owned_by_me(sid: str) -> bool:
    """resolve_path 先找私有仓库；目录名就是用户 id（u_xxxx），不是我的一律不算。"""
    path = repo.resolve_path(sid)
    return path.parent == repo.root_for(auth.current_user_id())


def _assert_writable(sid: str) -> None:
    """内置策略对非管理员只读：想改就 fork 一份到自己的仓库，别人的版本不被覆盖。"""
    if not auth.auth_required() or auth.is_admin() or _owned_by_me(sid):
        return
    raise PermissionError(f"「{sid}」是共享策略，不能直接修改。请先复制到我的策略再改。")


def fork_strategy(sid: str, new_sid: str) -> dict:
    """把共享策略复制到当前用户仓库（保留代码与参数 schema，历史从新提交开始）。"""
    src = repo.resolve_path(sid)
    if not (src / "meta.json").exists():
        raise FileNotFoundError(sid)
    meta = json.loads((src / "meta.json").read_text(encoding="utf-8"))
    code = (src / "strategy.py").read_text(encoding="utf-8")
    meta["name"] = f"{meta.get('name', sid)}（我的副本）"
    meta["author"] = auth.current_username()
    meta["created_at"] = datetime.now().isoformat(timespec="seconds")
    meta["forked_from"] = sid
    repo.create(new_sid, meta, code, owner=auth.current_user_id())
    repo.commit_strategy(new_sid, f"strategy({new_sid}): 从 {sid} 复制")
    return get_strategy(new_sid)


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
        "author": auth.current_username(),
        "tags": [template],
        "params_schema": tpl["params_schema"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        **({"fundamentals": tpl["fundamentals"]} if tpl.get("fundamentals") else {}),
    }
    repo.create(sid, meta, tpl["code"], owner=auth.current_user_id())
    repo.commit_strategy(sid, f"strategy({sid}): 新建策略（模板 {template}）")
    return get_strategy(sid)


def save_code(sid: str, code: str, message: str = "") -> dict:
    _assert_writable(sid)
    compile(code, f"{sid}/strategy.py", "exec")  # 语法检查
    repo.write_code(sid, code)
    version = repo.commit_strategy(sid, message or f"strategy({sid}): 更新策略代码")
    meta = get_strategy(sid)
    meta["version"] = version or meta["version"]
    return meta


def save_params_schema(sid: str, schema: dict) -> dict:
    _assert_writable(sid)
    meta = repo.read_meta(sid)
    meta["params_schema"] = schema
    repo.write_meta(sid, meta)
    repo.commit_strategy(sid, f"strategy({sid}): 更新参数 schema")
    return get_strategy(sid)


def set_params_meta(sid: str, name: str, description: str) -> dict:
    _assert_writable(sid)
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
    """按 JSON Schema 做最小校验（required / type / enum / 范围 / 互斥边界 / 跨字段）。

    刻意不引 jsonschema 依赖：支持的子集足够小，自己写反而能把报错写成中文人话。
    但"schema 声明了、代码没实现"的选项必须拦住 —— quality_value 曾在 enum 里
    放了 quarterly，选中即崩，属于声明与实现脱节。
    """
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
        if "exclusiveMinimum" in spec and isinstance(val, (int, float)) and val <= spec["exclusiveMinimum"]:
            errors.append(f"{key} 必须大于 {spec['exclusiveMinimum']}")
        if "exclusiveMaximum" in spec and isinstance(val, (int, float)) and val >= spec["exclusiveMaximum"]:
            errors.append(f"{key} 必须小于 {spec['exclusiveMaximum']}")
        if "multipleOf" in spec and isinstance(val, (int, float)) and spec["multipleOf"]:
            step = spec["multipleOf"]
            if abs(val / step - round(val / step)) > 1e-9:
                errors.append(f"{key} 必须是 {step} 的整数倍")
    # 跨字段约束：dual_ma 要求 fast < slow，否则"金叉"条件永远不成立，
    # 参数合法但策略退化成空仓 —— 这类错误不该留给用户自己发现。
    if (schema or {}).get("x-constraints", {}).get("fast_lt_slow"):
        fast, slow = params.get("fast"), params.get("slow")
        if isinstance(fast, (int, float)) and isinstance(slow, (int, float)) and fast >= slow:
            errors.append(f"短均线 fast({fast}) 必须小于长均线 slow({slow})")
    return {"valid": not errors, "errors": errors}


def repo_path(sid: str) -> Path:
    """策略源码路径（供 loader 在**进程内**读代码用）。"""
    return repo.path_of(sid) / "strategy.py"


def resolved_dir(sid: str) -> Path:
    """当前会话视角下的策略目录（先私有仓库、后共享仓库）。

    沙箱子进程里没有登录态，自己解析只会去共享目录找；成员上传的策略在
    私有目录里，所以目录必须由父进程（知道"这活是谁的"）解析好传下去。
    """
    return repo.resolve_path(sid)


def load_module(sid: str):
    """动态加载策略模块（进程内使用；回测走沙箱）。"""
    return loader.load_module(repo_path(sid), sid)


def save_guide(sid: str, guide: dict) -> dict:
    """写入策略说明书（逻辑/适用/失效/风险/参数说明）。

    UAT-B 实测：自建策略的 guide 只能在 meta.json 里手写，界面没有入口，
    详情页就永远报"缺策略说明"。这里复用 `guide.validate_guide`：参数说明
    必须与 `params_schema` 一一对应，少写/多写都 400。
    """
    from app.domains.strategy import guide as guide_mod

    meta = repo.read_meta(sid)
    m = {**meta, "guide": guide or {}}
    issues = guide_mod.validate_guide(m)
    if issues:
        raise ValueError("说明书与参数不匹配：" + "；".join(issues[:5]))
    repo.write_meta(sid, m)
    return {"guide": m["guide"], "guide_issues": []}


def defaults_from_schema(schema: dict) -> dict:
    out = {}
    for k, v in (schema or {}).get("properties", {}).items():
        if "default" in v:
            out[k] = v["default"]
    return out


def meta_json(sid: str) -> str:
    return json.dumps(repo.read_meta(sid), ensure_ascii=False)
