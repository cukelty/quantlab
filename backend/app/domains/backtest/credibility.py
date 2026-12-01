"""结论可信度评级。

问题：DSR、PBO、benchmark_coverage、data_bias、fill_quality、retention 这些证据
散落在四五个卡片里，人不会自己综合。结果是"看着数字做决定"，而数字里最容易被忽略的
恰恰是那些"让结论变弱"的项。

这里把它们合成一个 A/B/C，并列出每一条的判定理由。评级不改变任何回测结果，
只回答一句话：**这个结论，现在能拿去做决策吗？**
"""
from __future__ import annotations

GRADE_ORDER = {"A": 0, "B": 1, "C": 2}


def _check(ok: bool, level: str, text: str, info: bool = False) -> dict:
    """info=True：只提示，不参与评级。用于"偏差已知且已量化、不影响结论方向"的项。"""
    return {"ok": bool(ok), "level": level, "text": text, "info": info}


def credibility(metrics: dict | None, result: dict | None = None,
                extra: dict | None = None) -> dict:
    """metrics: 回测指标；result: 完整结果（有 engine_rules / data_bias / holdout 时更准）。"""
    metrics = metrics or {}
    result = result or {}
    checks: list[dict] = []
    # 指数模式走另一套判据：没有选股、没有撮合、没有"同池等权"。
    # 拿个股那套检查项硬套，会让评级替一件根本没发生的事背书。
    is_index = (metrics.get("engine") == "index") or (result.get("engine") == "index")

    # ---- 样本长度 ----
    periods = int(metrics.get("periods") or 0)
    checks.append(_check(periods >= 500, "high" if periods >= 250 else "mid",
                         f"样本 {periods} 个交易日" + ("" if periods >= 250 else "（少于一年，结论不稳）")))

    # ---- 数据完整性 ----
    if is_index:
        # 指数没有"池子里缺了几只"的问题，只有"这条序列断没断"
        checks.append(_check(True, "low", f"指数日线 {periods} 个交易日，单条序列，无成分股口径问题"))
    else:
        bias = result.get("data_bias") or {}
        missing = int(bias.get("missing") or 0)
        blocked = int((bias.get("quality") or {}).get("blocked_n") or 0)
        delisted_gap = int(bias.get("delisted_after_start") or 0)
        n_syms = (len(result.get("symbols") or [])
                  or int(bias.get("universe_n") or 0)
                  or int(metrics.get("trade_count") or 0) or 1)
        gap = missing + blocked
        # 排除几只不算硬伤，排除一大片才是：比例超过 5% 才降级为硬伤
        checks.append(_check(gap == 0, "high" if gap / max(n_syms, 1) > 0.05 else "mid",
                             "数据完整" if gap == 0 else
                             f"缺 {missing} 只、体检排除 {blocked} 只（占池子 {gap / max(n_syms, 1):.1%}，结果偏乐观）"))
        if delisted_gap:
            checks.append(_check(False, "high",
                                 f"{delisted_gap} 只在区间内退市的标的没有行情（幸存者偏差）"))

    # ---- 基准 ----
    if is_index:
        checks.append(_check(True, "low",
                             "基准 = 同一指数的买入持有，不存在市值加权/等权的口径差"))
    else:
        cov = metrics.get("benchmark_coverage")
        if cov is not None:
            checks.append(_check(float(cov) >= 0.95, "high" if float(cov) < 0.9 else "mid",
                                 f"基准覆盖 {float(cov):.0%} 的交易日"))
        mode = metrics.get("benchmark_mode") or result.get("benchmark") or ""
        if mode:                              # 不知道基准是什么就不判，别凭空扣分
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
    if is_index:
        # 指数模式不撮合。留着"逐日撮合、含涨跌停"那句，等于给一件没发生的事背书。
        checks.append(_check(False, "mid",
                             "指数净值模拟：按目标仓位×指数日收益，不含撮合/流动性约束"
                             "（指数本身没有涨跌停、停牌、整手这些概念）"))
    elif er:
        checks.append(_check(bool(er.get("limit_up_down")), "high" if not er.get("limit_up_down") else "low",
                             "逐日撮合，含涨跌停/整手/停牌" if er.get("limit_up_down")
                             else "向量引擎，未模拟涨跌停/整手/停牌"))

    # ---- 价格口径：分红 ----
    if is_index and metrics.get("price_index_only"):
        cur = metrics.get("currency") or "CNY"
        checks.append(_check(False, "mid",
                             f"价格指数，不含分红；全收益口径下策略年化会更高"
                             f"（{cur}计价"
                             + ("，另不含人民币汇率变动" if cur == "USD" else "") + "）"))

    # ---- 分红口径：策略含分红 vs 基准不含 ----
    # 这是最容易被漏掉的一条：+10% 超额里可能有 3pp 只是"股票分了红、指数没算"。
    bd = result.get("benchmark_dividend") or {}
    if bd.get("yield"):
        if is_index:
            checks.append(_check(
                True, "low",
                f"策略与基准同为价格指数（{bd['index']}，股息率 {float(bd['yield']):.2%}），"
                f"两边都不含分红，超额口径一致；但绝对收益比全收益口径低这么多"))
        else:
            f = float(bd["yield"])
            raw, adj = bd.get("excess_raw"), bd.get("excess_adj")
            if raw is not None and adj is not None:
                checks.append(_check(
                    False, "low",
                    f"策略含分红、基准（{bd['index']}）不含：超额 {raw:+.2%} 里约 {f:.2%} 是股息率差，"
                    f"扣掉后 {adj:+.2%}", info=True))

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

    # ---- 收益归因 ----
    # 这是唯一一条"看穿超额来源"的检查：β 能解释的部分不是本事。
    # α 的 t 值不到 2 就说明这点超额连方向都说不准，评级必须降下来。
    attr = result.get("attribution") or {}
    if attr.get("applicable"):
        t_alpha = abs(float(attr.get("alpha_t") or 0.0))
        r2 = float(attr.get("r2") or 0.0)
        if attr.get("verdict") == "无超额可归因":
            checks.append(_check(True, "low",
                                 "与同池等权基准打平，没有需要解释的超额", info=True))
        elif t_alpha >= 2.0 and r2 >= 0.45:
            checks.append(_check(True, "low",
                                 f"超额可归因：α {attr.get('alpha_annual', 0) * 100:+.1f}%/年，"
                                 f"t={t_alpha:.2f}，四因子解释不掉这部分"))
        elif t_alpha >= 2.0:
            # t 值够但模型几乎没解释力：这是"归因模型不适用"，不是"发现了 alpha"。
            # 择时/仓位大幅变化的策略，常数 β 会把"波动被削掉"记进 α。
            # 之前这里只看 t，把 state_switch_mom 的 α=37%、R²=0.39 直接打了勾。
            checks.append(_check(False, "mid",
                                 f"α 显著（{attr.get('alpha_annual', 0) * 100:+.1f}%/年，t={t_alpha:.2f}）"
                                 f"但四因子只解释了 {r2 * 100:.0f}% 的波动："
                                 f"仓位变化大的策略，常数 β 会把降波动记成 α，这个数不能当 alpha 用"))
        else:
            checks.append(_check(False, "mid",
                                 f"α 不显著（{attr.get('alpha_annual', 0) * 100:+.1f}%/年，t={t_alpha:.2f}）："
                                 f"{attr.get('months', 0)} 个月样本分不清这点超额是本事还是运气"))
    elif attr.get("reason"):
        checks.append(_check(True, "low", f"未做收益归因：{attr['reason']}", info=True))

    # ---- 汇总 ----
    fails = [c for c in checks if not c["ok"] and not c.get("info")]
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
