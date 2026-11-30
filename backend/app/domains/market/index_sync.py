"""指数日线同步：给回测一个"真正的基准"。

为什么非做不可：`ew_bh` 基准是"你选的这一篮子股票等权买入持有"，
不是沪深300指数。跑 hs300 池时拿它当基准，等于自己跟自己比，
"超额收益"这个指标就失去意义。

数据源用 `stock_zh_index_daily_em`（东财指数日线，实测可用；
`index_zh_a_hist` 在本机会 RemoteDisconnected）。
指数没有复权概念，adj_factor 固定 1.0，与个股共用同一套 Parquet 布局：
data/bars/market=index/freq=1d/<code>.parquet。
"""
from __future__ import annotations

import logging

import pandas as pd

from app.domains.market import storage

logger = logging.getLogger("quantlab.index")

# 已确认常用的指数；需要别的直接传代码
KNOWN = {"000300": "沪深300", "000905": "中证500", "000016": "上证50", "399006": "创业板指"}


def _em_symbol(code: str) -> str:
    """000xxx 在上交所，399xxx 在深交所。"""
    return ("sz" if code.startswith("39") else "sh") + code


def _fetch(code: str) -> tuple[pd.DataFrame, str]:
    """东财优先、新浪兜底；两边都偶发 RemoteDisconnected，所以各重试 3 次。"""
    import time

    import akshare as ak

    errors = []
    for attempt in range(3):
        try:
            df = ak.stock_zh_index_daily_em(symbol=_em_symbol(code))
            if df is not None and not df.empty:
                return df, "akshare.index_zh_daily_em"
        except Exception as exc:  # noqa: BLE001
            errors.append(f"em#{attempt + 1}: {type(exc).__name__}")
        time.sleep(1.2 * (attempt + 1))

    for attempt in range(3):
        try:
            df = ak.stock_zh_index_daily(symbol=_em_symbol(code))
            if df is not None and not df.empty:
                return df, "akshare.index_zh_daily"
        except Exception as exc:  # noqa: BLE001
            errors.append(f"sina#{attempt + 1}: {type(exc).__name__}")
        time.sleep(1.2 * (attempt + 1))

    raise RuntimeError(f"指数 {code} 拉取失败（东财+新浪各 3 次）：{'; '.join(errors[-3:])}")


def sync_index(code: str) -> dict:
    df, source = _fetch(code)
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            raise ValueError(f"指数 {code} 返回缺少列 {col}")
    if "amount" not in df.columns:
        df["amount"] = 0.0
    df["adj_factor"] = 1.0
    df = df[["open", "high", "low", "close", "volume", "amount", "adj_factor"]].astype(float)

    out = storage.upsert_bars("index", "1d", code, df, source=source)
    logger.info("指数 %s 同步完成：%s 行 %s~%s", code, out["rows"], out["start"], out["end"])
    return {"code": code, "name": KNOWN.get(code, code), **out}


def index_close(code: str, start: str, end: str) -> pd.Series:
    """取指数收盘序列（未同步时返回空 Series，由调用方决定报什么错）。"""
    df = storage.read_symbol("index", "1d", code)
    if df.empty:
        return pd.Series(dtype=float)
    s = df["close"].astype(float)
    return s.loc[(s.index >= pd.Timestamp(start)) & (s.index <= pd.Timestamp(end))]


def has_index(code: str) -> bool:
    return not storage.read_symbol("index", "1d", code).empty
