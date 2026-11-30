"""因子库：一批"纯函数"因子，输入数据面板，输出因子值矩阵。

约定：
- 因子函数签名 `fn(data: dict[str, DataFrame], **params) -> DataFrame`
- 输出 index=交易日，columns=标的，**数值越大越看多**（方向已在函数内部处理）
- 只依赖面板里已有的字段，不碰数据库、不碰网络，方便单测与将来搬到别的引擎

这里不追求因子数量的堆砌，而是把"每个因子都自洽、可解释、能算 IC"这条链路先跑通。
新增因子只要在 `FACTORS` 里注册一行，前端下拉框、IC 分析、分层分析会自动带上它。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class FactorSpec:
    name: str
    label: str
    category: str            # 动量 / 反转 / 波动 / 量价 / 位置
    desc: str
    fn: Callable
    params: dict


def _ret(data) -> pd.DataFrame:
    return data["close_adj"].pct_change(fill_method=None)


def _mom(data, n: int = 20) -> pd.DataFrame:
    """N 日动量：过去 N 日累计收益。"""
    return data["close_adj"].pct_change(n, fill_method=None)


def _mom_skip(data, n: int = 60, skip: int = 5) -> pd.DataFrame:
    """跳过最近 skip 日的 N 日动量（规避短期反转污染）。"""
    px = data["close_adj"]
    return px.shift(skip) / px.shift(n + skip) - 1.0


def _reversal(data, n: int = 5) -> pd.DataFrame:
    """短期反转：过去 N 日跌得多的更看多，所以取负号。"""
    return -data["close_adj"].pct_change(n, fill_method=None)


def _vol(data, n: int = 20) -> pd.DataFrame:
    """低波动优先：波动率取负号。"""
    return -_ret(data).rolling(n, min_periods=max(5, n // 2)).std()


def _rsi(data, n: int = 14) -> pd.DataFrame:
    """RSI(14)，越高动量越强。"""
    diff = data["close_adj"].diff()
    up = diff.clip(lower=0).rolling(n, min_periods=n).mean()
    down = (-diff.clip(upper=0)).rolling(n, min_periods=n).mean()
    rs = up / down.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _dist_high(data, n: int = 60) -> pd.DataFrame:
    """距 N 日最高点的距离（越接近 0 越强，取负号后越大越好）。"""
    high = data["high"].rolling(n, min_periods=max(10, n // 3)).max()
    return -(high / data["close_adj"] - 1.0)


def _ma_gap(data, n: int = 20) -> pd.DataFrame:
    """价格相对 N 日均线的偏离度。"""
    px = data["close_adj"]
    return px / px.rolling(n, min_periods=max(5, n // 2)).mean() - 1.0


def _liquidity(data, n: int = 20) -> pd.DataFrame:
    """成交额均值取对数：流动性越好越容易进出（这里是容量偏好，不是收益预测）。"""
    amt = data["amount"].rolling(n, min_periods=5).mean()
    return np.log1p(amt)


def _volume_ratio(data, n: int = 20) -> pd.DataFrame:
    """量比：当日成交量 / N 日均量，放量视为资金关注。"""
    v = data["volume"]
    return v / v.rolling(n, min_periods=5).mean()


def _amplitude(data, n: int = 20) -> pd.DataFrame:
    """振幅（低振幅优先）：(high-low)/prev_close 的 N 日均值取负。"""
    amp = (data["high"] - data["low"]) / data["close_adj"].shift(1)
    return -amp.rolling(n, min_periods=5).mean()


def _zscore(df: pd.DataFrame) -> pd.DataFrame:
    """横截面 z-score：每个交易日内部标准化，消除时间序列的量级差异。"""
    mean = df.mean(axis=1)
    std = df.std(axis=1).replace(0, np.nan)
    return df.sub(mean, axis=0).div(std, axis=0)


FACTORS: dict[str, FactorSpec] = {
    f.name: f
    for f in [
        FactorSpec("mom_20", "20日动量", "动量", "过去20个交易日累计收益", _mom, {"n": 20}),
        FactorSpec("mom_60", "60日动量", "动量", "过去60个交易日累计收益", _mom, {"n": 60}),
        FactorSpec("mom_120", "120日动量", "动量", "过去120个交易日累计收益", _mom, {"n": 120}),
        FactorSpec("mom_skip_5", "跳过近期动量", "动量", "60日动量但剔除最近5日，规避短期反转", _mom_skip, {"n": 60, "skip": 5}),
        FactorSpec("reversal_5", "5日反转", "反转", "过去5日跌幅越大越看多", _reversal, {"n": 5}),
        FactorSpec("vol_20", "20日低波", "波动", "20日收益率标准差取负，低波动优先", _vol, {"n": 20}),
        FactorSpec("vol_60", "60日低波", "波动", "60日收益率标准差取负", _vol, {"n": 60}),
        FactorSpec("rsi_14", "RSI(14)", "动量", "相对强弱指标", _rsi, {"n": 14}),
        FactorSpec("dist_high_60", "距60日高点", "位置", "越接近60日高点得分越高", _dist_high, {"n": 60}),
        FactorSpec("ma_gap_20", "均线偏离度", "位置", "收盘价相对20日均线的偏离", _ma_gap, {"n": 20}),
        FactorSpec("volume_ratio_20", "量比", "量价", "当日成交量相对20日均量的倍数", _volume_ratio, {"n": 20}),
        FactorSpec("amplitude_20", "低振幅", "波动", "20日振幅均值取负", _amplitude, {"n": 20}),
        FactorSpec("liquidity_20", "流动性", "量价", "20日平均成交额取对数", _liquidity, {"n": 20}),
    ]
}


def compute(name: str, data: dict[str, pd.DataFrame], **overrides) -> pd.DataFrame:
    spec = FACTORS[name]
    params = {**spec.params, **overrides}
    return spec.fn(data, **params)


def describe_all() -> list[dict]:
    return [
        {"name": f.name, "label": f.label, "category": f.category,
         "desc": f.desc, "params": f.params}
        for f in FACTORS.values()
    ]


def composite(names: list[str], data: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """等权合成多个因子：各自 z-score 后取平均。缺失值按"中性"处理。"""
    if not names:
        raise ValueError("至少选择一个因子")
    parts = [_zscore(compute(n, data)) for n in names]
    return sum(parts) / len(parts)
