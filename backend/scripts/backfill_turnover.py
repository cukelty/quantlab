"""按"平均在用净值"口径重算历史 run 的年换手。

旧口径：turnover_value / initial_cash / years。
净值涨了 10 倍的策略，换手就被放大 10 倍，导致"高收益策略看起来换手高"这种假象。

新口径：turnover_value / mean(equity) / years。

只改派生指标，不动金额结果，所以不需要升 ENGINE_VERSION、不需要重跑。
用法：cd backend && .venv/bin/python scripts/backfill_turnover.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from app.core.config import settings  # noqa: E402


def new_turnover(d: dict) -> float | None:
    tl = d.get("timeline") or []
    tv = (d.get("stats") or {}).get("turnover_value")
    if not tl or tv is None or len(tl) < 2:
        return None
    eq = pd.Series([float(t["equity"]) for t in tl],
                   index=pd.to_datetime([t["date"] for t in tl]))
    years = max((eq.index[-1] - eq.index[0]).days / 365.0, 1e-9)
    avg = float(eq.mean())
    if avg <= 0:
        return None
    return round(float(tv) / avg / years, 2)


def main() -> None:
    con = sqlite3.connect(settings.db_path)
    rows = con.execute(
        "select id, metrics from runs where status='success' and result_path is not null"
    ).fetchall()
    changed = skipped = missing = 0
    for rid, mj in rows:
        p = Path(settings.run_dir) / rid / "result.json"
        if not p.exists():
            missing += 1
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        nt = new_turnover(d)
        if nt is None:
            skipped += 1
            continue
        old = (d.get("metrics") or {}).get("annual_turnover")
        d.setdefault("metrics", {})["annual_turnover"] = nt
        d["turnover_basis"] = "average_nav"
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

        try:
            m = json.loads(mj) if mj else {}
        except json.JSONDecodeError:
            m = {}
        m["annual_turnover"] = nt
        con.execute("update runs set metrics=? where id=?", (json.dumps(m, ensure_ascii=False), rid))
        if old != nt:
            changed += 1
            if changed <= 6:
                print(f"  {rid} {old} -> {nt}")
    con.commit()
    print(f"更新 {changed} 个 run（无 timeline 跳过 {skipped}，缺文件 {missing}）")


if __name__ == "__main__":
    main()
