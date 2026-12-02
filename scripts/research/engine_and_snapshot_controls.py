"""两个对照实验：引擎口径、成分快照。

为什么要单独跑：

1. **引擎**。`auto` 按标的数量在 loop / vector 之间切换，vector 不模拟涨跌停、
   整手、停牌。如果两个池子用不同引擎跑，比出来的差异里混着引擎的影响。
   这里用同一策略、同一池子、只换引擎，量化这个影响有多大。

2. **成分快照**。`universe_members` 只有 2026-11-30 一个快照，2019 年的回测
   用的是今天的名单——"后来才被纳入"的股票在进池前也被当成候选，结论偏乐观。
   把池子换成"2019 年就存在的成分"再跑一遍，两次的差就是这个偏差的估计。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from app.domains.market import storage  # noqa: E402
from app.domains.market.service import resolve_universe  # noqa: E402

API = "http://127.0.0.1:8000"
START, END = "2019-01-01", "2026-11-30"


def get(path: str):
    with urllib.request.urlopen(API + path, timeout=60) as f:
        return json.load(f)


def backtest(strategy: str, universe: str, benchmark: str, engine: str) -> str:
    before = {r["id"] for r in get("/api/backtest/runs?limit=500")}
    body = {
        "strategy_id": strategy,
        "params": {},
        "universe": universe,
        "start": START,
        "end": END,
        "benchmark": benchmark,
        "engine": engine,
    }
    req = urllib.request.Request(
        API + "/api/backtest/run",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=60).read()
    for _ in range(150):
        time.sleep(2)
        for r in get("/api/backtest/runs?limit=500"):
            if (
                r["id"] not in before
                and r["strategy_id"] == strategy
                and r["universe"] == universe
                and r["status"] in ("success", "failed")
            ):
                if r["status"] != "success":
                    raise SystemExit(f"{strategy}@{universe} 失败 {r['id']}")
                return r["id"]
    raise SystemExit(f"{strategy}@{universe} 超时")


def stable(universe: str) -> list[str]:
    syms = [s.symbol for s in resolve_universe(universe)]
    panel = storage.load_panel(syms, "2019-01-01", END)
    first = panel["close_adj"].apply(lambda c: c.first_valid_index())
    return sorted(first[first <= pd.Timestamp("2019-01-10")].index.tolist())


def main() -> None:
    out = {"window": [START, END], "runs": {}}
    plans = [
        (
            "accrual_quality@hs300_engine_vector",
            "accrual_quality",
            "index:000300",
            "index:000300",
            "vector",
        ),
    ]
    hs300_stable = stable("index:000300")
    print(f"hs300 稳定成分 {len(hs300_stable)} / 300")
    out["hs300_stable_n"] = len(hs300_stable)
    for s in ("state_switch_mom", "accrual_quality"):
        plans.append(
            (
                f"{s}@hs300_stable",
                s,
                "custom:" + ",".join(hs300_stable),
                "index:000300",
                "loop",
            )
        )

    for label, s, uni, bm, eng in plans:
        rid = backtest(s, uni, bm, eng)
        d = get(f"/api/backtest/runs/{rid}")
        r, m = d["result"], d["result"]["metrics"]
        out["runs"][label] = {
            "run_id": rid,
            "engine": r["engine"],
            "n_symbols": len(r["symbols"]),
            "metrics": {
                k: m.get(k)
                for k in (
                    "annual_return",
                    "sharpe",
                    "max_drawdown",
                    "excess_cagr",
                    "excess_cagr_vs_ew",
                    "annual_turnover",
                    "trade_count",
                )
            },
            "data_bias": {
                k: v for k, v in (r.get("data_bias") or {}).items() if k != "examples"
            },
        }
        print(
            f"   {label:40s} {rid} {r['engine']:6s} 年化 {m['annual_return']:+.2%} "
            f"夏普 {m['sharpe']:+.2f} 回撤 {m['max_drawdown']:.1%}"
        )

    Path("/tmp/controls.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
