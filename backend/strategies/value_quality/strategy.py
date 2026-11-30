"""低估值 + 高 ROE（PB 与 ROE 双排序）。

PB 用的是**当期原始收盘价**除以 PIT 的每股净资产：净资产是公告日的账面值，
价格是当天的市价，两边都对齐到"当天能看到的信息"。
这里不能用复权价 —— 复权价被公司行为改过尺度，和 bps 不在一个量纲上。
"""
import numpy as np
import pandas as pd


class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close"]                    # 原始价：和 bps 同量纲
        bps = ctx.data["fund_bps"]
        roe = ctx.data["fund_roe"]

        pb = px / bps.where(bps > 0)
        live = pb.notna() & roe.notna() & (roe >= float(ctx.params.get("min_roe") or 0))
        max_pb = float(ctx.params.get("max_pb") or 0)
        if max_pb > 0:
            live &= pb <= max_pb

        # 便宜（PB 排名靠前）和赚钱（ROE 排名靠前）都要，加权后取前 top_n
        w = float(ctx.params.get("w_value") or 0.6)
        cheap = pb.rank(axis=1, ascending=True)
        good = roe.rank(axis=1, ascending=False)
        score = cheap * w + good * (1 - w)
        score = score.where(live)

        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        idx = score.index.intersection(dates)
        return score.loc[idx].rank(axis=1, ascending=True).le(int(ctx.params["top_n"]))
