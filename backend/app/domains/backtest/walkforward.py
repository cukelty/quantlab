"""样本内外切分与 walk-forward（滚动前推）验证。

为什么必须做这件事：
在整段历史上挑一组"最优参数"，本质是用未来信息选参数。
walk-forward 的做法是——只用训练段选参数，把参数冻结后到紧随其后的测试段去跑，
再把所有测试段拼成一条"样本外净值"。这条曲线才是策略真实可预期的表现上限。

实现上刻意复用同一个回测引擎：策略信号只算一次（全区间），
按窗口切片喂给引擎重跑，保证"信号生成"和"撮合估值"两套逻辑各只有一处实现。
"""
from __future__ import annotations


import pandas as pd

from app.domains.backtest.engine import run_backtest
from app.domains.backtest.rules import CostConfig


def build_windows(start: str, end: str, n_splits: int = 4,
                  train_months: int = 24, test_months: int = 6) -> list[dict]:
    """滚动窗口：训练段固定长度，测试段紧随其后；每次向前滚动一个测试段。"""
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    windows = []
    cursor = s
    for _ in range(n_splits):
        train_start = cursor
        train_end = train_start + pd.DateOffset(months=train_months) - pd.Timedelta(days=1)
        test_start = train_end + pd.Timedelta(days=1)
        test_end = test_start + pd.DateOffset(months=test_months) - pd.Timedelta(days=1)
        if test_end > e:
            break
        windows.append({
            "train_start": train_start.strftime("%Y-%m-%d"),
            "train_end": train_end.strftime("%Y-%m-%d"),
            "test_start": test_start.strftime("%Y-%m-%d"),
            "test_end": test_end.strftime("%Y-%m-%d"),
        })
        cursor = cursor + pd.DateOffset(months=test_months)
    if not windows:
        raise ValueError("区间太短，切不出任何 walk-forward 窗口；请拉长区间或减少训练月数")
    return windows


