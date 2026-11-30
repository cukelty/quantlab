"""数据源适配层。

原则：
1. 每个数据源一个 Provider，统一接口 fetch_daily / list_symbols。
2. Provider 内部的数据源差异（字段名、复权、代码前缀）在这里消化掉，
   上层（storage / service / 回测）只看到统一 schema。
3. 任何真实数据源都可能挂，所以内置 synthetic provider 作为离线演示兜底，
   平台永远不会因为网络问题打不开。

统一 schema（fetch_daily 返回）：
    index: DatetimeIndex(name='date')
    columns: open, high, low, close, volume, amount, adj_factor
    - close 为未复权真实价格，用于涨跌停判断
    - adj_factor 为复权因子（后复权价/真实价），分析收益时乘上
"""
from __future__ import annotations

import hashlib
import json
import socket
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

# ---------------------------------------------------------------- 标的定义

@dataclass(frozen=True)
class SymbolInfo:
    symbol: str
    name: str
    market: str = "cn"
    exchange: str = "SH"
    board: str = "main"

    @property
    def uid(self) -> str:
        return f"{self.market}:{self.symbol}"


DEMO_UNIVERSE: list[tuple[str, str]] = [
    ("600519", "贵州茅台"), ("000858", "五粮液"), ("601318", "中国平安"),
    ("600036", "招商银行"), ("000333", "美的集团"), ("002594", "比亚迪"),
    ("300750", "宁德时代"), ("600900", "长江电力"), ("601899", "紫金矿业"),
    ("600030", "中信证券"), ("000001", "平安银行"), ("600276", "恒瑞医药"),
    ("601012", "隆基绿能"), ("000651", "格力电器"), ("600887", "伊利股份"),
    ("601166", "兴业银行"), ("600309", "万华化学"), ("002415", "海康威视"),
    ("600048", "保利发展"), ("601088", "中国神华"), ("000725", "京东方A"),
    ("600104", "上汽集团"), ("601668", "中国建筑"), ("600028", "中国石化"),
    ("601857", "中国石油"), ("000002", "万科A"), ("002304", "洋河股份"),
    ("600585", "海螺水泥"), ("601988", "中国银行"), ("600016", "民生银行"),
]


def board_of(symbol: str) -> tuple[str, str]:
    """返回 (exchange, board)。"""
    if symbol.startswith(("600", "601", "603", "605", "688", "689")):
        ex = "SH"
        board = "star" if symbol.startswith(("688", "689")) else "main"
        return ex, board
    if symbol.startswith(("000", "001", "002", "003", "300", "301")):
        ex = "SZ"
        board = "chinext" if symbol.startswith(("300", "301")) else "main"
        return ex, board
    if symbol.startswith(("8", "4")):
        return "BJ", "bse"
    return "SZ", "main"


def price_limit_pct(symbol: str, board: str) -> float:
    """板别涨跌幅限制（不含 ST）。"""
    if board == "star":
        return 0.20
    if board == "chinext":
        return 0.20
    if board == "bse":
        return 0.30
    return 0.10


def to_bs_code(symbol: str) -> str:
    ex, _ = board_of(symbol)
    return f"{ex.lower()}.{symbol}"


# ---------------------------------------------------------------- 接口

def base_symbols(universe: str, sample_size: int = 30) -> list[SymbolInfo]:
    """离线标的池：demo 与 custom 不需要联网即可解析。"""
    if universe.startswith("custom:"):
        codes = [c.strip() for c in universe[7:].split(",") if c.strip()]
        return [SymbolInfo(symbol=c, name=c, exchange=board_of(c)[0], board=board_of(c)[1])
                for c in codes]
    return [SymbolInfo(symbol=s, name=n, exchange=board_of(s)[0], board=board_of(s)[1])
            for s, n in DEMO_UNIVERSE[:sample_size]]


