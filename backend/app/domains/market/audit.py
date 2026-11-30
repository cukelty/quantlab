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
from datetime import datetime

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


def audit_frame(df: pd.DataFrame, symbol: str = "") -> dict:
    """对单只票做体检，返回 {grade, issues, stats}。"""
    issues: list[str] = []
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
    if close.isna().any():
        issues.append(f"收盘价缺失 {int(close.isna().sum())} 条")
    if (close <= 0).any():
        issues.append(f"非正收盘价 {int((close <= 0).sum())} 条")

    vol = pd.to_numeric(df.get("volume"), errors="coerce")
    if vol is not None and len(vol):
        zero_ratio = float((vol.fillna(0) <= 0).mean())
        stats["zero_vol_pct"] = round(100 * zero_ratio, 2)
        if zero_ratio > ZERO_VOL_PCT:
            issues.append(f"零成交占比 {zero_ratio:.1%} > {ZERO_VOL_PCT:.0%}（长期停牌或数据缺失）")

    # OHLC 内部一致性
    o = pd.to_numeric(df.get("open"), errors="coerce")
    h = pd.to_numeric(df.get("high"), errors="coerce")
    lo = pd.to_numeric(df.get("low"), errors="coerce")
    if all(x is not None for x in (o, h, lo)):
        bad = ((h + 1e-6 < lo) | (o > h + 1e-6) | (o < lo - 1e-6)).sum()
        if bad:
            issues.append(f"OHLC 不自洽 {int(bad)} 条（high<low 或 open 越界）")

    # 单日收益异常：必须看**复权后**的收益。
    # 原始收盘里的 -67% 往往只是 1:3 转增，复权因子已经把它抹平了；
    # 真正要报的是"复权之后还跳"的那种 —— 那才是数据错。
    adj = pd.to_numeric(df.get("adj_factor"), errors="coerce")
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
        issues.append(f"复权后单日涨跌仍超 {MAX_DAILY_MOVE:.0%} 共 {int(extreme.sum())} 次（数据本身有问题）")
    if raw_extreme and not extreme.any():
        logger.info("%s 原始收盘有 %d 次断崖，已由复权因子解释（转增/送股）", symbol, raw_extreme)

    if have_adj and len(adj) > 1:
        ratio = (adj / adj.shift(1)).replace([np.inf, -np.inf], np.nan)
        jump = int(((ratio > ADJ_JUMP) | (ratio < 1 / ADJ_JUMP)).sum())
        stats["adj_jumps"] = jump
        if jump:
            issues.append(f"复权因子跳变 {jump} 次（> {ADJ_JUMP}x）")

    # 缺口
    gaps = df.index.to_series().diff().dt.days
    big_gaps = gaps[gaps > GAP_DAYS]
    stats["gaps"] = int(len(big_gaps))
    if len(big_gaps):
        longest = int(big_gaps.max())
        issues.append(f"行情缺口 {len(big_gaps)} 段（最长 {longest} 天）")
        if longest >= 120:
            issues[-1] += "，可能已中断上市/长期停牌"

    grade = "ok"
    severe = ("无数据", "样本过少", "收盘价缺失", "非正收盘价", "OHLC 不自洽", "复权后单日涨跌")
    if any(any(s in i for s in severe) for i in issues):
        grade = "broken"
    elif issues:
        grade = "warn"
    return {"grade": grade, "issues": issues, "stats": stats}


def audit_symbol(symbol: str) -> dict:
    df = storage.read_symbol("cn", "1d", symbol)
    out = audit_frame(df, symbol)
    out["symbol"] = symbol
    with get_db() as db:
        db.execute(
            "UPDATE datasets SET quality=?, issues=? WHERE market='cn' AND freq='1d' AND symbol=?",
            (out["grade"], json.dumps(out["issues"], ensure_ascii=False), symbol),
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


def gate(symbols: list[str]) -> tuple[list[str], list[str], list[dict]]:
    """回测前的门禁：broken 拦掉，warn 放行但带回说明。

    返回 (allowed, blocked, warnings)
    """
    if not symbols:
        return [], [], []
    placeholders = ",".join("?" for _ in symbols)
    with get_db() as db:
        rows = db.execute(
            f"""SELECT symbol, quality, issues FROM datasets
                WHERE market='cn' AND freq='1d' AND symbol IN ({placeholders})""",
            symbols,
        ).fetchall()
    grade = {r["symbol"]: (r["quality"] or "ok") for r in rows}
    issues = {r["symbol"]: json.loads(r["issues"] or "[]") for r in rows}

    allowed, blocked, warnings = [], [], []
    for s in symbols:
        g = grade.get(s, "ok")          # 没体检过的按 ok 放行（老库不强制）
        if g == "broken":
            blocked.append(s)
        else:
            allowed.append(s)
            if g == "warn":
                warnings.append({"symbol": s, "issues": issues.get(s, [])})
    return allowed, blocked, warnings
