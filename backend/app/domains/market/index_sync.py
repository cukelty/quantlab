"""指数日线同步：给回测一个"真正的基准"，也给"单指数择时"提供可回测的标的。

为什么非做不可：`ew_bh` 基准是"你选的这一篮子股票等权买入持有"，
不是沪深300指数。跑 hs300 池时拿它当基准，等于自己跟自己比，
"超额收益"这个指标就失去意义。

两个数据源，按指数所属市场分流：
- A 股：`stock_zh_index_daily_em`（东财），失败退到 `stock_zh_index_daily`（新浪）
- 美股：`index_us_stock_sina`（新浪），取数时带前导点（`.NDX`），落盘去掉

指数没有复权概念，adj_factor 固定 1.0，与个股共用同一套 Parquet 布局：
data/bars/market=index/freq=1d/<code>.parquet

**价格口径**：这里存的是价格指数，不含分红。沪深300 全收益指数（H00300）
东财源不支持（实测 RemoteDisconnected），所以"全收益"只能在报告层按股息率估算补，
不能假装手里的数就是全收益。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import pandas as pd

from app.core.config import settings
from app.domains.market import storage

logger = logging.getLogger("quantlab.index")

# code -> 元信息。market 决定走哪个数据源；earliest 是这个指数最早能拉到的月份，
# 用来在用户把回测起点设在数据之前时明确报错，而不是静默返回一条空净值。
KNOWN: dict[str, dict] = {
    # A 股
    "000300": {"name": "沪深300", "market": "cn", "earliest": "2002-01"},
    "000905": {"name": "中证500", "market": "cn", "earliest": "2005-01"},
    "000688": {"name": "科创50", "market": "cn", "earliest": "2019-12"},
    "000852": {"name": "中证1000", "market": "cn", "earliest": "2005-01"},
    "000016": {"name": "上证50", "market": "cn", "earliest": "2004-01"},
    "000001": {"name": "上证指数", "market": "cn", "earliest": "1990-12"},
    "399001": {"name": "深证成指", "market": "cn", "earliest": "1991-04"},
    "399006": {"name": "创业板指", "market": "cn", "earliest": "2010-06"},
    # 美股（新浪源；代码落盘不带点，取数时加回）
    "NDX": {"name": "纳斯达克100", "market": "us", "earliest": "2014-02"},
    "INX": {"name": "标普500", "market": "us", "earliest": "2004-01"},
    "IXIC": {"name": "纳斯达克综指", "market": "us", "earliest": "2004-01"},
    "DJI": {"name": "道琼斯", "market": "us", "earliest": "2004-01"},
}

# 默认先同步这 5 个：宽基三只 + 美股两只。
# NDX 只有 2014 起，做压力测试要用 INX（2004 起，覆盖 2008）。
DEFAULT_CODES = ["000300", "000905", "000688", "NDX", "INX"]

US_PREFIX = "."


def meta_of(code: str) -> dict:
    return KNOWN.get(code) or {"name": code, "market": "cn" if code.isdigit() else "us"}


def is_us(code: str) -> bool:
    return meta_of(code).get("market") == "us"


def _em_symbol(code: str) -> str:
    """000xxx 在上交所，399xxx 在深交所。"""
    return ("sz" if code.startswith("39") else "sh") + code


def _fetch_cn(code: str) -> tuple[pd.DataFrame, str]:
    """东财优先、新浪兜底；两边都偶发 RemoteDisconnected，所以各重试 3 次。"""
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


def _fetch_us(code: str) -> tuple[pd.DataFrame, str]:
    import akshare as ak

    errors = []
    for attempt in range(3):
        try:
            df = ak.index_us_stock_sina(symbol=US_PREFIX + code)
            if df is not None and not df.empty:
                return df, "akshare.index_us_stock_sina"
        except Exception as exc:  # noqa: BLE001
            errors.append(f"sina#{attempt + 1}: {type(exc).__name__}")
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"美股指数 {code} 拉取失败（新浪 3 次）：{'; '.join(errors[-3:])}")


def _fetch(code: str) -> tuple[pd.DataFrame, str]:
    return _fetch_us(code) if is_us(code) else _fetch_cn(code)


def _normalize(df: pd.DataFrame, code: str) -> pd.DataFrame:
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
    df = df[~df.index.duplicated(keep="last")]
    return df[df["close"] > 0]


def validate(code: str, df: pd.DataFrame) -> list[str]:
    """数据体检。返回问题清单，空列表表示干净。

    只报"会让回测结论失真"的问题：空数据、非正价格、长时间断档、数据太旧。
    长假造成的 7-10 天缺口不算问题。
    """
    issues: list[str] = []
    if df.empty:
        return ["空数据"]
    early = meta_of(code).get("earliest")
    if early and df.index.min().strftime("%Y-%m") > early:
        issues.append(f"起点 {df.index.min().date()} 晚于预期 {early}，可能只拿到最近一段")
    gaps = int((df.index.to_series().diff().dt.days > 15).sum())
    if gaps:
        issues.append(f"{gaps} 处超过 15 天的断档")
    lag = (pd.Timestamp.today().normalize() - df.index.max()).days
    if lag > 10:
        issues.append(f"末行 {df.index.max().date()} 距今 {lag} 天，可能没更新")
    jumps = int((df["close"].pct_change().abs() > 0.12).sum())
    if jumps:
        issues.append(f"{jumps} 个单日涨跌超 12% 的交易日（需确认不是拆股/口径错）")
    return issues


def sync_index(code: str) -> dict:
    code = code.strip().lstrip(US_PREFIX)
    df, source = _fetch(code)
    df = _normalize(df, code)
    issues = validate(code, df)

    out = storage.upsert_bars("index", "1d", code, df, source=source)
    logger.info("指数 %s 同步完成：%s 行 %s~%s", code, out["rows"], out["start"], out["end"])
    # 注意：out 里的 issues 是落库体检（audit_frame）给的，这里用另一个键，
    # 否则会把它覆盖掉——第一次就踩了，看到的是"零成交占比"而不是本函数的结论。
    return {"code": code, "name": meta_of(code)["name"], "ok": True,
            "source": source, "validate_issues": issues, **out}


def sync_many(codes: list[str] | None = None) -> list[dict]:
    """批量同步；单个失败不影响其它，失败项带 error 返回。"""
    results = []
    for code in (codes or DEFAULT_CODES):
        try:
            results.append(sync_index(code))
        except Exception as exc:  # noqa: BLE001
            logger.warning("指数 %s 同步失败：%s", code, exc)
            results.append({"code": code, "name": meta_of(code)["name"],
                            "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
    return results


def index_frame(code: str) -> pd.DataFrame:
    """读本地指数日线（未同步时返回空 DataFrame）。"""
    return storage.read_symbol("index", "1d", code)


def index_close(code: str, start: str, end: str) -> pd.Series:
    """取指数收盘序列（未同步时返回空 Series，由调用方决定报什么错）。"""
    df = index_frame(code)
    if df.empty:
        return pd.Series(dtype=float)
    s = df["close"].astype(float)
    return s.loc[(s.index >= pd.Timestamp(start)) & (s.index <= pd.Timestamp(end))]


def has_index(code: str) -> bool:
    return not index_frame(code).empty


# ---------------------------------------------------------------- 股息率
# 价格指数不含分红，而策略净值含分红（按 adj_factor 补股数）。
# 拿价格指数当基准，"超额"就系统性高估了这只指数的股息率。
#
# 全收益指数（H00300）在各家免费源上都拉不到；中证官网的估值表能给出
# 最近 20 个交易日的股息率。够用：要修正的不是"每天的股息率怎么变"，
# 而是"这只指数大概分多少红"。科创50 是 0.26%，上证50 是 3.44%——
# 差 13 倍，用一个常数去修正是错的。
DIV_COLUMNS = ["date", "code", "yield_ttm", "yield_ann"]


def _div_path() -> Path:
    return settings.data_dir / "dividends" / "index_yield.parquet"


def sync_div_yield(codes: list[str] | None = None) -> list[dict]:
    """拉中证官方估值表的股息率快照，累加进本地 parquet。"""
    codes = codes or DEFAULT_CODES
    path = _div_path()
    old = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=DIV_COLUMNS)
    out, frames = [], []
    for code in codes:
        if is_us(code):
            out.append({"code": code, "ok": False, "error": "美股指数没有中证估值表"})
            continue
        df = None
        for attempt in range(3):
            try:
                import akshare as ak
                df = ak.stock_zh_index_value_csindex(symbol=code)
                break
            except Exception as exc:  # noqa: BLE001
                last = f"{type(exc).__name__}: {exc}"[:120]
                if attempt == 2:
                    out.append({"code": code, "ok": False, "error": last})
                else:
                    time.sleep(1.5)
        if df is None or df.empty:
            continue
        part = pd.DataFrame({
            "date": pd.to_datetime(df["日期"]).dt.strftime("%Y-%m-%d"),
            "code": code,
            "yield_ttm": pd.to_numeric(df["股息率1"], errors="coerce"),
            "yield_ann": pd.to_numeric(df["股息率2"], errors="coerce"),
        }).dropna(subset=["yield_ttm"])
        frames.append(part)
        latest = part.sort_values("date").iloc[-1]
        out.append({"code": code, "ok": True, "rows": int(len(part)),
                    "date": latest["date"],
                    "yield_ttm": round(float(latest["yield_ttm"]), 4),
                    "yield_ann": round(float(latest["yield_ann"]), 4)
                    if pd.notna(latest["yield_ann"]) else None})
    if frames:
        merged = pd.concat([old, *frames], ignore_index=True)
        merged = merged.drop_duplicates(subset=["date", "code"], keep="last")
        path.parent.mkdir(parents=True, exist_ok=True)
        merged.to_parquet(path, index=False)
    return out


def div_yield(code: str) -> float | None:
    """这只指数最近一次同步到的股息率（小数，0.0294 = 2.94%）。美股返回 None。"""
    if is_us(code):
        return None
    path = _div_path()
    if not path.exists():
        return None
    df = pd.read_parquet(path)
    sub = df[df["code"] == code].sort_values("date")
    if sub.empty:
        return None
    v = sub.iloc[-1]["yield_ttm"]
    return round(float(v) / 100.0, 6) if pd.notna(v) else None


def catalog() -> list[dict]:
    """全量清单 + 本地同步状态，给前端下拉和数据中心用。"""
    rows = []
    for code, meta in KNOWN.items():
        df = index_frame(code)
        rows.append({
            "code": code,
            "name": meta["name"],
            "market": meta["market"],
            "currency": "USD" if meta["market"] == "us" else "CNY",
            "earliest": meta.get("earliest"),
            "synced": not df.empty,
            "rows": int(len(df)),
            "start": df.index.min().strftime("%Y-%m-%d") if len(df) else None,
            "end": df.index.max().strftime("%Y-%m-%d") if len(df) else None,
            "default": code in DEFAULT_CODES,
            "div_yield": div_yield(code),
        })
    return rows