class DataProvider(ABC):
    name: str = "base"

    @abstractmethod
    def available(self) -> tuple[bool, str]:
        """是否可用，返回 (可用, 说明)。"""

    def list_symbols(self, universe: str, sample_size: int = 30) -> list[SymbolInfo]:
        return base_symbols(universe, sample_size)

    @abstractmethod
    def fetch_daily(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        ...


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    need = ["open", "high", "low", "close", "volume", "amount"]
    for c in need:
        if c not in df.columns:
            df[c] = np.nan
    if "adj_factor" not in df.columns:
        df["adj_factor"] = 1.0
    df = df[need + ["adj_factor"]].copy()
    for c in need + ["adj_factor"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["close"])
    return df


# ---------------------------------------------------------------- 合成数据

class SyntheticProvider(DataProvider):
    """确定性合成行情：同一 symbol 每次生成完全一致，保证回测可复现。

    用途：离线演示、CI 自检、新同事上手时保证"点一下就有数据"。
    """

    name = "synthetic"

    def available(self) -> tuple[bool, str]:
        return True, "合成数据源（离线可用，仅供演示/自检）"

    def list_symbols(self, universe: str, sample_size: int = 30) -> list[SymbolInfo]:
        return [
            SymbolInfo(symbol=s, name=n, exchange=board_of(s)[0], board=board_of(s)[1])
            for s, n in DEMO_UNIVERSE[:sample_size]
        ]

    def fetch_daily(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        seed = int(hashlib.md5(symbol.encode()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        idx = pd.bdate_range(start, end)
        n = len(idx)
        if n == 0:
            return pd.DataFrame()
        # 分段设置漂移，制造牛熊与震荡，避免回测只看单一行情
        regimes = rng.choice([-0.0006, 0.0002, 0.0009], size=max(1, n // 250 + 1))
        drift = np.repeat(regimes, 250)[:n]
        vol = rng.uniform(0.012, 0.028)
        rets = drift + rng.normal(0, vol, n)
        rets = np.clip(rets, -0.1, 0.1)  # 粗模拟涨跌停
        base = 8 + (seed % 90)
        close = base * np.exp(np.cumsum(rets))
        open_ = close * (1 + rng.normal(0, 0.004, n))
        high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
        low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
        volume = rng.integers(200_000, 3_000_000, n).astype(float)
        amount = volume * close
        df = pd.DataFrame(
            {"open": open_, "high": high, "low": low, "close": close,
             "volume": volume, "amount": amount, "adj_factor": 1.0},
            index=pd.DatetimeIndex(idx, name="date"),
        ).round(3)
        return _normalize(df)


# ---------------------------------------------------------------- baostock

class BaostockProvider(DataProvider):
    name = "baostock"
    _lock = threading.Lock()
    _logged_in = False

    def __init__(self) -> None:
        self._bs = None
        self._err: str = "未初始化"

    def _ensure(self) -> bool:
        if BaostockProvider._logged_in:
            return True
        with BaostockProvider._lock:
            if BaostockProvider._logged_in:
                return True
            try:
                import baostock as bs  # 延迟导入，避免未安装时崩整个应用

                socket.setdefaulttimeout(20)
                lg = bs.login()
                if lg.error_code != "0":
                    self._err = f"登录失败: {lg.error_msg}"
                    return False
                self._bs = bs
                BaostockProvider._logged_in = True
                self._err = "ok"
                return True
            except Exception as exc:  # noqa: BLE001
                self._err = f"不可用: {exc}"
                return False

    def available(self) -> tuple[bool, str]:
        ok = self._ensure()
        return ok, "baostock 日线（免费、稳定、需联网）" if ok else self._err

    def list_symbols(self, universe: str, sample_size: int = 30) -> list[SymbolInfo]:
        if universe.startswith("hs300") and self._ensure():
            try:
                rs = self._bs.query_hs300_stocks()
                rows = []
                while rs.error_code == "0" and rs.next():
                    rows.append(rs.get_row_data())
                if rows:
                    cols = rs.fields
                    code_i, name_i = cols.index("code"), cols.index("code_name")
                    out = []
                    for r in rows[:sample_size]:
                        code = r[code_i].split(".")[-1]
                        out.append(SymbolInfo(symbol=code, name=r[name_i],
                                              exchange=board_of(code)[0], board=board_of(code)[1]))
                    return out
            except Exception:  # noqa: BLE001
                pass
        return base_symbols(universe, sample_size)

    def fetch_daily(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        if not self._ensure():
            raise RuntimeError(self._err)
        bs = self._bs
        assert bs is not None
        field = "date,open,high,low,close,volume,amount"
        code = to_bs_code(symbol)

        def query(adjustflag: str) -> pd.DataFrame:
            rs = bs.query_history_k_data_plus(
                code, field, start_date=start, end_date=end, frequency="d", adjustflag=adjustflag
            )
            data = []
            while rs.error_code == "0" and rs.next():
                data.append(rs.get_row_data())
            if not data:
                return pd.DataFrame()
            df = pd.DataFrame(data, columns=field.split(","))
            df["date"] = pd.to_datetime(df["date"])
            return df.set_index("date")

        raw = query("3")   # 不复权：用于涨跌停判断
        hfq = query("1")   # 后复权：用于收益计算
        if raw.empty:
            return pd.DataFrame()
        raw = raw[["open", "high", "low", "close", "volume", "amount"]].astype(float)
        if not hfq.empty:
            factor = (hfq["close"].astype(float) / raw["close"]).replace([np.inf, -np.inf], np.nan)
            raw["adj_factor"] = factor.fillna(1.0)
        else:
            raw["adj_factor"] = 1.0
        return _normalize(raw)


# ---------------------------------------------------------------- akshare

class AkshareProvider(DataProvider):
    """akshare 封装，优先走新浪日线接口（稳定、且一次能取到原始+后复权）。

    东方财富接口在短时间内多次请求容易断连，因此这里加了重试与节流；
    真断了也不影响平台运转，上层会明确报出哪个标的失败。
    """

    name = "akshare"

    def available(self) -> tuple[bool, str]:
        try:
            import akshare  # noqa: F401
            return True, "akshare 日线（新浪接口，覆盖广，作补充源）"
        except Exception as exc:  # noqa: BLE001
            return False, f"不可用: {exc}"

    @staticmethod
    def _sina_code(symbol: str) -> str:
        return f"{board_of(symbol)[0].lower()}{symbol}"

    def fetch_daily(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        import time

        import akshare as ak

        code = self._sina_code(symbol)
        s = start.replace("-", "")
        e = end.replace("-", "")

        def _get(adjust: str, tries: int = 3) -> pd.DataFrame:
            last: Exception | None = None
            for attempt in range(tries):
                try:
                    return ak.stock_zh_a_daily(symbol=code, start_date=s, end_date=e, adjust=adjust)
                except Exception as exc:  # noqa: BLE001
                    last = exc
                    if attempt + 1 < tries:
                        time.sleep(0.8 * (attempt + 1))
            raise last if last else RuntimeError("取数失败")

        raw = _get("")
        time.sleep(0.3)
        # 后复权只用来算 adj_factor：拿不到就按 1.0 处理，绝不为了一个"锦上添花"的
        # 字段重试三次（那会让每只票白等 9 秒 —— 全市场补数直接多出几小时）
        try:
            hfq = _get("hfq", tries=1)
        except Exception:  # noqa: BLE001
            hfq = None
        if raw is None or raw.empty:
            return pd.DataFrame()
        raw = raw.copy()
        raw["date"] = pd.to_datetime(raw["date"])
        raw = raw.set_index("date")[["open", "high", "low", "close", "volume", "amount"]].astype(float)
        if hfq is not None and not hfq.empty:
            h = hfq.copy()
            h["date"] = pd.to_datetime(h["date"])
            h = h.set_index("date")["close"].astype(float)
            raw["adj_factor"] = (h / raw["close"]).replace([np.inf, -np.inf], np.nan).fillna(1.0)
        else:
            raw["adj_factor"] = 1.0
        return _normalize(raw)


# ---------------------------------------------------------------- 工厂

def get_provider(name: str = "auto") -> DataProvider:
    if name == "synthetic":
        return SyntheticProvider()
    if name == "baostock":
        return BaostockProvider()
    if name == "akshare":
        return AkshareProvider()
    # auto：优先能用的真实源，都不通就明确降级到 synthetic
    for cls in (AkshareProvider, BaostockProvider):
        p = cls()
        try:
            if p.available()[0]:
                return p
        except Exception:  # noqa: BLE001
            continue
    return SyntheticProvider()


_STATUS_TTL = 300.0          # 探测结果 5 分钟内复用
_status_lock = threading.Lock()
_status_memo: dict = {"at": 0.0, "items": []}
_status_refreshing = False


def _status_file():
    from app.core.config import settings
    return settings.data_dir / "meta" / "provider_status.json"


def _probe() -> list[dict]:
    out = []
    for name, cls in (("synthetic", SyntheticProvider), ("baostock", BaostockProvider),
                      ("akshare", AkshareProvider)):
        p = cls()
        try:
            ok, msg = p.available()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, str(exc)
        out.append({"name": name, "available": ok, "message": msg})
    return out


def _refresh_status() -> None:
    """真去探测（慢：baostock 登录 + akshare 握手，实测 40–60 秒）。"""
    global _status_refreshing
    items = _probe()
    now = time.time()
    with _status_lock:
        _status_memo["items"] = items
        _status_memo["at"] = now
        _status_refreshing = False
    try:                                   # 落盘：下次进程启动也能秒回
        f = _status_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": now, "items": items}, ensure_ascii=False))
    except OSError:
        pass


def provider_status(wait: bool = False) -> list[dict]:
    """数据源可用性。

    **这个接口必须秒回**：探测要 40–60 秒（baostock 登录超时），而首页把它放在关键路径上，
    一次 await 就把"最近表现"整块卡没了。所以：有缓存直接回，过期了在后台刷。
    wait=True 才同步等探测结果（只有排障脚本用）。
    """
    global _status_refreshing
    if wait:
        _refresh_status()
        return list(_status_memo["items"])

    if not _status_memo["items"]:          # 冷启动：先看看上次落盘的结果
        try:
            raw = json.loads(_status_file().read_text())
            _status_memo["items"] = raw.get("items") or []
            _status_memo["at"] = float(raw.get("at") or 0)
        except (OSError, ValueError):
            pass

    stale = time.time() - _status_memo["at"] > _STATUS_TTL
    if not _status_memo["items"]:
        _refresh_status()                  # 全新机器、无历史文件：只能等这一次
    elif stale and not _status_refreshing:
        with _status_lock:
            if not _status_refreshing:
                _status_refreshing = True
                threading.Thread(target=_refresh_status, name="provider-status", daemon=True).start()

    at = _status_memo["at"]
    return [{**it, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(at)) if at else None}
            for it in _status_memo["items"]]


def today_str() -> str:
    return date.today().isoformat()


__all__ = [
    "SymbolInfo", "DataProvider", "SyntheticProvider", "BaostockProvider",
    "AkshareProvider", "get_provider", "provider_status", "DEMO_UNIVERSE",
    "board_of", "price_limit_pct",
]
