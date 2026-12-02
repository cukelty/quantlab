"""行情存储层：Parquet 落地 + DuckDB 查询。

目录约定（Hive 风格，便于将来直接搬对象存储 / 换 ClickHouse）：
    data/bars/market=cn/freq=1d/600519.parquet

为什么不是数据库：日线全市场 20 年约几 GB，Parquet + DuckDB 单机扫全表都是秒级，
零运维、零成本，而且天然支持"一个文件 = 一个标的"的增量更新。
"""
from __future__ import annotations

import json

import hashlib
from pathlib import Path

import re

import duckdb
import pandas as pd

from app.core.config import settings
from app.infra.db import get_db

# 这三个值会拼进文件路径，必须是白名单而不是"转义"。
# 之前 /api/market/bars?symbol=../../../../outside/evil 可以读到 bars 目录外的 parquet。
MARKET_RE = re.compile(r"^[a-z]{2,8}$")
FREQ_RE = re.compile(r"^[a-z0-9]{1,6}$")
SYMBOL_RE = re.compile(r"^[0-9A-Za-z.\-]{1,16}$")


def _check_component(kind: str, value: str, pattern: re.Pattern) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"非法的 {kind}: {value!r}")
    return value


def bars_path(market: str, freq: str, symbol: str) -> Path:
    _check_component("market", market, MARKET_RE)
    _check_component("freq", freq, FREQ_RE)
    _check_component("symbol", symbol, SYMBOL_RE)
    root = settings.bars_dir.resolve()
    p = root / f"market={market}" / f"freq={freq}" / f"{symbol}.parquet"
    # 双保险：即使白名单出现漏洞，解析后的路径也必须还在 bars 目录里。
    if not p.resolve().is_relative_to(root):
        raise ValueError(f"非法的数据路径: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def glob_pattern(market: str, freq: str) -> str:
    return str(settings.bars_dir / f"market={market}" / f"freq={freq}" / "*.parquet")


def upsert_bars(market: str, freq: str, symbol: str, df: pd.DataFrame, source: str) -> dict:
    """幂等写入：已有数据按日期合并去重，重跑不会重复。"""
    path = bars_path(market, freq, symbol)
    if path.exists():
        old = pd.read_parquet(path)
        old.index = pd.to_datetime(old.index)
        df = pd.concat([old[~old.index.isin(df.index)], df]).sort_index()
    df.index.name = "date"
    df = df.copy()
    df["symbol"] = symbol          # 冗余存一列，DuckDB 查询与跨市场合表都要用
    # 原子写：进程被 kill（补数时手动中断很常见）也不能留下半截 parquet，
    # 否则下次读这个文件直接 "Parquet magic bytes not found"，看起来像数据坏了。
    tmp = path.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, engine="pyarrow", compression="snappy")
    tmp.replace(path)

    start = df.index.min().strftime("%Y-%m-%d")
    end = df.index.max().strftime("%Y-%m-%d")
    # 落库时就用体检的同一套口径打分（以前这里另有一套 _quality，
    # 两套口径会打架：重拉一次就把体检的结论覆盖掉，issues 还留着旧的）。
    from app.domains.market import audit as audit_mod

    graded = audit_mod.audit_frame(df, symbol)
    quality = graded["grade"]
    issues = json.dumps(graded["issues"], ensure_ascii=False)
    spans = json.dumps(graded.get("spans") or [], ensure_ascii=False)
    with get_db() as db:
        db.execute(
            """INSERT INTO datasets(market,freq,symbol,start_date,end_date,rows,source,quality,issues,issue_spans,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,datetime('now'))
               ON CONFLICT(market,freq,symbol) DO UPDATE SET
                 start_date=excluded.start_date, end_date=excluded.end_date, rows=excluded.rows,
                 source=excluded.source, quality=excluded.quality, issues=excluded.issues,
                 issue_spans=excluded.issue_spans, updated_at=excluded.updated_at""",
            (market, freq, symbol, start, end, len(df), source, quality, issues, spans),
        )
    return {"symbol": symbol, "rows": int(len(df)), "start": start, "end": end,
            "quality": quality, "issues": graded["issues"]}


def _quality(df: pd.DataFrame) -> str:      # 已被 audit.audit_frame 取代，保留给外部调用
    """轻量质量分级：broken(明显错误) / warn(有缺口) / ok。

    两个坑这里都避开了：
    - 用真实交易日历判断缺口，不用 bdate_range（A 股有春节/国庆长假）
    - 用复权价判断异动，否则除权日 30% 的跳空会被误判成异常
    """
    if df.empty:
        return "broken"
    if (df["close"] <= 0).any() or (df["high"] < df["low"]).any():
        return "broken"

    from app.domains.market.calendar import ensure_calendar

    start = df.index.min().strftime("%Y-%m-%d")
    end = df.index.max().strftime("%Y-%m-%d")
    cal = ensure_calendar(start, end)
    cal = cal[(cal >= df.index.min()) & (cal <= df.index.max())]
    if len(cal) > 0:
        missing = 1 - len(df.index.intersection(cal)) / len(cal)
        if missing > 0.1:
            return "warn"

    adj_close = df["close"] * df.get("adj_factor", 1.0)
    if (adj_close.pct_change().abs() > 0.30).any():
        return "warn"
    return "ok"


