"""参数敏感性报告：同一策略、同一池子，改参数后超额和 α 怎么变。

不重跑任何回测 —— 直接把库里已有的 run 按参数分组汇总。
存在的意义：一个策略如果换个 top_n 就从 +10% 掉到 0，那不是策略，是拟合。

用法：
    .venv/bin/python scripts/param_sensitivity.py --strategy mom_lowturn --universe hs300
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DB = Path(__file__).resolve().parents[2] / "data" / "meta" / "quantlab.db"
RUNS = Path(__file__).resolve().parents[2] / "data" / "runs"


def load_rows(strategy: str, universe: str) -> list[dict]:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, params, start_date, end_date, created_at, metrics FROM runs "
        "WHERE strategy_id=? AND universe=? AND status='success' ORDER BY created_at DESC",
        (strategy, universe),
    ).fetchall()
    out, seen = [], set()
    for r in rows:
        p = json.loads(r["params"] or "{}")
        key = (p.get("lookback"), p.get("top_n"), p.get("buffer"), p.get("rebalance"))
        if key in seen:                      # 同参数留最新一条
            continue
        seen.add(key)
        path = RUNS / r["id"] / "result.json"
        if not path.exists():
            continue
        d = json.loads(path.read_text(encoding="utf-8"))
        m = d.get("metrics") or {}
        a = d.get("attribution") or {}
        out.append({
            "run_id": r["id"], "lookback": p.get("lookback"), "top_n": p.get("top_n"),
            "buffer": p.get("buffer"), "rebalance": p.get("rebalance", ""),
            "start": r["start_date"], "end": r["end_date"],
            "excess_ew": m.get("excess_cagr_vs_ew"),
            "annual": m.get("annual_return"),
            "alpha": a.get("alpha_annual"), "alpha_t": a.get("alpha_t"),
            "alpha_excess": a.get("alpha_excess_annual"),
            "alpha_excess_t": a.get("alpha_excess_t"),
            "verdict": a.get("verdict"), "months": a.get("months"),
        })
    return out


def fmt(v, pct=True, nd=2):
    if v is None:
        return "—"
    return f"{v * 100:+.{nd}f}%" if pct else f"{v:+.{nd}f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="mom_lowturn")
    ap.add_argument("--universe", default="hs300")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    rows = load_rows(args.strategy, args.universe)
    if not rows:
        raise SystemExit("没有可用的 run")

    # 只保留同一区间，避免拿不同年份的结果互相比较
    spans = {(r["start"], r["end"]) for r in rows}
    if len(spans) > 1:
        main_span = max(spans, key=lambda s: sum(1 for r in rows if (r["start"], r["end"]) == s))
        dropped = len(rows) - sum(1 for r in rows if (r["start"], r["end"]) == main_span)
        rows = [r for r in rows if (r["start"], r["end"]) == main_span]
    else:
        main_span, dropped = spans.pop(), 0

    rows.sort(key=lambda r: (r["rebalance"], r["buffer"] or 0, r["lookback"] or 0, r["top_n"] or 0))
    lines = [f"# 参数敏感性 · {args.strategy} / {args.universe}", "",
             f"区间 {main_span[0]} ~ {main_span[1]}，共 {len(rows)} 组参数（同参数取最新一次）。"
             + (f"另有 {dropped} 条不同区间的 run 已排除。" if dropped else ""), "",
             "| 调仓 | buffer | lookback | top_n | 同池超额 | α | α 的 t | 相对 α | 相对 α 的 t | 判定 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            r["rebalance"], r["buffer"], r["lookback"], r["top_n"],
            fmt(r["excess_ew"]), fmt(r["alpha"]),
            "—" if r["alpha_t"] is None else f"{r['alpha_t']:+.2f}",
            fmt(r["alpha_excess"]),
            "—" if r["alpha_excess_t"] is None else f"{r['alpha_excess_t']:+.2f}",
            r["verdict"]))

    # 敏感性量化：同一 buffer/调仓下，lookback×top_n 的极差
    lines += ["", "## 敏感性", ""]
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((r["rebalance"], r["buffer"]), []).append(r)
    for (reb, buf), g in sorted(groups.items()):
        vals = [x["excess_ew"] for x in g if x["excess_ew"] is not None]
        if len(vals) < 2:
            continue
        best = max(g, key=lambda x: x["excess_ew"] or -9)
        worst = min(g, key=lambda x: x["excess_ew"] or 9)
        lines.append(f"- {reb} / buffer={buf}：超额从 {fmt(worst['excess_ew'])} "
                     f"(lb={worst['lookback']}, n={worst['top_n']}) 到 {fmt(best['excess_ew'])} "
                     f"(lb={best['lookback']}, n={best['top_n']})，极差 {fmt(max(vals) - min(vals))}")

    sig = [r for r in rows if r["alpha_excess_t"] is not None and abs(r["alpha_excess_t"]) >= 2]
    lines += ["", f"**{len(rows)} 组里，相对 α 达到 |t| ≥ 2 的有 {len(sig)} 组。**"]
    if sig:
        lines.append("")
        for r in sig:
            lines.append(f"- lb={r['lookback']}, n={r['top_n']}, buffer={r['buffer']}, "
                         f"{r['rebalance']}：相对 α {fmt(r['alpha_excess'])}，t={r['alpha_excess_t']:+.2f}")
    else:
        lines.append("")
        lines.append("也就是说：**没有任何一组参数能在统计上把这笔超额和运气区分开**。")

    # 多重检验：从 N 组里挑 t 值最大的一组，这个 t 值是"挑过"的，不能按单次检验的
    # 门槛看。Bonferroni 把单次 5% 的门槛压到 0.05/N，对应的 t 大概在 3.0–3.4。
    n_test = len(rows)
    if sig:
        best = max(sig, key=lambda r: abs(r["alpha_excess_t"]))
        need = 3.0 if n_test <= 30 else 3.3
        lines += ["", "## 但要注意多重检验", "",
                  f"这些 t 值是从 {n_test} 组参数里挑出来的。挑最大值本身就会放大 t——"
                  f"在 {n_test} 组里，即便全是噪声，也大概率能挑出一两个 |t|>2 的。",
                  f"按 Bonferroni 校正，单次 5% 的门槛要压到 0.05/{n_test}，对应 |t| ≈ {need:.1f}。",
                  f"最好的一组是 lb={best['lookback']}, n={best['top_n']}, buffer={best['buffer']}, "
                  f"{best['rebalance']}，|t|={abs(best['alpha_excess_t']):.2f} —— "
                  + ("过线了。" if abs(best["alpha_excess_t"]) >= need else "**没过线**。")]

    text = "\n".join(lines) + "\n"
    out = Path(args.out) if args.out else (
        Path(__file__).resolve().parents[2] / "data" / "reports" / f"param_sensitivity_{args.strategy}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"[written] {out}")


if __name__ == "__main__":
    main()
