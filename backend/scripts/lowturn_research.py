"""低换手动量：换手压下来之后，同口径超额能不能翻正。

上一轮结论：mom_20d 换手 105 倍，对"同池等权买了不动"超额 -0.96%。
这里加一条缓冲带（跌出 top_n×(1+buffer) 才卖），扫参数看"换手—超额"的前沿。

选参区间刻意避开留出集：2019-01-01 ~ 2025-12-31。
2026 年那段留作最后验证，不参与挑参数。

用法：cd backend && .venv/bin/python scripts/lowturn_research.py
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.domains.backtest.service import run_backtest_task  # noqa: E402
from app.infra.tasks import TaskContext  # noqa: E402

SID = "mom_lowturn"
UNIVERSE = "hs300"
SEL_START, SEL_END = "2019-01-01", "2025-12-31"
FULL_END = "2026-11-30"

GRID = {
    "lookback": [20, 60, 120],
    "top_n": [5, 10],
    "rebalance": ["weekly", "monthly"],
    "buffer": [0.0, 0.5, 1.0],
}


def one(params: dict, start: str, end: str) -> dict:
    ctx = TaskContext(task_id=f"lt-{abs(hash(json.dumps(params, sort_keys=True)))}", payload={})
    r = run_backtest_task(ctx, {
        "strategy_id": SID, "params": params, "universe": UNIVERSE,
        "start": start, "end": end, "benchmark": "index:000300",
        "purpose": "research",
    })
    m = r["metrics"]
    return {
        "params": params,
        "run_id": r["run_id"],
        "annual_return": m.get("annual_return"),
        "excess_vs_index": m.get("excess_cagr"),
        "excess_vs_ew": m.get("excess_cagr_vs_ew"),
        "turnover": m.get("annual_turnover"),
        "fees": m.get("total_fees"),
        "sharpe": m.get("sharpe"),
        "mdd": m.get("max_drawdown"),
    }


def main() -> None:
    keys = list(GRID)
    combos = [dict(zip(keys, v)) for v in itertools.product(*(GRID[k] for k in keys))]
    print(f"网格 {len(combos)} 组，选参区间 {SEL_START} ~ {SEL_END}\n")

    rows = []
    for i, p in enumerate(combos, 1):
        r = one(p, SEL_START, SEL_END)
        rows.append(r)
        print(f"[{i:>2}/{len(combos)}] lb={p['lookback']:>3} top={p['top_n']:>2} {p['rebalance']:<7} "
              f"buf={p['buffer']:.1f} | 年化 {r['annual_return']*100:6.2f}%  "
              f"超额EW {r['excess_vs_ew']*100:+6.2f}%  换手 {r['turnover']:6.1f}")

    rows.sort(key=lambda x: -(x["excess_vs_ew"] or -9))
    out = Path(settings.data_dir) / "lowturn_research.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print("\n=== 前 6（按同口径超额）===")
    print(f"{'lookback':>8}{'top_n':>6}{'rebal':>9}{'buffer':>7}{'年化':>9}{'超额EW':>9}{'换手':>7}{'夏普':>7}")
    for r in rows[:6]:
        p = r["params"]
        print(f"{p['lookback']:>8}{p['top_n']:>6}{p['rebalance']:>9}{p['buffer']:>7.1f}"
              f"{r['annual_return']*100:>8.2f}%{r['excess_vs_ew']*100:>8.2f}%"
              f"{r['turnover']:>7.1f}{r['sharpe']:>7.2f}")

    # 稳健性：buffer 的平均效果（跨所有其它参数）
    print("\n=== buffer 的平均效应（同口径超额 / 换手）===")
    for b in GRID["buffer"]:
        sub = [r for r in rows if r["params"]["buffer"] == b]
        avg_ex = sum(r["excess_vs_ew"] for r in sub) / len(sub)
        avg_tv = sum(r["turnover"] for r in sub) / len(sub)
        print(f"  buffer={b:.1f}:  超额 {avg_ex*100:+6.2f}%   换手 {avg_tv:6.1f}")

    # 全区间复核 top3（含 2026 留出集，标注 contaminated）
    print("\n=== top3 全区间复核 2019-01-01 ~ 2026-11-30（含留出集）===")
    verify = []
    for r in rows[:3]:
        v = one(r["params"], SEL_START, FULL_END)
        verify.append(v)
        print(f"  {r['params']} -> 年化 {v['annual_return']*100:6.2f}%  超额EW {v['excess_vs_ew']*100:+6.2f}%  "
              f"换手 {v['turnover']:6.1f}")

    (Path(settings.data_dir) / "lowturn_verify.json").write_text(
        json.dumps(verify, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n结果: {out}")


if __name__ == "__main__":
    main()
