#!/usr/bin/env python
"""三项"待定"的只读验证：改判 / 入库门槛 / 策略相关性。

设计约束（很重要，别改坏）：

1. **不写开发库**。脚本把 `data/meta/quantlab.db` 复制到临时目录，`DB_PATH` 与
   `RUN_DIR` 都指到副本上；开发库的 run 数、`multiple-testing` 的 N 都不会被这次
   验证改写。否则"验证 223 次试验的门槛"这件事本身就把 N 又改了一次。
2. **不改判定**。这里只产出数字，`meta.json` 的 `verdict`、`docs/33`、前端徽标
   一律不动——改不改由人拍板。
3. **回测参数写死**：`engine=loop`、`benchmark=ew_bh`、`2019-01-01~2026-11-30`。
   `run_id` 里含 `ENGINE_VERSION` 与数据快照，所以本机 1.6.1 跑的这批不会命中
   1.5.0 的历史缓存；反过来，**同一台机器上重跑本脚本会命中自己上一次的缓存**，
   这是有意的（省时间），要强制新算就换 `--tag` 或清 `RUN_DIR`。

用法：
    cd backend && .venv/bin/python ../scripts/audit/verify_open_items.py verdict
    ... thresholds
    ... corr
    ... all --json /tmp/open-items.json

每个子命令都把结论打到 stdout（markdown 片段），再拼进 `docs/43-open-items-verification.md`。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sqlite3
import statistics
import sys
import tempfile
from pathlib import Path
from statistics import NormalDist

BACKEND = Path(__file__).resolve().parents[2] / "backend"
PROJECT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

NORM = NormalDist()
EXPORTS: dict = {}   # 名称 -> DataFrame，供 main() 落 CSV

START = "2019-01-01"
END = "2026-11-30"
BENCH = "ew_bh"
POOLS = {"hs300": "hs300", "zz500": "zz500", "index:000300": "000300"}


# ---------------------------------------------------------------- 环境隔离
def isolate() -> tuple[Path, Path]:
    """把库与结果目录搬到临时区，开发库保持只读。"""
    if os.environ.get("VERIFY_DB_COPIED") == "1":
        return Path(os.environ["DB_PATH"]), Path(os.environ["RUN_DIR"])
    root = Path(tempfile.gettempdir()) / "ql_verify_open_items"
    root.mkdir(exist_ok=True)
    src = PROJECT / "data" / "meta" / "quantlab.db"
    dst = root / "quantlab.db"
    if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
        shutil.copy2(src, dst)
    # 再加一份"进来时的原始快照"：门槛那一节要数的是**验证之前**库里有几次试验。
    # 否则本轮为了看相关性新跑的 20 多条 run 会把 N 从 224 顶到 244，
    # 算出来的阈值和歷史对不上（第一次跑就踩了这个坑）。
    base = root / "quantlab.base.db"
    if not base.exists() or base.stat().st_mtime < src.stat().st_mtime:
        shutil.copy2(src, base)
    runs = root / "runs"
    runs.mkdir(exist_ok=True)
    os.environ["DB_PATH"] = str(dst)
    os.environ["RUN_DIR"] = str(runs)
    os.environ["VERIFY_DB_COPIED"] = "1"
    os.environ.setdefault("SCHEDULER_ENABLED", "0")
    return dst, runs


# ---------------------------------------------------------------- 跑回测
def _daily(equity: list[float]) -> list[float]:
    out = []
    for i in range(1, len(equity)):
        prev = equity[i - 1]
        out.append(equity[i] / prev - 1.0 if prev else 0.0)
    return out


def run_one(sid: str, pool: str, *, tag: str = "", params: dict | None = None,
            start: str = START, end: str = END) -> dict:
    """跑一个策略×池，返回 {run_id, metrics, daily, bench_daily, dates, ...}。"""
    from app.domains.backtest import service
    from app.infra.tasks import TaskContext

    if pool in ("hs300", "zz500"):
        payload = {"strategy_id": sid, "universe": pool, "start": start, "end": end,
                   "benchmark": BENCH, "engine": "loop", "params": params or {},
                   "purpose": f"verify-open-items{(':' + tag) if tag else ''}"}
        ctx = TaskContext(task_id=f"verify-{sid}-{pool}{tag}", payload=payload)
        res = service.run_backtest_task(ctx, payload)
    else:
        payload = {"strategy_id": sid, "index": POOLS[pool], "start": start, "end": end,
                   "engine": "index", "params": params or {},
                   "purpose": f"verify-open-items{(':' + tag) if tag else ''}"}
        ctx = TaskContext(task_id=f"verify-{sid}-{pool}{tag}", payload=payload)
        res = service.run_index_task(ctx, payload)

    rid = res["run_id"]
    path = Path(os.environ["RUN_DIR"]) / rid / "result.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    tl = data["timeline"]
    dates = [row["date"] for row in tl]
    eq = [row["equity"] for row in tl]
    bm = [row.get("benchmark") for row in tl]
    bench_ok = all(isinstance(b, (int, float)) and b for b in bm)
    return {
        "strategy_id": sid, "pool": pool, "run_id": rid, "reused": res.get("reused", False),
        "metrics": data["metrics"], "engine": data.get("engine"),
        "start": dates[1] if len(dates) > 1 else None, "end": dates[-1],
        "dates": dates[1:],
        "daily": _daily(eq),
        "bench_daily": _daily([float(b) for b in bm]) if bench_ok else None,
        "data_bias": data.get("data_bias"),
        "end_invested": (1 - tl[-1]["cash"] / tl[-1]["equity"]) if tl[-1].get("equity") else None,
        "path": str(path),
    }


# ---------------------------------------------------------------- ① 改判
def block_bootstrap(x: list[float], block: int = 21, n: int = 5000, seed: int = 42,
                    ann: int = 252) -> dict:
    """对日收益序列做循环块 bootstrap（块长 21 日），返回年化均值/IR 的 95% CI。"""
    import random

    T = len(x)
    if T < block * 3:
        return {"n": T, "note": "序列太短，不做 bootstrap"}
    rng = random.Random(seed)
    n_blocks = math.ceil(T / block)
    starts_max = T - block
    means, irs = [], []
    for _ in range(n):
        sample = []
        for _ in range(n_blocks):
            s = rng.randint(0, starts_max)
            sample.extend(x[s:s + block])
        sample = sample[:T]
        mu = sum(sample) / T
        means.append(mu * ann)
        sd = statistics.pstdev(sample)
        irs.append(mu / sd * math.sqrt(ann) if sd else 0.0)
    means.sort()
    irs.sort()
    def q(arr, p):
        return arr[int(p * (len(arr) - 1))]
    return {
        "n": T, "block": block, "boot": n, "seed": seed,
        "mean_ann": sum(x) / T * ann,
        "mean_ci": [q(means, 0.025), q(means, 0.975)],
        "ir": (sum(x) / T) / statistics.pstdev(x) * math.sqrt(ann) if statistics.pstdev(x) else None,
        "ir_ci": [q(irs, 0.025), q(irs, 0.975)],
        "p_le_0": sum(1 for m in means if m <= 0) / len(means),
    }


def _slice(dates: list[str], daily: list[float], lo: str, hi: str | None = None) -> list[float]:
    return [d for dt, d in zip(dates, daily) if dt >= lo and (hi is None or dt < hi)]


def cmd_verdict(args) -> dict:
    rows = []
    series, dates_for = {}, {}
    for sid in ("multi_factor", "earnings_accel"):
        for pool in ("hs300", "zz500"):
            r = run_one(sid, pool, tag="verdict")
            exc = [a - b for a, b in zip(r["daily"], r["bench_daily"])] if r["bench_daily"] else None
            if exc is None:
                raise RuntimeError(f"{sid}/{pool} 基准序列缺失")
            seg = {
                "2019-2022": _slice(r["dates"], exc, "2019-01-01", "2023-01-01"),
                "2023-2026": _slice(r["dates"], exc, "2023-01-01"),
            }
            seg_stats = {k: {"n": len(v), "ann": sum(v) / len(v) * 252 if v else None,
                             "pos": sum(v) > 0 if v else None} for k, v in seg.items()}
            starts = {}
            for lo in ("2019-01-01", "2020-01-01", "2021-01-01"):
                v = _slice(r["dates"], exc, lo)
                starts[lo[:4]] = {"n": len(v), "ann": sum(v) / len(v) * 252 if v else None,
                                  "sr_excess": (sum(v) / len(v)) / statistics.pstdev(v) * math.sqrt(252)
                                  if len(v) > 30 and statistics.pstdev(v) else None}
            series[f"{sid}@{pool}"] = exc
            dates_for[f"{sid}@{pool}"] = r["dates"]
            rows.append({
                "strategy_id": sid, "pool": pool, "run_id": r["run_id"],
                "periods": r["metrics"].get("periods"),
                "annual_return": r["metrics"].get("annual_return"),
                "excess_cagr": r["metrics"].get("excess_cagr"),
                "sharpe": r["metrics"].get("sharpe"),
                "bench_cagr": r["metrics"].get("benchmark_cagr"),
                "excess_ann_arith": sum(exc) / len(exc) * 252,
                "bootstrap": block_bootstrap(exc),
                "segments": seg_stats, "by_start": starts,
                "data_bias": {k: r["data_bias"].get(k) for k in
                              ("delisted_after_start", "universe_is_current_snapshot")}
                if r["data_bias"] else None,
            })
    # 校准：纯 buy_hold 策略 vs ew_bh 的差，就是"整手/费用/100 万买不满 300 只"带来的
    # 实现拖累。所有超额都带这个方向的顺风，必须先把量级说清。
    calib = []
    for pool in ("hs300", "zz500"):
        r = run_one("buy_hold", pool, tag="calib")
        calib.append({"pool": pool, "run_id": r["run_id"],
                      "annual_return": r["metrics"].get("annual_return"),
                      "bench_cagr": r["metrics"].get("benchmark_cagr"),
                      "drag": r["metrics"].get("excess_cagr"),
                      "fills": r["metrics"].get("fill_quality"),
                      "end_invested": r.get("end_invested")})
    import pandas as pd

    EXPORTS["verdict_excess"] = pd.DataFrame(
        {k: pd.Series(v, index=pd.to_datetime(dates_for[k])) for k, v in series.items()}
    ) if series else None
    return {"item": "verdict", "start": START, "end": END, "engine": "loop 1.6.1",
            "benchmark": BENCH, "rows": rows, "calibration": calib}


# ---------------------------------------------------------------- ② 门槛
def _pvals(pools=("hs300", "zz500")) -> dict:
    """重算库级 p 值（与 multiple_testing.primary_runs 同口径，但只取标准池）。

    口径差异要说清：`primary_runs()` 把 index:000300 / index:000905 也算进来，
    那是"指数择时"这一类，跟选股策略不是同一把尺子；docs/37 的 223/88 是
    **只数 hs300/zz500** 得出的。这里两种都算，正文用后者对齐历史。
    """
    from app.domains.backtest import multiple_testing as mt

    base_db = Path(os.environ["DB_PATH"]).with_name("quantlab.base.db")
    con = sqlite3.connect(str(base_db if base_db.exists() else os.environ["DB_PATH"]))
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id,strategy_id,universe,start_date,end_date,metrics "
                       "FROM runs WHERE status='success'").fetchall()
    con.close()
    out = []
    for r in rows:
        if r["universe"] not in pools:
            continue
        m = json.loads(r["metrics"] or "{}")
        if (m.get("engine") or "loop") == "vector":
            continue
        p = mt.p_value_one_sided(m.get("sharpe"), m.get("periods"))
        if p is None:
            continue
        out.append({"run_id": r["id"], "strategy_id": r["strategy_id"],
                    "universe": r["universe"], "sharpe": m.get("sharpe"),
                    "periods": m.get("periods"), "p": p})
    pv = [o["p"] for o in out]
    return {"rows": out, "p": pv}


def cmd_thresholds(args) -> dict:
    from app.domains.backtest import multiple_testing as mt

    base = _pvals()
    pv = base["p"]
    n = len(pv)
    periods = [o["periods"] for o in base["rows"] if o["periods"]]
    T = statistics.median(periods)
    sigma_T = math.sqrt(252.0 / T)                  # 单条估计量的年化夏普标准差
    sharpes = [float(o["sharpe"]) for o in base["rows"] if o["sharpe"] is not None]
    mean_sr = sum(sharpes) / len(sharpes)
    sr_std = statistics.stdev(sharpes)

    bh = mt.benjamini_hochberg(pv, 0.05)
    bonf = 0.05 / n
    qvals = bh["q_values"]

    def power(alpha_ann: float, thresh: float) -> float:
        """真实年化 alpha 下，单条测试通过固定门槛的概率（正态近似）。"""
        if thresh <= 0:
            return 0.0
        z_crit = NORM.inv_cdf(1 - thresh)
        return 1 - NORM.cdf(z_crit - alpha_ann / sigma_T)

    def bh_row(q: float) -> tuple:
        """BH 的"等效门槛"取末位命中那条的临界值 q·k/m；命中 0 条则无门槛可比。"""
        k = sum(1 for x in qvals if x <= q)
        return k, (q * k / n if k else None)

    k10, t10 = bh_row(0.10)
    k05, t05 = bh_row(0.05)
    k01, t01 = bh_row(0.01)
    defs = [
        ("raw p<0.05（不做校正）", 0.05, sum(1 for p in pv if p <= 0.05), 11.2),
        ("BH q=0.10", t10, k10, 0.10 * k10),
        ("BH q=0.05（现用）", t05, k05, 0.05 * k05),
        ("BH q=0.01", t01, k01, 0.01 * k01),
        ("Bonferroni 0.05/N（现用）", bonf, sum(1 for p in pv if p <= bonf), 0.05),
        ("自定义 p<0.001", 0.001, sum(1 for p in pv if p <= 0.001), n * 0.001),
        ("自定义 p<1e-4", 1e-4, sum(1 for p in pv if p <= 1e-4), n * 1e-4),
    ]
    table = []
    for name, thresh, hits, fp in defs:
        # BH 是自适应门槛：门槛列写末位命中阈值，power 用它当参照（偏保守）
        eff = thresh if thresh is not None else 0.0
        table.append({
            "rule": name, "threshold": thresh, "effective_threshold": eff, "hits": hits,
            "expected_false_positives_if_all_null": fp,
            "power_alpha_0.3": power(0.3, eff),
            "power_alpha_0.5": power(0.5, eff),
            "power_alpha_0.8": power(0.8, eff),
        })

    # 反向问题：门槛要"有意义"需要多大样本
    need = []
    for label, nn in (("N=1（不校正）", 1), ("N=10", 10), ("N=50", 50),
                      ("N=223（当前库）", n), ("N=1000", 1000)):
        z = NORM.inv_cdf(1 - 0.05 / nn) + NORM.inv_cdf(0.8)
        need.append({
            "trials": label, "n": nn, "bonferroni": 0.05 / nn,
            "alpha_min_at_power_0.8": z * sigma_T,
            "T_years_needed_for_alpha_0.5": (z * math.sqrt(252) / 0.5) ** 2 / 252,
            "T_years_needed_for_alpha_0.8": (z * math.sqrt(252) / 0.8) ** 2 / 252,
        })
    return {
        "item": "thresholds", "n_trials": n, "raw_hits": sum(1 for p in pv if p <= 0.05),
        "bonferroni_threshold": bonf, "bonferroni_hits": sum(1 for p in pv if p <= bonf),
        "bh_hits": bh["significant"], "median_periods": T, "sigma_annual_sharpe": sigma_T,
        "sharpe_mean": mean_sr, "sharpe_std": sr_std,
        "expected_max_sharpe_null": mt.expected_max_sharpe(sr_std, n),
        "max_sharpe": max(sharpes), "table": table, "sample_need": need,
        "note": "p 值为单边正态近似（H0: 夏普≤0）；power 用 σ=√(252/T) 的正态近似，"
                "未考虑试验间相关性，因此真实 power 略高于表中值。",
    }


# ---------------------------------------------------------------- ③ 相关
def _clusters(names: list[str], corr: dict, cut: float = 0.8) -> list[dict]:
    """平均联动层次聚类（距离 = 1-|ρ|），在 |ρ|>cut 处切。无 scipy 依赖。"""
    groups = [[n] for n in names]

    def dist(a: list[str], b: list[str]) -> float:
        vals = [1 - abs(corr[x][y]) for x in a for y in b]
        return sum(vals) / len(vals)

    while len(groups) > 1:
        best = None
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                d = dist(groups[i], groups[j])
                if best is None or d < best[0]:
                    best = (d, i, j)
        if best is None or best[0] > 1 - cut:
            break
        _, i, j = best
        groups[i] = groups[i] + groups[j]
        groups.pop(j)
    out = []
    for g in groups:
        if len(g) == 1:
            continue
        pairs = [(x, y, corr[x][y]) for i, x in enumerate(g) for y in g[i + 1:]]
        out.append({"members": g, "min_abs": min(abs(p[2]) for p in pairs),
                    "max_abs": max(abs(p[2]) for p in pairs),
                    "pairs": [{"a": a, "b": b, "rho": round(r, 4)} for a, b, r in pairs]})
    out.sort(key=lambda c: -c["max_abs"])
    return out


def cmd_corr(args) -> dict:
    import pandas as pd

    sids = sorted(p.name for p in (BACKEND / "strategies").iterdir()
                  if p.is_dir() and not p.name.startswith("u_") and (p / "meta.json").exists())
    series, meta, failed, bench = {}, {}, {}, {}
    for sid in sids:
        pool = "index:000300" if sid == "index_ma_timing" else "hs300"
        try:
            r = run_one(sid, pool, tag="corr")
        except Exception as exc:      # noqa: BLE001 —— 一个策略跑不动不能拖垮整张矩阵
            failed[sid] = f"{type(exc).__name__}: {str(exc)[:180]}"
            print(f"[skip] {sid}: {failed[sid]}", file=sys.stderr)
            continue
        series[sid] = pd.Series(r["daily"], index=pd.to_datetime(r["dates"]))
        if r["bench_daily"]:
            bench[sid] = pd.Series(r["bench_daily"], index=pd.to_datetime(r["dates"]))
        meta[sid] = {"run_id": r["run_id"], "pool": pool, "engine": r["engine"],
                     "periods": r["metrics"].get("periods"),
                     "annual_return": r["metrics"].get("annual_return"),
                     "first": r["dates"][0], "last": r["dates"][-1], "n": len(r["daily"]),
                     "index_mode": r["engine"] == "index"}
    frame = pd.DataFrame(series)
    common = frame.dropna(how="any")
    corr_df = common.corr(method="pearson")
    names = list(corr_df.columns)
    corr = {a: {b: float(corr_df.loc[a, b]) for b in names} for a in names}

    coverage = {s: {"n": int(frame[s].notna().sum()),
                    "common": int(common[s].notna().sum()),
                    "first": meta[s]["first"], "last": meta[s]["last"],
                    "periods_reported": meta[s]["periods"]} for s in names}

    # 超额口径：把共同的池子 β 拿掉再看。"哪些其实是同一个交易"问的是这一层——
    # 原始日收益里 0.5 以上的 |ρ| 多半只是"都在做多同一批股票"。
    # 指数择时那条的"基准"是它自己持有的指数，跟选股策略的 ew_bh 不是一条线；
    # 混进超额矩阵会把"口径差"算成"相关性"。原始矩阵保留它（都在做多 A 股），
    # 超额矩阵剔除它，并在报告里单列。
    exc_names = [s for s in names if s in bench and s != "index_ma_timing"]
    exc = pd.DataFrame({s: series[s] - bench[s] for s in exc_names})
    exc_common = exc.dropna(how="any")
    exc_corr_df = exc_common.corr(method="pearson")
    exc_corr = {a: {b: float(exc_corr_df.loc[a, b]) for b in exc_corr_df.columns}
                for a in exc_corr_df.columns}

    def neff(mat: dict, labels: list[str]):
        import numpy as np

        m = np.array([[mat[a][b] for b in labels] for a in labels])
        lam = np.linalg.eigvalsh(m)
        lam = np.clip(lam, 1e-9, None)
        return float(lam.sum() ** 2 / (lam ** 2).sum()), [round(float(x), 2) for x in sorted(lam, reverse=True)]

    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            pairs.append({"a": a, "b": b, "rho": corr[a][b]})
    pairs.sort(key=lambda p: -abs(p["rho"]))
    high = [p for p in pairs if abs(p["rho"]) > 0.8]
    very_high = [p for p in pairs if abs(p["rho"]) > 0.95]
    EXPORTS["daily_returns"] = frame.copy()
    EXPORTS["excess_returns"] = exc.copy()
    return {
        "item": "corr", "n_strategies": len(names), "common_days": int(len(common)),
        "common_first": str(common.index[0].date()), "common_last": str(common.index[-1].date()),
        "coverage": coverage, "meta": meta, "names": names, "corr": corr, "failed": failed,
        "clusters": _clusters(names, corr, cut=0.8),
        "excess_corr": exc_corr,
        "excess_names": list(exc_corr_df.columns),
        "excess_clusters": _clusters(list(exc_corr_df.columns), exc_corr, cut=0.8),
        "excess_pairs_gt_0.8": sorted(
            [{"a": a, "b": b, "rho": exc_corr[a][b]}
             for i, a in enumerate(exc_corr_df.columns)
             for b in list(exc_corr_df.columns)[i + 1:]
             if abs(exc_corr[a][b]) > 0.8], key=lambda x: -abs(x["rho"])),
        "neff_raw": neff(corr, names)[0],
        "eig_raw": neff(corr, names)[1][:6],
        "neff_excess": neff(exc_corr, list(exc_corr_df.columns))[0],
        "eig_excess": neff(exc_corr, list(exc_corr_df.columns))[1][:6],
        "pairs_gt_0.8": high, "pairs_gt_0.95": very_high,
        "mean_abs_offdiag": sum(abs(p["rho"]) for p in pairs) / len(pairs),
    }


# ---------------------------------------------------------------- 输出
def _fmt_pct(x, nd=2):
    return "—" if x is None else f"{x * 100:+.{nd}f}%"


def print_verdict(res: dict) -> None:
    print("### 结论表")
    print("| 策略 | 池 | run_id | 年化 | 超额(几何 CAGR) | 超额(算术·年化) | 95% CI（算术） | IR | IR CI | CI 跨 0 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in res["rows"]:
        b = r["bootstrap"]
        cross = "是" if b["mean_ci"][0] <= 0 <= b["mean_ci"][1] else "否"
        print(f"| {r['strategy_id']} | {r['pool']} | `{r['run_id']}` | {_fmt_pct(r['annual_return'])} | "
              f"{_fmt_pct(r['excess_cagr'])} | {_fmt_pct(r['excess_ann_arith'])} | "
              f"[{_fmt_pct(b['mean_ci'][0])}, {_fmt_pct(b['mean_ci'][1])}] | "
              f"{b['ir']:.2f} | [{b['ir_ci'][0]:.2f}, {b['ir_ci'][1]:.2f}] | {cross} |")
    print("\n### 实盘化拖累校准（纯 buy_hold 对同池 ew_bh）")
    print("| 池 | buy_hold 年化 | ew_bh CAGR | 差 | 成交笔数 | 期末持仓市值占比 |")
    print("|---|---|---|---|---|---|")
    for c in res["calibration"]:
        f = c["fills"] or {}
        print(f"| {c['pool']} | {_fmt_pct(c['annual_return'])} | {_fmt_pct(c['bench_cagr'])} | "
              f"{_fmt_pct(c['drag'])} | {f.get('buy_attempts', '—')} 笔 | "
              f"{_fmt_pct(c['end_invested'], 1) if c.get('end_invested') is not None else '—'} |")
    print("\n### 分段与换起点（日超额年化，同一序列切片）")
    print("| 策略 | 池 | 2019–2022 | 2023–2026 | 符号一致 | 2019 起 | 2020 起 | 2021 起 |")
    print("|---|---|---|---|---|---|---|---|")
    for r in res["rows"]:
        s = r["segments"]
        same = "是" if (s["2019-2022"]["ann"] or 0) * (s["2023-2026"]["ann"] or 0) > 0 else "否"
        bs = r["by_start"]
        print(f"| {r['strategy_id']} | {r['pool']} | {_fmt_pct(s['2019-2022']['ann'])} | "
              f"{_fmt_pct(s['2023-2026']['ann'])} | {same} | {_fmt_pct(bs['2019']['ann'])} | "
              f"{_fmt_pct(bs['2020']['ann'])} | {_fmt_pct(bs['2021']['ann'])} |")


def print_thresholds(res: dict) -> None:
    print(f"N={res['n_trials']} · 中位样本 {res['median_periods']} 个交易日 · "
          f"σ(年化夏普)={res['sigma_annual_sharpe']:.3f} · 夏普均值 {res['sharpe_mean']:.3f} "
          f"标准差 {res['sharpe_std']:.3f}")
    print()
    print("| 门槛 | 门槛值 | 通过数 | 全零假设下期望假阳 | power@α=0.3 | power@α=0.5 | power@α=0.8 |")
    print("|---|---|---|---|---|---|---|")
    for row in res["table"]:
        t = "自适应·无命中" if row["threshold"] is None else f"{row['threshold']:.2g}"
        print(f"| {row['rule']} | {t} | {row['hits']} | "
              f"{row['expected_false_positives_if_all_null']:.2f} | "
              f"{row['power_alpha_0.3']:.0%} | {row['power_alpha_0.5']:.0%} | "
              f"{row['power_alpha_0.8']:.0%} |")
    print("\n| 试验次数 | Bonferroni 阈值 | 80% power 能测出的最小年化 α | 要测出 α=0.5 需历史 | 要测出 α=0.8 需历史 |")
    print("|---|---|---|---|---|")
    for row in res["sample_need"]:
        print(f"| {row['trials']} | {row['bonferroni']:.2e} | "
              f"{row['alpha_min_at_power_0.8'] * 100:.2f}% | "
              f"{row['T_years_needed_for_alpha_0.5']:.0f} 年 | "
              f"{row['T_years_needed_for_alpha_0.8']:.0f} 年 |")


def print_corr(res: dict) -> None:
    names = res["names"]
    print(f"共同交易日 {res['common_days']}（{res['common_first']} ~ {res['common_last']}）· "
          f"策略 {res['n_strategies']} 个 · 平均 |ρ| {res['mean_abs_offdiag']:.3f}")
    print("\n| | " + " | ".join(n[:12] for n in names) + " |")
    print("|---" * (len(names) + 1) + "|")
    for a in names:
        cells = []
        for b in names:
            r = res["corr"][a][b]
            cells.append("  ·  " if a == b else f"{r:+.2f}")
        print(f"| {a[:14]} | " + " | ".join(cells) + " |")
    print("\n### 覆盖度")
    print("| 策略 | 池 | 序列长度 | 共同交易日 | 首日 | 末日 | run_id |")
    print("|---|---|---|---|---|---|---|")
    for s in names:
        c = res["coverage"][s]
        m = res["meta"][s]
        print(f"| {s} | {m['pool']} | {c['n']} | {c['common']} | {c['first']} | {c['last']} | `{m['run_id']}` |")
    print("\n### |ρ|>0.8 的簇")
    for c in res["clusters"]:
        print(f"- {' / '.join(c['members'])}（|ρ| {c['min_abs']:.2f}–{c['max_abs']:.2f}）")
    print(f"\n有效独立策略数（相关矩阵特征值口径）：日收益 {res['neff_raw']:.1f} / "
          f"超额 {res['neff_excess']:.1f}（前 6 个特征值 {res['eig_excess']}）")
    print("\n### 超额收益（减掉同池 ew_bh）的 |ρ|>0.8 簇")
    if not res["excess_clusters"]:
        print("- 无：超额层面没有 |ρ|>0.8 的簇")
    for c in res["excess_clusters"]:
        print(f"- {' / '.join(c['members'])}（|ρ| {c['min_abs']:.2f}–{c['max_abs']:.2f}）")
    print("\n### 超额层面最强相关对（前 8）")
    for p in res["excess_pairs_gt_0.8"][:8]:
        print(f"- {p['a']} ~ {p['b']}: ρ={p['rho']:+.3f}")
    print("\n### 最强相关对（前 15）")
    for p in res["pairs_gt_0.8"][:15]:
        print(f"- {p['a']} ~ {p['b']}: ρ={p['rho']:+.3f}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("what", choices=["verdict", "thresholds", "corr", "all"])
    ap.add_argument("--json", help="把原始结果写到这里")
    ap.add_argument("--out-dir", default=str(PROJECT / "docs" / "verification" / "open-items"),
                    help="CSV/JSON 落盘目录（默认 docs/verification/open-items）")
    args = ap.parse_args()

    isolate()
    out = {}
    if args.what in ("verdict", "all"):
        out["verdict"] = cmd_verdict(args)
        print_verdict(out["verdict"])
        print()
    if args.what in ("thresholds", "all"):
        out["thresholds"] = cmd_thresholds(args)
        print_thresholds(out["thresholds"])
        print()
    if args.what in ("corr", "all"):
        out["corr"] = cmd_corr(args)
        print_corr(out["corr"])
    outdir = Path(args.out_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    for name, df in EXPORTS.items():
        if df is None:
            continue
        df.to_csv(outdir / f"{name}.csv", float_format="%.6g")
        print(f"[序列] {outdir / (name + '.csv')}")
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[原始结果] {args.json}")


if __name__ == "__main__":
    main()
