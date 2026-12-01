"""状态分组检验：按预注册规则执行，不按结果调整切法。

预注册文档：docs/23-state-split-prereg.md
- 主维度：沪深300 是否在 200 日均线上
- 次维度：沪深300 60 日波动率在过去 36 个月的分位 > 70%
- 只测 roe_ttm 和 mom20，共 8 格
- Bonferroni 门槛 |t| >= 2.73

用法
----
    cd backend && .venv/bin/python scripts/state_split.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from scripts.signal_screen import build_signals, load_wide, screen  # noqa: E402

MDE_T = 2.73          # 8 格 Bonferroni


def market_states(me: pd.DatetimeIndex, ma_win: int = 200) -> pd.DataFrame:
    """每个月末的市场状态，只用当日及之前的数据。"""
    con = duckdb.connect()
    idx = con.execute(f"""select date::date as date, close from
        read_parquet('{ROOT}/data/bars/market=index/**/*.parquet')
        where symbol='000300' order by date""").df()
    con.close()
    idx["date"] = pd.to_datetime(idx["date"])
    idx = idx.set_index("date")["close"].astype(float)

    ma = idx.rolling(ma_win).mean()
    trend = idx > ma

    ret = idx.pct_change()
    vol = ret.rolling(60).std() * np.sqrt(252)
    vol_m = vol.reindex(me)
    # 过去 36 个月（含当月）的分位：当月波动在窗口内的百分位
    pct = vol_m.rolling(36).apply(lambda s: float((s <= s.iloc[-1]).mean()), raw=False)

    out = pd.DataFrame(index=me)
    out["trend_up"] = trend.reindex(me).astype("boolean")
    out["vol_pct"] = pct
    return out


def main() -> int:
    monthly = pd.read_parquet(ROOT / "data/factors/monthly_panel.parquet")
    monthly["date"] = pd.to_datetime(monthly["date"])
    me_px = monthly.pivot_table(index="date", columns="symbol", values="close",
                                aggfunc="last").sort_index()
    fwd = me_px.shift(-1) / me_px - 1
    ew = fwd.mean(axis=1)
    me = pd.DatetimeIndex(me_px.index)

    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--ma", type=int, default=200)
    args = ap.parse_args()
    st = market_states(me, args.ma)

    px, _ = load_wide(ROOT / "data/bars", ROOT / "data/factors/monthly_panel.parquet",
                      "2018-12-01")
    mom = build_signals(px)["mom20"]

    fund = pd.read_parquet(ROOT / "data/factors/fundamental_signals.parquet")
    fund["date"] = pd.to_datetime(fund["date"])
    roe = fund.pivot_table(index="date", columns="symbol", values="roe_ttm", aggfunc="last")

    sigs = {"roe_ttm": roe, "mom20": mom}
    subsets = {
        "趋势上行": me[st["trend_up"].fillna(False).to_numpy()],
        "趋势下行": me[~st["trend_up"].fillna(False).to_numpy()],
        "高波动": me[(st["vol_pct"] > 0.7).fillna(False).to_numpy()],
        "低波动": me[(st["vol_pct"] <= 0.7).fillna(False).to_numpy()],
    }

    rows = []
    for sname, sscore in sigs.items():
        for dname, sub in subsets.items():
            if len(sub) < 24:
                rows.append({"信号": sname, "状态": dname, "判定": "样本不足",
                             "月数": len(sub)})
                continue
            r = screen(sscore, sub, fwd, ew, 5)
            if not r.get("ok"):
                rows.append({"信号": sname, "状态": dname, "判定": "样本不足",
                             "月数": len(sub)})
                continue
            if abs(r["rho"]) >= 0.8 and abs(r["t_spread"]) >= MDE_T:
                tag = "有效" if r["rho"] > 0 else "反向"
            elif abs(r["rho"]) >= 0.8 and abs(r["t_spread"]) >= 2:
                tag = "提示性(未过校正)"
            else:
                tag = "无效"
            rows.append({"信号": sname, "状态": dname, "判定": tag,
                         "ρ": round(r["rho"], 2), "多空": round(r["spread"] * 100, 2),
                         "t": round(r["t_spread"], 2), "月数": r["months"],
                         "最高组": round(r["top"] * 100, 2), "最高组t": round(r["t_top"], 2)})

    tab = pd.DataFrame(rows)
    lines = ["# 状态分组检验（按预注册执行）", "",
             f"Bonferroni 门槛 |t| ≥ {MDE_T}（8 格）。低于此只能叫提示性。", "",
             "| 信号 | 状态 | 判定 | ρ | 多空年化 | t | 最高组 | 最高组t | 月数 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for _, r in tab.iterrows():
        if r.get("判定") == "样本不足":
            lines.append(f"| {r['信号']} | {r['状态']} | 样本不足 | – | – | – | – | – | {r['月数']} |")
        else:
            lines.append(f"| {r['信号']} | {r['状态']} | {r['判定']} | {r['ρ']:+.2f} | "
                         f"{r['多空']:+.2f}% | {r['t']:+.2f} | {r['最高组']:+.2f}% | "
                         f"{r['最高组t']:+.2f} | {r['月数']} |")

    eff = tab[tab["判定"] == "有效"]
    rev = tab[tab["判定"] == "反向"]
    lines += ["", f"达到预注册门槛的正向格子：{len(eff)} 个"
              + (f"（{', '.join(eff['信号'] + '/' + eff['状态'])}）" if len(eff) else "——没有")]
    if len(rev):
        lines.append(f"反向且过门槛：{len(rev)} 个（{', '.join(rev['信号'] + '/' + rev['状态'])}）")

    text = "\n".join(lines)
    print(text)
    out = ROOT / "data/reports/state_split.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"\n已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
