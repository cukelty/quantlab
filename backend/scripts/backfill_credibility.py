"""重算所有历史 run 的可信度评级。

为什么需要单独回填：credibility 是**算完就写进 result.json** 的，
不是每次读页面现算。判定规则一改（例如"α 显著但 R² 低不能打勾"），
旧结果里的评级就还是旧结论，页面上会继续给错背书。

只改 `credibility` 一个字段，不动 metrics / 归因 / 曲线。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.domains.backtest.credibility import credibility  # noqa: E402
from app.infra.db import get_db  # noqa: E402


def main() -> int:
    runs_dir = settings.data_dir / "runs"
    with get_db() as db:
        rows = db.execute(
            "SELECT id, metrics FROM runs WHERE status='success' ORDER BY created_at"
        ).fetchall()

    changed = skipped = 0
    for r in rows:
        rid = r["id"]
        path = runs_dir / rid / "result.json"
        if not path.exists():
            skipped += 1
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        metrics = payload.get("metrics") or json.loads(r["metrics"] or "{}")
        old = (payload.get("credibility") or {}).get("grade")
        new = credibility(metrics, payload)
        if old != new.get("grade"):
            changed += 1
            print(f"{rid[:12]}  {old} -> {new.get('grade')}  {new.get('headline','')[:40]}")
        payload["credibility"] = new
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with get_db() as db:
            db.execute("UPDATE runs SET metrics=? WHERE id=?",
                       (json.dumps(metrics, ensure_ascii=False), rid))

    print(f"\n共 {len(rows)} 条：评级变化 {changed}，跳过 {skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
