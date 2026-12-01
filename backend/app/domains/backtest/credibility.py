"""结论可信度评级。

问题：DSR、PBO、benchmark_coverage、data_bias、fill_quality、retention 这些证据
散落在四五个卡片里，人不会自己综合。结果是"看着数字做决定"，而数字里最容易被忽略的
恰恰是那些"让结论变弱"的项。

这里把它们合成一个 A/B/C，并列出每一条的判定理由。评级不改变任何回测结果，
只回答一句话：**这个结论，现在能拿去做决策吗？**
"""
from __future__ import annotations

GRADE_ORDER = {"A": 0, "B": 1, "C": 2}


def _check(ok: bool, level: str, text: str) -> dict:
    return {"ok": bool(ok), "level": level, "text": text}


def credibility(metrics: dict | None, result: dict | None = None,
                extra: dict | None = None) -> dict:
    """metrics: 回测指标；result: 完整结果（有 engine_rules / data_bias / holdout 时更准）。"""
    metrics = metrics or {}
    result = result or {}
    checks: list[dict] = []

    # ---- 样本长度 ----
    periods = int(metrics.get("periods") or 0)
    checks.append(_check(periods >= 500, "high" if periods >= 250 else "mid",
                         f"样本 {periods} 个交易日" + ("" if periods >= 250 else "（少于一年，结论不稳）")))

    # ---- 数据完整性 ----
    bias = result.get("data_bias") or {}
    missing = int(bias.get("missing") or 0)
    blocked = int((bias.get("quality") or {}).get("blocked_n") or 0)
    delisted_gap = int(bias.get("delisted_after_start") or 0)
    n_syms = len(result.get("symbols") or []) or int(metrics.get("trade_count") or 0) or 1
    gap = missing + blocked
    # 排除几只不算硬伤，排除一大片才是：比例超过 5% 才降级为硬伤
    checks.append(_check(gap == 0, "high" if gap / max(n_syms, 1) > 0.05 else "mid",
                         "数据完整" if gap == 0 else
                         f"缺 {missing} 只、体检排除 {blocked} 只（占池子 {gap / max(n_syms, 1):.1%}，结果偏乐观）"))
    if delisted_gap:
        checks.append(_check(False, "high",
                             f"{delisted_gap} 只在区间内退市的标的没有行情（幸存者偏差）"))

    # ---- 基准 ----
    cov = metrics.get("benchmark_coverage")
    if cov is not None:
        checks.append(_check(float(cov) >= 0.95, "high" if float(cov) < 0.9 else "mid",
                             f"基准覆盖 {float(cov):.0%} 的交易日"))
    mode = metrics.get("benchmark_mode") or result.get("benchmark") or ""
    if mode:                                  # 不知道基准是什么就不判，别凭空扣分
        checks.append(_check(str(mode).startswith("index:"),
                             "low" if str(mode).startswith("index:") else "high",
                             "基准是真指数" if str(mode).startswith("index:") else
                             f"基准是自建等权（{mode}），不能说跑赢大盘"))

    # ---- 同口径超额：这才是 alpha 的判据 ----
    # 等权组合去比市值加权指数，2019–2026 天然多出约 12pp/年（实测 docs/12）。
    # 那个"超额"跟能力无关，唯一有意义的问题是：跑不跑得赢"同池等权买了不动"。
    ex_ew = metrics.get("excess_cagr_vs_ew")
    if ex_ew is not None:
        v = float(ex_ew)
        checks.append(_check(v > 0, "high",
                             f"对同池等权基准超额 {v:+.2%}"
                             + ("（同口径下的真实 alpha）" if v > 0
                                else "（跑不赢同池等权买了不动，换手只在付费用）")))

    # ---- 撮合口径 ----
    er = result.get("engine_rules") or {}
    if er:
        checks.append(_check(bool(er.get("limit_up_down")), "high" if not er.get("limit_up_down") else "low",
                             "逐日撮合，含涨跌停/整手/停牌" if er.get("limit_up_down")
                             else "向量引擎，未模拟涨跌停/整手/停牌"))

    # ---- 成交可行性 ----
    fq = metrics.get("fill_quality") or {}
    if fq.get("sell_attempts"):
        blocked_pct = max(float(fq.get("sell_blocked_pct") or 0), float(fq.get("buy_blocked_pct") or 0))
        checks.append(_check(blocked_pct < 5, "mid",
                             f"买卖被停牌/涨跌停挡掉 {blocked_pct:.2f}%"))

    # ---- 多重检验（扫描/滚动验证才有的）----
    sig = (extra or {}).get("significance") or {}
    if sig.get("dsr") is not None:
        checks.append(_check(float(sig["dsr"]) >= 0.95, "high",
                             f"DSR {float(sig['dsr']):.3f}（试了 {sig.get('n_trials')} 次）"
                             + ("：显著" if float(sig["dsr"]) >= 0.95 else "：不够显著")))
    pbo = ((extra or {}).get("pbo") or {}).get("pbo")
    if pbo is not None:
        checks.append(_check(float(pbo) <= 0.3, "high", f"PBO {float(pbo):.2f}"
                             + ("：选参有延续性" if float(pbo) <= 0.3 else "：选参多半在拟合噪声")))
    retention = (extra or {}).get("retention")
    if retention is not None:
        checks.append(_check(float(retention) >= 0.5, "high",
                             f"样本外保留率 {float(retention):.2f}"))

    # ---- holdout 干净度 ----
    hold = result.get("holdout") or {}
    if hold.get("contaminated"):
        checks.append(_check(False, "mid",
                             f"区间包含留出集（{hold.get('start')} 起 {hold.get('days')} 个交易日），"
                             f"这段之后不再干净"))

    # ---- 汇总 ----
    fails = [c for c in checks if not c["ok"]]
    hard = [c for c in fails if c["level"] == "high"]
    grade = "A" if not fails else ("B" if not hard else "C")
    score = round(100 * (len(checks) - len(fails)) / max(len(checks), 1))
    headline = {
        "A": "可以拿去决策：口径、数据、方法都过关",
        "B": "能看，但要打折：有几项口径不完备",
        "C": "别当结论：存在会让结果偏乐观的硬伤",
    }[grade]
    return {"grade": grade, "score": score, "headline": headline,
            "checks": checks,
            "blockers": [c["text"] for c in hard]}
