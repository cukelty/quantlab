"""给历史回测补上"同池等权超额"（excess_cagr_vs_ew）。

新跑的回测会自动带这个字段；旧的 result.json 里没有，详情页就只剩那个会虚高 12pp 的
"超额年化"。这个脚本读回旧结果，用同一份行情重算等权基准，把两个字段写回 DB 和 result.json。

用法：cd backend && .venv/bin/python scripts/backfill_ew_excess.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.domains.backtest.engine import _benchmark_curve  # noqa: E402
from app.domains.backtest.metrics import compute_metrics  # noqa: E402
from app.domains.backtest.rules import CostConfig  # noqa: E402
from app.domains.backtest.service import _load_data  # noqa: E402
from app.infra.db import get_db  # noqa: E402


def main() -> None:
    with get_db() as db:
        rows = db.execute(
            "select id, strategy_id, universe, start_date, end_date, result_path, metrics "
            "from runs where status='success' and result_path is not null"
        ).fetchall()

    done = skipped = failed = 0
    for r in rows:
        path = settings.run_dir / r["result_path"]
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        m = data.get("metrics") or {}
        if m.get("excess_cagr_vs_ew") is not None:
            skipped += 1
            continue
        bench = data.get("benchmark") or ""
        if not str(bench).startswith("index:"):
            skipped += 1
            continue
        try:
            symbols = [s["symbol"] for s in (data.get("symbols") or [])]
            panel, used, _bias = _load_data(symbols, data["start"], data["end"], data["universe"])
            eq = pd.Series(
                [t["equity"] for t in data["timeline"]],
                index=pd.to_datetime([t["date"] for t in data["timeline"]]),
            )
            cfg = CostConfig(**{**CostConfig.from_settings().to_dict(), **(data.get("cost") or {})})
            bench_ew = _benchmark_curve(panel["close_adj"].reindex(columns=symbols),
                                        eq.index, cfg.initial_cash, "ew_bh")
            m2 = compute_metrics(eq, bench_ew, 0.0, int(m.get("trade_count") or 0),
                                 float(m.get("total_fees") or 0), cfg)
            m["benchmark_ew_cagr"] = m2.get("benchmark_cagr")
            m["excess_cagr_vs_ew"] = m2.get("excess_cagr")
            data["metrics"] = m
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with get_db() as db:
                db.execute("UPDATE runs SET metrics=? WHERE id=?",
                           (json.dumps(m, ensure_ascii=False), r["id"]))
            done += 1
            print(f"  ok {r['id']} {r['strategy_id']:<18} 同口径超额 {m2['excess_cagr']*100:+.2f}%")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  !! {r['id']} {r['strategy_id']}: {exc}")

    print(f"\n补齐 {done} 个，跳过 {skipped}，失败 {failed}")


if __name__ == "__main__":
    main()
