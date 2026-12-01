"""信号横截面筛查：一次跑完所有价格类策略的核心排序变量。

分层检验证明「净值曲线回归」分不清真 alpha 和运气，但那只回答了一个策略。
这个脚本把同样的横截面方法套到每个策略的排序变量上，回答一个更前置的问题：
**这个信号本身在横截面上有没有分离度？**

判定标准（写死在这里，避免事后挑口径）
--------------------------------------
- 单调性 ρ = Spearman(组序, 组超额)，用 5 分组
- 分离度 = 多空（最高组 − 最低组）年化的 t 值
- **可用**：|ρ| ≥ 0.8 且 |t| ≥ 2
- **单调但不显著**：|ρ| ≥ 0.8，|t| < 2
- **不单调**：|ρ| < 0.5
- **待定**：其余

只有「可用」才值得继续投入回测。不单调的信号换参数救不回来——
参数只会改变分数刻度，不会改变横截面的相对顺序。

口径
----
信号全部在日频复权收盘价上算，取月末快照，持有到次月末，组内等权。
分数统一成「越大越好」，反向信号取负。
财务类信号（quality_value / value_quality）不在本脚本内：它们依赖 PIT 财务面板，
把 ROE 和利润增速凑进同一个横截面需要额外核对口径，单独处理。

用法
----
    cd backend && .venv/bin/python scripts/signal_screen.py
"""
from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def load_wide(bars: Path, panel: Path, start: str) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    """日频复权价宽表（交易日 × 股票）和月末快照日期。"""
    con = duckdb.connect()
    con.execute("SET threads=6")
    con.execute(f"""create or replace table px as
        select symbol, date::date as date, close*adj_factor as px
        from read_parquet('{bars}/**/*.parquet') where date >= '{start}'""")
    wide = con.execute("select date, symbol, px from px").df()
    con.close()
    w = wide.pivot_table(index="date", columns="symbol", values="px", aggfunc="last").sort_index()
    w = w.ffill()
    me = pd.read_parquet(panel, columns=["date"])["date"].drop_duplicates().sort_values()
    me = pd.to_datetime(me)
    me = me[(me >= w.index.min()) & (me <= w.index.max())]
    return w, pd.DatetimeIndex(me)


def _rsi(px: pd.DataFrame, n: int) -> pd.DataFrame:
    """与 strategies/rsi_reversal 同口径：简单移动平均，不做 Wilder 平滑。"""
    delta = px.diff()
    up = delta.clip(lower=0).rolling(n).mean()
    down = (-delta.clip(upper=0)).rolling(n).mean()
    rs = up / down.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _z(df: pd.DataFrame) -> pd.DataFrame:
    mu = df.mean(axis=1)
    sd = df.std(axis=1).replace(0, np.nan)
    return df.sub(mu, axis=0).div(sd, axis=0)


