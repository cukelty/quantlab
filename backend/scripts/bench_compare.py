"""同一批策略，两个基准各跑一遍：市值加权指数 vs 同池等权。

偏差实验的结论是：等权组合对市值加权指数，2019–2026 天然多出约 12pp/年。
那不是策略能力，是"拿等权组合比市值加权指数"的口径差。这个脚本量化它对每个策略的影响。

用法：cd backend && .venv/bin/python scripts/bench_compare.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.domains.backtest.service import run_backtest_task  # noqa: E402
from app.infra.tasks import TaskContext  # noqa: E402

STRATEGIES = ["mom_20d", "trend_filter_mom", "risk_adj_mom", "value_quality", "low_vol"]
START, END = "2019-01-01", "2026-11-30"
UNIVERSE = "hs300"
BENCHES = [("index:000300", "市值加权"), ("ew_bh", "同池等权")]


def one(sid: str, bench: str) -> dict:
    ctx = TaskContext(task_id=f"bench-{sid}-{bench}", payload={})
    res = run_backtest_task(ctx, {
        "strategy_id": sid, "params": {}, "universe": UNIVERSE,
        "start": START, "end": END, "benchmark": bench,
        "purpose": "bench_compare",
    })
    m = res["metrics"]
    return {
        "strategy": sid, "benchmark": bench, "run_id": res["run_id"],
        "annual_return": m.get("annual_return"),
        "excess_cagr": m.get("excess_cagr"),
        "sharpe": m.get("sharpe"),
        "max_drawdown": m.get("max_drawdown"),
    }


def main() -> None:
    rows: dict[str, dict] = {}
    for sid in STRATEGIES:
        rows[sid] = {"strategy": sid}
        for bench, label in BENCHES:
            r = one(sid, bench)
            rows[sid][label] = r["excess_cagr"]
            rows[sid]["annual"] = r["annual_return"]
            rows[sid]["sharpe"] = r["sharpe"]
            rows[sid]["mdd"] = r["max_drawdown"]
            rows[sid][f"run_{label}"] = r["run_id"]
        print(f"  {sid} done")

    out = Path(settings.data_dir) / "bench_compare.json"
    out.write_text(json.dumps(list(rows.values()), ensure_ascii=False, indent=2, default=str))

    print(f"\n{'策略':<18}{'年化':>8}{'超额(市值加权)':>16}{'超额(等权)':>13}{'口径差':>10}{'夏普':>7}")
    for r in rows.values():
        iw, ew = r["市值加权"] or 0, r["同池等权"] or 0
        print(f"{r['strategy']:<18}{r['annual']*100:>7.2f}%{iw*100:>15.2f}%{ew*100:>12.2f}%"
              f"{(iw - ew)*100:>9.2f}%{r['sharpe']:>7.2f}")
    print(f"\n结果文件: {out}")


if __name__ == "__main__":
    main()
