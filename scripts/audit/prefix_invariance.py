"""前缀不变性检验：策略有没有用到未来数据。

原理很朴素：如果策略是因果的，那么"跑到 2023 年底"和"跑到 2025 年底"这两次回测，
在 2023 年底之前的净值必须**逐日相同**。任何差异都只能来自三种情况：

1. 策略读了未来数据（真前视）；
2. 引擎在某个环节用了全窗口信息（比如按整段数据做质量门禁、按整段算基准）；
3. 回测不可复现（随机性/线程顺序）。

第 2、3 种同样要修——它们会让"历史回测"在补数据之后悄悄变样。

注意：这个检验对**参数**不敏感，不需要知道策略想干什么，适合当全库的常规体检。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

API = "http://127.0.0.1:8000"
UNIVERSE = "demo"
START = "2019-01-01"
END_SHORT = "2023-12-31"
END_LONG = "2025-12-31"
SKIP = {"index_ma_timing"}  # 指数模式走另一套接口，单独验


def get(path: str):
    with urllib.request.urlopen(API + path, timeout=120) as f:
        return json.load(f)


def post(path: str, body: dict):
    req = urllib.request.Request(
        API + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as f:
        return json.load(f)


def run(strategy: str, end: str) -> str:
    before = {r["id"] for r in get("/api/backtest/runs?limit=500")}
    post("/api/backtest/run", {
        "strategy_id": strategy, "params": {}, "universe": UNIVERSE,
        "start": START, "end": end, "benchmark": "index:000300",
    })
    for _ in range(90):
        time.sleep(1.5)
        for r in get("/api/backtest/runs?limit=500"):
            if (r["id"] not in before and r["strategy_id"] == strategy
                    and r["universe"] == UNIVERSE and r["status"] in ("success", "failed")):
                if r["status"] != "success":
                    raise RuntimeError(f"{strategy}@{end} 失败 {r['id']}")
                return r["id"]
    raise TimeoutError(f"{strategy}@{end}")


def equity(run_id: str) -> dict[str, float]:
    t = get(f"/api/backtest/runs/{run_id}")["result"]["timeline"]
    return {x["date"]: float(x["equity"]) for x in t}


def compare(short: dict, long: dict) -> tuple[int, float, str]:
    dates = sorted(set(short) & set(long))
    worst, worst_day = 0.0, ""
    for d in dates:
        a, b = short[d], long[d]
        if b == 0:
            continue
        diff = abs(a / b - 1.0)
        if diff > worst:
            worst, worst_day = diff, d
    return len(dates), worst, worst_day


def main() -> None:
    strategies = [json.loads((d / "meta.json").read_text())["id"]
                  for d in sorted((ROOT / "backend/strategies").iterdir()) if d.is_dir()]
    strategies = [s for s in strategies if s not in SKIP]

    rows = []
    for s in strategies:
        try:
            a = equity(run(s, END_SHORT))
            b = equity(run(s, END_LONG))
        except Exception as exc:  # noqa: BLE001
            rows.append({"strategy": s, "error": str(exc)[:120]})
            print(f"{s:20s} ERROR {exc}")
            continue
        n, worst, day = compare(a, b)
        ok = worst <= 1e-9
        rows.append({"strategy": s, "days": n, "max_rel_diff": worst, "worst_day": day, "ok": ok})
        print(f"{s:20s} {'OK ' if ok else 'DIFF'} days={n:4d} max_rel_diff={worst:.3e} {day if not ok else ''}")

    Path("/tmp/prefix_invariance.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    bad = [r for r in rows if r.get("error") or not r.get("ok")]
    print(f"\n{len(rows) - len(bad)}/{len(rows)} 通过")


if __name__ == "__main__":
    main()