def build_signals(px: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """每个信号返回「越大越好」的分数矩阵，索引为交易日、列为股票。"""
    ret = px.pct_change(fill_method=None)
    mom20 = px.pct_change(20, fill_method=None)
    mom60 = px.pct_change(60, fill_method=None)
    vol20 = ret.rolling(20).std()
    vol60 = ret.rolling(60).std()
    ma5 = px.rolling(5).mean()
    ma20 = px.rolling(20).mean()
    out: dict[str, pd.DataFrame] = {}
    out["mom20"] = mom20
    out["mom60"] = mom60
    out["low_vol"] = -vol60
    out["risk_adj_mom"] = (mom20 / vol20.replace(0, np.nan) * np.sqrt(252)).where(mom20 > 0)
    out["rsi_reversal"] = -_rsi(px, 14)
    out["dual_ma"] = (ma5 / ma20 - 1).where((ma5 > ma20) & (px > ma20))
    out["multi_factor"] = _z(mom60) + _z(-px.pct_change(5, fill_method=None)) - _z(vol20)
    return out


def geo(r) -> float:
    r = np.asarray(r, float)
    r = r[~np.isnan(r)]
    return float((np.prod(1 + r)) ** (12 / len(r)) - 1) if len(r) else float("nan")


def tstat(r) -> float:
    r = np.asarray(r, float)
    r = r[~np.isnan(r)]
    if len(r) < 3 or r.std(ddof=1) == 0:
        return float("nan")
    return float(r.mean() / (r.std(ddof=1) / np.sqrt(len(r))) * np.sqrt(12))


def screen(score: pd.DataFrame, me: pd.DatetimeIndex, fwd: pd.DataFrame,
           ew: pd.Series, k: int = 5) -> dict:
    """按月排序分组，返回单调性与多空分离度。"""
    s = score.reindex(me).dropna(how="all")
    rows = {}
    for d in s.index:
        v = s.loc[d].dropna()
        r = fwd.loc[d].reindex(v.index).dropna()
        if len(r) < 50:
            continue
        v = v.reindex(r.index)
        try:
            g = pd.qcut(v.rank(method="first"), k, labels=False)
        except ValueError:
            continue
        rows[d] = r.groupby(g).mean()
    if not rows:
        return {"ok": False}
    tab = pd.DataFrame(rows).T.sort_index()
    tab = tab.dropna(how="any")
    ex = tab.sub(ew.reindex(tab.index), axis=0)
    ann = ex.mean() * 12
    spread = tab[k - 1] - tab[0]
    rho = round(float(pd.Series(ann.values).rank().corr(pd.Series(range(k)).rank())), 2)
    t_sp = tstat(spread)
    t_top = tstat(ex[k - 1])
    # 信号统一是「越大越好」，所以 ρ > 0 才是策略假设的方向；
    # ρ 显著为负说明这个特征有信息，但收益方向和常规假设相反——策略买反了。
    if abs(rho) >= 0.8 and abs(t_sp) >= 2:
        tag = "强分离·正向" if rho > 0 else "强分离·反向"
    elif abs(rho) >= 0.8:
        tag = "单调但不显著"
    elif abs(rho) < 0.5:
        tag = "不单调"
    else:
        tag = "待定"
    return {"ok": True, "months": len(tab), "rho": rho, "spread": float(spread.mean() * 12),
            "t_spread": t_sp, "top": float(ann[k - 1]), "t_top": t_top,
            "bottom": float(ann[0]), "tag": tag}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", default=str(ROOT / "data/bars"))
    ap.add_argument("--panel", default=str(ROOT / "data/factors/monthly_panel.parquet"))
    ap.add_argument("--start", default="2018-12-01")
    ap.add_argument("--quantiles", type=int, default=5)
    ap.add_argument("--out", default=str(ROOT / "data/reports/signal_screen.md"))
    args = ap.parse_args()

    px, me = load_wide(Path(args.bars), Path(args.panel), args.start)
    # 下月收益：月末 → 次月末（用月末快照对齐，避免用日频 shift）
    me_px = px.reindex(me).ffill()
    fwd_m = me_px.shift(-1) / me_px - 1
    fwd_m.index = me_px.index
    ew = fwd_m.mean(axis=1)          # 全样本等权基准，与回测的 ew_bh 同义

    sigs = build_signals(px)
    res = {}
    for name, sc in sigs.items():
        res[name] = screen(sc, me, fwd_m, ew, args.quantiles)

    order = ["强分离·正向", "强分离·反向", "单调但不显著", "待定", "不单调"]
    lines: list[str] = []
    w = lines.append
    w("# 信号横截面筛查")
    w("")
    w(f"标的 {px.shape[1]} 只，月末快照 {len(me)} 个"
      f"（{me.min():%Y-%m-%d} ~ {me.max():%Y-%m-%d}），{args.quantiles} 分组。")
    w("")
    w("信号统一成「越大越好」。判定：|ρ| ≥ 0.8 且 |多空 t| ≥ 2 → 强分离；")
    w("ρ > 0 与策略假设同向，ρ < 0 表示特征有信息但收益方向相反（买反了）。")
    w("|ρ| < 0.5 → 不单调。ρ = Spearman(组序, 组超额)。")
    w("")
    w("| 信号 | 判定 | 单调性 ρ | 多空年化 | 多空 t | 最高组超额 | t | 月数 |")
    w("|---|---|---|---|---|---|---|---|")
    for name, r in sorted(res.items(), key=lambda kv: order.index(kv[1].get("tag", "待定"))
                          if kv[1].get("ok") else 9):
        if not r.get("ok"):
            w(f"| {name} | 样本不足 | – | – | – | – | – | – |")
            continue
        w(f"| {name} | {r['tag']} | {r['rho']:+.2f} | {r['spread'] * 100:+.2f}% | "
          f"{r['t_spread']:+.2f} | {r['top'] * 100:+.2f}% | {r['t_top']:+.2f} | {r['months']} |")
    w("")
    pos = [k for k, v in res.items() if v.get("tag") == "强分离·正向"]
    neg = [k for k, v in res.items() if v.get("tag") == "强分离·反向"]
    w(f"结论：{len(pos)} 个信号按策略假设的方向有分离度"
      + (f"（{', '.join(pos)}）" if pos else "——一个都没有") + "。")
    if neg:
        w("")
        w(f"{len(neg)} 个信号分离度强但**方向相反**（{', '.join(neg)}）："
          "特征本身有信息，按常规方向买是逆着收益走的。")
    w("")
    w("不单调的信号不必再调参：参数只改分数刻度，不改横截面相对顺序。")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
