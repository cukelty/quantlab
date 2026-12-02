"""策略上下文：策略代码能看到的全部东西。

刻意保持"窄"：策略只能拿到数据、日历、参数，拿不到数据库、网络、文件系统。
这样将来把策略放到独立 worker 甚至沙箱里执行时，接口不用改。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class Context:
    params: dict
    data: dict[str, pd.DataFrame]          # open/high/low/close/close_adj/volume/amount
    calendar: pd.DatetimeIndex
    start: str = ""
    end: str = ""
    meta: dict = field(default_factory=dict)
    # 指数日线（含预热期），只有 meta.json 声明了 "index" 的策略才拿得到。
    # 为什么必须显式注入而不是让策略自己读文件：策略进程是隔离的、没有文件系统权限，
    # 而且"预热"必须在引擎层做——回测窗口内只有 N 天，算不出 200 日均线。
    index_data: pd.Series | None = None

    @property
    def symbols(self) -> list[str]:
        return list(self.data["close_adj"].columns)

    @property
    def prices(self) -> pd.DataFrame:
        """复权收盘价（算收益用这个，不要用原始 close）。"""
        return self.data["close_adj"]

    def history(self, symbol: str, field_name: str = "close_adj") -> pd.Series:
        return self.data[field_name][symbol]

    def index_close(self) -> pd.Series | None:
        """指数收盘价，覆盖回测起点之前若干天（预热）。未声明 index 时为 None。"""
        return self.index_data

    def rebalance_dates(self, freq: str = "weekly") -> pd.DatetimeIndex:
        """调仓日：日频=全部交易日；周/月/季频=对应周期最后一个交易日。"""
        cal = self.calendar
        if freq == "daily":
            return cal
        if freq == "weekly":
            key = cal.isocalendar()
            grp = pd.Series(range(len(cal)), index=key.apply(lambda r: (r.year, r.week), axis=1).values)
            return cal[grp.groupby(level=0).tail(1).values]
        if freq == "monthly":
            grp = pd.Series(range(len(cal)), index=cal.to_period("M"))
            return cal[grp.groupby(level=0).tail(1).values]
        if freq == "quarterly":
            # 季频曾被 schema 声明（quality_value）但引擎没实现，选中即崩；
            # 按自然季末（3/6/9/12 月最后一个交易日）取，和月度同一套写法。
            grp = pd.Series(range(len(cal)), index=cal.to_period("Q"))
            return cal[grp.groupby(level=0).tail(1).values]
        raise ValueError(f"未知调仓频率: {freq}")
