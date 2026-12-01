"""财务因子的横截面筛查：ROE / 增速 / 毛利率 / 现金流 / PB。

复用 signal_screen 的判定和分组逻辑，只是分数来源换成月末财务面板。
默认跑两个时点版本（法定截止日 vs 表里的公告日），差异就是数据滞后拖累了多少。

用法
----
    cd backend && .venv/bin/python scripts/fund_screen.py
    .venv/bin/python scripts/fund_screen.py --timing announce
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from scripts.signal_screen import screen  # noqa: E402

FACTORS = {
    "roe_ttm": ("ROE(TTM)", +1),          # 越高越好
    "g_ttm": ("利润增速(TTM)", +1),
    "gross_margin": ("毛利率", +1),
    "ocf_to_profit": ("现金流/利润", +1),
    "pb": ("PB", -1),                      # 越低越好，取负后统一成越大越好
}


def load_scores(path: Path) -> dict[str, pd.DataFrame]:
    d = pd.read_parquet(path)
    d["date"] = pd.to_datetime(d["date"])
    out = {}
    for col, (_, sign) in FACTORS.items():
        if col not in d.columns:
            continue
        w = d.pivot_table(index="date", columns="symbol", values=col, aggfunc="last")
        out[col] = w * sign
    # 复合：PB 便宜 + ROE 高（对齐 value_quality 策略的 0.6/0.4 权重）
    if "pb" in d.columns and "roe_ttm" in d.columns:
        pb_w = d.pivot_table(index="date", columns="symbol", values="pb", aggfunc="last")
        roe_w = d.pivot_table(index="date", columns="symbol", values="roe_ttm", aggfunc="last")
        r_pb = pb_w.rank(axis=1, ascending=True)      # 越便宜排名越前
        r_roe = roe_w.rank(axis=1, ascending=False)
        out["pb+roe"] = -(r_pb * 0.6 + r_roe * 0.4)   # 取负：分数越大越好
    if "roe_ttm" in d.columns and "g_ttm" in d.columns:
        roe_w = d.pivot_table(index="date", columns="symbol", values="roe_ttm", aggfunc="last")
        g_w = d.pivot_table(index="date", columns="symbol", values="g_ttm", aggfunc="last")
        out["roe+g"] = -(roe_w.rank(axis=1, ascending=False) + g_w.rank(axis=1, ascending=False))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timing", choices=["legal", "announce"], default="legal")
    ap.add_argument("--panel", default=str(ROOT / "data/factors/monthly_panel.parquet"))
    args = ap.parse_args()

    suffix = "" if args.timing == "legal" else "_announce"
    fpath = ROOT / f"data/factors/fundamental_signals{suffix}.parquet"
    if not fpath.exists():
        print(f"缺少 {fpath}，先跑 build_fundamental_signals.py --timing {args.timing}")
        return 1

    monthly = pd.read_parquet(args.panel)
    monthly["date"] = pd.to_datetime(monthly["date"])
    me_px = monthly.pivot_table(index="date", columns="symbol", values="close", aggfunc="last")
    me_px = me_px.sort_index()
    fwd = me_px.shift(-1) / me_px - 1
    ew = fwd.mean(axis=1)
    me = pd.DatetimeIndex(me_px.index)

    scores = load_scores(fpath)
    res = {k: screen(v, me, fwd, ew, 5) for k, v in scores.items()}

    label = "法定截止日" if args.timing == "legal" else "表里的公告日"
    lines = [f"# 财务因子筛查（时点：{label}）", "",
             f"月末快照 {len(me)} 个，5 分组。ρ = Spearman(组序, 组超额)。", "",
             "| 因子 | 判定 | ρ | 多空年化 | 多空 t | 最高组超额 | t | 月数 |",
             "|---|---|---|---|---|---|---|---|"]
    order = ["强分离·正向", "强分离·反向", "单调但不显著", "待定", "不单调"]
    for name, r in sorted(res.items(), key=lambda kv: order.index(kv[1].get("tag", "待定"))
                          if kv[1].get("ok") else 9):
        if not r.get("ok"):
            lines.append(f"| {name} | 样本不足 | – | – | – | – | – | – |")
            continue
        lines.append(f"| {name} | {r['tag']} | {r['rho']:+.2f} | {r['spread'] * 100:+.2f}% | "
                     f"{r['t_spread']:+.2f} | {r['top'] * 100:+.2f}% | {r['t_top']:+.2f} | {r['months']} |")
    pos = [k for k, v in res.items() if v.get("tag") == "强分离·正向"]
    lines += ["", f"正向强分离：{len(pos)} 个" + (f"（{', '.join(pos)}）" if pos else "——没有")]

    text = "\n".join(lines)
    print(text)
    out = ROOT / f"data/reports/fund_screen{'' if args.timing == 'legal' else '_announce'}.md"
    out.write_text(text + "\n", encoding="utf-8")
    print(f"\n已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
