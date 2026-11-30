"""行情存储层：Parquet 落地 + DuckDB 查询。

目录约定（Hive 风格，便于将来直接搬对象存储 / 换 ClickHouse）：
    data/bars/market=cn/freq=1d/600519.parquet

为什么不是数据库：日线全市场 20 年约几 GB，Parquet + DuckDB 单机扫全表都是秒级，
零运维、零成本，而且天然支持"一个文件 = 一个标的"的增量更新。
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from app.core.config import settings
from app.infra.db import get_db


def bars_path(market: str, freq: str, symbol: str) -> Path:
    p = settings.bars_dir / f"market={market}" / f"freq={freq}" / f"{symbol}.parquet"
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
    df.to_parquet(path, engine="pyarrow", compression="snappy")

    start = df.index.min().strftime("%Y-%m-%d")
    end = df.index.max().strftime("%Y-%m-%d")
    quality = _quality(df)
    with get_db() as db:
        db.execute(
            """INSERT INTO datasets(market,freq,symbol,start_date,end_date,rows,source,quality,updated_at)
               VALUES(?,?,?,?,?,?,?,?,datetime('now'))
               ON CONFLICT(market,freq,symbol) DO UPDATE SET
                 start_date=excluded.start_date, end_date=excluded.end_date, rows=excluded.rows,
                 source=excluded.source, quality=excluded.quality, updated_at=excluded.updated_at""",
            (market, freq, symbol, start, end, len(df), source, quality),
        )
    return {"symbol": symbol, "rows": int(len(df)), "start": start, "end": end, "quality": quality}


def _quality(df: pd.DataFrame) -> str:
    """轻量质量分级：broken(明显错误) / warn(有缺口) / ok。"""
    if df.empty:
        return "broken"
    if (df["close"] <= 0).any() or (df["high"] < df["low"]).any():
        return "broken"
    idx = pd.bdate_range(df.index.min(), df.index.max())
    missing = 1 - len(df) / max(len(idx), 1)
    if missing > 0.25:
        return "warn"
    pct = df["close"].pct_change().abs()
    if (pct > 0.25).any():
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


def dataset_summary(market: str = "cn", freq: str = "1d") -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM datasets WHERE market=? AND freq=? ORDER BY symbol", (market, freq)
        ).fetchall()
    return [dict(r) for r in rows]


def coverage(market: str = "cn", freq: str = "1d") -> dict:
    rows = dataset_summary(market, freq)
    if not rows:
        return {"symbols": 0, "rows": 0, "start": None, "end": None, "total_mb": 0.0}
    total_rows = sum(r["rows"] for r in rows)
    start = min(r["start_date"] for r in rows if r["start_date"])
    end = max(r["end_date"] for r in rows if r["end_date"])
    size = sum(p.stat().st_size for p in
               (settings.bars_dir / f"market={market}" / f"freq={freq}").glob("*.parquet"))
    return {"symbols": len(rows), "rows": total_rows, "start": start, "end": end,
            "total_mb": round(size / 1024 / 1024, 1)}


def bars_for_chart(symbol: str, start: str, end: str, market: str = "cn", freq: str = "1d") -> list[dict]:
    df = read_symbol(market, freq, symbol)
    if df.empty:
        return []
    df = df.loc[start:end]
    df = df.reset_index()
    df["date"] = df["date"].dt.strftime("%Y-%m-%d")
    return df.to_dict("records")
