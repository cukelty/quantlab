"""市场注册表：把"多市场"从口号变成一处显式的配置。

当前只有 A 股（cn）真正接通。港股/美股预留了结构：
- 存储层已按 market=xx/freq=1d 分区，加市场不需要改存储代码
- 交易规则在 backtest/rules.py 里按 board 分派，扩市场时加一组 BoardRules 即可
- 未接通的市场在这里显式标 `enabled=False` 并给出原因，避免"看起来支持其实空转"
"""
from __future__ import annotations

MARKETS: dict[str, dict] = {
    "cn": {
        "name": "A 股",
        "enabled": True,
        "currency": "CNY",
        "board": "SH/SZ/BJ",
        "rules": "T+1、涨跌停 10%/20%/30%、整手 100、印花税卖出 0.1%",
        "calendar": "baostock → 已落库并集 → 工作日降级",
        "provider": "akshare(新浪) / baostock",
    },
    "hk": {
        "name": "港股",
        "enabled": False,
        "currency": "HKD",
        "board": "HKEX",
        "rules": "T+0、无涨跌停、每手股数按标的、印花税双边 0.1%",
        "calendar": "HKEX 交易日历（未接入）",
        "reason": "免费数据源不稳定，规则层也需独立的 BoardRules；结构已预留",
    },
    "us": {
        "name": "美股",
        "enabled": False,
        "currency": "USD",
        "board": "NYSE/NASDAQ",
        "rules": "T+0、无涨跌停、1 股起、无印花税、有 SEC 费",
        "calendar": "NYSE 交易日历（未接入）",
        "reason": "同上；另需处理复权与拆股口径差异",
    },
}


def list_markets() -> list[dict]:
    return [{"market": k, **v} for k, v in MARKETS.items()]


def require(market: str) -> dict:
    m = MARKETS.get(market)
    if not m:
        raise ValueError(f"未知市场: {market}")
    if not m["enabled"]:
        raise ValueError(f"{m['name']}尚未接入：{m.get('reason', '')}")
    return m