def read_symbol(market: str, freq: str, symbol: str) -> pd.DataFrame:
    path = bars_path(market, freq, symbol)
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_parquet(path)
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def load_panel(
    symbols: list[str], start: str, end: str, fields: list[str] | None = None,
    market: str = "cn", freq: str = "1d",
) -> dict[str, pd.DataFrame]:
    """一次查多个标的，返回字段 -> 宽表（index=date, columns=symbol）。"""
    fields = fields or ["open", "high", "low", "close", "volume", "amount", "adj_factor"]
    pattern = glob_pattern(market, freq)
    if not Path(settings.bars_dir / f"market={market}" / f"freq={freq}").exists():
        return {}
    cols = ", ".join(f'"{f}"' for f in fields)
    placeholders = ", ".join("?" for _ in symbols)
    q = f"""
        SELECT CAST(date AS DATE) AS date, symbol, {cols}
        FROM read_parquet('{pattern}')
        WHERE symbol IN ({placeholders})
          AND CAST(date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
        ORDER BY date
    """
    con = duckdb.connect()
    try:
        df = con.execute(q, [*symbols, start, end]).df()
    except duckdb.IOException:
        return {}
    finally:
        con.close()
    if df.empty:
        return {}
    out: dict[str, pd.DataFrame] = {}
    for f in fields:
        if f in ("symbol", "date"):
            continue
        out[f] = df.pivot(index="date", columns="symbol", values=f)
        out[f].index = pd.to_datetime(out[f].index)
    # 复权价（分析用）：close_adj = close * adj_factor
    if "close" in out and "adj_factor" in out:
        out["close_adj"] = out["close"] * out["adj_factor"]
    return out


def data_fingerprint(market: str = "cn", freq: str = "1d") -> str:
    """行情内容指纹。

    与"标的数|行数|区间"这种元数据哈希不同，聚合校验和对**内容**敏感：
    修正一条错价、补一次复权因子、替换数据源，指纹都会变。
    这样 run_id 才不会错误命中共用旧结果的缓存。
    """
    d = settings.bars_dir / f"market={market}" / f"freq={freq}"
    if not d.exists() or not any(d.glob("*.parquet")):
        return "empty"
    pattern = str(d / "*.parquet")
    q = f"""
        SELECT symbol,
               COUNT(*) AS n,
               MIN(CAST(date AS DATE)) AS a,
               MAX(CAST(date AS DATE)) AS b,
               ROUND(SUM(close), 4) AS sc,
               ROUND(SUM(volume), 2) AS sv,
               ROUND(SUM(adj_factor), 6) AS sf
        FROM read_parquet('{pattern}')
        GROUP BY symbol ORDER BY symbol
    """
    con = duckdb.connect()
    try:
        rows = con.execute(q).fetchall()
    except Exception:  # noqa: BLE001
        # 兜底：某些文件可能缺 date 列（历史遗留/外部导入），
        # 此时退化为"文件元信息哈希"——不如内容哈希精确，但绝不阻断回测。
        con.close()
        meta = sorted((f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in d.glob("*.parquet"))
        return hashlib.sha1(repr(meta).encode()).hexdigest()[:16]
    finally:
        try:
            con.close()
        except Exception:  # noqa: BLE001
            pass
    return hashlib.sha1(repr(rows).encode()).hexdigest()[:16]


def dataset_summary(market: str = "cn", freq: str = "1d") -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM datasets WHERE market=? AND freq=? ORDER BY symbol", (market, freq)
        ).fetchall()
    return [dict(r) for r in rows]


def coverage(market: str = "cn", freq: str = "1d") -> dict:
    rows = dataset_summary(market, freq)
    with get_db() as db:
        reg = db.execute(
            "SELECT COUNT(*) n, SUM(CASE WHEN COALESCE(is_active,1)=0 THEN 1 ELSE 0 END) d "
            "FROM symbols WHERE market=?", (market,)).fetchone()
        reg_n = int(reg["n"] or 0)
        delisted_n = int(reg["d"] or 0)
    if not rows:
        return {"symbols": 0, "rows": 0, "start": None, "end": None, "total_mb": 0.0,
                "registered": reg_n, "delisted_registered": delisted_n,
                "delisted_with_bars": 0}
    total_rows = sum(r["rows"] for r in rows)
    start = min(r["start_date"] for r in rows if r["start_date"])
    end = max(r["end_date"] for r in rows if r["end_date"])
    size = sum(p.stat().st_size for p in
               (settings.bars_dir / f"market={market}" / f"freq={freq}").glob("*.parquet"))
    have = {r["symbol"] for r in rows}
    with get_db() as db:
        dsyms = {r["symbol"] for r in db.execute(
            "SELECT symbol FROM symbols WHERE market=? AND COALESCE(is_active,1)=0", (market,))}
    return {"symbols": len(rows), "rows": total_rows, "start": start, "end": end,
            "total_mb": round(size / 1024 / 1024, 1),
            "registered": reg_n, "delisted_registered": delisted_n,
            # 退市股有行情的只数：>0 才说明数据层真的做过幸存者偏差的处理
            "delisted_with_bars": len(dsyms & have),
            "coverage_pct": round(100 * len(rows) / reg_n, 1) if reg_n else None}


def bars_for_chart(symbol: str, start: str, end: str, market: str = "cn", freq: str = "1d") -> list[dict]:
    df = read_symbol(market, freq, symbol)
    if df.empty:
        return []
    df = df.loc[start:end]
    df = df.reset_index()
    df["date"] = df["date"].dt.strftime("%Y-%m-%d")
    return df.to_dict("records")
