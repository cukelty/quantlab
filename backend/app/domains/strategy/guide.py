"""策略说明书（meta.json 的 `guide` 段）的口径与校验。

为什么把"中文说明"做成结构化字段而不是一段 markdown：
- 前端要按"逻辑 / 参数 / 适用 / 失效 / 风险"分区展示，一段长文本没法分；
- 参数说明必须**和 schema 一一对应**，缺一个就说明这份说明已经过期，
  能被机器检查出来，比人工读一遍可靠。
"""
from __future__ import annotations

GUIDE_KEYS = ("thesis", "logic", "params", "works_when", "fails_when", "risks")
MIN_LEN = {"thesis": 8, "logic": 40, "works_when": 20, "fails_when": 20, "risks": 20}


def validate_guide(meta: dict) -> list[str]:
    """返回问题列表（空列表 = 合格）。

    只检查"有没有写、写没写全、和 schema 对不对得上"，不评价内容好坏：
    内容质量靠评审，格式一致性靠这里。
    """
    sid = meta.get("id") or "?"
    guide = meta.get("guide")
    if not isinstance(guide, dict):
        return [f"{sid}: 缺少 guide（中文说明）"]

    problems: list[str] = []
    for key in GUIDE_KEYS:
        if key not in guide:
            problems.append(f"{sid}: guide 缺少 {key}")
    for key, min_len in MIN_LEN.items():
        val = guide.get(key)
        if isinstance(val, str) and len(val.strip()) < min_len:
            problems.append(f"{sid}: guide.{key} 太短（<{min_len} 字），像占位符")

    params = guide.get("params")
    props = set((meta.get("params_schema") or {}).get("properties", {}))
    if not isinstance(params, dict):
        problems.append(f"{sid}: guide.params 应为 {{参数名: 说明}}")
    else:
        missing = sorted(props - set(params))
        extra = sorted(set(params) - props)
        if missing:
            problems.append(f"{sid}: guide.params 缺参数说明 {missing}")
        if extra:
            problems.append(f"{sid}: guide.params 有 schema 里不存在的参数 {extra}")
        for k, v in params.items():
            if not isinstance(v, str) or len(v.strip()) < 6:
                problems.append(f"{sid}: guide.params[{k}] 说明太短")

    evidence = guide.get("evidence")
    if evidence is not None and not (isinstance(evidence, list) and all(isinstance(e, str) for e in evidence)):
        problems.append(f"{sid}: guide.evidence 应为字符串列表")

    for key in ("works_when", "fails_when", "risks"):
        if isinstance(guide.get(key), str) and "TODO" in guide[key]:
            problems.append(f"{sid}: guide.{key} 还留着 TODO")
    return problems


def summarize(guide: dict | None) -> dict:
    """给列表页用的精简版：只要一句话逻辑 + 是否写了说明。"""
    if not guide:
        return {"has_guide": False, "thesis": ""}
    return {"has_guide": True, "thesis": guide.get("thesis") or ""}
