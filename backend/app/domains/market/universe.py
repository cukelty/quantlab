"""标的池的时点（PIT）视图：解决幸存者偏差。

问题：如果只用"今天还活着的成分股"回测过去，等于提前剔除了后来退市/被调出的股票，
收益会被系统性高估——这是最容易被忽视、也最致命的一类回测错误。

做法：
- `universe_members` 存 (universe, symbol, start_date, end_date)，end_date 为空表示仍在池内
- 查询走 `members_asof(universe, date)`，历史成分缺数据时**明确降级并标记**，
  而不是假装自己是对的
- 免费数据源只给"当前成分"，历史成分需自行导入（见 import_members）
"""
from __future__ import annotations

from datetime import date

from app.infra.db import get_db


def members_asof(universe: str, asof: str | None = None) -> dict:
    """返回时点成分。`pit=False` 表示该池没有历史成分数据，退化为当前成分。"""
    asof = asof or date.today().isoformat()

    with get_db() as db:
        rows = db.execute(
            """SELECT symbol FROM universe_members
               WHERE universe=? AND start_date<=?
                 AND (end_date IS NULL OR end_date>=?)
               ORDER BY symbol""",
            (universe, asof, asof),
        ).fetchall()
        if rows:
            return {"universe": universe, "asof": asof, "pit": True,
                    "symbols": [r["symbol"] for r in rows]}

        # 降级：用当前注册表（含已退市标记的也纳入，只要在区间内还有行情）
        rows = db.execute(
            """SELECT symbol, delisted_date FROM symbols WHERE market='cn'
               ORDER BY symbol"""
        ).fetchall()

    symbols = []
    for r in rows:
        end = r["delisted_date"]
        if end and end < asof:
            continue
        symbols.append(r["symbol"])
    return {"universe": universe, "asof": asof, "pit": False,
            "symbols": symbols,
            "note": "该池无历史成分数据，已退化为当前成分，回测存在幸存者偏差"}


def import_members(universe: str, rows: list[dict]) -> dict:
    """导入历史成分。rows: [{"symbol": "600519", "start_date": "2019-01-01", "end_date": null}]"""
    n = 0
    with get_db() as db:
        for r in rows:
            if not r.get("symbol") or not r.get("start_date"):
                continue
            db.execute(
                """INSERT INTO universe_members(universe,symbol,start_date,end_date)
                   VALUES(?,?,?,?)
                   ON CONFLICT(universe,symbol,start_date) DO UPDATE SET end_date=excluded.end_date""",
                (universe, r["symbol"], r["start_date"], r.get("end_date")),
            )
            n += 1
    return {"universe": universe, "imported": n}


def coverage(universe: str) -> dict:
    """这个池的 PIT 覆盖度：有几个标的、区间多长、覆盖多少交易日区间。"""
    with get_db() as db:
        row = db.execute(
            """SELECT COUNT(DISTINCT symbol) AS n,
                      MIN(start_date) AS a, MAX(COALESCE(end_date,'2099-12-31')) AS b
               FROM universe_members WHERE universe=?""",
            (universe,),
        ).fetchone()
        delisted = db.execute(
            "SELECT COUNT(*) AS n FROM symbols WHERE delisted_date IS NOT NULL"
        ).fetchone()
    return {
        "universe": universe,
        "has_pit": bool(row and row["n"]),
        "members": int(row["n"]) if row else 0,
        "range": [row["a"], row["b"]] if row and row["n"] else None,
        "delisted_registered": int(delisted["n"]) if delisted else 0,
    }


def mark_delisted(symbols: list[dict]) -> dict:
    """登记退市：symbols: [{"symbol":"000001","delisted_date":"2021-05-06"}]"""
    n = 0
    with get_db() as db:
        for s in symbols:
            if not s.get("symbol") or not s.get("delisted_date"):
                continue
            db.execute(
                "UPDATE symbols SET delisted_date=?, is_active=0 WHERE market='cn' AND symbol=?",
                (s["delisted_date"], s["symbol"]),
            )
            n += 1
    return {"updated": n}
