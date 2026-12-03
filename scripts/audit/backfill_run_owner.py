#!/usr/bin/env python3
"""把历史回测 run 的归属从 'local' 补回到真实用户。

为什么会有这个脚本：run 是在任务线程里落库的，早年那条路径拿不到登录态
（ContextVar 不跨线程），于是 `runs.user_id` 写成 'local'。只有一个用户时没人在意；
一旦开始多用户，'local' 就是"谁都能看、谁都能改"的公共数据——UAT 里直接复现了
跨用户读结果、跨用户改标签。

现在代码已经改成任务带着 `owner_id` 进来（docs/41 §P0），但**已经写进去的历史行**
还需要一次性补回来。归属必须靠证据恢复，不能猜：`tasks.result` 里存着
`{"run_id": ...}`，`tasks.owner_id` 是当时发任务的人——两者对上，就能确定
这个 run 是谁的。对不上的（系统任务、被清理的任务、跨版本删过的）保持 'local'，
留给管理员看，脚本会单独列出来。

用法（在仓库根目录跑，跟 contract_check.py 同一层）：
    backend/.venv/bin/python scripts/audit/backfill_run_owner.py            # 只报告，不改库
    backend/.venv/bin/python scripts/audit/backfill_run_owner.py --apply    # 真改
    backend/.venv/bin/python scripts/audit/backfill_run_owner.py --db /path/to/quantlab.db --apply
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND_DIR))


def _task_run_owner(db: sqlite3.Connection) -> dict[str, str]:
    """从 tasks 反推：run_id -> owner_id（只认 result 里带 run_id 且 owner 非空的）。"""
    out: dict[str, str] = {}
    for row in db.execute("SELECT owner_id, result FROM tasks WHERE owner_id IS NOT NULL AND result IS NOT NULL"):
        try:
            res = json.loads(row[1])
        except (TypeError, ValueError):
            continue
        if not isinstance(res, dict) or not row[0]:
            continue
        # 单次回测：result.run_id；参数扫描：result.rows[].run_id（每个组合一条）
        rows = res.get("rows")
        rids = [res.get("run_id")]
        if isinstance(rows, list):
            rids += [r.get("run_id") for r in rows if isinstance(r, dict)]
        for rid in rids:
            if rid:
                out[rid] = row[0]
    return out


def plan(db: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    mapping = _task_run_owner(db)
    fixable, orphans = [], []
    rows = db.execute(
        "SELECT id, user_id, strategy_id, created_at FROM runs WHERE user_id IS NULL OR user_id='local' "
        "ORDER BY created_at"
    ).fetchall()
    for rid, owner, sid, created in rows:
        if rid in mapping:
            fixable.append({"run_id": rid, "from": owner or "NULL", "to": mapping[rid],
                            "strategy_id": sid, "created_at": created})
        else:
            orphans.append({"run_id": rid, "owner": owner or "NULL", "strategy_id": sid,
                            "created_at": created})
    return fixable, orphans


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None, help="库路径，默认取 settings.db_path")
    ap.add_argument("--apply", action="store_true", help="真的写库（默认只打印计划）")
    args = ap.parse_args(argv)

    if args.db:
        db_file = Path(args.db)
    else:
        from app.core.config import settings
        db_file = Path(settings.db_path)
    if not db_file.exists():
        print(f"库不存在：{db_file}")
        return 2

    with sqlite3.connect(db_file) as db:
        fixable, orphans = plan(db)
        print(f"待补归属：{len(fixable)} 条；无据可查（保持 local）：{len(orphans)} 条")
        for r in fixable:
            print(f"  {r['run_id']}  {r['strategy_id']:<20} {r['from']} -> {r['to']}  ({r['created_at']})")
        if orphans:
            print("无法归属（需人工判断）:")
            for r in orphans[:50]:
                print(f"  {r['run_id']}  {r['strategy_id']:<20} owner={r['owner']}  ({r['created_at']})")
            if len(orphans) > 50:
                print(f"  ... 还有 {len(orphans) - 50} 条")
        if args.apply and fixable:
            for r in fixable:
                db.execute("UPDATE runs SET user_id=? WHERE id=?", (r["to"], r["run_id"]))
            db.commit()
            print(f"已写入 {len(fixable)} 条")
        elif fixable:
            print("（未加 --apply，库没动）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
