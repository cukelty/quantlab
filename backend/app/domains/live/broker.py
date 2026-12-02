"""Broker 抽象：回测、纸面、实盘共用同一份策略，只在"把订单交给谁"这一步分开。

为什么要这层：
回测按开盘价撮合、纸面按开盘价模拟、实盘要发给券商。三者前面 99% 的逻辑
（选股、定权重、算手数、先卖后买）完全一样，只有最后一步不同。如果各写一遍，
半年后必然出现"纸面赚钱实盘亏钱，因为算法早就漂了"。

所以这里只定义契约，具体实现分三种：
- PaperBroker   ：现有 paper 域，按开盘价模拟成交（暂未迁移，先标出来）
- ManualBroker  ：生成清单 → 人工在券商 APP 下单 → 回填成交（P0，风险最低）
- QmtBroker     ：xtquant 直连 MiniQMT（P1 只读对账 / P2 下单）

**契约里最重要的一条是 submit 必须幂等**：同一个 client_order_id 重复提交
只能产生一笔委托。断线重连、任务重跑都会走到这条路径，不幂等的代价是重复下单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class OrderIntent:
    """想做的交易。还没进券商，只是本地的意图。"""

    account_id: str
    symbol: str
    side: str                 # buy / sell
    shares: int
    ref_price: float          # 生成时的参考价（信号日开盘价）
    signal_date: str
    client_order_id: str = "" # 幂等键；留空则由 Broker 生成
    note: str = ""

    @property
    def amount(self) -> float:
        return round(self.shares * self.ref_price, 2)


@dataclass(frozen=True)
class Position:
    symbol: str
    shares: int
    cost: float               # 成本价，注意各券商复权口径不同，对账只对股数
    available: int | None = None   # 可卖数量（T+1 下与 shares 不同）


@dataclass(frozen=True)
class Asset:
    cash: float               # 可用资金
    market_value: float
    equity: float


@dataclass(frozen=True)
class OrderState:
    client_order_id: str
    broker_order_id: str | None
    status: str               # pending / submitted / partial / filled / cancelled / rejected
    filled_shares: int = 0
    filled_price: float | None = None
    message: str = ""


@dataclass
class Preview:
    """下单前的预览：给人看的，不产生任何副作用（除审计）。"""

    account_id: str
    signal_date: str
    equity: float
    cash: float
    orders: list[OrderIntent] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)   # [{order, reasons}]
    warnings: list[str] = field(default_factory=list)


class Broker(Protocol):
    name: str

    def query_asset(self, account_id: str) -> Asset: ...

    def query_positions(self, account_id: str) -> list[Position]: ...

    def submit(self, orders: list[OrderIntent]) -> list[OrderState]:
        """幂等：同 client_order_id 重复调用只应产生一笔委托。"""
        ...

    def cancel(self, client_order_id: str) -> None: ...

    def query_orders(self, account_id: str, since: str | None = None) -> list[OrderState]: ...
