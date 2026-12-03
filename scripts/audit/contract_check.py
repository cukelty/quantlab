"""静态契约体检：策略声明 vs 代码、前端调用 vs 后端路由。

跑一次几秒钟，适合在改完策略/路由后先跑它，再跑 pytest。
用法：backend/.venv/bin/python scripts/audit/contract_check.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

problems: list[str] = []


def check_strategies() -> int:
    root = ROOT / "backend/strategies"
    # 只查随仓库发布的策略。`u_*` 是用户在运行时自己建的私有策略目录
    # （data，不是代码），可能有半写状态、也可能随时被用户改名/删除，
    # 拿它当契约会误报——以前这里一遇到用户目录就直接 FileNotFound 崩掉。
    metas = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("u_"))
    ids = set()
    for d in metas:
        meta_file = d / "meta.json"
        if not meta_file.exists():
            print(f"  跳过（没有 meta.json）：{d.name}")
            continue
        meta = json.loads(meta_file.read_text())
        sid = meta.get("id") or ""
        src = (d / "strategy.py").read_text()
        if sid != d.name:
            problems.append(f"{d.name}: meta.id={sid!r} 与目录名不一致")
        if sid in ids:
            problems.append(f"{d.name}: 策略 id 重复 {sid}")
        ids.add(sid)

        props = set((meta.get("params_schema") or {}).get("properties", {}))
        used = set(re.findall(r'ctx\.params\["(\w+)"\]', src)) | set(
            re.findall(r'ctx\.params\.get\("(\w+)"', src))
        for k in sorted(used - props):
            problems.append(f"{sid}: 代码读了 ctx.params[{k!r}]，但 params_schema 没声明")

        fund_used = set(re.findall(r"fund_(\w+)", src))
        fund_decl = set(meta.get("fundamentals") or [])
        for k in sorted(fund_used - fund_decl):
            problems.append(f"{sid}: 代码用了 fund_{k}，但 meta.fundamentals 没声明")

        # 中文说明书：每个策略都要有，且参数说明必须和 schema 一一对应
        from app.domains.strategy.guide import validate_guide

        problems.extend(validate_guide(meta))
    return len(metas)


def check_api() -> tuple[int, int]:
    from app.main import app

    routes = [getattr(r, "path", "") for r in app.routes if getattr(r, "path", "").startswith("/api")]
    patterns = [re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", r) + "$") for r in routes]

    src = ROOT / "frontend/src"
    literals: dict[str, set[str]] = {}
    for f in src.rglob("*.ts*"):
        for m in re.finditer(r'["\'](/api/[^"\']*)["\']', f.read_text()):
            p = m.group(1).split("?")[0]
            if "${" in p or p.endswith("/"):
                continue
            literals.setdefault(p, set()).add(f.name)

    for p, files in sorted(literals.items()):
        if not any(pat.match(p) for pat in patterns):
            problems.append(f"前端 {'/'.join(sorted(files))} 调了不存在的接口 {p}")
    return len(literals), len(set(routes))


def main() -> None:
    n_strat = check_strategies()
    n_fe, n_api = check_api()
    print(f"策略 {n_strat} 个 · 前端静态接口引用 {n_fe} 条 · 后端 /api 路由 {n_api} 条")
    if problems:
        print(f"\n发现 {len(problems)} 个问题：")
        for p in problems:
            print("  -", p)
        raise SystemExit(1)
    print("契约一致。")


if __name__ == "__main__":
    main()
