"""PIT（Point-In-Time）财务数据：只用"当时已经公告"的数字。

最常见的未来函数：用 2023 年报数据去做 2023 年 1 月的选股。
报表 4 月才公告，1 月根本看不到。所以查询必须按 announce_date <= 查询日 过滤。
"""
from __future__ import annotations

from datetime import date

from app.infra.db import get_db


def asof(symbol: str, item: str, asof_date: str | None = None, market: str = "cn") -> dict | None:
    """返回该日期时点上，最近一期"已公告"的指标值。"""
    asof_date = asof_date or date.today().isoformat()
    with get_db() as db:
        row = db.execute(
            """SELECT report_period, announce_date, value FROM fundamentals
               WHERE market=? AND symbol=? AND item=? AND announce_date<=?
               ORDER BY announce_date DESC LIMIT 1""",
            (market, symbol, item, asof_date),
        ).fetchone()
    return dict(row) if row else None


def series(symbol: str, item: str, market: str = "cn") -> list[dict]:
    """按公告日排序的全历史（画趋势用）。"""
    with get_db() as db:
        rows = db.execute(
            """SELECT report_period, announce_date, value FROM fundamentals
               WHERE market=? AND symbol=? AND item=?
               ORDER BY announce_date""",
            (market, symbol, item),
        ).fetchall()
    return [dict(r) for r in rows]


def upsert(market: str, symbol: str, report_period: str, announce_date: str,
           items: dict[str, float], source: str = "manual") -> int:
    n = 0
    with get_db() as db:
        for item, value in items.items():
            db.execute(
                """INSERT INTO fundamentals(market,symbol,report_period,announce_date,item,value,source,updated_at)
                   VALUES(?,?,?,?,?,?,?,datetime('now'))
                   ON CONFLICT(market,symbol,report_period,announce_date,item)
                   DO UPDATE SET value=excluded.value, source=excluded.source, updated_at=excluded.updated_at""",
                (market, symbol, report_period, announce_date, item, value, source),
            )
            n += 1
    return n


def coverage(market: str = "cn") -> dict:
    with get_db() as db:
        row = db.execute(
            """SELECT COUNT(DISTINCT symbol) AS symbols, COUNT(*) AS rows,
                      MIN(announce_date) AS a, MAX(announce_date) AS b
               FROM fundamentals WHERE market=?""",
            (market,),
        ).fetchone()
        items = db.execute(
            "SELECT DISTINCT item FROM fundamentals WHERE market=? ORDER BY item", (market,)
        ).fetchall()
    d = dict(row) if row else {}
    d["items"] = [i["item"] for i in items]
    d["ready"] = bool(d.get("rows"))
    d["note"] = "尚未导入财务数据；导入后策略可通过 pit.asof 读取，避免用未公告的报表" if not d.get("ready") else ""
    return d
