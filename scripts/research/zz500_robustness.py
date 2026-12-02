"""zz500 稳健性检验：把 hs300 的结论放到中盘股上再问一遍。

为什么要单独写脚本而不是手点：这次要比的是**同一策略在不同池子/不同引擎下**的差异，
口径必须完全一致（区间、基准、成本、引擎），手点很容易漏一项，而漏掉的那一项
恰好就是差异的来源。

审计要点（写进输出，不靠记忆）：
- engine 显式指定 loop。auto 会按标的数量切到 vector，vector 不模拟涨跌停/整手/停牌，
  拿它和 hs300 的 loop 结果比，比的是引擎不是池子。
- 记录每次 run 的 data_snapshot / data_bias / engine_rules，结论要能追到数据版本。
- 另跑一组"2019 年就存在的成分"（369 只），用来估计单日快照带来的幸存者偏差。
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
POOLS = {"hs300": "index:000300", "zz500": "index:000905"}
STRATEGIES = ["state_switch_mom", "accrual_quality", "reversal_1m", "earnings_accel"]


def get(path: str):
    with urllib.request.urlopen(API + path, timeout=60) as f:
        return json.load(f)


def post(path: str, body: dict):
    req = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as f:
        return json.load(f)


def stable_members() -> list[str]:
    """2019-01-10 之前就有行情的 zz500 成员：剔除"后来上市才进指数"的那批。"""
    syms = [s.symbol for s in resolve_universe("index:000905")]
    panel = storage.load_panel(syms, "2019-01-01", END)
    first = panel["close_adj"].apply(lambda c: c.first_valid_index())
    return sorted(first[first <= pd.Timestamp("2019-01-10")].index.tolist())


def submit(strategy: str, universe: str, benchmark: str, label: str) -> str:
    before = {r["id"] for r in get("/api/backtest/runs?limit=500")}
    post(
        "/api/backtest/run",
        {
            "strategy_id": strategy,
            "params": {},
            "universe": universe,
            "start": START,
            "end": END,
            "benchmark": benchmark,
            "engine": "loop",
        },
    )
    for _ in range(120):
        time.sleep(2)
        for r in get("/api/backtest/runs?limit=500"):
            if (
                r["id"] not in before
                and r["strategy_id"] == strategy
                and r["universe"] == universe
            ):
                if r["status"] in ("success", "failed"):
                    if r["status"] != "success":
                        raise SystemExit(f"{label} 失败：{r['id']}")
                    return r["id"]
    raise SystemExit(f"{label} 超时")


def collect(run_id: str) -> dict:
    d = get(f"/api/backtest/runs/{run_id}")
    r, m = d["result"], d["result"]["metrics"]
    return {
        "run_id": run_id,
        "engine": r["engine"],
        "calc_era": d.get("calc_era"),
        "n_symbols": len(r["symbols"]),
        "benchmark": r["benchmark"],
        "engine_rules": r.get("engine_rules"),
        "data_snapshot": r.get("data_snapshot"),
        "data_bias": {
            k: v for k, v in (r.get("data_bias") or {}).items() if k != "examples"
        },
        "metrics": {
            k: m.get(k)
            for k in (
                "annual_return",
                "sharpe",
                "max_drawdown",
                "excess_cagr",
                "excess_cagr_vs_ew",
                "benchmark_ew_cagr",
                "annual_turnover",
                "trade_count",
                "total_fees",
                "periods",
            )
        },
        "timeline": [
            {"date": t["date"], "equity": t["equity"], "benchmark": t.get("benchmark")}
            for t in r["timeline"]
        ],
    }


def main() -> None:
    out: dict = {"window": [START, END], "engine": "loop", "runs": {}}

    print("== 计算 2019 年就存在的 zz500 成分 ==")
    stable = stable_members()
    print(f"   稳定成分 {len(stable)} / 500")
    out["stable_universe_n"] = len(stable)

    plans = []
    for s in STRATEGIES:
        plans.append((f"{s}@zz500", s, "index:000905", "index:000905"))
    for s in ("state_switch_mom", "accrual_quality", "reversal_1m"):
        plans.append(
            (f"{s}@zz500_stable", s, "custom:" + ",".join(stable), "index:000905")
        )
    # 引擎对照：同一策略同一池子，只用 vector 跑一遍，量化"换引擎"本身的影响
    plans.append(
        (
            "accrual_quality@hs300_vector",
            "accrual_quality",
            "index:000300",
            "index:000300",
        )
    )

    for label, s, uni, bm in plans:
        rid = submit(s, uni, bm, label)
        got = collect(rid)
        out["runs"][label] = got
        m = got["metrics"]
        print(
            f"   {label:38s} {rid}  {got['engine']:6s}  "
            f"年化 {m['annual_return']:+.2%}  夏普 {m['sharpe']:+.2f}  回撤 {m['max_drawdown']:.1%}"
        )

    path = Path("/tmp/zz500_robustness.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n写入 {path}")


if __name__ == "__main__":
    main()
