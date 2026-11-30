"""A 股交易规则与成本模型。

这些细节如果模拟不对，回测收益可以和真实差出一倍以上，
所以单独抽成模块，方便单测和后续替换（港股/美股/加密各有自己的 rules）。
"""
from __future__ import annotations

import math

from dataclasses import asdict, dataclass

from app.core.config import settings
from app.domains.market.providers import board_of, price_limit_pct


@dataclass
class CostConfig:
    initial_cash: float = 1_000_000.0
    commission_rate: float = 0.00025     # 佣金 万2.5
    commission_min: float = 5.0          # 单笔最低 5 元
    stamp_duty_rate: float = 0.001       # 印花税，仅卖出
    transfer_fee_rate: float = 0.00001   # 过户费（沪深双向）
    slippage_bps: float = 5.0            # 滑点，万分之几（单边）
    max_volume_participation: float = 0.1  # 单日最多吃掉当日成交量的 10%
    lot_size: int = 100
    min_trade_value: float = 1000.0      # 低于该金额不调仓，抑制无效换手
    # 平方根冲击成本：impact = coef_bps * sqrt(成交额/当日成交额) * 成交额
    # 50bps 对应"吃掉 1% 日成交额约 5bp、10% 约 16bp"，与经验值量级相符
    impact_coef_bps: float = 50.0
    # 连续多少个交易日没有行情就认定"已经不在市场上了"（退市/摘牌/长期停牌），
    # 按最后有效价清算。不退市也要防：价格冻结的持仓会让净值看起来一动不动，
    # 而真实世界它可能已经跌到脚踝。
    delist_days: int = 10

    @classmethod
    def from_settings(cls) -> "CostConfig":
        return cls(
            initial_cash=settings.initial_cash,
            commission_rate=settings.commission_rate,
            commission_min=settings.commission_min,
            stamp_duty_rate=settings.stamp_duty_rate,
            transfer_fee_rate=settings.transfer_fee_rate,
            slippage_bps=settings.slippage_bps,
            max_volume_participation=settings.max_volume_participation,
            lot_size=settings.lot_size,
            impact_coef_bps=settings.impact_coef_bps,
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BoardRules:
    limit_pct: float
    lot_size: int = 100
    t_plus_1: bool = True


ST_LIMIT_PCT = 0.05


def board_rules(symbol: str) -> BoardRules:
    _, board = board_of(symbol)
    return BoardRules(limit_pct=price_limit_pct(symbol, board))


def limit_pct_of(symbol: str, is_st: bool = False) -> float:
    """当日涨跌幅上限。

    ST 的影响只存在于主板：注册制后创业板/科创板的 ST 仍是 20%，
    北交所 30%，都不受戴帽影响。
    """
    _, board = board_of(symbol)
    if board in ("star", "chinext"):
        return 0.20
    if board == "bse":
        return 0.30
    return ST_LIMIT_PCT if is_st else 0.10


def limit_up_price(prev_close: float, symbol: str, limit_pct: float | None = None) -> float:
    pct = limit_pct if limit_pct is not None else board_rules(symbol).limit_pct
    return round(prev_close * (1 + pct) + 1e-8, 2)


def limit_down_price(prev_close: float, symbol: str, limit_pct: float | None = None) -> float:
    pct = limit_pct if limit_pct is not None else board_rules(symbol).limit_pct
    return round(prev_close * (1 - pct) + 1e-8, 2)


def is_limit_up(price: float, prev_close: float, symbol: str,
                limit_pct: float | None = None) -> bool:
    if prev_close <= 0:
        return False
    return price >= limit_up_price(prev_close, symbol, limit_pct) * 0.999


def is_limit_down(price: float, prev_close: float, symbol: str,
                  limit_pct: float | None = None) -> bool:
    if prev_close <= 0:
        return False
    return price <= limit_down_price(prev_close, symbol, limit_pct) * 1.001


def buy_cost(value: float, cfg: CostConfig) -> float:
    commission = max(value * cfg.commission_rate, cfg.commission_min)
    return commission + value * cfg.transfer_fee_rate


def sell_cost(value: float, cfg: CostConfig) -> float:
    commission = max(value * cfg.commission_rate, cfg.commission_min)
    return commission + value * cfg.transfer_fee_rate + value * cfg.stamp_duty_rate


def impact_cost(value: float, day_amount: float, cfg: CostConfig) -> float:
    """平方根冲击成本：大资金无法按"所见即所得"的价格成交。

    value      本次成交金额
    day_amount 当日该标的成交额（缺失时退化为 0，即不计冲击）
    """
    coef = cfg.impact_coef_bps
    if coef <= 0 or not day_amount or not math.isfinite(float(day_amount)) or day_amount <= 0:
        return 0.0
    participation = min(float(value) / float(day_amount), 1.0)
    return coef / 10000.0 * math.sqrt(participation) * float(value)


def exec_price(price: float, side: str, cfg: CostConfig) -> float:
    slip = cfg.slippage_bps / 10000
    return price * (1 + slip) if side == "buy" else price * (1 - slip)


def round_lot(shares: float, lot: int) -> int:
    return int(shares // lot * lot) if shares > 0 else 0


def max_shares_by_volume(volume: float, cfg: CostConfig) -> int:
    return round_lot(volume * cfg.max_volume_participation, cfg.lot_size)


__all__ = [
    "CostConfig", "BoardRules", "board_rules", "is_limit_up", "is_limit_down",
    "buy_cost", "sell_cost", "exec_price", "round_lot", "max_shares_by_volume",
]
