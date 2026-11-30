"""名称历史与 ST 判定。

为什么要单独一张表：ST 是**按时间变**的。2019 年不是 ST 的票，2021 年可能戴帽。
拿今天的名字去判 2019 年的涨跌停，等于用未来信息交易 —— 和 PIT 财务是同一类错误，
只不过错在规则层而不是因子层。

数据来源：业绩报表里的「股票简称」+「最新公告日期」。

**重要限制（实测过，不是猜的）**：东财业绩报表的「股票简称」返回的是**抓取当时**的名字，
不是报告期当时的名字 —— 全库 11,653 个代码里「同一个代码不同期不同名」的记录数是 **0**。
真实的 A 股不可能七年零改名。所以这张表只能当"当前简称快照"，不能当名称历史用；
拿它反推 2019 年的 ST 状态，就是在规则层偷看未来（600581 八一钢铁的表里写着 2020 年起
*ST，但它 2022 年整年的日振幅都在 ±10%，根本不可能在 5% 限幅下交易）。

因此 `st_mask()` 的口径是：**名称先验 + 当日价格否决**。
只有当天整根 K 线都落在 ±5.2% 以内、且名称说它是 ST 时，才按 5% 处理。
一旦当天振幅超过 5.2%，说明那个交易日的限幅一定不是 5%，直接否决名称先验。
要彻底解决，需要真正的简称变更历史（交易所/巨潮公告），或用价格限幅反推 ——
后者已原型验证：单日推 ±5% 误报太多（茅台 2020 年会被推成 ST），不可用。
"""
from __future__ import annotations

import logging

import pandas as pd

from app.infra.db import get_db

logger = logging.getLogger(__name__)

MARKET = "cn"

# 数据源能不能提供"当期"名字。yjbb 的实际行为是"当前名字"，这里显式标出来，
# 免得以后有人看到 symbol_names 就以为它是 PIT 名称历史。
SOURCE_IS_PIT = False

# 主板 ST 涨跌幅 5%；创业板/科创板注册制后 ST 仍是 20%，北交所 30%
ST_LIMIT_PCT = 0.05


def is_st_name(name: str | None) -> bool:
    if not name:
        return False
    n = str(name).upper().replace(" ", "")
    return "ST" in n or "退" in n


def upsert_names(records: list[tuple[str, str, str]]) -> int:
    """records: [(symbol, as_of, name)]"""
    if not records:
        return 0
    with get_db() as db:
        db.executemany(
            """INSERT INTO symbol_names(market,symbol,as_of,name,source)
               VALUES(?,?,?,?,?)
               ON CONFLICT(market,symbol,as_of) DO UPDATE SET name=excluded.name,
                 source=excluded.source""",
            [(MARKET, s, a, n, "eastmoney.yjbb") for s, a, n in records],
        )
    return len(records)


def name_frame(dates: pd.DatetimeIndex, symbols: list[str]) -> pd.DataFrame:
    """名称面板（PIT）：每个交易日看到的是"那天已公告"的最新简称。

    没有任何名称记录的标的，退回 symbols 表里的当前名称 —— 这是 bootstrap，
    不是 PIT，但比"什么都不判"要好；覆盖率会在审计接口里单独报出来。
    """
    if not symbols:
        return pd.DataFrame(index=dates, columns=[])

    placeholders = ",".join("?" for _ in symbols)
    with get_db() as db:
        rows = db.execute(
            f"""SELECT symbol, as_of, name FROM symbol_names
                WHERE market=? AND symbol IN ({placeholders}) ORDER BY as_of""",
            [MARKET, *symbols],
        ).fetchall()
        cur = db.execute(
            f"""SELECT symbol, name FROM symbols
                WHERE market=? AND symbol IN ({placeholders})""",
            [MARKET, *symbols],
        ).fetchall()

    base = {r["symbol"]: r["name"] for r in cur}
    if not rows:
        return pd.DataFrame({s: base.get(s) for s in symbols}, index=dates)

    raw = pd.DataFrame([dict(r) for r in rows])
    raw["as_of"] = pd.to_datetime(raw["as_of"])
    wide = raw.pivot_table(index="as_of", columns="symbol", values="name", aggfunc="last").sort_index()

    # 只向前 ffill：第一条记录之前是"不知道"，不是"和第一条一样"。
    # 拿最早一条往前回填，会让 2019 年初也当成 ST（历史上并非如此），属于反向污染。
    idx = dates.union(wide.index).sort_values()
    wide = wide.reindex(idx).ffill().reindex(dates)
    wide = wide.reindex(columns=symbols)
    for s in symbols:                                  # 完全没记录的用当前名称兜底
        if wide[s].isna().all() and base.get(s):
            wide[s] = base[s]
    return wide


def st_mask(dates: pd.DatetimeIndex, symbols: list[str]) -> pd.DataFrame:
    """ST 面板（bool）。只对主板有意义 —— 创业板/科创板 ST 仍是 20%。

    调用方（引擎）必须再叠加"当日振幅在 ±5.2% 内"这条否决条件，见文件头说明。
    """
    names = name_frame(dates, symbols)
    if names.empty:
        return pd.DataFrame(False, index=dates, columns=symbols)
    return names.apply(lambda col: col.map(is_st_name)).astype(bool)


def coverage() -> dict:
    """名称历史的覆盖情况，给审计用。"""
    with get_db() as db:
        row = db.execute(
            """SELECT COUNT(*) n, COUNT(DISTINCT symbol) syms, MIN(as_of) a0, MAX(as_of) a1
               FROM symbol_names WHERE market=?""", (MARKET,)).fetchone()
        total = db.execute("SELECT COUNT(*) n FROM symbols WHERE market=?", (MARKET,)).fetchone()
        st_now = db.execute(
            """SELECT COUNT(*) n FROM symbol_names
               WHERE market=? AND (name LIKE '%ST%' OR name LIKE '%退%')""", (MARKET,)).fetchone()
    return {
        "rows": int(row["n"] or 0),
        "symbols": int(row["syms"] or 0),
        "registered": int(total["n"] or 0),
        "as_of_start": row["a0"],
        "as_of_end": row["a1"],
        "st_rows": int(st_now["n"] or 0),
    }
