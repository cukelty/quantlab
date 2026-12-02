"""应计质量在两池上的 IC 诊断：alpha 消失，还是组合构建出了问题。

引擎给的组合结果是"一个数"，看不出一层：到底是**分数和未来收益没关系了**（异象消失），
还是**分数还有效，但选出来的 30 只太集中/太偏**（组合构建问题）。

这里绕开组合，直接算月度 Spearman IC：每个月的分数排序，对下个月收益排序的相关性。
IC ≈ 0 说明这一池里根本没有这个效应；IC 仍为正但组合不赚钱，才是选股/权重的问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from app.domains.market import fundamentals, storage  # noqa: E402
from app.domains.market.service import resolve_universe  # noqa: E402

START, END = "2019-01-01", "2026-11-30"


def diagnose(universe: str) -> dict:
    symbols = [s.symbol for s in resolve_universe(universe)]
    panel = storage.load_panel(symbols, START, END)
    close = panel["close_adj"]
    dates = close.index

    eps = fundamentals.as_of("eps", symbols, dates)
    ocf = fundamentals.as_of("ocf_ps", symbols, dates)

    # 月末调仓日
    me = close.groupby([dates.year, dates.month]).apply(lambda g: g.index[-1])
    me = pd.DatetimeIndex(sorted(set(me.values)))
    me = me[me <= dates[-1]]

    fwd = close.loc[me].pct_change().shift(-1)  # 下一个月收益
    score = ((eps - ocf) / (eps.abs() + ocf.abs() + 0.01)).where(eps > 0)

    ics, coverage, disp, abs_eps = [], [], [], []
    for d in me[:-1]:
        s = score.loc[d]
        f = fwd.loc[d]
        ok = s.notna() & f.notna()
        coverage.append(int(ok.sum()))
        disp.append(float(s[ok].std()))
        abs_eps.append(float(eps.loc[d][ok].abs().median()))
        if ok.sum() >= 20:
            # 环境里没有 scipy，用"先排名再算 Pearson"等价实现 Spearman
            ics.append(s[ok].rank().corr(f[ok].rank()))

    ic = pd.Series(ics).dropna()
    t = ic.mean() / (ic.std() / np.sqrt(len(ic))) if len(ic) > 2 else float("nan")
    return {
        "universe": universe,
        "n_symbols": len(symbols),
        "months": len(ic),
        "ic_mean": round(float(ic.mean()), 4),
        "ic_std": round(float(ic.std()), 4),
        "ic_t": round(float(t), 2),
        "ic_pos_share": round(float((ic > 0).mean()), 3),
        "coverage_median": int(np.median(coverage)),
        "coverage_min": int(np.min(coverage)),
        "score_dispersion_median": round(float(np.median(disp)), 3),
        "abs_eps_median": round(float(np.median(abs_eps)), 3),
    }


if __name__ == "__main__":
    rows = [diagnose("index:000300"), diagnose("index:000905")]
    df = pd.DataFrame(rows).set_index("universe")
    print(df.to_string())
    print("\nIC 为负是预期方向（应计越低越好，分数与收益应负相关）")
    df.to_csv("/tmp/accrual_ic.csv", encoding="utf-8-sig")
