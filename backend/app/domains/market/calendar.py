"""A 股交易日历。

为什么需要它：
1. 数据质量校验用自然工作日近似交易日，A 股每年多出约 19 个"应有交易日"，
   会把正常数据误判成有缺口。
2. 涨跌停/停牌/调仓日对齐、样本内外切分、纸面交易，都需要"真实交易日"这一基础。

来源优先级：
1. baostock 的 query_trade_dates（权威、免费、一次可拉十年）
2. 已落库行情日期的并集（自举，零成本）
3. pd.bdate_range（最后兜底，调用方应标注质量降级）

结果缓存在 SQLite 的 trading_days 表，避免每次联网。
"""
from __future__ import annotations

import logging
from datetime import date

import pandas as pd

from app.infra.db import get_db

logger = logging.getLogger(__name__)


def _from_db(start: str, end: str, market: str) -> pd.DatetimeIndex:
    with get_db() as db:
        rows = db.execute(
            "SELECT date FROM trading_days WHERE market=? AND date BETWEEN ? AND ? ORDER BY date",
            (market, start, end),
        ).fetchall()
    return pd.DatetimeIndex(pd.to_datetime([r["date"] for r in rows]))


def _save(dates: list[str], market: str) -> None:
    if not dates:
        return
    with get_db() as db:
        db.executemany(
            "INSERT OR IGNORE INTO trading_days(market, date) VALUES(?, ?)",
            [(market, d) for d in dates],
        )


def _from_baostock(start: str, end: str) -> list[str]:
    try:
        import baostock as bs

        lg = bs.login()
        if lg.error_code != "0":
            return []
        try:
            rs = bs.query_trade_dates(start_date=start, end_date=end)
            out = []
            while rs.error_code == "0" and rs.next():
                row = rs.get_row_data()
                if len(row) >= 2 and row[1] == "1":     # is_trading_day
                    out.append(row[0])
            return out
        finally:
            bs.logout()
    except Exception as exc:  # noqa: BLE001
        logger.info("交易日历拉取失败（baostock）：%s", exc)
        return []


def _from_bars(start: str, end: str, market: str) -> list[str]:
    """自举：所有已落地标的的日期并集。

    缺失日无法被发现（只能比"工作日近似"准确，不能比权威日历准确），
    因此它只是 baostock 不可用时的降级方案。
    """
    from app.core.config import settings

    d = settings.bars_dir / f"market={market}" / "freq=1d"
    if not d.exists():
        return []
    dates: set[str] = set()
    for f in d.glob("*.parquet"):
        try:
            idx = pd.read_parquet(f, columns=[]).index
            sub = idx[(idx >= pd.Timestamp(start)) & (idx <= pd.Timestamp(end))]
            dates.update(pd.DatetimeIndex(sub).strftime("%Y-%m-%d").tolist())
        except Exception:  # noqa: BLE001
            continue
    return sorted(dates)


def ensure_calendar(start: str, end: str, market: str = "cn") -> pd.DatetimeIndex:
    """返回 [start, end] 内的交易日索引。缺失时自动补齐并缓存。"""
    cached = _from_db(start, end, market)
    if len(cached) > 0:
        # 粗略判断覆盖是否足够：跨度内至少一半日期命中即可认为已缓存
        span = pd.bdate_range(start, end)
        if len(cached) >= len(span) * 0.8:
            return cached

    dates = _from_baostock(start, end)
    source = "baostock"
    if not dates:
        dates = _from_bars(start, end, market)
        source = "bars"
    if dates:
        _save(dates, market)
        logger.info("交易日历已补齐 %s~%s：%d 天（来源 %s）", start, end, len(dates), source)
        return pd.DatetimeIndex(pd.to_datetime(dates))

    return pd.bdate_range(start, end)


def calendar_status() -> dict:
    with get_db() as db:
        row = db.execute("SELECT COUNT(*) c, MIN(date) a, MAX(date) b FROM trading_days").fetchone()
    return {"days": row["c"], "start": row["a"], "end": row["b"]}


def is_trading_day(day: str, market: str = "cn") -> bool:
    d = pd.Timestamp(day)
    cal = ensure_calendar(d.strftime("%Y-%m-%d"), d.strftime("%Y-%m-%d"), market)
    return len(cal) == 1


def latest_trading_day(market: str = "cn") -> str:
    today = date.today().strftime("%Y-%m-%d")
    cal = ensure_calendar((pd.Timestamp(today) - pd.Timedelta(days=30)).strftime("%Y-%m-%d"), today, market)
    if len(cal) == 0:
        return today
    return pd.Timestamp(cal[-1]).strftime("%Y-%m-%d")
