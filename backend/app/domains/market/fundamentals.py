"""PIT 财务数据（point-in-time）。

为什么不是"直接拉一张财务表"：财报是有**公布日期**的。
2023 年年报的数字，2024 年 4 月才被市场看到，在此之前任何人都不该用它选股。
把年报数字按报告期对齐到 2023-12-31 用，等于用未来信息做交易 ——
回测收益会好看得不像话，而且完全不真实。

本模块用东财「业绩报表」（`stock_yjbb_em`，按报告期一次返回全市场，
自带「最新公告日期」）作为数据源：
- 每行落成 (symbol, report_period, announce_date, item, value)
- **读取时不认 announce_date**，统一按法定披露截止日作为可见起点（见 `_known_dates`）：
  该字段在历史季度上系统性错位，用它会把信号推迟一年以上，也不利于跨模块口径统一。

代价与取舍：
- 免费源只给得到摘要级指标（EPS/ROE/增速/毛利率等），拿不到三张表明细；
- 按截止日"看到"数据最多晚 4 个月（保守方向，不可能前视）。
"""
from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd

from app.domains.market import names
from app.infra.db import get_db

logger = logging.getLogger(__name__)

MARKET = "cn"
SOURCE = "eastmoney.yjbb"

# akshare 列名 -> 统一 item 名。只收数值型，文本字段（行业）不入库
ITEMS: dict[str, str] = {
    "eps": "每股收益",
    "revenue": "营业总收入-营业总收入",
    "revenue_yoy": "营业总收入-同比增长",
    "profit": "净利润-净利润",
    "profit_yoy": "净利润-同比增长",
    "bps": "每股净资产",
    "roe": "净资产收益率",
    "ocf_ps": "每股经营现金流量",
    "gross_margin": "销售毛利率",
}

ITEM_LABELS = {
    "eps": "每股收益（元）",
    "revenue": "营业总收入",
    "revenue_yoy": "营收同比（%）",
    "profit": "净利润",
    "profit_yoy": "净利润同比（%）",
    "bps": "每股净资产（元）",
    "roe": "净资产收益率（%）",
    "ocf_ps": "每股经营现金流（元）",
    "gross_margin": "销售毛利率（%）",
}


def quarter_ends(start_year: int, end_year: int) -> list[str]:
    """生成报告期列表：0331 / 0630 / 0930 / 1231。"""
    out = []
    for y in range(int(start_year), int(end_year) + 1):
        for md in ("0331", "0630", "0930", "1231"):
            out.append(f"{y}{md}")
    return out


def _fetch(period: str) -> pd.DataFrame:
    import akshare as ak

    return ak.stock_yjbb_em(date=period)


def sync_period(period: str) -> dict:
    """拉一个报告期并落库。返回 {period, rows, symbols, announce_min/max}。"""
    df = _fetch(period)
    if df is None or df.empty:
        return {"period": period, "rows": 0, "symbols": 0}

    df = df.copy()
    df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
    ann = pd.to_datetime(df["最新公告日期"], errors="coerce")
    now = datetime.now().isoformat(timespec="seconds")

    records: list[tuple] = []
    for item, col in ITEMS.items():
        if col not in df.columns:
            continue
        vals = pd.to_numeric(df[col], errors="coerce")
        for sym, a, v in zip(df["股票代码"], ann, vals):
            if pd.isna(a) or pd.isna(v):
                continue
            records.append((MARKET, sym, period, a.strftime("%Y-%m-%d"), item, float(v), SOURCE, now))

    if not records:
        return {"period": period, "rows": 0, "symbols": 0}

    with get_db() as db:
        db.executemany(
            """INSERT INTO fundamentals(market,symbol,report_period,announce_date,item,value,source,updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(market,symbol,report_period,announce_date,item)
               DO UPDATE SET value=excluded.value, source=excluded.source, updated_at=excluded.updated_at""",
            records,
        )
    # 顺手把「股票简称 + 公告日」存成名称历史：ST 判定要用，且必须是 PIT 的
    if "股票简称" in df.columns:
        name_records = [
            (sym, a.strftime("%Y-%m-%d"), str(nm))
            for sym, a, nm in zip(df["股票代码"], ann, df["股票简称"])
            if pd.notna(a) and isinstance(nm, str) and nm
        ]
        names.upsert_names(name_records)

    valid_ann = ann.dropna()
    return {
        "period": period,
        "rows": len(records),
        "symbols": int(df["股票代码"].nunique()),
        "announce_min": valid_ann.min().strftime("%Y-%m-%d") if len(valid_ann) else None,
        "announce_max": valid_ann.max().strftime("%Y-%m-%d") if len(valid_ann) else None,
    }


def sync_range(start_year: int = 2019, end_year: int | None = None, progress=None) -> list[dict]:
    end_year = int(end_year or datetime.now().year)
    periods = quarter_ends(start_year, end_year)
    out = []
    for i, p in enumerate(periods):
        try:
            r = sync_period(p)
        except Exception as exc:  # noqa: BLE001
            logger.warning("财务数据 %s 拉取失败：%s", p, str(exc)[:120])
            r = {"period": p, "error": str(exc)[:160]}
        out.append(r)
        if progress:
            progress((i + 1) / len(periods) * 100, f"{p} 完成（{r.get('rows', 0)} 条）")
    return out


