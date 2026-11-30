"""内置策略模板。

作用：新策略从这里"改参数"起步，而不是从空白文件起步。
每个模板都是可运行的完整策略，同时是 ctx 接口的活文档。
"""
from __future__ import annotations

TEMPLATES: dict[str, dict] = {
    "buy_hold": {
        "name": "等权买入持有",
        "description": "基准策略：全池等权持有，用于对照。",
        "params_schema": {
            "type": "object",
            "properties": {},
        },
        "code": '''"""等权买入持有（基准策略）"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        return pd.DataFrame(True, index=ctx.calendar, columns=px.columns)
''',
    },
    "mom_20d": {
        "name": "20 日动量轮动",
        "description": "按过去 N 日涨幅排序，持有最强的 top_n 只，定期调仓。",
        "params_schema": {
            "type": "object",
            "properties": {
                "lookback": {"type": "integer", "title": "动量回看天数", "default": 20,
                             "minimum": 5, "maximum": 250},
                "top_n": {"type": "integer", "title": "持仓只数", "default": 10,
                          "minimum": 1, "maximum": 50},
                "rebalance": {"type": "string", "title": "调仓频率", "default": "weekly",
                              "enum": ["daily", "weekly", "monthly"]},
            },
            "required": ["lookback", "top_n", "rebalance"],
        },
        "code": '''"""20 日动量轮动（截面选股）"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        mom = px.pct_change(int(ctx.params["lookback"]), fill_method=None)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        score = mom.loc[mom.index.intersection(dates)]
        return score.rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
''',
    },
    "dual_ma": {
        "name": "双均线趋势",
        "description": "短期均线上穿长期均线且价格在长期均线之上时持有，等权。",
        "params_schema": {
            "type": "object",
            "properties": {
                "fast": {"type": "integer", "title": "短均线", "default": 20,
                         "minimum": 2, "maximum": 120},
                "slow": {"type": "integer", "title": "长均线", "default": 60,
                         "minimum": 5, "maximum": 250},
                "rebalance": {"type": "string", "title": "调仓频率", "default": "weekly",
                              "enum": ["daily", "weekly", "monthly"]},
            },
            "required": ["fast", "slow", "rebalance"],
        },
        "code": '''"""双均线趋势（时序 + 等权）"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        fast = px.rolling(int(ctx.params["fast"])).mean()
        slow = px.rolling(int(ctx.params["slow"])).mean()
        ok = (fast > slow) & (px > slow)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        return ok.loc[ok.index.intersection(dates)]
''',
    },
    "multi_factor": {
        "name": "三因子打分",
        "description": "动量 + 短期反转 + 低波动，横截面 zscore 加权打分选股。",
        "params_schema": {
            "type": "object",
            "properties": {
                "top_n": {"type": "integer", "title": "持仓只数", "default": 10,
                          "minimum": 1, "maximum": 50},
                "w_mom": {"type": "number", "title": "动量权重", "default": 0.5,
                          "minimum": 0, "maximum": 2},
                "w_rev": {"type": "number", "title": "反转权重", "default": 0.3,
                          "minimum": 0, "maximum": 2},
                "w_vol": {"type": "number", "title": "低波权重", "default": 0.2,
                          "minimum": 0, "maximum": 2},
                "rebalance": {"type": "string", "title": "调仓频率", "default": "weekly",
                              "enum": ["daily", "weekly", "monthly"]},
            },
            "required": ["top_n", "w_mom", "w_rev", "w_vol", "rebalance"],
        },
        "code": '''"""三因子打分（动量 + 反转 + 低波）"""
import pandas as pd


def _z(df: pd.DataFrame) -> pd.DataFrame:
    mu = df.mean(axis=1)
    sd = df.std(axis=1).replace(0, pd.NA)
    return df.sub(mu, axis=0).div(sd, axis=0)


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        ret = px.pct_change(fill_method=None)
        mom = px.pct_change(60, fill_method=None)
        rev = -px.pct_change(5, fill_method=None)
        vol = ret.rolling(20).std()
        score = (_z(mom) * float(ctx.params["w_mom"])
                 + _z(rev) * float(ctx.params["w_rev"])
                 - _z(vol) * float(ctx.params["w_vol"]))
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = score.loc[score.index.intersection(dates)]
        return s.rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
''',
    },
    "rsi_reversal": {
        "name": "RSI 超卖反转",
        "description": "RSI 最低的一批标的视为超卖，等权持有，等待均值回归。",
        "params_schema": {
            "type": "object",
            "properties": {
                "window": {"type": "integer", "title": "RSI 窗口", "default": 14,
                           "minimum": 5, "maximum": 60},
                "top_n": {"type": "integer", "title": "持仓只数", "default": 10,
                          "minimum": 1, "maximum": 50},
                "rebalance": {"type": "string", "title": "调仓频率", "default": "weekly",
                              "enum": ["daily", "weekly", "monthly"]},
            },
            "required": ["window", "top_n", "rebalance"],
        },
        "code": '''"""RSI 超卖反转"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]
        n = int(ctx.params["window"])
        delta = px.diff()
        up = delta.clip(lower=0).rolling(n).mean()
        down = (-delta.clip(upper=0)).rolling(n).mean()
        rs = up / down.replace(0, pd.NA)
        rsi = 100 - 100 / (1 + rs)
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = rsi.loc[rsi.index.intersection(dates)]
        return s.rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
''',
    },
    "quality_value": {
        "name": "PIT 质量+成长（财务）",
        "description": "用已公布财报选股：ROE 与净利润同比都在前列的标的等权持有。"
                       "财务面板按公告日对齐（PIT），不会用到当时还没披露的数字。",
        "fundamentals": ["roe", "profit_yoy", "revenue_yoy"],
        "params_schema": {
            "type": "object",
            "properties": {
                "top_n": {"type": "integer", "title": "持仓只数", "default": 20,
                          "minimum": 5, "maximum": 100},
                "min_roe": {"type": "number", "title": "ROE 下限（%）", "default": 8.0},
                "rebalance": {"type": "string", "title": "调仓频率", "default": "monthly",
                              "enum": ["weekly", "monthly", "quarterly"]},
            },
            "required": ["top_n", "min_roe", "rebalance"],
        },
        "code": '''"""PIT 质量+成长：ROE 与利润增速双排序"""
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        roe = ctx.data["fund_roe"]
        yoy = ctx.data["fund_profit_yoy"]

        # 财务面板已按公告日 ffilled：每一格都只含"那天已经公布"的数字。
        # 没财报的格子是 NaN，不猜不填，直接排除。
        ok = roe.notna() & yoy.notna() & (roe >= float(ctx.params["min_roe"]))
        score = roe.rank(axis=1, ascending=False) + yoy.rank(axis=1, ascending=False)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = score.loc[score.index.intersection(dates)]
        m = ok.loc[ok.index.intersection(dates)]
        s = s.where(m)
        return s.rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
''',
    },
}
