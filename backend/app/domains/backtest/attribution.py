"""收益归因（第一步）：构造 A 股的 size / value / momentum 因子月收益。

回答一个问题：**"+10.58% 的同口径超额里，多少是 beta，多少是真的？"**

## 为什么是"简化 FF"而不是标准 Fama-French

标准 FF 是 2×3 双重排序：先按市值二分，再在每一半里按 BP 三分，得到 6 个组合。
809 只股票分完，最小的一格只有 40 来只；A 股小盘股又高度同质（同涨同跌），
格子里的均值噪声比信号大。

这里用**独立 3 分组**：每只股票按 size 单独分三组、按 BP 单独分三组、按动量单独分三组，
三套分组之间可以重叠。代价是 SMB 与 HML 的相关性比标准 FF 高（要报出相关系数），
好处是每组约 270 只，均值稳定。

**不冒充标准 FF**：文档和接口里都写"简化三因子"，不写"Fama-French 三因子"。

## 四个约定

1. **月频**。BP 是季度更新的，日频回归里因子噪声会盖过信号。
2. **等权**。平台所有策略都是等权选股，等权因子才和策略同口径。
3. **收益用后复权价**。用不复权价会在除权日算出一个假的暴跌，正好砸在分红除权的高 BP 股上。
4. **t 月分组，t+1 月持有**。分组用的是 t 月末的市值/BP/动量，收益取 t→t+1，
   严格无前视。停牌股最多前向填 3 个月（停牌期间价格视为不变）。
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from app.core.config import settings
from app.domains.factor import fundamentals as fund
from app.domains.market import storage

logger = logging.getLogger("quantlab.attribution")

N_GROUPS = 3
FACTOR_FILE = "ff_monthly.parquet"
STALE_LIMIT = 3          # 停牌最多前向填 3 个月（用于"判断还在不在交易"）
LIQUIDATE = True         # 退市/超长停牌按最后有效价清算，不当作消失


def factor_path() -> Path:
    return settings.data_dir / "factors" / FACTOR_FILE


def _labels(s: pd.Series, n: int = N_GROUPS) -> pd.Series:
    """按分位把截面切成 n 组，返回 '0'..'n-1'（0 = 最小/最低）。"""
    s = s.dropna()
    if len(s) < n * 5:                      # 少于 15 只不分，避免一组只有两三个
        return pd.Series(index=s.index, dtype="object")
    ranks = s.rank(pct=True)
    bins = [i / n for i in range(n + 1)]
    return pd.cut(ranks, bins, labels=[str(i) for i in range(n)], include_lowest=True)


def build_factor_returns(start: str = "2019-01-01", end: str | None = None) -> pd.DataFrame:
    """返回 index=月末 t 的因子收益表：mkt / smb / hml / mom + 每组只数。"""
    monthly = fund.read_monthly()
    if monthly.empty:
        raise RuntimeError("因子面板为空，先跑 factor.fundamentals.write_monthly()")

    symbols = sorted(monthly["symbol"].unique().tolist())
    panel = storage.load_panel(symbols, start, end or "2030-01-01",
                               fields=["close", "adj_factor"])
    if not panel or "close" not in panel:
        raise RuntimeError("读不到行情")
    adj = panel["close"] * panel["adj_factor"]
    me = fund.month_ends(adj.index)
    # 最后一个月必须已经走完。否则 12 月 1 日这一天会被当成"12 月的月收益"，
    # 拿一天的价格变动冒充整月，因子序列的最后一期就是假的。
    # 判据用交易日数：不足上月一半就当没走完，整个月丢掉。
    per_month = adj.groupby(adj.index.to_period("M")).size()
    if len(per_month) >= 2 and per_month.iloc[-1] < per_month.iloc[-2] * 0.5:
        me = me[me < me[-1]]
    # 停牌日没有收盘价：前向填，最多 3 个月。停牌期间"价格不变"是最少假设的假设。
    adj_m = adj.reindex(me).ffill(limit=STALE_LIMIT)
    # 收益用"无限前向填充"的价格：退市/超长停牌的股票，下个月不是"没有收益"，
    # 而是"按最后一价清算"。用 limit=3 的话，退市股在 t+1 月就是 NaN，
    # 会被 dropna 从当月的分组里剔掉 —— 那一跌（往往 -60% 以上）就不计入了。
    # 实测这么做会让每月少 76 只进组，SMB 被系统性抬高。
    adj_liq = adj.reindex(me).ffill() if LIQUIDATE else adj_m

    # t 月末定组，t+1 月末算收益
    ret_next = adj_liq.shift(-1) / adj_liq - 1.0
    # 动量：**在 t 时刻**只能看 t-12 到 t-1（跳过最近一个月，避开短期反转）。
    # shift 的方向必须想清楚：shift(1)[t] = 值[t-1]，shift(13)[t] = 值[t-13]。
    # 写成 shift(-1)/shift(-13) 就是拿未来 12 个月的收益分组 —— 前视，结果会好得离谱。
    mom_signal = adj_m.shift(1) / adj_m.shift(13) - 1.0

    size = monthly.pivot(index="date", columns="symbol", values="size")
    bp = monthly.pivot(index="date", columns="symbol", values="bp")

    rows = []
    # 关键：这一行的 date 记的是**收益实现的那个月末**，不是分组月。
    # 用 t 月末的市值分组、赚的是 t→t+1 的收益，所以这行属于 t+1 那个月。
    # 记成 t 的话，因子会比策略早一个月，回归 R² 会掉到 0.06、β 全是噪声。
    for i, t in enumerate(me[:-1]):
        month_end = me[i + 1]
        if t not in size.index or t not in bp.index:
            continue
        r = ret_next.loc[t] if t in ret_next.index else None
        if r is None:
            continue
        sz = size.loc[t].dropna()
        bv = bp.loc[t].dropna()
        mo = mom_signal.loc[t].dropna() if t in mom_signal.index else pd.Series(dtype=float)

        # 每个因子独立分组，各自和自己那组的收益比
        def spread(signal: pd.Series) -> tuple[float, float, int, int]:
            lab = _labels(signal)
            if lab.empty:
                return (float("nan"), float("nan"), 0, 0)
            joined = pd.DataFrame({"g": lab, "r": r.reindex(lab.index)}).dropna()
            if joined.empty:
                return (float("nan"), float("nan"), 0, 0)
            lo = joined.loc[joined["g"] == "0", "r"]
            hi = joined.loc[joined["g"] == str(N_GROUPS - 1), "r"]
            if lo.empty or hi.empty:
                return (float("nan"), float("nan"), len(lo), len(hi))
            return (float(lo.mean()), float(hi.mean()), int(len(lo)), int(len(hi)))

        smb_lo, smb_hi, n_small, n_big = spread(sz)
        hml_lo, hml_hi, n_cheap_low, n_cheap_high = spread(bv)
        mom_lo, mom_hi, n_lose, n_win = spread(mo)

        allr = r.reindex(sz.index).dropna()
        rows.append({
            "date": pd.Timestamp(month_end),
            "mkt": float(allr.mean()) if len(allr) else float("nan"),
            # size: 小市值组 - 大市值组（size 分组 0=最小）
            "smb": smb_lo - smb_hi if pd.notna(smb_lo) and pd.notna(smb_hi) else float("nan"),
            # bp: 高 BP（便宜）组 - 低 BP（贵）组
            "hml": hml_hi - hml_lo if pd.notna(hml_lo) and pd.notna(hml_hi) else float("nan"),
            "mom": mom_hi - mom_lo if pd.notna(mom_lo) and pd.notna(mom_hi) else float("nan"),
            "n_size_lo": n_small, "n_size_hi": n_big,
            "n_bp_lo": n_cheap_low, "n_bp_hi": n_cheap_high,
            "n_mom_lo": n_lose, "n_mom_hi": n_win,
            "n_total": int(len(allr)),
        })

    out = pd.DataFrame(rows)
    if out.empty:
        return out
    # 最后一行没有"下个月"，收益必然是空的
    out = out.dropna(subset=["mkt"]).reset_index(drop=True)
    return out


def write_factors(start: str = "2019-01-01", end: str | None = None) -> dict:
    df = build_factor_returns(start, end)
    if df.empty:
        return {"months": 0}
    path = factor_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    return {
        "months": int(len(df)),
        "start": df["date"].min().strftime("%Y-%m-%d"),
        "end": df["date"].max().strftime("%Y-%m-%d"),
        "mean_smb": round(float(df["smb"].mean()), 4),
        "mean_hml": round(float(df["hml"].mean()), 4),
        "mean_mom": round(float(df["mom"].mean()), 4),
        "path": str(path),
    }


def read_factors() -> pd.DataFrame:
    path = factor_path()
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


# ---------------------------------------------------------------- 回归
# 模型：r_p - rf = α + β_mkt·(MKT - rf) + β_smb·SMB + β_hml·HML + β_mom·MOM + ε
#
# 三条口径：
# - 只有 MKT 减 rf。SMB/HML/MOM 是多空组合，自融资，没有"无风险利率"这回事，
#   给它们减 rf 是错的。
# - rf 用常数 1.8%/年（近年 1 年期国债均值），不做期限结构。它只影响 α 的水平
#   （把"含无风险利率的收益"剥掉），不影响任何 β。
# - 标准误用 Newey-West(lag=3)：月度收益有自相关，普通 OLS 标准误会低估 t 值。
RF_ANNUAL = 0.018
NW_LAG = 3
MIN_MONTHS = 24
FACTOR_COLS = ("mkt", "smb", "hml", "mom")


def _ols_nw(y: np.ndarray, X: np.ndarray, lag: int = NW_LAG):
    """OLS + Newey-West 标准误。返回 (beta, se, resid, r2)。"""
    n, k = X.shape
    xtx_inv = np.linalg.inv(X.T @ X)
    beta = xtx_inv @ X.T @ y
    resid = y - X @ beta
    ss_res = float(resid @ resid)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0

    # Newey-West：Bartlett 核
    S = np.zeros((k, k))
    for t in range(n):
        S += (resid[t] ** 2) * np.outer(X[t], X[t])
    for lag_i in range(1, min(lag, n - 1) + 1):
        w = 1.0 - lag_i / (lag + 1.0)
        for t in range(lag_i, n):
            g = w * resid[t] * resid[t - lag_i]
            S += g * (np.outer(X[t], X[t - lag_i]) + np.outer(X[t - lag_i], X[t]))
    V = xtx_inv @ S @ xtx_inv
    se = np.sqrt(np.clip(np.diag(V), 1e-18, None))
    return beta, se, resid, r2


def _vif(X: np.ndarray) -> dict:
    """方差膨胀因子：>5 说明该因子和其它因子共线，单个 β 的 t 值不可信。"""
    out = {}
    n, k = X.shape
    for j in range(1, k):                 # 跳过截距
        yj = X[:, j]
        xo = np.delete(X, j, axis=1)
        b, *_ = np.linalg.lstsq(xo, yj, rcond=None)
        resid = yj - xo @ b
        ss = ((yj - yj.mean()) ** 2).sum()
        r2 = 1 - (resid @ resid) / ss if ss > 0 else 0.0
        out[FACTOR_COLS[j - 1]] = round(float(1.0 / max(1 - r2, 1e-6)), 2)
    return out


def monthly_returns(timeline: list[dict]) -> pd.Series:
    """从回测 timeline 提取月收益，index 为 Period('M')。"""
    if not timeline:
        return pd.Series(dtype="float64")
    s = pd.Series({pd.Timestamp(x["date"]): float(x["equity"]) for x in timeline}).sort_index()
    if len(s) < 2:
        return pd.Series(dtype="float64")
    last = s.resample("ME").last().dropna()
    return last.pct_change().dropna().set_axis(last.index[1:].to_period("M"))


def regress(strategy_returns: pd.Series, factors: pd.DataFrame | None = None,
            *, excess_vs_ew: float | None = None,
            pool_alpha: float | None = None,
            bench_returns: pd.Series | None = None) -> dict:
    """对因子做时序回归，返回 α、β、t 值、R²、VIF、收益分解和一句话结论。

    excess_vs_ew: 这个 run 相对「同池等权」的年化超额（result.json 里的
    metrics.excess_cagr_vs_ew）。传它是为了区分两种 "alpha"：
      - 对全市场因子模型的 alpha：包含"池子差异"，比如在沪深300 池里等权买入，
        天然就跑赢全市场等权，这不是选股能力。
      - 相对同池等权的超额：这才是"选股/择时"挣到的钱。
    只有当后者明显偏离 0 时，归因才有意义；否则直接判"无超额可归因"。

    bench_returns: 同池等权的月度收益（ew_monthly 算出来的）。传了它，就额外跑一次
    "相对超额"的回归：把 r_p − r_ew 直接对四因子回归。这比"用同池 buy_hold 的 α 相减"
    更直接——相减是两个独立估计的差，方差会放大；直接回归相对序列只用一份噪声。

    pool_alpha: 同池 buy_hold 的 α。在沪深300 池里等权买入，α 就有 5.6%/年 ——
    这是"池子效应"，不是选股。减去它才得到相对同池的选股 alpha。
    """
    factors = read_factors() if factors is None else factors
    if factors.empty or strategy_returns.empty:
        return {"applicable": False, "reason": "因子序列或收益序列为空"}

    f = factors.copy()
    f["period"] = pd.to_datetime(f["date"]).dt.to_period("M")
    f = f.set_index("period")[list(FACTOR_COLS)]
    r = strategy_returns.copy()
    r.index = pd.PeriodIndex(r.index, freq="M")

    joined = pd.concat([r.rename("r"), f], axis=1, join="inner").dropna()
    n = len(joined)
    if n < MIN_MONTHS:
        return {"applicable": False,
                "reason": f"有效月份只有 {n} 个（少于 {MIN_MONTHS}），不足以做归因",
                "months": n}

    rf_m = (1 + RF_ANNUAL) ** (1 / 12) - 1
    y = (joined["r"] - rf_m).to_numpy()
    cols = [np.ones(n), (joined["mkt"] - rf_m).to_numpy(),
            joined["smb"].to_numpy(), joined["hml"].to_numpy(), joined["mom"].to_numpy()]
    X = np.column_stack(cols)

    beta, se, _resid, r2 = _ols_nw(y, X)
    alpha_m = float(beta[0])
    alpha_t = float(alpha_m / se[0])
    betas = {c: round(float(beta[i + 1]), 3) for i, c in enumerate(FACTOR_COLS)}
    tvals = {c: round(float(beta[i + 1] / se[i + 1]), 2) for i, c in enumerate(FACTOR_COLS)}
    vif = _vif(X)

    # 判定：先看 α 显不显著，再看 size 暴露重不重
    # （t 的门槛用 2.0，是"两倍标准误"的常规做法，不是精确的 5% 双侧临界值）
    alpha_sig = abs(alpha_t) >= 2.0
    size_heavy = abs(betas["smb"]) >= 0.3
    no_excess = excess_vs_ew is not None and abs(excess_vs_ew) < 0.01
    if no_excess:
        verdict = "无超额可归因"
    elif alpha_sig and not size_heavy:
        verdict = "真 alpha"
    elif (not alpha_sig) and size_heavy:
        verdict = "size beta 复刻"
    elif alpha_sig and size_heavy:
        verdict = "真 alpha + size 暴露"
    else:
        verdict = "分不清"

    # 收益分解：把年化收益拆成 rf + 各因子的 β 贡献 + α，加起来≈策略年化
    mf = {c: float(joined[c].mean()) for c in FACTOR_COLS}
    contrib_m = {
        "rf": rf_m,
        "mkt": float(beta[1]) * (mf["mkt"] - rf_m),
        "smb": float(beta[2]) * mf["smb"],
        "hml": float(beta[3]) * mf["hml"],
        "mom": float(beta[4]) * mf["mom"],
        "alpha": alpha_m,
    }
    contrib = {k: round((1 + v) ** 12 - 1, 4) for k, v in contrib_m.items()}

    # 相对同池等权的超额：再跑一次回归。这条曲线的噪声比"两个 α 相减"小得多。
    excess_block = {}
    if bench_returns is not None and len(bench_returns):
        try:
            diff = (strategy_returns - bench_returns).dropna()
            core2 = _regress_core(diff, f, deduct_rf=False)
            if core2:
                a2 = float(core2["beta"][0])
                t2 = float(core2["beta"][0] / core2["se"][0])
                excess_block = {
                    "alpha_excess_annual": round((1 + a2) ** 12 - 1, 4),
                    "alpha_excess_t": round(t2, 2),
                    "alpha_excess_months": int(core2["n"]),
                    "alpha_excess_r2": round(float(core2["r2"]), 3),
                    "alpha_excess_monthly": round(a2, 5),
                    # 检测能力：这个样本量能可靠检出多大的 α？
                    # MDE = t 取 2 时的 α，年化方式与 alpha_excess_annual 一致（几何），
                    # 否则两个数摆在一起会因为口径不同而看起来对不上。
                    # 观测到的 α 达不到 MDE 时，说"不显著"其实是在说"测不出来"。
                    "alpha_excess_mde": round((1 + float(core2["se"][0]) * 2) ** 12 - 1, 4),
                    "verdict_vs_ew": ("同池超额里仍有 alpha" if abs(t2) >= 2.0
                                      else "同池超额也分不清"),
                }
        except Exception:                      # pragma: no cover - 兜底
            excess_block = {}

    return {
        "applicable": True,
        "frequency": "monthly",
        **excess_block,
        "months": n,
        "start": str(joined.index.min()),
        "end": str(joined.index.max()),
        "alpha_monthly": round(alpha_m, 5),
        "alpha_annual": round((1 + alpha_m) ** 12 - 1, 4),
        "alpha_t": round(alpha_t, 2),
        # 检测能力：t=2 对应的最小可检出效应，年化口径与 alpha_annual 一致（几何）。
        # 观测到的 |α| 小于 MDE 时，"不显著"不代表"没有"，只代表"测不出来"。
        "alpha_mde": round((1 + float(se[0]) * 2) ** 12 - 1, 4),
        "betas": betas,
        "t_stats": tvals,
        "r2": round(float(r2), 3),
        "vif": vif,
        "rf_annual": RF_ANNUAL,
        "contrib_annual": contrib,
        "excess_vs_ew": None if excess_vs_ew is None else round(float(excess_vs_ew), 4),
        "pool_alpha": None if pool_alpha is None else round(float(pool_alpha), 4),
        "alpha_vs_pool": None if pool_alpha is None
        else round((1 + alpha_m) ** 12 - 1 - pool_alpha, 4),
        "verdict": verdict,
        "note": ("α 的 t 值按 Newey-West(lag=3) 计算；|t| ≥ 2 才算分得清。"
                 "VIF > 5 的因子之间高度共线，单看它的 β 会误导。"),
    }


POOL_ALPHA_FILE = "pool_alpha.json"


def build_pool_alpha() -> dict:
    """给每个池子算一条基线：在这个池子里等权买入并持有，α 是多少。

    这不是选股能力，是池子效应 —— 沪深300 池等权买入，α 就有 5.6%/年，
    因为它比"全市场等权"更偏大盘、更偏白马。任何该池的策略都要先扣掉这一块，
    否则会把贝塔当成阿尔法。
    """
    import json

    from app.infra.db import get_db

    out = {}
    with get_db() as db:
        rows = db.execute(
            "SELECT id, universe FROM runs WHERE strategy_id LIKE 'buy_hold%' "
            "AND status='success' AND end_date >= '2025-06-01'"
        ).fetchall()
    for rid, uid in rows:
        # 自定义股票列表每个 run 都不一样，"池子效应"无从谈起，只留标准池
        if uid in out or uid.startswith("custom:"):
            continue
        path = settings.data_dir / "runs" / rid / "result.json"
        if not path.exists():
            continue
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            r = regress(monthly_returns(d.get("timeline") or []))
        except Exception:
            continue
        if r.get("applicable") and r["months"] >= 36:
            out[uid] = r["alpha_annual"]
    path = factor_path().parent / POOL_ALPHA_FILE
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def pool_alpha(universe: str) -> float | None:
    """读池子基线 α；没有基线（自定义股票列表、指数）就返回 None。"""
    import json

    path = factor_path().parent / POOL_ALPHA_FILE
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get(universe)
    except Exception:
        return None


def attribution_block(timeline: list, *, universe: str, excess_vs_ew: float | None,
                      is_index: bool = False,
                      symbols: list[str] | None = None,
                      start: str | None = None, end: str | None = None) -> dict:
    """给一个 run 生成 result.json 里的 attribution 段。任何异常都不该拖垮回测。"""
    try:
        if is_index:
            return {"applicable": False,
                    "reason": "指数回测是择时，不是选股，四因子模型不适用"}
        returns = monthly_returns(timeline)
        bench = None
        if symbols and start and end:
            # 同池等权的月度序列：直接从行情算，不依赖回测有没有把它存下来
            bench = ew_monthly(symbols, start, end)
        res = regress(returns, excess_vs_ew=excess_vs_ew, pool_alpha=pool_alpha(universe),
                      bench_returns=bench)
        return res
    except Exception as exc:                      # pragma: no cover - 兜底
        return {"applicable": False, "reason": f"归因计算失败：{exc}"}


def ew_monthly(symbols: list[str], start: str, end: str) -> pd.Series:
    """同池等权买入持有的月收益，index 为 Period('M')。

    复刻 engine._benchmark_curve 的 ew_bh 口径：复权价无限前向填充，
    每只股票归一到自己第一个有效价，横截面取均值。这样算出来的曲线
    和回测里 metrics.excess_cagr_vs_ew 用的是同一条，不是另造一个基准。

    不重跑回测就能拿到月度序列 —— 历史 run 只存了年化汇总，没有月度值。
    """
    from app.domains.market import storage

    if not symbols:
        return pd.Series(dtype="float64")
    panel = storage.load_panel(sorted(set(symbols)), start, end,
                               fields=["close", "adj_factor"])
    if not panel or "close" not in panel:
        return pd.Series(dtype="float64")
    px = (panel["close"] * panel["adj_factor"]).ffill()
    px = px.loc[:, px.notna().any()]
    if px.empty:
        return pd.Series(dtype="float64")
    first = px.apply(lambda s: s.dropna().iloc[0])
    curve = px.div(first).mean(axis=1)
    # 最后一个月没走完就丢掉：拿一天的价格冒充整月，会让月收益序列最后一期失真。
    # 和 build_factor_returns 用同一个判据（不足上月一半交易日）。
    per_month = curve.groupby(curve.index.to_period("M")).size()
    if len(per_month) >= 2 and per_month.iloc[-1] < per_month.iloc[-2] * 0.5:
        curve = curve[curve.index.to_period("M") < per_month.index[-1]]
    m = curve.resample("ME").last().dropna()
    return m.pct_change().dropna().set_axis(m.index[1:].to_period("M"))


def _regress_core(y: pd.Series, f: pd.DataFrame, *, deduct_rf: bool = True) -> dict | None:
    """对一条收益序列跑四因子回归，返回最小结果集；样本不够返回 None。

    deduct_rf=False 用于"相对同池等权的超额"：两边都含无风险利率，相减已经抵消，
    再减一次会把 α 压低 1.8%。
    """
    joined = pd.concat([y.rename("r"), f], axis=1, join="inner").dropna()
    n = len(joined)
    if n < MIN_MONTHS:
        return None
    rf_m = (1 + RF_ANNUAL) ** (1 / 12) - 1 if deduct_rf else 0.0
    yy = (joined["r"] - rf_m).to_numpy()
    X = np.column_stack([np.ones(n), (joined["mkt"] - rf_m).to_numpy(),
                         joined["smb"].to_numpy(), joined["hml"].to_numpy(),
                         joined["mom"].to_numpy()])
    beta, se, _resid, r2 = _ols_nw(yy, X)
    return {"beta": beta, "se": se, "r2": r2, "n": n, "rf_m": rf_m}
