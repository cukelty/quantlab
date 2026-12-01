"""因子分层检验：把「信号有没有预测力」从单条净值曲线里剥出来。

为什么必须分开
--------------
一条 10 只股票、81 个月、年化超额波动 11% 的组合，α 的标准误就有 11%，
最小可检出效应（MDE）高达 22%/年。拿它去检验 10% 的 α，
即使 α 是真的，也只有 14% 的概率能测出来——这是功效问题，不是方法问题。

把同一个信号放到每月 700-800 只股票的横截面上排序分组，
样本量放大几十倍，才能回答「信号有没有预测力」。
「策略能不能赚钱」是另一个问题，那个才该看净值。

口径
----
信号与 strategies/mom_lowturn 完全一致：复权收盘价过去 lookback 个交易日的收益。
排名靠前 = 动量强。分组在每个月末做，持有到次月末，组内等权。
超额 = 组收益 − 全样本等权收益（同池等权基准，与回测的 ew_bh 同义）。

所有年化一律几何复利：(∏(1+r))^(12/n) − 1。
线性年化（月均×12）只作参考，两者在高波动下能差 20pp。

用法
----
    cd backend && .venv/bin/python scripts/factor_quantile.py
    .venv/bin/python scripts/factor_quantile.py --lookback 60 --quantiles 10
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def build_panel(bars: Path, panel: Path, start: str, lookback: int) -> pd.DataFrame:
    """每个月末每只股票的 20 日动量与下月收益。

    关键点：窗口函数必须在日频完整序列上算，不能先过滤到月末再 lag——
    那样 lag(20) 会变成「20 个月末」，动量就成了 20 个月收益。
    停牌日用前值填充（与回测 close_adj 一致），另存 volume 供质量检查。
    """
    con = duckdb.connect()
    con.execute("SET threads=6")
    con.execute(f"""create or replace view px0 as
        select symbol, date::date as date, close*adj_factor as px, volume
        from read_parquet('{bars}/**/*.parquet') where date >= '{start}'""")
    con.execute(f"""create or replace view me as
        select distinct date::date as date from read_parquet('{panel}')""")
    con.execute("""create or replace table grid as
        with cal as (select distinct date from px0), syms as (select distinct symbol from px0)
        select cal.date, syms.symbol from cal cross join syms""")
    con.execute("""create or replace table pf as
        select g.date, g.symbol,
          last_value(b.px ignore nulls) over (partition by g.symbol order by g.date
            rows between unbounded preceding and current row) as px,
          max(b.volume) over (partition by g.symbol, g.date) as vol
        from grid g left join px0 b on g.date=b.date and g.symbol=b.symbol""")
    df = con.execute(f"""with m as (
          select date, symbol, px, vol,
            px / lag(px, {int(lookback)}) over (partition by symbol order by date) - 1 as mom
          from pf
        )
        select * from m where date in (select date from me)""").df()
    con.close()
    return df


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    d = df.dropna(subset=["mom"]).copy()
    d = d[d.mom.abs() < 3]                     # 20 日翻 3 倍以上基本是数据问题
    d = d.sort_values(["symbol", "date"])
    d["ret_next"] = d.groupby("symbol")["px"].shift(-1) / d["px"] - 1
    return d.dropna(subset=["ret_next"]).copy()


def geo(r) -> float:
    r = np.asarray(r, float)
    r = r[~np.isnan(r)]
    return float((np.prod(1 + r)) ** (12 / len(r)) - 1) if len(r) else float("nan")


def lin(r) -> float:
    r = np.asarray(r, float)
    r = r[~np.isnan(r)]
    return float(r.mean() * 12) if len(r) else float("nan")


def tstat(r) -> float:
    r = np.asarray(r, float)
    r = r[~np.isnan(r)]
    if len(r) < 3 or r.std(ddof=1) == 0:
        return float("nan")
    return float(r.mean() / (r.std(ddof=1) / np.sqrt(len(r))) * np.sqrt(12))


def spearman(a, b) -> float:
    return float(pd.Series(a).rank().corr(pd.Series(b).rank()))


def quantile_table(d: pd.DataFrame, ew: pd.Series, k: int) -> tuple[pd.DataFrame, pd.Series]:
    d = d.copy()
    d["g"] = d.groupby("date")["mom"].transform(
        lambda s: pd.qcut(s.rank(method="first"), k, labels=False)
    )
    tab = d.groupby(["date", "g"])["ret_next"].mean().unstack()
    ex = tab.sub(ew, axis=0).dropna()
    return tab, ex


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", default=str(ROOT / "data/bars"))
    ap.add_argument("--panel", default=str(ROOT / "data/factors/monthly_panel.parquet"))
    ap.add_argument("--start", default="2018-12-01")
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--quantiles", type=int, default=5)
    ap.add_argument("--topn", default="5,8,10,15,20,30,50")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    raw = build_panel(Path(args.bars), Path(args.panel), args.start, args.lookback)
    d = prepare(raw)
    if d.empty:
        print("没有可用样本", file=sys.stderr)
        return 1

    suspend = float((d["vol"].fillna(0) <= 0).mean())
    ew = d.groupby("date")["ret_next"].mean()
    n_month = d["date"].nunique()
    n_obs = len(d)
    lines: list[str] = []
    w = lines.append

    w(f"# 因子分层检验 · 过去 {args.lookback} 日动量")
    w("")
    w(f"- 样本：{n_month} 个月（{d['date'].min():%Y-%m-%d} ~ {d['date'].max():%Y-%m-%d}），"
      f"月均 {n_obs // n_month} 只，共 {n_obs} 个观测")
    w(f"- 全样本等权几何年化：**{(geo(ew) * 100):.1f}%**")
    w(f"- 月末停牌（前值填充）占比：{suspend * 100:.1f}%")
    w("")
    w("> 分组在每月末按动量排名做，持有到次月末，组内等权。"
      "超额 = 组收益 − 同池等权。年化均为几何复利。")
    w("")

    # 分位数表
    tab, ex = quantile_table(d, ew, args.quantiles)
    ann = ex.mean() * 12
    tt = ex.apply(tstat)
    w(f"## {args.quantiles} 分组")
    w("")
    w("| 组（0=动量最低） | 超额年化 | t 值 |")
    w("|---|---|---|")
    for g in ann.index:
        w(f"| {g} | {ann[g] * 100:+.2f}% | {tt[g]:+.2f} |")
    top, bot = tab[args.quantiles - 1], tab[0]
    spread = top - bot
    w("")
    w(f"- 多空（最高−最低）：{lin(spread) * 100:+.2f}%/年，t = {tstat(spread):+.2f}")
    w(f"- 单调性（组序 vs 超额，Spearman）：{spearman(range(args.quantiles), ann.values):+.2f}")
    w("")

    # top_n 曲线
    rank = d.groupby("date")["mom"].rank(ascending=False, method="first")
    rows = []
    for n in [int(x) for x in args.topn.split(",") if x.strip()]:
        s = d[rank <= n].groupby("date")["ret_next"].mean()
        rows.append({
            "top_n": n,
            "组合几何年化": geo(s) * 100,
            "几何超额pp": (geo(s) - geo(ew)) * 100,
            "线性超额": lin(s - ew) * 100,
            "月波动": s.std() * 100,
        })
    tn = pd.DataFrame(rows)
    w("## 集中度：持仓数与超额")
    w("")
    w("| top_n | 组合几何年化 | 几何超额(pp) | 线性超额 | 月波动 |")
    w("|---|---|---|---|---|")
    for _, r in tn.iterrows():
        w(f"| {int(r['top_n'])} | {r['组合几何年化']:.1f}% | {r['几何超额pp']:+.1f} | "
          f"{r['线性超额']:+.2f}% | {r['月波动']:.1f}% |")
    w("")
    span = tn["几何超额pp"].max() - tn["几何超额pp"].min()
    w(f"超额随持仓数的极差：**{span:.1f}pp**。"
      "真实因子的超额应该随持仓数平滑稀释；断崖式衰减说明收益来自少数个股。")
    w("")

    # 集中度诊断
    n_top = int(args.topn.split(",")[2]) if len(args.topn.split(",")) > 2 else 10
    t10 = d[rank <= n_top]
    p10 = t10.groupby("date")["ret_next"].mean()
    ex10 = (p10 - ew).dropna()
    keep = t10[t10.ret_next.abs() <= 0.5].groupby("date")["ret_next"].mean()
    w(f"## 集中度诊断（top {n_top}）")
    w("")
    w(f"- 组合几何年化：{geo(p10) * 100:.1f}%（同池等权 {geo(ew) * 100:.1f}%）")
    w(f"- 单只贡献度：中位月份里，收益最好的 1 只贡献了组合收益的 "
      f"{np.median([g.nlargest(1).sum() / abs(g.sum()) if g.sum() else np.nan for _, g in t10.groupby('date').ret_next]) * 100:.0f}%")
    w(f"- 剔除单月 |收益| > 50% 的样本后，几何年化 {geo(keep.dropna()) * 100:.1f}%")
    w(f"- 超额为正的月份：{100 * (ex10 > 0).mean():.0f}%")
    w(f"- 最好的 3 个月贡献了总超额的 {ex10.nlargest(3).sum() / ex10.sum() * 100:.0f}%")
    w("")
    w("| 年 | top 组合 | 同池等权 | 超额(pp) | 月数 |")
    w("|---|---|---|---|---|")
    for y in sorted(set(ex10.index.year)):
        a = p10[p10.index.year == y]
        b = ew[ew.index.year == y]
        w(f"| {y} | {geo(a) * 100:.1f}% | {geo(b) * 100:.1f}% | "
          f"{(geo(a) - geo(b)) * 100:+.1f} | {len(a)} |")
    w("")

    out = Path(args.out) if args.out else ROOT / f"data/reports/quantile_mom{args.lookback}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
