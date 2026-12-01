"""因子用的基本面面板：市值与账面市值比（BP）。

## 为什么要自己算市值

免费源给不了历史市值（东财只给"当前"总市值/流通市值，没有时间维度）。
但 `fundamentals` 表里有 `profit`（归母净利润）和 `eps`（基本每股收益）——
两者的分母是同一个股本，所以

    shares = profit / eps

就是当期总股本，不用再拉任何行情接口。实测：

    贵州茅台 2025Q3：646.27亿 / 51.53 = 12.54 亿股，真实总股本 12.56 亿，差 0.15%
    平安银行 2025Q3：383.39亿 / 1.87  = 205.0 亿股，真实约 194 亿，差 5%（优先股口径）

茅台这种单一股本的差 0.15%，银行差 5%——对"分三组"的用途来说，5% 的股本误差
不足以把一只股票从大市值组挪到小市值组，可以接受，但不能当成精确市值报给用户。

## 三条口径

1. **用不复权 close**。bps、eps 都是当期名义值，配后复权价会得到荒谬的 BP。
2. **PIT**：只用"那天已公告"的报表，复用 `market.fundamentals.as_of`。
3. **不插补**。算不出来的格子留 NaN，让分组函数自己丢掉，而不是填一个看起来合理的数。

## 股本为什么可以沿用

`eps <= 0`（亏损）时算不出股本 —— 全市场约 20% 的股票在某个季度是亏的，
如果当期就丢，小市值组会系统性缺一批亏损股（而亏损股恰恰是 size 因子的重要成分）。
股本变化很慢（增发/回购），所以用**最近一次能算出的值**往前沿用，上限 24 个月。
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from app.core.config import settings
from app.domains.market import storage
from app.infra.db import get_db

logger = logging.getLogger("quantlab.factor.fund")

MIN_SHARES = 1e6            # 少于 100 万股一定是算错了（反向拆股/数据脏）
ITEM_KEYS = ("eps", "profit", "bps")
SHARES_CARRY_MONTHS = 24    # 股本沿用上限（月）
PANEL_NAME = "monthly_panel.parquet"


def panel_path() -> Path:
    return settings.data_dir / "factors" / PANEL_NAME


def known_date(report_period: str) -> pd.Timestamp:
    """报告期 -> "最早可能已经知道"的日期 = 法定披露截止日。

    **不用表里的 announce_date**：那张表的公告日在历史季度上是错的。
    东财业绩报表的「最新公告日期」返回的是"这只股票最近一次披露"，
    不是当期披露日 —— 实测 600519 的 report_period=20190331 被记成
    2020-04-28 公告（那是 2019 年报的日子），全库 20 万条晚 12~16 个月。

    用法定截止日是**严格保守**的做法：真实公告日一定不晚于它，
    所以按这个日期看到数据，绝不会前视。代价是最多晚知道 4 个月
    （一季报 4 月 30 才"确定知道"，实际多数公司 4 月中就发了）。
    """
    raw = str(report_period).replace("-", "")   # 库里是 20190331，测试/调用可能给 2019-03-31
    y, md = int(raw[:4]), raw[4:]
    if md == "0331":
        return pd.Timestamp(y, 4, 30)
    if md == "0630":
        return pd.Timestamp(y, 8, 31)
    if md == "0930":
        return pd.Timestamp(y, 10, 31)
    return pd.Timestamp(y + 1, 4, 30)     # 年报：次年 4 月 30


def pit_panel(items: tuple[str, ...], symbols: list[str],
              dates: pd.DatetimeIndex) -> dict[str, pd.DataFrame]:
    """PIT 面板（按法定截止日），返回 item -> 日期 × 股票。"""
    if not symbols:
        return {i: pd.DataFrame(index=dates) for i in items}
    frames = []
    for start in range(0, len(symbols), 400):        # SQLite 变量上限 999
        chunk = symbols[start:start + 400]
        with get_db() as db:
            rows = db.execute(
                f"""SELECT symbol, report_period, item, value FROM fundamentals
                    WHERE market=? AND item IN ({','.join('?' * len(items))})
                      AND symbol IN ({','.join('?' * len(chunk))})""",
                ["cn", *items, *chunk],
            ).fetchall()
        if rows:
            frames.append(pd.DataFrame([dict(r) for r in rows]))
    if not frames:
        return {i: pd.DataFrame(index=dates, columns=symbols, dtype="float64") for i in items}
    raw = pd.concat(frames, ignore_index=True)
    raw["known"] = raw["report_period"].map(known_date)

    out: dict[str, pd.DataFrame] = {}
    for item in items:
        sub = raw[raw["item"] == item].sort_values("known")
        sub = sub.drop_duplicates(["symbol", "report_period"], keep="last")
        wide = sub.pivot_table(index="known", columns="symbol",
                               values="value", aggfunc="last").sort_index()
        idx = dates.union(wide.index).sort_values()
        out[item] = (wide.reindex(idx).ffill().reindex(dates).reindex(columns=symbols))
    return out


def month_ends(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """每个自然月的最后一个交易日。"""
    idx = pd.DatetimeIndex(index)
    if len(idx) == 0:
        return idx
    s = pd.Series(idx, index=idx)
    return pd.DatetimeIndex(s.groupby(idx.to_period("M")).max().values)


def shares_panel(symbols: list[str], dates: pd.DatetimeIndex) -> pd.DataFrame:
    """总股本（股）。profit / eps，负 EPS 的季度用最近一次可算值沿用。"""
    pit = pit_panel(ITEM_KEYS, symbols, dates)
    eps, profit = pit["eps"], pit["profit"]
    raw = profit / eps.where(eps > 0)
    raw = raw.where(raw >= MIN_SHARES)
    return raw.ffill(limit=SHARES_CARRY_MONTHS)


def build_monthly(symbols: list[str], start: str, end: str) -> pd.DataFrame:
    """月末长表：date / symbol / close / shares / size / bps / bp。

    只保留至少有一个因子可用的行 —— 两个因子都缺的股票对归因没有贡献。
    """
    panel = storage.load_panel(symbols, start, end, fields=["close"])
    if not panel or "close" not in panel:
        return pd.DataFrame()
    close = panel["close"]
    if close.empty:
        return pd.DataFrame()

    me = month_ends(close.index)
    close_m = close.reindex(me)
    shares = shares_panel(symbols, me).reindex(index=me, columns=close_m.columns)
    bps = pit_panel(("bps",), symbols, me)["bps"].reindex(index=me, columns=close_m.columns)

    size = close_m * shares
    # bp 只在 bps>0 时有意义：净资产为负的公司 BP 是负的，
    # 在"高 BP = 便宜"的排序里会被排到最贵那端，方向反了。
    bp = bps.where(bps > 0) / close_m.where(close_m > 0)

    frames = []
    for name, df in (("close", close_m), ("shares", shares), ("size", size),
                     ("bps", bps), ("bp", bp)):
        s = df.stack(dropna=False).rename(name)
        s.index.names = ["date", "symbol"]
        frames.append(s)
    out = pd.concat(frames, axis=1).reset_index()
    out = out[out["size"].notna() | out["bp"].notna()].copy()
    out["date"] = pd.to_datetime(out["date"])
    out = out.sort_values(["date", "symbol"]).reset_index(drop=True)

    # 丢掉最后一个不完整的月：月末取的是"当月最后一个有行情的交易日"。
    # 如果这个月还没走完（数据只到月中），那个"月末"只有一部分股票有价，
    # 分组会整体偏移 —— 实测 2026-12-01 只有 300 只（当天只同步了 300 只）。
    counts = out.groupby(out["date"].dt.to_period("M")).size()
    if len(counts) > 1:
        last, prev = counts.index[-1], counts.iloc[-2]
        if counts.iloc[-1] < float(prev) * 0.8:
            logger.info("丢弃不完整月 %s（%d 只，上月 %d 只）", last, counts.iloc[-1], prev)
            out = out[out["date"].dt.to_period("M") < last]
    return out.reset_index(drop=True)


def write_monthly(symbols: list[str], start: str, end: str) -> dict:
    out = build_monthly(symbols, start, end)
    path = panel_path()
    if out.empty:
        return {"rows": 0, "path": None}
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(path, index=False)
    return {
        "rows": int(len(out)),
        "months": int(out["date"].nunique()),
        "symbols": int(out["symbol"].nunique()),
        "start": out["date"].min().strftime("%Y-%m-%d"),
        "end": out["date"].max().strftime("%Y-%m-%d"),
        "size_ready": int(out["size"].notna().sum()),
        "bp_ready": int(out["bp"].notna().sum()),
        "path": str(path),
    }


def read_monthly() -> pd.DataFrame:
    path = panel_path()
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)
