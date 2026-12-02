"""库级多重检验：把"我一共试了多少次"这件事算清楚。

单个回测结果里的 DSR 只惩罚"这一次扫描里的组合"；但整个策略库已经跑了 200+ 次，
拿"最好看的那一条"去讲结论，等于在 200 次抽奖里挑中奖号码念一遍。
这里提供三件东西：

1. 试验计数 N：从 runs 表统计"参与过结论竞争"的成功回测；
2. 逐条的 p 值（单边，H0: 夏普 ≤ 0，正态近似）与 Bonferroni / BH 校正后的命中数；
3. 零假设下"N 次试验的期望最大夏普"，给报告一个"随机也能到多少"的锚。

口径写在返回值里，别让读者猜。
"""
from __future__ import annotations

import json
import math
from statistics import NormalDist

from app.infra.db import get_db

_N = NormalDist()
PRIMARY_UNIVERSES = ("index:000300", "index:000905", "hs300", "zz500")


def _parse(raw: str | None) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def primary_runs() -> list[dict]:
    """参与"策略是否有效"结论竞争的 run。

    只算：成功 + 标准池 + 非近似引擎。demo 池与大池混合、vector 近似跑、
    失败/中断的记录都不参与 —— 它们不是同一把尺子。
    """
    ph = ",".join("?" * len(PRIMARY_UNIVERSES))
    with get_db() as db:
        rows = db.execute(
            f"""SELECT id,strategy_id,universe,start_date,end_date,metrics,result_path
                FROM runs WHERE status='success' AND universe IN ({ph})""",
            list(PRIMARY_UNIVERSES),
        ).fetchall()
    out = []
    for r in rows:
        m = _parse(r["metrics"])
        if (m.get("engine") or "loop") == "vector":
            continue
        out.append({"run_id": r["id"], "strategy_id": r["strategy_id"],
                    "universe": r["universe"], "start": r["start_date"], "end": r["end_date"],
                    "metrics": m})
    return out


def p_value_one_sided(sharpe: float | None, periods: int | None) -> float | None:
    """H0: 真实夏普 ≤ 0。t = SR_daily × √T，正态近似（样本 >100 日足够）。"""
    if sharpe is None or periods is None or periods < 30:
        return None
    t = (float(sharpe) / math.sqrt(252.0)) * math.sqrt(float(periods))
    return 1.0 - _N.cdf(t)


def benjamini_hochberg(pvals: list[float], alpha: float = 0.05) -> dict:
    """BH 步进上升：返回命中条数与被拒阈值。"""
    if not pvals:
        return {"significant": 0, "threshold": None, "q_values": []}
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    thresh = None
    k_max = 0
    for rank, idx in enumerate(order, start=1):
        crit = alpha * rank / m
        if pvals[idx] <= crit:
            k_max, thresh = rank, crit
    q = [None] * m
    running = 1.0
    for rank in range(m, 0, -1):
        idx = order[rank - 1]
        running = min(running, pvals[idx] * m / rank)
        q[idx] = running
    return {"significant": k_max, "threshold": thresh, "q_values": [round(x, 6) for x in q]}


def expected_max_sharpe(sr_std: float, n_trials: int) -> float:
    """N 次独立试验、夏普估计量标准差为 sr_std 时，期望的最大夏普（同年化口径）。"""
    from app.domains.backtest.significance import expected_max_sharpe as _ems

    return _ems(sr_std, n_trials)


def library_summary(alpha: float = 0.05) -> dict:
    runs = primary_runs()
    rows = []
    for r in runs:
        m = r["metrics"]
        p = p_value_one_sided(m.get("sharpe"), m.get("periods"))
        if p is None:
            continue
        rows.append({**r, "p_value": p})
    pvals = [r["p_value"] for r in rows]
    sharpe_std = None
    sharpes = [float(r["metrics"].get("sharpe")) for r in rows if r["metrics"].get("sharpe") is not None]
    if len(sharpes) > 2:
        mean = sum(sharpes) / len(sharpes)
        sharpe_std = (sum((s - mean) ** 2 for s in sharpes) / (len(sharpes) - 1)) ** 0.5
    bh = benjamini_hochberg(pvals, alpha)
    hits = sorted(rows, key=lambda r: r["p_value"])
    return {
        "n_trials": len(pvals),
        "alpha": alpha,
        "bonferroni_threshold": round(alpha / len(pvals), 8) if pvals else None,
        "bonferroni_hits": sum(1 for p in pvals if p <= alpha / len(pvals)) if pvals else 0,
        "bh": bh,
        "raw_hits_p05": sum(1 for p in pvals if p <= alpha),
        "sharpe_std": round(sharpe_std, 4) if sharpe_std else None,
        "expected_max_sharpe_null": (round(expected_max_sharpe(sharpe_std, len(pvals)), 3)
                                    if sharpe_std and pvals else None),
        "top": [{"run_id": r["run_id"], "strategy_id": r["strategy_id"],
                 "universe": r["universe"], "sharpe": r["metrics"].get("sharpe"),
                 "annual_return": r["metrics"].get("annual_return"),
                 "p_value": round(r["p_value"], 5)} for r in hits[:10]],
        "basis": ("只统计 标准池(hs300/zz500) + success + 非 vector 引擎 的 run；"
                  "p 值为单边正态近似（H0: 夏普≤0）；未做持有期重叠修正"),
    }


def holdout_status() -> dict:
    """留出集花费情况：跑过多少条、纯留出集多少条、跨边界多少条。"""
    from app.core.config import settings

    h = settings.holdout_start
    with get_db() as db:
        rows = db.execute(
            "SELECT id,start_date,end_date,strategy_id,universe,status FROM runs WHERE status='success'"
        ).fetchall()
    pure, crossing = [], []
    for r in rows:
        if not r["end_date"] or str(r["end_date"]) < h:
            continue
        if str(r["start_date"]) >= h:
            pure.append(dict(r))
        else:
            crossing.append(dict(r))
    return {
        "holdout_start": h,
        "pure_holdout_runs": len(pure),
        "crossing_runs": len(crossing),
        "spent": bool(pure or crossing),
        "note": ("留出集已经被用于研究：只要跑过，它就不再是干净的样本外。"
                 "结论里必须标注“holdout 已花费”，或者另划一段真正没碰过的数据。"
                 if (pure or crossing) else "留出集尚未被使用"),
        "examples": [r["id"] for r in pure[:5]],
    }
