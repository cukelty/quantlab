"""前缀不变性检验：策略有没有用到未来数据。

原理很朴素：如果策略是因果的，那么"跑到 2023 年底"和"跑到 2025 年底"这两次回测，
在 2023 年底之前的净值必须**逐日相同**。任何差异都只能来自三种情况：

1. 策略读了未来数据（真前视）；
2. 引擎在某个环节用了全窗口信息（比如按整段数据做质量门禁、按整段算基准）；
3. 回测不可复现（随机性/线程顺序）。

第 2、3 种同样要修——它们会让"历史回测"在补数据之后悄悄变样。

注意：这个检验对**参数**不敏感，不需要知道策略想干什么，适合当全库的常规体检。

实现说明（2026-12 修）：以前靠"轮询 runs 列表里出现新 id"来等结果。但 run id 是
参数+区间+版本的确定性哈希，同配置第二次跑会**命中缓存**、不会产生新记录，
于是每个策略都要白白等满 135 秒再报 TimeoutError。
现在改为按任务 id 轮询（`/api/system/tasks/{id}`），命中缓存也能立刻拿到 run_id。

用法：
    python scripts/audit/prefix_invariance.py                  # demo 池全策略
    python scripts/audit/prefix_invariance.py --universe hs300 --start 2019-01-01
    python scripts/audit/prefix_invariance.py --strategies mom_20d,state_switch_mom
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

API = os.environ.get("QL_API", "http://127.0.0.1:8000")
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


def run(strategy: str, universe: str, start: str, end: str, benchmark: str,
        timeout_s: int = 900) -> str:
    """提交回测并等到结束，返回 run_id（缓存命中时返回已有 run 的 id）。"""
    task_id = post("/api/backtest/run", {
        "strategy_id": strategy, "params": {}, "universe": universe,
        "start": start, "end": end, "benchmark": benchmark,
    })["task_id"]
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        t = get(f"/api/system/tasks/{task_id}")
        if t["status"] == "success":
            res = t.get("result") or {}
            if not res.get("run_id"):
                raise RuntimeError(f"{strategy}@{end} 任务成功但没有 run_id")
            return res["run_id"]
        if t["status"] in ("failed", "cancelled"):
            raise RuntimeError(f"{strategy}@{end} {t['status']}: {t.get('error')}")
        time.sleep(1.0)
    raise TimeoutError(f"{strategy}@{end} 超过 {timeout_s}s 未完成")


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
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="demo")
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--end-short", default="2023-12-31")
    ap.add_argument("--end-long", default="2025-12-31")
    ap.add_argument("--benchmark", default="ew_bh")
    ap.add_argument("--strategies", default="", help="逗号分隔；留空=全部")
    ap.add_argument("--out", default="/tmp/prefix_invariance.json")
    ap.add_argument("--api", default="", help="后端地址，默认取环境变量 QL_API 或 :8000")
    args = ap.parse_args()
    if args.api:
        global API
        API = args.api

    if args.strategies:
        strategies = [s.strip() for s in args.strategies.split(",") if s.strip()]
    else:
        strategies = [json.loads((d / "meta.json").read_text())["id"]
                      for d in sorted((ROOT / "backend/strategies").iterdir()) if d.is_dir()]
        strategies = [s for s in strategies if s not in SKIP]

    rows = []
    for s in strategies:
        try:
            a = equity(run(s, args.universe, args.start, args.end_short, args.benchmark))
            b = equity(run(s, args.universe, args.start, args.end_long, args.benchmark))
        except Exception as exc:  # noqa: BLE001
            rows.append({"strategy": s, "error": str(exc)[:160]})
            print(f"{s:22s} ERROR {exc}")
            continue
        n, worst, day = compare(a, b)
        ok = worst <= 1e-9
        rows.append({"strategy": s, "universe": args.universe, "days": n,
                     "max_rel_diff": worst, "worst_day": day, "ok": ok})
        print(f"{s:22s} {'OK ' if ok else 'DIFF'} days={n:4d} "
              f"max_rel_diff={worst:.3e} {day if not ok else ''}")

    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    bad = [r for r in rows if r.get("error") or not r.get("ok")]
    print(f"\n{len(rows) - len(bad)}/{len(rows)} 通过（结果写入 {args.out}）")


if __name__ == "__main__":
    main()
