"""行情数据体检（数据质量门禁）。

为什么需要它：回测最怕的不是"没数据"，而是"数据看起来有、其实是错的"。
一根 -30% 的日线可能是真实跌停、也可能是一次没复权的除权、或者抓取时被腰斩的文件。
两者对回测的后果完全不同，但界面上长得一模一样。

所以这里做的是：对每只票做一组确定性检查，给出 ok / warn / broken 三级，
把问题写在 `datasets.issues` 里；回测加载数据时按等级处理 ——
broken 直接拦下（并说清是哪个标的、什么问题），warn 放行但写进结果。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime

import numpy as np
import pandas as pd

from app.domains.market import storage
from app.infra.db import get_db

logger = logging.getLogger(__name__)

MIN_ROWS = 60                 # 少于 60 根别用来回测
MAX_DAILY_MOVE = 0.45         # 单日涨跌超过 45% 只可能是数据问题（科创板最大 20% + 除权）
GAP_DAYS = 15                 # 相邻两根 K 线间隔超过 15 个自然日 → 记一次缺口
ZERO_VOL_PCT = 0.05           # 零成交占比超过 5% 报警
ADJ_JUMP = 3.0                # 复权因子单日变化超过 3 倍 → 可疑


def _span(spans: list[dict], kind: str, start, end, severity: str, note: str) -> None:
    """把一个问题记成"发生在哪段时间"。gate 靠它判断问题是否落在回测窗口内。"""
    spans.append({
        "kind": kind,
        "start": str(start)[:10],
        "end": str(end)[:10],
        "severity": severity,
        "note": note,
    })


def audit_frame(df: pd.DataFrame, symbol: str = "") -> dict:
    """对单只票做体检，返回 {grade, issues, stats, spans}。

    issues 给人看，spans 给机器算：只有能落到日期上的问题，才允许"窗口外就放行"。
    """
    issues: list[str] = []
    spans: list[dict] = []
    if df is None or df.empty:
        return {"grade": "broken", "issues": ["无数据"], "stats": {"rows": 0}}

    df = df.sort_index()
    rows = len(df)
    stats = {"rows": rows, "start": df.index.min().strftime("%Y-%m-%d"),
             "end": df.index.max().strftime("%Y-%m-%d")}

    if rows < MIN_ROWS:
        issues.append(f"样本过少：{rows} 根 < {MIN_ROWS}")

    if df.index.duplicated().any():
        issues.append(f"重复日期 {int(df.index.duplicated().sum())} 条")

    close = pd.to_numeric(df["close"], errors="coerce")
    bad_close = close.isna() | (close <= 0)
    if bad_close.any():
        if close.isna().any():
            issues.append(f"收盘价缺失 {int(close.isna().sum())} 条")
        if (close <= 0).any():
            issues.append(f"非正收盘价 {int((close <= 0).sum())} 条")
        bad_dates = df.index[bad_close]
        _span(spans, "bad_price", bad_dates.min(), bad_dates.max(), "broken",
              f"收盘价缺失/非正 {int(bad_close.sum())} 条")

    vol = pd.to_numeric(df["volume"], errors="coerce") if "volume" in df.columns else None
    if vol is not None and len(vol):
        zero_ratio = float((vol.fillna(0) <= 0).mean())
        stats["zero_vol_pct"] = round(100 * zero_ratio, 2)
        if zero_ratio > ZERO_VOL_PCT:
            issues.append(f"零成交占比 {zero_ratio:.1%} > {ZERO_VOL_PCT:.0%}（长期停牌或数据缺失）")

    # OHLC 内部一致性
    o = pd.to_numeric(df["open"], errors="coerce") if "open" in df.columns else None
    h = pd.to_numeric(df["high"], errors="coerce") if "high" in df.columns else None
    lo = pd.to_numeric(df["low"], errors="coerce") if "low" in df.columns else None
    if all(x is not None for x in (o, h, lo)):
        bad_mask = (h + 1e-6 < lo) | (o > h + 1e-6) | (o < lo - 1e-6)
        bad = int(bad_mask.sum())
        if bad:
            issues.append(f"OHLC 不自洽 {bad} 条（high<low 或 open 越界）")
            bad_dates = df.index[bad_mask.fillna(False)]
            if len(bad_dates):
                _span(spans, "bad_ohlc", bad_dates.min(), bad_dates.max(), "broken",
                      f"OHLC 不自洽 {bad} 条")

    # 单日收益异常：必须看**复权后**的收益。
    # 原始收盘里的 -67% 往往只是 1:3 转增，复权因子已经把它抹平了；
    # 真正要报的是"复权之后还跳"的那种 —— 那才是数据错。
    adj = pd.to_numeric(df["adj_factor"], errors="coerce") if "adj_factor" in df.columns else None
    have_adj = adj is not None and len(adj) == len(close) and adj.notna().all()
    adj_close = close * adj if have_adj else close
    ret = close.pct_change()
    adj_ret = adj_close.pct_change()
    raw_extreme = int((ret.abs() > MAX_DAILY_MOVE).sum())
    extreme = adj_ret.abs() > MAX_DAILY_MOVE
    stats["extreme_moves"] = int(extreme.sum())
    stats["raw_extreme_moves"] = raw_extreme
    stats["corp_actions"] = max(raw_extreme - int(extreme.sum()), 0)
    if extreme.any():
        # 区分"数据错"和"真事件"：长期停牌/重组后的复牌首日，涨跌幅可能远超阈值，
        # 但复权因子没变、成交量是常态的几十倍——那是真实价格，不是脏数据。
        real_moves, resumptions = [], []
        for d in df.index[extreme.fillna(False)]:
            pos = df.index.get_loc(d)
            prev = df.index[pos - 1] if isinstance(pos, int) and pos > 0 else None
            gap_days = (d - prev).days if prev is not None else 0
            ratio = 0.0
            if vol is not None and isinstance(pos, int) and pos > 0:
                hist = pd.to_numeric(vol.iloc[max(0, pos - 60):pos], errors="coerce").dropna()
                base = float(hist.median()) if len(hist) else 0.0
                today = float(vol.iloc[pos] or 0)
                ratio = today / base if base > 0 else 0.0
            listing = pos < 5      # 新股上市前 5 日没有涨跌幅限制，成交量也没有可比基准
            if listing or (gap_days >= 60 and ratio >= 3):
                resumptions.append((d, gap_days if not listing else 0, ratio, listing))
            else:
                real_moves.append(d)
        if real_moves:
            issues.append(f"复权后单日涨跌仍超 {MAX_DAILY_MOVE:.0%} 共 {len(real_moves)} 次（数据本身有问题）")
            for d in real_moves:
                _span(spans, "extreme_move", d, d, "broken",
                      f"复权后单日异动 >{MAX_DAILY_MOVE:.0%}")
        if resumptions:
            issues.append(f"上市/复牌首日异动 {len(resumptions)} 次（无涨跌幅限制或长缺口后放量，按公司事件处理）")
            for d, gap_days, ratio, listing in resumptions:
                note = (f"上市初期无涨跌幅限制，成交量 {ratio:.1f} 倍" if listing
                        else f"停牌 {gap_days} 天后复牌，成交量 {ratio:.1f} 倍")
                _span(spans, "resumption", d, d, "warn", note)
    if raw_extreme and not extreme.any():
        logger.info("%s 原始收盘有 %d 次断崖，已由复权因子解释（转增/送股）", symbol, raw_extreme)

    if have_adj and len(adj) > 1:
        ratio = (adj / adj.shift(1)).replace([np.inf, -np.inf], np.nan)
        jump = int(((ratio > ADJ_JUMP) | (ratio < 1 / ADJ_JUMP)).sum())
        stats["adj_jumps"] = jump
        if jump:
            issues.append(f"复权因子跳变 {jump} 次（> {ADJ_JUMP}x）")
            for d in df.index[(ratio > ADJ_JUMP) | (ratio < 1 / ADJ_JUMP)]:
                _span(spans, "adj_jump", d, d, "warn", f"复权因子跳变 >{ADJ_JUMP}x")

    # 缺口
    gaps = df.index.to_series().diff().dt.days
    big_gaps = gaps[gaps > GAP_DAYS]
    stats["gaps"] = int(len(big_gaps))
    if len(big_gaps):
        longest = int(big_gaps.max())
        issues.append(f"行情缺口 {len(big_gaps)} 段（最长 {longest} 天）")
        for end_date, days in big_gaps.items():
            pos = df.index.get_loc(end_date)
            if isinstance(pos, slice):
                continue
            prev_date = df.index[pos - 1] if pos > 0 else end_date
            _span(spans, "gap", prev_date, end_date, "warn", f"行情缺口 {int(days)} 天")
        if longest >= 120:
            issues[-1] += "，可能已中断上市/长期停牌"

    grade = "ok"
    severe = ("无数据", "样本过少", "收盘价缺失", "非正收盘价", "OHLC 不自洽", "复权后单日涨跌")
    if any(any(s in i for s in severe) for i in issues):
        grade = "broken"
    elif issues:
        grade = "warn"
    return {"grade": grade, "issues": issues, "stats": stats, "spans": spans}


def audit_symbol(symbol: str) -> dict:
    df = storage.read_symbol("cn", "1d", symbol)
    out = audit_frame(df, symbol)
    out["symbol"] = symbol
    with get_db() as db:
        db.execute(
            """UPDATE datasets SET quality=?, issues=?, issue_spans=?
               WHERE market='cn' AND freq='1d' AND symbol=?""",
            (out["grade"], json.dumps(out["issues"], ensure_ascii=False),
             json.dumps(out.get("spans") or [], ensure_ascii=False), symbol),
        )
    return out


def audit_all(symbols: list[str] | None = None, progress=None) -> dict:
    if symbols is None:
        with get_db() as db:
            symbols = [r["symbol"] for r in db.execute(
                "SELECT symbol FROM datasets WHERE market='cn' AND freq='1d' ORDER BY symbol")]
    counts = {"ok": 0, "warn": 0, "broken": 0}
    samples: dict[str, list] = {"warn": [], "broken": []}
    for i, s in enumerate(symbols, start=1):
        try:
            r = audit_symbol(s)
        except Exception as exc:  # noqa: BLE001
            logger.warning("体检 %s 失败：%s", s, str(exc)[:120])
            counts["broken"] += 1
            samples["broken"].append({"symbol": s, "issues": [f"读取失败：{str(exc)[:80]}"]})
            continue
        counts[r["grade"]] += 1
        if r["grade"] in samples and len(samples[r["grade"]]) < 20:
            samples[r["grade"]].append({"symbol": s, "issues": r["issues"]})
        if progress:
            progress(100 * i / max(1, len(symbols)), f"体检 {s}（{i}/{len(symbols)}）")
    return {"checked": len(symbols), "counts": counts, "samples": samples,
            "at": datetime.now().isoformat(timespec="seconds")}


def summary() -> dict:
    """体检结果汇总（给界面用，不重新扫文件）。"""
    with get_db() as db:
        rows = db.execute(
            """SELECT quality, COUNT(*) n, SUM(rows) rows FROM datasets
               WHERE market='cn' AND freq='1d' GROUP BY quality""").fetchall()
        bad = db.execute(
            """SELECT symbol, issues FROM datasets
               WHERE market='cn' AND freq='1d' AND quality IN ('warn','broken')
               ORDER BY CASE quality WHEN 'broken' THEN 0 ELSE 1 END, symbol LIMIT 30""").fetchall()
    counts = {r["quality"] or "unknown": {"n": int(r["n"]), "rows": int(r["rows"] or 0)} for r in rows}
    return {
        "counts": counts,
        "examples": [{"symbol": r["symbol"],
                      "issues": json.loads(r["issues"] or "[]")} for r in bad],
        "rules": {"min_rows": MIN_ROWS, "max_daily_move": MAX_DAILY_MOVE,
                  "gap_days": GAP_DAYS, "zero_vol_pct": ZERO_VOL_PCT, "adj_jump": ADJ_JUMP},
    }


def _window(start: str | None, end: str | None) -> tuple[str, str] | None:
    """门禁窗口 = 引擎真正加载的区间。

    引擎只查 [start, end]（storage.load_panel 的 BETWEEN），没有"预热期"；
    把窗口外的历史也算进来，会拿根本不会进入计算的数据去否决回测。
    """
    if not start or not end:
        return None
    try:
        return date.fromisoformat(start).isoformat(), date.fromisoformat(end).isoformat()
    except ValueError:
        return None


def _overlaps(span: dict, win: tuple[str, str]) -> bool:
    lo, hi = win
    return (span.get("start") or "") <= hi and (span.get("end") or "") >= lo


def gate(symbols: list[str], start: str | None = None,
         end: str | None = None) -> tuple[list[str], list[str], list[dict], list[dict]]:
    """回测前的门禁：broken 拦掉，warn 放行但带回说明。

    关键在 start/end：只有**问题区间与回测窗口 [start, end] 相交**时才拦。
    引擎只加载这段数据，没有预热期，所以窗口外的问题不会进入计算。
    这样 2020 年的一次数据断裂不会否决 2022 年才开始的回测；老记录没有 spans，
    仍然整段拦截——宁可保守，不会因为缺信息而放松。

    返回 (allowed, blocked, warnings, ignored)。
    """
    if not symbols:
        return [], [], [], []
    placeholders = ",".join("?" for _ in symbols)
    with get_db() as db:
        rows = db.execute(
            f"""SELECT symbol, quality, issues, issue_spans FROM datasets
                WHERE market='cn' AND freq='1d' AND symbol IN ({placeholders})""",
            symbols,
        ).fetchall()
    grade = {r["symbol"]: (r["quality"] or "ok") for r in rows}
    issues = {r["symbol"]: json.loads(r["issues"] or "[]") for r in rows}
    spans = {}
    for r in rows:
        try:
            spans[r["symbol"]] = json.loads(r["issue_spans"] or "[]")
        except (TypeError, json.JSONDecodeError):
            spans[r["symbol"]] = []

    win = _window(start, end)
    allowed, blocked, warnings, ignored = [], [], [], []
    for s in symbols:
        g = grade.get(s, "ok")          # 没体检过的按 ok 放行（老库不强制）
        sp = spans.get(s) or []
        if g == "broken":
            if win and sp:
                hits = [x for x in sp if x.get("severity") == "broken" and _overlaps(x, win)]
                if hits:
                    blocked.append(s)
                else:
                    allowed.append(s)
                    ignored.append({"symbol": s, "issues": issues.get(s, [])[:3],
                                    "why": "问题发生在回测窗口之外"})
            else:
                blocked.append(s)
        else:
            allowed.append(s)
            if g == "warn":
                if win and sp and not any(_overlaps(x, win) for x in sp):
                    continue                      # 窗口外的数据缺口，不当成本次回测的告警
                warnings.append({"symbol": s, "issues": issues.get(s, [])})
    return allowed, blocked, warnings, ignored
