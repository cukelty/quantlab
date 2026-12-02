"""因子分析服务：取数 → 算因子 → 出结论。同步执行（单标的池毫秒级完成）。"""
from __future__ import annotations

from app.domains.backtest.service import _load_data
from app.domains.factor import analysis, library
from app.domains.market.service import resolve_universe


def analyze(factor: str, start: str, end: str, universe: str = "demo",
            horizon: int = 5, groups: int = 5, params: dict | None = None,
            factors: list[str] | None = None) -> dict:
    if factors:
        label = " + ".join(library.FACTORS[n].label for n in factors)
    else:
        if factor not in library.FACTORS:
            raise ValueError(f"未知因子: {factor}")
        label = library.FACTORS[factor].label

    symbols = [s.symbol for s in resolve_universe(universe)]
    # _load_data 返回 (panel, 有效标的, 偏差)；第三项这里是 bias，不影响 IC 计算，
    # 但不接就会 ValueError——这个解包曾经长期错着，因子实验室整页 500。
    panel, used, _bias = _load_data(symbols, start, end, universe)
    close_adj = panel["close_adj"]

    fv = (library.composite(factors, panel) if factors
          else library.compute(factor, panel, **(params or {})))

    ic = analysis.ic_series(fv, close_adj, horizon)
    layered = analysis.layered_portfolio(fv, close_adj, groups, horizon)

    return {
        "factor": factor or ",".join(factors or []),
        "label": label,
        "universe": universe,
        "symbols": len(used),
        "start": str(close_adj.index[0].date()),
        "end": str(close_adj.index[-1].date()),
        "horizon": horizon,
        "groups": groups,
        "ic": analysis.summarize_ic(ic, horizon),
        "ic_series": [{"date": str(d.date()), "ic": round(float(v), 4)}
                      for d, v in ic.items()],
        "ic_decay": analysis.ic_decay(fv, close_adj),
        "ic_monthly": analysis.ic_monthly(ic),
        "ic_hist": analysis.ic_histogram(ic),
        "layers": {
            "nav": [{"date": str(d.date()), **{k: round(float(v), 4) for k, v in row.items()}}
                    for d, row in layered["nav"].iterrows()],
            "group_returns": layered["group_returns"],
            "monotonicity": layered["monotonicity"],
        },
    }
