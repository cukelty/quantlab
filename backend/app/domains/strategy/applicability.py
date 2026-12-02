"""策略的适用域：这个结论是在哪个池子、哪段时间、多大误差下得到的。

为什么值得单独一个模块：
"年化 15.26%" 这种数字，离开"哪个池子"就没有意义。同一个策略在 hs300 上是这个数，
换到 zz500 可能直接翻负（`docs/32` 就是一次现成的例子）。
把适用域写进 `meta.json`，再在回测详情里跟当前 universe 比对，就能在界面上拦住
"拿大盘股的结论去跑中盘股"这种静默外推——而不是靠人记得。

字段约定（写在 meta.json 顶层，不影响老策略）：

    "applicability": {
      "verdict": "robust" | "pool_specific" | "negative" | "benchmark",
      "pools": ["index:000300", "index:000905"],   # 实测过的池子；空 = 不限制
      "window": ["2019-01-01", "2026-11-30"],
      "summary": "一句话结论",
      "uncertainty": "±5pp（成分单日快照）",        # 可空
      "evidence": ["docs/32", "<run_id>"]
    }

`pools` 记的是**跑过**的池子，不是**验证过**的池子；结论写在 `summary` 里。
两者混在一起才是骗人的开始。
"""
from __future__ import annotations

VERDICTS = ("robust", "pool_specific", "negative", "benchmark")

# 别名与 index: 形式必须视为同一个池子，否则 hs300 跑的结论会对不上 index:000300 的配置
ALIASES = {"hs300": "index:000300", "zz500": "index:000905", "zz1000": "index:000852"}


def normalize_pool(universe: str | None) -> str:
    u = (universe or "").strip()
    return ALIASES.get(u, u)


def matches_pool(universe: str | None, pools: list[str] | None) -> bool:
    """当前回测的池子是否落在策略实测过的范围内。

    - `pools` 为空 → 视为不限制（基准类策略、以及还没做适用域标注的老策略）；
    - `custom:` 只在完全相同的自定义清单下才算命中——子集不是同一个池子，
      拿全池的结论去跑子集，同样是外推。
    """
    if not pools:
        return True
    return normalize_pool(universe) in {normalize_pool(p) for p in pools}
