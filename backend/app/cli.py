"""命令行入口：用于纯终端环境（服务器 / cron / CI）。

用法：
    python -m app.cli fetch --universe demo --size 30 --start 2021-01-01
    python -m app.cli status
    python -m app.cli backtest --strategy mom_20d --start 2021-01-01
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from app.core.config import settings
from app.domains.strategy.service import seed_defaults
from app.infra.db import init_db
from app.infra.tasks import TaskContext


def _bootstrap() -> None:
    settings.ensure_dirs()
    init_db()
    seed_defaults()


def cmd_fetch(args) -> int:
    from app.domains.market import service as market

    ctx = TaskContext(task_id="cli", payload={})
    payload = {"universe": args.universe, "provider": args.provider,
               "start": args.start, "end": args.end or date.today().isoformat(),
               "sample_size": args.size}
    result = market.run_update(ctx, payload)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["updated"] else 1


def cmd_status(args) -> int:
    from app.domains.market.storage import coverage

    print(json.dumps(coverage(), ensure_ascii=False, indent=2))
    return 0


def cmd_backtest(args) -> int:
    from app.domains.backtest import service as bt
    from app.domains.strategy import service as strategy

    meta = strategy.get_strategy(args.strategy)
    params = strategy.defaults_from_schema(meta.get("params_schema") or {})
    result = bt.run_backtest_task(
        TaskContext(task_id="cli", payload={}),
        {"strategy_id": args.strategy, "params": params, "universe": args.universe,
         "start": args.start, "end": args.end or date.today().isoformat(), "cost": {}},
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_symbols(args) -> int:
    from app.domains.market import universe_sync

    out = {}
    if args.action in ("sync", "all"):
        out["symbols"] = universe_sync.sync_symbols()
    if args.action in ("delisted", "all"):
        out["delisted"] = universe_sync.sync_delisted()
    out["stats"] = universe_sync.symbol_stats()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_universe(args) -> int:
    from app.domains.market import universe_sync

    if args.action == "snapshot":
        out = universe_sync.snapshot_index(args.index, args.name)
    elif args.action == "stats":
        out = universe_sync.symbol_stats()
    else:
        out = sector_help()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_index(args) -> int:
    from app.domains.market import index_sync

    # 允许写成 `index sync 000300`，别让一个多余的动词换来一堆报错
    raw = [c for c in (args.codes or []) if c != "sync"]
    codes = raw or list(index_sync.KNOWN)
    out = []
    for code in codes:
        try:
            out.append(index_sync.sync_index(code))
        except Exception as exc:  # noqa: BLE001
            out.append({"code": code, "error": str(exc)[:200]})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_fundamentals(args) -> int:
    from app.domains.market import fundamentals

    if args.status:
        print(json.dumps(fundamentals.status(), ensure_ascii=False, indent=2))
        return 0
    out = fundamentals.sync_range(args.start_year, args.end_year,
                                 progress=lambda p, m: print(f"[{p:5.1f}%] {m}", flush=True))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_audit(args) -> int:
    from app.domains.market import audit

    if args.summary:
        print(json.dumps(audit.summary(), ensure_ascii=False, indent=2))
        return 0
    syms = [x.strip() for x in (args.symbols or "").split(",") if x.strip()] or None
    out = audit.audit_all(syms, progress=lambda p, m: print(f"[{p:5.1f}%] {m}", flush=True))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def sector_help() -> dict:
    return {"usage": ["universe snapshot 000300", "universe snapshot 000905 --name zz500",
                      "universe stats"]}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="quantlab", description="QuantLab CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="拉取行情数据")
    f.add_argument("--universe", default="demo")
    f.add_argument("--provider", default="auto")
    f.add_argument("--start", default="2021-01-01")
    f.add_argument("--end", default=None)
    f.add_argument("--size", type=int, default=30)
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("status", help="数据覆盖情况")
    s.set_defaults(func=cmd_status)

    b = sub.add_parser("backtest", help="命令行跑一次回测")
    b.add_argument("--strategy", required=True)
    b.add_argument("--universe", default="demo")
    b.add_argument("--start", default="2021-01-01")
    b.add_argument("--end", default=None)
    b.set_defaults(func=cmd_backtest)

    sym = sub.add_parser("symbols", help="同步全市场标的清单 / 退市名单")
    sym.add_argument("action", choices=["sync", "delisted", "all"], default="all", nargs="?")
    sym.set_defaults(func=cmd_symbols)

    uni = sub.add_parser("universe", help="成分股快照（PIT 来源）")
    uni.add_argument("action", choices=["snapshot", "stats"], default="stats", nargs="?")
    uni.add_argument("index", nargs="?", default="000300")
    uni.add_argument("--name", default=None)
    uni.set_defaults(func=cmd_universe)

    fu = sub.add_parser("fundamentals", help="同步 PIT 财务数据（按报告期）")
    fu.add_argument("start_year", nargs="?", type=int, default=2019)
    fu.add_argument("end_year", nargs="?", type=int, default=None)
    fu.add_argument("--status", action="store_true", help="只看现状，不拉数据")
    fu.set_defaults(func=cmd_fundamentals)

    au = sub.add_parser("audit", help="行情体检（回测数据门禁）")
    au.add_argument("symbols", nargs="?", default=None, help="逗号分隔；不给=全部")
    au.add_argument("--summary", action="store_true", help="只看上次体检结果")
    au.set_defaults(func=cmd_audit)

    idx = sub.add_parser("index", help="同步指数日线（给基准用）")
    idx.add_argument("codes", nargs="*", default=None,
                     help="指数代码，如 000300 000905；不给则同步常用几只")
    idx.set_defaults(func=cmd_index)

    args = p.parse_args(argv)
    _bootstrap()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
