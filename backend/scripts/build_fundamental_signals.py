"""财务因子面板：把累计口径的财报算成月度可比的 TTM 指标。

三个口径问题（见 docs/20-quality-data-audit.md）
------------------------------------------------
1. **profit / roe 都是年内累计**，不是单季也不是 TTM。
   600519 的 roe：Q1 9.47% → 全年 33.09%，跨期直接比是错的。
   TTM = 本期累计 + 上年年报 − 上年同期累计；年报本身就是 TTM。
2. **时点用法定截止日**（known_date），不用表里的 announce_date。
   后者中位滞后 416 天、比法定截止日晚整一年，等于把财务信号的时变性抹平。
3. **负净资产会污染 ROE**：原始值域 −41598% ~ 1418 万倍。
   bps ≤ 0 的股票当期直接剔除，不是截断——截断会保留错误的排名。

输出
----
data/factors/fundamental_signals.parquet
    date, symbol, roe_ttm, g_ttm, gross_margin, ocf_to_profit, bps, pb
每月末一行，只在「那天确实已经知道财报」的时点取值。

用法
----
    cd backend && .venv/bin/python scripts/build_fundamental_signals.py
    .venv/bin/python scripts/build_fundamental_signals.py --timing announce   # 对照版本
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app.domains.factor.fundamentals import known_date  # noqa: E402

ITEMS = ("profit", "bps", "revenue", "gross_margin", "ocf_ps", "eps")


def load_panel(db_path: Path, symbols: list[str]) -> pd.DataFrame:
    """从 fundamentals 读成 (symbol, report_period) × item 的宽表。"""
    import sqlite3

    con = sqlite3.connect(db_path)
    ph = ",".join("?" * len(symbols))
    q = f"""SELECT symbol, report_period, announce_date, item, value, updated_at
            FROM fundamentals
            WHERE market='cn' AND item IN ({",".join("?" * len(ITEMS))})
              AND symbol IN ({ph})"""
    raw = pd.read_sql(q, con, params=[*ITEMS, *symbols])
    con.close()

    # 15 组重复：按 updated_at 取最新
    raw["updated_at"] = raw["updated_at"].fillna("")
    raw = raw.sort_values("updated_at").drop_duplicates(
        ["symbol", "report_period", "item"], keep="last")

    wide = raw.pivot_table(index=["symbol", "report_period"], columns="item",
                           values="value", aggfunc="last").reset_index()
    ann = (raw[raw["item"] == "profit"][["symbol", "report_period", "announce_date"]]
           .drop_duplicates(["symbol", "report_period"]))
    wide = wide.merge(ann, on=["symbol", "report_period"], how="left")
    wide["rp"] = pd.to_datetime(wide["report_period"], format="%Y%m%d", errors="coerce")
    wide = wide.dropna(subset=["rp"]).copy()
    wide["year"] = wide["report_period"].str[:4].astype(int)
    wide["md"] = wide["report_period"].str[4:]
    return wide.sort_values(["symbol", "report_period"]).reset_index(drop=True)


def add_ttm(w: pd.DataFrame) -> pd.DataFrame:
    """累计 → TTM。年报直接取，其余用「本期 + 上年年报 − 上年同期」。"""
    d = w.copy()
    # 自己派生 year/md，不依赖上游先建好这些列（测试里直接调这个函数）
    d["report_period"] = d["report_period"].astype(str)
    d["year"] = d["report_period"].str[:4].astype(int)
    d["md"] = d["report_period"].str[4:]
    d["prev_yp"] = (d["year"] - 1).astype(str) + d["md"]
    d["prev_fy"] = (d["year"] - 1).astype(str) + "1231"

    for col in ("profit", "revenue", "ocf_ps", "eps"):
        if col not in d.columns:
            continue
        key = d[["symbol", "report_period", col]].rename(
            columns={"report_period": "prev_yp", col: f"{col}_pyp"})
        d = d.merge(key, on=["symbol", "prev_yp"], how="left")
        key2 = d[["symbol", "report_period", col]].rename(
            columns={"report_period": "prev_fy", col: f"{col}_pfy"})
        d = d.merge(key2, on=["symbol", "prev_fy"], how="left")
        ann = d["md"] == "1231"
        d[f"{col}_ttm"] = np.where(ann, d[col],
                                   d[col] + d[f"{col}_pfy"] - d[f"{col}_pyp"])

    # 4 期前的 TTM，用于同比
    d = d.sort_values(["symbol", "report_period"])
    d["profit_ttm_prev4"] = d.groupby("symbol")["profit_ttm"].shift(4)
    return d


def to_monthly(d: pd.DataFrame, monthly: pd.DataFrame, timing: str) -> pd.DataFrame:
    """对齐到月末：每个月末只取那天已经知道的最新一期。"""
    if timing == "legal":
        d["known"] = d["report_period"].map(known_date)
    else:
        d["known"] = pd.to_datetime(d["announce_date"], errors="coerce")
    d["known"] = pd.to_datetime(d["known"]).astype("datetime64[ns]")
    monthly = monthly.copy()
    monthly["known"] = pd.to_datetime(monthly["known"]).astype("datetime64[ns]")
    d = d.dropna(subset=["known"]).sort_values(["symbol", "known"])

    # bps 为负 → 净资产为负，ROE 无意义，当期剔除
    d = d[d["bps"].fillna(0) > 0]

    cols = ["symbol", "known", "profit_ttm", "profit_ttm_prev4",
            "bps", "gross_margin", "ocf_ps_ttm", "revenue_ttm", "eps_ttm"]
    src = d[[c for c in cols if c in d.columns]].copy()

    out = []
    for m, g in monthly.groupby("date"):
        g = g.sort_values("symbol")
        hit = pd.merge_asof(g.sort_values("known"), src.sort_values("known"),
                            on="known", by="symbol", direction="backward",
                            allow_exact_matches=True)
        if hit.empty:
            continue
        hit["date"] = m
        out.append(hit)
    if not out:
        return pd.DataFrame(columns=["date", "symbol"])
    res = pd.concat(out, ignore_index=True)

    res["roe_ttm"] = res["profit_ttm"] / (res["bps"] * res["shares"])
    res["g_ttm"] = res["profit_ttm"] / res["profit_ttm_prev4"] - 1
    # 现金流/利润用两个 TTM 相除，不能拿 TTM 现金流去除累计 EPS
    res["ocf_to_profit"] = res["ocf_ps_ttm"] / res["eps_ttm"].replace(0, np.nan)
    res["pb"] = res["close"] / res["bps"]

    # 值域清理：负净资产之外，再挡掉单位错乱和重组股
    res.loc[~res["roe_ttm"].between(-1, 3), "roe_ttm"] = np.nan
    res.loc[~res["g_ttm"].between(-1, 10), "g_ttm"] = np.nan
    res.loc[~res["ocf_to_profit"].between(-20, 20), "ocf_to_profit"] = np.nan
    res.loc[~res["pb"].between(0, 100), "pb"] = np.nan

    # 横截面缩尾 2.5% / 97.5%，按 S&P 的做法
    for col in ("roe_ttm", "g_ttm", "gross_margin", "ocf_to_profit"):
        if col not in res.columns:
            continue
        lo = res.groupby("date")[col].transform(lambda s: s.quantile(0.025))
        hi = res.groupby("date")[col].transform(lambda s: s.quantile(0.975))
        res[col] = res[col].clip(lo, hi)

    keep = ["date", "symbol", "roe_ttm", "g_ttm", "gross_margin",
            "ocf_to_profit", "bps", "pb"]
    return res[[c for c in keep if c in res.columns]].copy()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timing", choices=["legal", "announce"], default="legal")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    monthly = pd.read_parquet(ROOT / "data/factors/monthly_panel.parquet")
    monthly = monthly[["date", "symbol", "close", "shares"]].copy()
    monthly["date"] = pd.to_datetime(monthly["date"])
    monthly["known"] = pd.to_datetime(monthly["date"])
    symbols = sorted(monthly["symbol"].unique().tolist())

    w = load_panel(ROOT / "data/meta/quantlab.db", symbols)
    d = add_ttm(w)
    res = to_monthly(d, monthly, args.timing)

    out = Path(args.out) if args.out else (
        ROOT / f"data/factors/fundamental_signals{'' if args.timing == 'legal' else '_announce'}.parquet")
    out.parent.mkdir(parents=True, exist_ok=True)
    res.to_parquet(out, index=False)

    n = res.groupby("date").size()
    print(f"时点={args.timing}  行数={len(res)}  月份={res['date'].nunique()}  "
          f"月均标的={int(n.mean())}（{n.min()}~{n.max()}）")
    for col in ("roe_ttm", "g_ttm", "gross_margin", "ocf_to_profit", "pb"):
        s = res[col].dropna()
        if len(s):
            print(f"  {col:14s} 覆盖 {len(s)/len(res)*100:5.1f}%  "
                  f"中位 {s.median():+.3f}  p5 {s.quantile(.05):+.2f}  p95 {s.quantile(.95):+.2f}")
    print(f"已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