def status() -> dict:
    with get_db() as db:
        row = db.execute(
            """SELECT COUNT(*) n, COUNT(DISTINCT symbol) syms, COUNT(DISTINCT report_period) periods,
                      MIN(report_period) p0, MAX(report_period) p1,
                      MIN(announce_date) a0, MAX(announce_date) a1
               FROM fundamentals WHERE market=?""", (MARKET,)).fetchone()
        per_item = db.execute(
            "SELECT item, COUNT(*) n FROM fundamentals WHERE market=? GROUP BY item", (MARKET,)).fetchall()
    return {
        "rows": int(row["n"] or 0),
        "symbols": int(row["syms"] or 0),
        "periods": int(row["periods"] or 0),
        "period_start": row["p0"],
        "period_end": row["p1"],
        "announce_start": row["a0"],
        "announce_end": row["a1"],
        "items": {r["item"]: int(r["n"]) for r in per_item},
        "item_labels": ITEM_LABELS,
        "source": SOURCE,
        # 口径写进接口：回测与归因都用法定截止日，不用表里的 announce_date
        "pit_rule": "按法定披露截止日可见（Q1 04-30 / H1 08-31 / Q3 10-31 / 年报次年 04-30）",
    }


def _known_dates(report_period: pd.Series, announce: pd.Series) -> pd.Series:
    """报告期 -> 法定披露截止日（"市场一定已经看到"的那天）。

    刻意**不用** announce_date：本库的它有两类脏值——
    1) 整体晚一年（实测 600519 2019Q1 的 EPS 记到 2020-04-28，那是 2019 年报的日子）；
    2) 等于同步日期（最新一期的 announce_date 全是同步当天）。
    直接用它当可见起点，财务信号会被推迟 12~16 个月，而且与归因面板
    （factor.fundamentals 用截止日）口径不一致：同一信号两条链路两个数。

    规则（A 股法定披露截止日）：
      Q1 → 当年 04-30；半年报 → 当年 08-31；Q3 → 当年 10-31；年报 → 次年 04-30。
    真实公告日一定不晚于截止日，所以按截止日"看到"数据不会前视，
    代价是最多晚 4 个月（保守方向）。
    """
    rp = pd.to_datetime(report_period, format="%Y%m%d", errors="coerce")
    year = rp.dt.year
    month = rp.dt.month
    ys = year.astype("Int64").astype(str)
    known = pd.Series(pd.NaT, index=rp.index, dtype="datetime64[ns]")
    known = known.where(~(month == 3), pd.to_datetime(ys + "-04-30", errors="coerce"))
    known = known.where(~(month == 6), pd.to_datetime(ys + "-08-31", errors="coerce"))
    known = known.where(~(month == 9), pd.to_datetime(ys + "-10-31", errors="coerce"))
    # 年报：截止日是次年 4 月 30
    known = known.where(~(month == 12),
                        pd.to_datetime((year + 1).astype("Int64").astype(str) + "-04-30", errors="coerce"))
    return known


def as_of(item: str, symbols: list[str], dates: pd.DatetimeIndex) -> pd.DataFrame:
    """PIT 面板：每个交易日看到的是"那一天已公布"的最新一期数值。

    没有公布记录的格子留 NaN，不做任何插补 —— 让策略自己决定怎么处理"没数据"，
    而不是由数据层偷偷填一个看起来合理的数字。
    """
    if not symbols:
        return pd.DataFrame(index=dates, columns=[])
    placeholders = ",".join("?" for _ in symbols)
    with get_db() as db:
        rows = db.execute(
            f"""SELECT symbol, report_period, announce_date, value FROM fundamentals
                WHERE market=? AND item=? AND symbol IN ({placeholders})
                ORDER BY announce_date""",
            [MARKET, item, *symbols],
        ).fetchall()
    if not rows:
        return pd.DataFrame(index=dates, columns=symbols, dtype="float64")

    raw = pd.DataFrame([dict(r) for r in rows])
    raw["known_date"] = _known_dates(raw["report_period"], raw["announce_date"])
    raw = raw.dropna(subset=["known_date"])
    wide = raw.pivot_table(index="known_date", columns="symbol",
                           values="value", aggfunc="last").sort_index()

    idx = dates.union(wide.index).sort_values()
    wide = wide.reindex(idx).ffill().reindex(dates)
    return wide.reindex(columns=symbols)


def attach(panel: dict[str, pd.DataFrame], items: list[str], symbols: list[str]) -> dict[str, pd.DataFrame]:
    """把 PIT 财务面板塞进 strategy 的 data 字典，键名 `fund_<item>`。

    只传策略显式声明的字段（meta.json 的 `fundamentals`），
    没人用的字段不查库 —— 300 只 × 8 年 × 9 个指标没必要全搬。

    **掩码**：财务数据必须遮到"这只股票当天有行情"为止。
    源数据会给新股回填早年报表（实测 600930 于 2025 年上市，但 2020 年就有
    报告期记录），不遮的话策略会在 2020 年就把它选进组合 —— 一只还不存在的
    股票。这也是前缀不变性 DIFF 的真实来源：窗口一长，多出来的新股就会
    挤掉老票的排名。
    """
    if not items:
        return panel
    dates = panel["open"].index
    live = panel["open"].notna()
    out = dict(panel)
    for item in items:
        if item not in ITEMS:
            logger.warning("未知财务字段 %s，已跳过", item)
            continue
        fund = as_of(item, symbols, dates)
        # 只保留"当天有行情"的格子；停牌/未上市/已退市一律 NaN
        out[f"fund_{item}"] = fund.where(live.reindex(columns=fund.columns, fill_value=False))
    return out
