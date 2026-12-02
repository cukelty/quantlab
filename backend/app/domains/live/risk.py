"""实盘风控：在 Broker 外面一层，任何订单进券商之前必须过这里。

为什么放在 Broker 外层而不是内层：
Broker 的职责是"把订单送出去"，风控的职责是"决定能不能送"。混在一起的结果是
换一家券商就要重写一遍风控——而风控恰恰是最不能重写的东西。

所有检查都返回**拒绝原因列表**而不是抛异常：拒单是正常业务，不是错误。
一次预览里可能三条通过两条被拒，被拒的要有明确原因给用户看。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.domains.live.broker import OrderIntent


@dataclass(frozen=True)
class RiskLimits:
    """默认值刻意保守。要放宽必须改这里并留审计——改限额本身也该被记录。"""

    max_order_value: float = 50_000.0      # 单笔金额上限
    max_daily_value: float = 200_000.0     # 单日累计成交额上限
    max_orders_per_day: int = 50           # 单日委托笔数上限
    max_position_pct: float = 0.20         # 单票市值占净值上限
    max_price_deviation: float = 0.03      # 参考价与最新价偏离上限
    max_buy_cash_ratio: float = 1.0        # 买入总额不得超过可用资金的这个比例


@dataclass
class RiskContext:
    equity: float
    cash: float
    positions: dict[str, int]              # symbol -> 当前股数
    latest_price: dict[str, float]         # symbol -> 最新价
    daily_submitted_value: float = 0.0     # 当日已提交金额
    daily_order_count: int = 0             # 当日已提交笔数


def check(orders: list[OrderIntent], ctx: RiskContext, limits: RiskLimits) -> tuple[list[OrderIntent], list[dict]]:
    """逐条检查，返回 (通过的, 被拒的)。被拒的带 reasons 供前端展示。"""
    passed: list[OrderIntent] = []
    rejected: list[dict] = []

    running_value = ctx.daily_submitted_value
    running_count = ctx.daily_order_count
    # 买入要占用现金，卖出会释放现金；按顺序模拟，避免"三笔买单各自都不超限、合起来超了"
    running_cash = ctx.cash

    for od in orders:
        reasons: list[str] = []
        px = ctx.latest_price.get(od.symbol, od.ref_price)

        if od.shares <= 0:
            reasons.append("股数必须大于 0")

        # 价格偏离：信号日和下单日之间跳空太大时，参考价已经不代表现实
        if px > 0 and od.ref_price > 0:
            dev = abs(od.ref_price - px) / px
            if dev > limits.max_price_deviation:
                reasons.append(
                    f"参考价 {od.ref_price:.2f} 与最新价 {px:.2f} 偏离 {dev:.1%}，超过 {limits.max_price_deviation:.0%}"
                )

        if od.amount > limits.max_order_value:
            reasons.append(f"单笔金额 {od.amount:,.0f} 超过上限 {limits.max_order_value:,.0f}")

        if running_count + 1 > limits.max_orders_per_day:
            reasons.append(f"当日委托笔数将达 {running_count + 1}，超过上限 {limits.max_orders_per_day}")

        if running_value + od.amount > limits.max_daily_value:
            reasons.append(f"当日累计金额将达 {running_value + od.amount:,.0f}，超过上限 {limits.max_daily_value:,.0f}")

        if od.side == "sell":
            held = ctx.positions.get(od.symbol, 0)
            if od.shares > held:
                reasons.append(f"卖出 {od.shares} 股超过持仓 {held} 股")
        elif od.side == "buy":
            need = od.amount
            if need > running_cash * limits.max_buy_cash_ratio:
                reasons.append(f"买入需 {need:,.0f} 元，可用资金只有 {running_cash:,.0f} 元")
            else:
                running_cash -= need
            # 单票集中度：买入后的市值不能超过净值的一定比例
            if ctx.equity > 0:
                after = (ctx.positions.get(od.symbol, 0) + od.shares) * px
                if after / ctx.equity > limits.max_position_pct:
                    reasons.append(
                        f"买入后 {od.symbol} 占净值 {after / ctx.equity:.1%}，超过上限 {limits.max_position_pct:.0%}"
                    )
        else:
            reasons.append(f"未知方向 {od.side}")

        if reasons:
            rejected.append({"order": od, "reasons": reasons})
        else:
            passed.append(od)
            running_value += od.amount
            running_count += 1

    return passed, rejected
