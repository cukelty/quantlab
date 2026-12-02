"""低频滚 IC 的证伪测试（一次性研究脚本，不进产品路径，不写库）。

背景：想清楚"要不要单独开一个低频滚 IC 的策略"。先花半天证伪，不过就不建。

预注册的四个问题（先写死，避免跑完再挑结论）：

  Q0  IC 到底衡量的是不是我们要交易的东西？
      → 月度 IC 与同期 Q5-Q1 多空价差的相关系数。若 Q0 就很弱，
        后面 Q2/Q3 再显著也没意义——信号量错了对象。

  Q1  滚动 IC 的时序波动里，多少是真实的"状态变化"，多少是估计噪声？
      → 按年切块，比较块均值的离散度与块均值的标准误。
        若块均值全落在 ±1SE 内 → 没有状态，只有噪声，滚 IC 无信息。

  Q2  过去窗口的 IC 均值，能不能预测下一期的 IC？
      → 月频，信号窗口 W ∈ {60,120,250}，滞后 H=5（只用到已走完前向收益的 IC）。

  Q3  过去窗口的 IC 均值，能不能预测下一期 Q5-Q1 的收益？
      → 同上。这是"能不能拿它做开关"的直接检验。

  Q4  就算 Q3 显著，按"过去的 IC 均值为正才持有"做开关，经济上比一直持有 Q5 更好吗？
      → 含一个 oracle（用未来一期 IC 的符号做开关）作为"完美预知"上界。

事前定死的判定标准：
  A. Q3 全样本 Spearman |ρ| >= 0.20 且 z >= 2，且样本外（后 40%）同号 |ρ| >= 0.10
  B. Q4 gated 年化 - always 年化 >= 3 个百分点，且回撤不变差
  A、B 同时满足才值得建策略；只满足一条算"有信息但不值钱"；都不满足 → 不做。

注意：
- 池子是 hs300 的**当前**成分（项目此前已明确拒绝严格历史 PIT 成分），
  存在幸存者偏差，但本测试比的是"同一池子内部时序可预测性"，
  偏差会同时作用在信号和目标上，不改变相关系数的符号判断。
- 分层净值是 5 日调仓的真实净值，月度收益只是按月末取点，不是重新调仓。
- 全部离线读本地 Parquet/SQLite，不联网。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

# 研究脚本，需要先把 backend 加进 sys.path 才能 import app.*，所以这里的 import 必须后置
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from app.domains.backtest.service import _load_data  # noqa: E402
from app.domains.factor import analysis, library  # noqa: E402
from app.domains.market.service import resolve_universe  # noqa: E402

UNIVERSE = "hs300"
FACTOR = "mom_20"
H = 5                      # 前向收益天数，也是 IC 的重叠长度
START, END = "2019-01-01", "2026-11-30"
WINDOWS = (60, 120, 250)   # 预注册的三个窗口，不做网格搜索
GROUPS = 5


# ---------- 统计小工具（本机没有 scipy，全部手写） ----------

def spearman(a: pd.Series, b: pd.Series) -> tuple[float, int, float]:
    """秩相关 + 正态近似 z。返回 (rho, n, z)。"""
    df = pd.concat([a, b], axis=1).dropna()
    if len(df) < 5:
        return float("nan"), len(df), float("nan")
    r = float(df.iloc[:, 0].rank().corr(df.iloc[:, 1].rank()))
    n = len(df)
    z = r * math.sqrt(max(n - 1, 1))
    return r, n, z


def autocorr(s: pd.Series, lag: int) -> float:
    s = s.dropna()
    if len(s) <= lag + 2:
        return float("nan")
    return float(s.autocorr(lag))


def perf(monthly: pd.Series, label: str) -> dict:
    """月度收益序列 → 年化/波动/夏普/最大回撤（几何年化）。"""
    r = monthly.dropna()
    if r.empty:
        return {"label": label, "months": 0}
    nav = (1 + r).cumprod()
    ann = float(nav.iloc[-1] ** (12 / len(r)) - 1)
    vol = float(r.std(ddof=1) * math.sqrt(12)) if len(r) > 2 else 0.0
    dd = float((nav / nav.cummax() - 1).min())
    return {
        "label": label,
        "months": int(len(r)),
        "ann_return": round(ann, 4),
        "ann_vol": round(vol, 4),
        "sharpe": round(ann / vol, 3) if vol > 0 else None,
        "max_drawdown": round(dd, 4),
    }


def main(universe: str = UNIVERSE, factor: str = FACTOR) -> dict:
    symbols = [s.symbol for s in resolve_universe(universe)]
    panel, used, bias = _load_data(symbols, START, END, universe)
    close_adj = panel["close_adj"]
    fv = library.compute(factor, panel)

    ic = analysis.ic_series(fv, close_adj, H)
    layered = analysis.layered_portfolio(fv, close_adj, GROUPS, H)
    nav = layered["nav"]

    dates = close_adj.index
    ic_arr = ic.reindex(dates)

    # 月末网格
    me = list(pd.Series(dates, index=dates).groupby([dates.year, dates.month]).max().values)
    me = pd.DatetimeIndex(sorted(me))
    pos = {d: i for i, d in enumerate(dates)}

    q5 = nav[f"Q{GROUPS}"]
    q1 = nav["Q1"]
    same = q5.index.intersection(me)
    _ = same  # 只为下面断言用，nav 的索引必须覆盖月末

    # ---------- 基础事实 ----------
    base = {
        "universe": universe,
        "factor": factor,
        "symbols": len(used),
        "bias_note": bias.get("missing") if isinstance(bias, dict) else None,
        "start": str(dates[0].date()),
        "end": str(dates[-1].date()),
        "trading_days": len(dates),
        "ic": analysis.summarize_ic(ic, H),
        "monotonicity": layered["monotonicity"],
        "q5": layered["group_returns"][f"Q{GROUPS}"],
        "q1": layered["group_returns"]["Q1"],
    }

    # 月度序列：IC 均值 / Q5 收益 / Q1 收益 / Q5-Q1 价差
    rows = []
    for k in range(len(me) - 1):
        a, b = pos[me[k]], pos[me[k + 1]]
        rows.append({
            "date": me[k + 1],
            "ic": float(ic_arr.iloc[a + 1:b + 1].mean()),
            # 分层净值 index 从 dates[1] 起，和 dates 差一位，必须按标签取而不是按位置
            "q5": float(q5.loc[me[k + 1]] / q5.loc[me[k]] - 1.0),
            "q1": float(q1.loc[me[k + 1]] / q1.loc[me[k]] - 1.0),
        })
    mdf = pd.DataFrame(rows).set_index("date")
    mdf["spread"] = mdf["q5"] - mdf["q1"]

    # 同期关系（Q0）
    rho0, n0, z0 = spearman(mdf["ic"], mdf["spread"])

    # ---------- Q1：按年切块，块均值 vs 块内噪声 ----------
    years = []
    for y, g in ic.groupby(pd.DatetimeIndex(ic.index).year):
        sd = float(g.std(ddof=1))
        n_eff = max(len(g) / H, 1.0)          # 重叠 h 天 → 有效样本 n/h
        se = sd / math.sqrt(n_eff) if n_eff > 1 else float("nan")
        years.append({
            "year": int(y),
            "days": int(len(g)),
            "mean_ic": round(float(g.mean()), 4),
            "se_of_mean": round(se, 4),
            "t_vs_zero": round(float(g.mean()) / se, 2) if se > 0 else None,
        })
    year_means = [x["mean_ic"] for x in years]
    year_ses = [x["se_of_mean"] for x in years]
    grand = float(ic.mean())
    # 块均值的离散度 ÷ 块均值的平均标准误：>1 说明存在真实的状态差异
    between_sd = float(np.std(year_means, ddof=1))
    mean_se = float(np.mean(year_ses))
    regime_ratio = between_sd / mean_se if mean_se > 0 else float("nan")

    # ---------- Q2/Q3/Q4：滚动信号 → 下一期 ----------
    tests = {}
    month_ic = mdf["ic"]
    signal_autocorr = {f"lag{k}": round(autocorr(month_ic, k), 3) for k in (1, 2, 3)}

    for W in WINDOWS:
        sig = ic_arr.rolling(W, min_periods=max(12, W // 2)).mean().shift(H)
        sig_m = sig.loc[me]

        nxt_ic = mdf["ic"].shift(-1)
        nxt_spread = mdf["spread"].shift(-1)

        r2, n2, z2 = spearman(sig_m, nxt_ic)
        r3, n3, z3 = spearman(sig_m, nxt_spread)

        # 样本外：最后 40% 的月份
        cut = int(len(sig_m) * 0.6)
        oos = pd.concat([sig_m.iloc[cut:], nxt_spread.iloc[cut:]], axis=1).dropna()
        r_oos = spearman(oos.iloc[:, 0], oos.iloc[:, 1])[0] if len(oos) >= 8 else float("nan")

        # 经济检验：上月末 sig>0 才持有下个月的 Q5，否则空仓。
        # 注意对齐：mdf 的第 j 行是 (me[j-1], me[j]] 的收益，只能用 me[j-1] 时点的信号，
        # 不能用 me[j] 当天的信号——那是"月末看本月收益再决定本月持不持有"，是前视。
        gate = (pd.Series((sig.loc[me] > 0).astype(float), index=me)
                .shift(1).reindex(mdf.index).fillna(0.0) > 0)
        gated_q5 = mdf["q5"].where(gate, 0.0)
        # 纯因子版：sig>0 时才做多 Q5 / 空 Q1 的价差
        gated_spread = mdf["spread"].where(gate, 0.0)
        # oracle：假设能预知"下个月 IC 的符号"，用它决定下个月持不持有（不可实现，只作上界）
        oracle_flag = (mdf["ic"].shift(-1) > 0).fillna(False).astype(bool)
        oracle_q5 = mdf["q5"].shift(-1).where(oracle_flag, 0.0)

        tests[f"W{W}"] = {
            "q2_predict_next_ic": {"rho": round(r2, 3), "n": n2, "z": round(z2, 2)},
            "q3_predict_next_spread": {"rho": round(r3, 3), "n": n3, "z": round(z3, 2),
                                        "rho_oos_last40": round(r_oos, 3), "n_oos": int(len(oos))},
            "q4_gate": {
                "always_q5": perf(mdf["q5"], "always Q5"),
                "gated_q5": {**perf(gated_q5, "gated Q5"), "invested_pct": round(float(gate.mean()), 3)},
                "gated_spread": perf(gated_spread, "gated Q5-Q1"),
                "oracle_q5": {**perf(oracle_q5, "oracle Q5"),
                              "invested_pct": round(float(oracle_flag.mean()), 3)},
                "always_spread": perf(mdf["spread"], "always Q5-Q1"),
            },
        }

    out = {
        "base": base,
        "q0_ic_vs_spread": {"rho": round(rho0, 3), "n": n0, "z": round(z0, 2)},
        "q1_by_year": {"years": years, "grand_mean": round(grand, 4),
                       "between_year_sd": round(between_sd, 4),
                       "mean_se_of_year": round(mean_se, 4),
                       "regime_ratio": round(regime_ratio, 2)},
        "signal_autocorr_monthly": signal_autocorr,
        "monthly_series": {
            "mean_ic": round(float(month_ic.mean()), 4),
            "sd_ic": round(float(month_ic.std(ddof=1)), 4),
            "mean_spread": round(float(mdf["spread"].mean()), 4),
            "sd_spread": round(float(mdf["spread"].std(ddof=1)), 4),
            "months": int(len(mdf)),
        },
        "tests": tests,
        "verdict_rules": {
            "A": "Q3 全样本 |rho|>=0.20 且 z>=2，且样本外同号 |rho|>=0.10",
            "B": "Q4 gated 年化 - always 年化 >= 0.03 且回撤不变差",
        },
    }
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="低频滚 IC 证伪测试")
    ap.add_argument("--universe", default=UNIVERSE)
    ap.add_argument("--factor", default=FACTOR)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    result = main(args.universe, args.factor)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"写好了：{args.out}")
    else:
        print(text)