def _slice(weights: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    idx = weights.index
    mask = (idx >= pd.Timestamp(start)) & (idx <= pd.Timestamp(end))
    return weights.loc[mask]


def _slice_panel(panel: dict[str, pd.DataFrame], start: str, end: str) -> dict[str, pd.DataFrame]:
    """引擎的交易日历直接取自面板索引，所以必须先把面板截到窗口内。"""
    a, b = pd.Timestamp(start), pd.Timestamp(end)
    out = {}
    for k, df in panel.items():
        out[k] = df.loc[(df.index >= a) & (df.index <= b)]
    return out


def _run_segment(panel, symbols, weights, start, end, cfg, benchmark, meta, bench_index=None):
    seg_panel = _slice_panel(panel, start, end)
    if len(seg_panel["open"].index) < 2:
        raise ValueError(f"窗口 {start}~{end} 无足够数据")
    return run_backtest(seg_panel, symbols, weights=weights, cfg=cfg,
                        start=start, end=end, meta=meta, benchmark=benchmark,
                        benchmark_index_close=bench_index,
                        params={}, strategy=None)


def walk_forward(panel: dict[str, pd.DataFrame], symbols: list[str],
                 weights_by_combo: dict[str, pd.DataFrame], windows: list[dict],
                 cfg: CostConfig, benchmark: str = "ew_bh",
                 objective: str = "sharpe", bench_index=None) -> dict:
    """weights_by_combo: 参数组合标签 -> 全区间权重矩阵（只算一次信号）。"""
    rows = []
    oos_daily: list[pd.Series] = []

    for w in windows:
        # ---- 训练段：每个参数组合跑一遍，按 objective 选最优 ----
        train_scores = {}
        for label, wts in weights_by_combo.items():
            seg = _slice(wts, w["train_start"], w["train_end"])
            if seg.empty:
                continue
            r = _run_segment(panel, symbols, seg, w["train_start"], w["train_end"],
                             cfg, benchmark, {"phase": "train"}, bench_index)
            val = r.metrics.get(objective)
            if val is None or not pd.notna(val):
                continue
            train_scores[label] = {"label": label, "score": float(val), "metrics": r.metrics}

        if not train_scores:
            continue
        best = max(train_scores.values(), key=lambda x: x["score"])

        # ---- 测试段：用训练段选出的参数，冻结后跑 ----
        seg = _slice(weights_by_combo[best["label"]], w["test_start"], w["test_end"])
        if seg.empty:
            continue
        r = _run_segment(panel, symbols, seg, w["test_start"], w["test_end"],
                         cfg, benchmark, {"phase": "test"}, bench_index)
        eq = pd.Series([t["equity"] for t in r.timeline],
                       index=pd.to_datetime([t["date"] for t in r.timeline]))
        if len(eq) > 1:
            oos_daily.append(eq.pct_change().dropna())

        # 全部组合也在样本外估一遍：只有这样才能知道"训练最优"在样本外排第几
        test_scores: dict[str, float | None] = {}
        if len(weights_by_combo) <= 12:
            for label, wts in weights_by_combo.items():
                seg_o = _slice(wts, w["test_start"], w["test_end"])
                if seg_o.empty:
                    continue
                ro = _run_segment(panel, symbols, seg_o, w["test_start"], w["test_end"],
                                  cfg, benchmark, {"phase": "test", "label": label}, bench_index)
                test_scores[label] = ro.metrics.get("sharpe")

        rows.append({
            **w,
            "best_label": best["label"],
            "test_scores": test_scores or None,
            "train_score": round(best["score"], 4),
            "train_return": best["metrics"].get("annual_return"),
            "test_return": r.metrics.get("annual_return"),
            "test_sharpe": r.metrics.get("sharpe"),
            "test_maxdd": r.metrics.get("max_drawdown"),
            # 指标字典里的键是 annual_turnover；写成 turnover 会永远是 None，
            # 前端"样本外换手"那一格因此长期空白。
            "test_turnover": r.metrics.get("annual_turnover"),
            "degradation": round(
                (r.metrics.get("sharpe") or 0) - best["score"], 3) if objective == "sharpe" else None,
        })

    if not rows:
        raise ValueError("所有窗口都没有可行结果，请检查数据区间与参数网格")

    # ---- 拼接样本外净值 ----
    curve = []
    if oos_daily:
        allret = pd.concat(oos_daily).sort_index()
        allret = allret[~allret.index.duplicated(keep="last")]
        nav = (1 + allret).cumprod() * cfg.initial_cash
        curve = [{"date": d.strftime("%Y-%m-%d"), "equity": round(float(v), 2)}
                 for d, v in nav.items()]

    test_sharpes = [r["test_sharpe"] for r in rows if r["test_sharpe"] is not None]
    train_scores_l = [r["train_score"] for r in rows]
    oos_total = (curve[-1]["equity"] / cfg.initial_cash - 1) if curve else 0.0
    oos_years = max(len(curve) / 252.0, 1e-9) if curve else 1.0
    oos_ann = (1 + oos_total) ** (1 / oos_years) - 1 if curve else 0.0

    from app.domains.backtest.significance import pbo_from_folds

    pbo = pbo_from_folds(rows)

    avg_train = sum(train_scores_l) / len(train_scores_l)
    avg_test = sum(test_sharpes) / len(test_sharpes) if test_sharpes else 0.0

    return {
        "windows": rows,
        "oos_curve": curve,
        "summary": {
            "n_windows": len(rows),
            "oos_total_return": round(oos_total, 4),
            "oos_annual_return": round(oos_ann, 4),
            "avg_train_score": round(avg_train, 3),
            "avg_test_sharpe": round(avg_test, 3),
            # <0.5 说明训练段的优势大部分是拟合出来的，实盘要打折看
            "retention": round(avg_test / avg_train, 3) if avg_train > 0 else None,
            "positive_windows": sum(1 for r in rows if (r["test_return"] or 0) > 0),
            "objective": objective,
            # 过拟合概率：训练段选出的参数在样本外排到后 50% 的窗口占比
            "pbo": pbo,
        },
    }


def split_holdout(panel, symbols, weights, start, end, cfg, benchmark="ew_bh",
                  split_ratio: float = 0.7, bench_index=None) -> dict:
    """最简单的样本内外：前 70% 训练、后 30% 测试，同一组参数。"""
    idx = panel["open"].index
    if len(idx) < 100:
        raise ValueError("区间不足 100 个交易日")
    cut = idx[int(len(idx) * split_ratio)]
    cut_s = cut.strftime("%Y-%m-%d")
    is_res = _run_segment(panel, symbols, weights.loc[weights.index < cut],
                          start, cut_s, cfg, benchmark, {"phase": "in"}, bench_index)
    oos_res = _run_segment(panel, symbols, weights.loc[weights.index >= cut],
                           cut_s, end, cfg, benchmark, {"phase": "out"}, bench_index)
    return {
        "split_date": cut.strftime("%Y-%m-%d"),
        "in_sample": is_res.metrics,
        "out_of_sample": oos_res.metrics,
        "retention": round((oos_res.metrics.get("sharpe") or 0) /
                           (is_res.metrics.get("sharpe") or 1), 3),
        "verdict": _verdict(is_res.metrics, oos_res.metrics),
    }


def _verdict(ins: dict, oos: dict) -> str:
    si = ins.get("sharpe") or 0
    so = oos.get("sharpe") or 0
    if si <= 0:
        return "样本内本身不成立，无需讨论样本外"
    ratio = so / si
    if ratio >= 0.7:
        return "样本外保持较好，参数不算过拟合"
    if ratio >= 0.3:
        return "样本外明显衰减，存在过拟合嫌疑"
    return "样本外基本失效，参数高度依赖历史"
