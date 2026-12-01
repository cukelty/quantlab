"""偏差上界实验：现有 hs300 回测的超额，有多少来自"成分表只有今日快照"。

背景：`universe_members` 只存了 2026-11-30 一天的成分，回测回溯到 2019 时用的是
"今天还活着且还在指数里"的 300 只。这些票能活到今天是幸存者，本身就比同期全市场好。
buy_hold 在 hs300 上跑出 +12.95pp 超额，而它没有任何选股逻辑——那 12.95pp 只可能是偏差。

三组对照（唯一变量是"选谁"，策略一律 buy_hold：首日等权建仓后不动）：

  A  今日 hs300 成分里随机 150          → 幸存者 + 等权
  B  2019-01 成交额前 150（当时真龙头） → 流动性/规模
  C  2019-01 可交易标的中随机 150（3 个 seed 取中位）→ 无偏基线

  A − C  ≈ 幸存者偏差（应扣掉的那部分）
  B − C  ≈ 大盘股溢价（真实可赚，不是偏差）

用法：cd backend && .venv/bin/python scripts/bias_ceiling.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import duckdb  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.domains.backtest.service import run_backtest_task  # noqa: E402
from app.infra.tasks import TaskContext  # noqa: E402

N = 150
START, END = "2019-01-01", "2026-11-30"
BENCH = "index:000300"
POOL = settings.bars_dir / "market=cn" / "freq=1d" / "*.parquet"


def jan2019_universe() -> list[str]:
    """2019-01-03 之前就在交易、且 2019 年 1 月有成交的标的。"""
    con = duckdb.connect()
    rows = con.execute(f"""
        select symbol, sum(amount) as amt, min(date) as d0
        from read_parquet('{POOL}')
        where date >= '2019-01-01' and date <= '2019-01-31'
        group by symbol
    """).fetchall()
    con.close()
    return [{"symbol": r[0], "amt": float(r[1])} for r in rows if str(r[2]) < "2019-01-04"]


def hs300_today() -> list[str]:
    from app.infra.db import get_db
    with get_db() as db:
        rows = db.execute(
            "select distinct symbol from universe_members where universe='index:000300'"
        ).fetchall()
    return [r[0] for r in rows]


def _used(run_id: str) -> int:
    """引擎最后真正用上的标的数（今日成分里有些 2019 年还没上市，会被剔掉）。"""
    try:
        d = json.loads((settings.run_dir / run_id / "result.json").read_text())
        return len(d.get("symbols") or [])
    except (OSError, ValueError):
        return 0


def run(name: str, symbols: list[str], bench: str = BENCH) -> dict:
    ctx = TaskContext(task_id=f"bias-{name}", payload={})
    res = run_backtest_task(ctx, {
        "strategy_id": "buy_hold",
        "params": {},
        "universe": "custom:" + ",".join(symbols),
        "start": START, "end": END,
        "benchmark": bench,
        "purpose": "bias_experiment",
    })
    m = res["metrics"]
    return {
        "group": name,
        "n_input": len(symbols),
        "n_used": _used(res["run_id"]),
        "run_id": res["run_id"],
        "annual_return": m.get("annual_return"),
        "excess_cagr": m.get("excess_cagr"),
        "sharpe": m.get("sharpe"),
        "max_drawdown": m.get("max_drawdown"),
    }


def main() -> None:
    pool = jan2019_universe()
    pool.sort(key=lambda x: -x["amt"])
    print(f"2019-01-03 前已上市且有成交: {len(pool)} 只")

    results = []

    # A：今日 hs300 随机 150（seed 固定，可复现）
    today = sorted(hs300_today())
    random.Random(42).shuffle(today)
    results.append(run("A_今日成分随机150", today[:N]))

    # B：2019-01 成交额前 150
    results.append(run("B_2019成交额前150", [x["symbol"] for x in pool[:N]]))

    # C：2019 可交易标的中随机 150，三个 seed
    for seed in (42, 7, 2024):
        cand = [x["symbol"] for x in pool]
        random.Random(seed).shuffle(cand)
        results.append(run(f"C_随机150_seed{seed}", cand[:N]))

    # D：把 A 组的基准换成"同池等权买入持有"——超额应≈0（只剩费用）。
    # 这一组直接量化"市值加权基准 vs 等权组合"的红利有多大。
    results.append(run("D_今日成分随机150_等权基准", today[:N], bench="ew_bh"))

    out = Path(settings.data_dir) / "bias_experiment.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str))

    print(f"\n{'组':<22}{'实际':>5}{'年化':>9}{'超额':>9}{'夏普':>7}{'MDD':>9}")
    for r in results:
        print(f"{r['group']:<22}{r['n_used']:>5}"
              f"{r['annual_return']*100:>8.2f}%{r['excess_cagr']*100:>8.2f}%"
              f"{r['sharpe']:>7.2f}{r['max_drawdown']*100:>8.2f}%")

    a = results[0]["excess_cagr"]
    cs = [r["excess_cagr"] for r in results if r["group"].startswith("C")]
    cm = sorted(cs)[len(cs) // 2]
    b = results[1]["excess_cagr"]
    print(f"\n幸存者偏差 A−C 中位 = {(a - cm)*100:+.2f}pp")
    print(f"大盘股溢价 B−C 中位 = {(b - cm)*100:+.2f}pp")
    print(f"结果文件: {out}")


if __name__ == "__main__":
    main()
