"""标的清单与成分股同步：把"一个 30 只的演示池"变成"能用的股票域"。

三件事，各自独立、可单独重跑：
1. `sync_symbols`   —— 全市场 A 股代码/名称入库（约 5500 只）
2. `sync_delisted`  —— 沪/深终止上市名单入库，标记 delisted_date
3. `snapshot_index` —— 把指数当前成分拍一张快照写进 universe_members

第 3 点是关键：免费源**只给当前成分**，没有历史成分。所以 PIT 只能靠"每次拍一张，
按时间累积"——今天拍一次，明天拍一次，一年后你就有了一年的真实成分变迁。
这比"假装有历史成分"诚实得多，也是这个平台对幸存者偏差的处理方式：
能拿到的就精确记录，拿不到的就明确留空并告诉你。
"""
from __future__ import annotations

import logging
from datetime import date

from app.infra.db import get_db

logger = logging.getLogger("quantlab.universe")


def _norm_code(raw: str) -> str:
    return str(raw).strip().zfill(6)


def sync_symbols() -> dict:
    """拉全市场 A 股清单（约 5500 只），upsert 进 symbols 表。"""
    import akshare as ak

    df = ak.stock_info_a_code_name()
    rows = [(_norm_code(r["code"]), str(r["name"]).replace(" ", "")) for _, r in df.iterrows()]

    from app.domains.market.providers import board_of

    with get_db() as db:
        for code, name in rows:
            ex, board = board_of(code)
            db.execute(
                """INSERT INTO symbols(market,symbol,name,exchange,board,is_active,updated_at)
                   VALUES('cn',?,?,?,?,1,datetime('now'))
                   ON CONFLICT(market,symbol) DO UPDATE SET name=excluded.name,
                     exchange=excluded.exchange, board=excluded.board,
                     is_active=1, updated_at=excluded.updated_at""",
                (code, name, ex, board),
            )
        total = db.execute("SELECT COUNT(*) AS n FROM symbols WHERE market='cn'").fetchone()["n"]
    logger.info("标的清单同步完成：%d 只", total)
    return {"synced": len(rows), "total_in_table": int(total)}


def sync_delisted() -> dict:
    """沪/深终止上市名单 -> symbols.delisted_date，避免回测里"只有活下来的股票"。"""
    import akshare as ak

    items: list[tuple[str, str, str]] = []
    errors = []

    try:
        sh = ak.stock_info_sh_delist()
        for _, r in sh.iterrows():
            code = _norm_code(r.get("公司代码"))
            d = str(r.get("暂停上市日期") or "")[:10]
            if code and d:
                items.append((code, str(r.get("公司简称") or code), d))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"沪市退市名单: {exc}")

    try:
        sz = ak.stock_info_sz_delist(symbol="终止上市公司")
        for _, r in sz.iterrows():
            code = _norm_code(r.get("证券代码"))
            d = str(r.get("终止上市日期") or "")[:10]
            if code and d:
                items.append((code, str(r.get("证券简称") or code), d))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"深市退市名单: {exc}")

    with get_db() as db:
        for code, name, d in items:
            ex, board = __import__("app.domains.market.providers", fromlist=["board_of"]).board_of(code)
            db.execute(
                """INSERT INTO symbols(market,symbol,name,exchange,board,delisted_date,is_active,updated_at)
                   VALUES('cn',?,?,?,?,?,0,datetime('now'))
                   ON CONFLICT(market,symbol) DO UPDATE SET delisted_date=excluded.delisted_date,
                     is_active=0, updated_at=excluded.updated_at""",
                (code, name, ex, board, d),
            )
        n = db.execute("SELECT COUNT(*) AS n FROM symbols WHERE delisted_date IS NOT NULL").fetchone()["n"]

    logger.info("退市登记完成：%d 只", n)
    return {"delisted": len(items), "total_delisted_in_table": int(n), "errors": errors}


def snapshot_index(index_code: str = "000300", label: str | None = None) -> dict:
    """拍一张当前成分快照。多次运行自动形成 PIT 区间。

    规则：
    - 本次仍在池内、但上次已结束的 -> 重新开始（start_date=今天）
    - 本次新进 -> start_date=今天
    - 上次在池内、本次消失 -> end_date=今天（即"今天起不再属于该池"）
    """
    import akshare as ak

    # 池名统一用 index:<code>，避免"同一次快照存成 zz500、查询按 index:000905"这种对不上
    universe = f"index:{index_code}"
    df = ak.index_stock_cons_csindex(symbol=index_code)
    today = date.today().isoformat()
    members = sorted({_norm_code(c) for c in df["成分券代码"]})

    if not members:
        raise ValueError("接口返回的空成分，已中止，避免把整池清空")

    from app.domains.market.providers import board_of

    with get_db() as db:
        existing = db.execute(
            """SELECT symbol, start_date, end_date FROM universe_members
               WHERE universe=? AND (end_date IS NULL OR end_date>=?)""",
            (universe, today),
        ).fetchall()
        active = {r["symbol"]: r for r in existing}

        added, removed, kept = [], [], []
        for s in members:
            if s in active:
                kept.append(s)
                continue
            ex, board = board_of(s)
            db.execute(
                """INSERT INTO universe_members(universe,symbol,start_date,end_date) VALUES(?,?,?,NULL)
                   ON CONFLICT(universe,symbol,start_date) DO UPDATE SET end_date=NULL""",
                (universe, s, today),
            )
            db.execute("UPDATE symbols SET name=COALESCE(name, symbol) WHERE market='cn' AND symbol=?", (s,))
            added.append(s)

        for s in active:
            if s not in members:
                db.execute(
                    """UPDATE universe_members SET end_date=?
                       WHERE universe=? AND symbol=? AND end_date IS NULL""",
                    (today, universe, s),
                )
                removed.append(s)

        count = db.execute(
            "SELECT COUNT(*) AS n FROM universe_members WHERE universe=? AND end_date IS NULL",
            (universe,),
        ).fetchone()["n"]

    logger.info("成分快照 %s：在池 %d，新增 %d，退出 %d", universe, count, len(added), len(removed))
    return {
        "universe": universe, "asof": today, "members": int(count),
        "added": added[:20], "removed": removed[:20],
        "added_count": len(added), "removed_count": len(removed),
        "note": "免费源只有当前成分，历史成分靠每次快照累积；已结束区间的标的会保留在表中",
    }


def symbol_stats() -> dict:
    with get_db() as db:
        row = db.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN delisted_date IS NOT NULL THEN 1 ELSE 0 END) AS delisted,
                      SUM(CASE WHEN is_active=1 THEN 1 ELSE 0 END) AS active
               FROM symbols WHERE market='cn'"""
        ).fetchone()
        with_bars = db.execute("SELECT COUNT(*) AS n FROM datasets").fetchone()["n"]
        uni = db.execute(
            """SELECT universe, COUNT(*) AS members,
                      COUNT(DISTINCT start_date) AS snapshots,
                      MIN(start_date) AS since, MAX(end_date) AS last_exit
               FROM universe_members GROUP BY universe"""
        ).fetchall()
    return {
        "symbols_total": int(row["total"] or 0),
        "symbols_active": int(row["active"] or 0),
        "symbols_delisted": int(row["delisted"] or 0),
        "symbols_with_bars": int(with_bars),
        "universes": [{"universe": u["universe"], "members": int(u["members"]),
                       "snapshots": int(u["snapshots"]), "since": u["since"]} for u in uni],
    }
