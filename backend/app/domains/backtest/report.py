"""可打印的回测报告：服务端生成一份自包含 HTML。

为什么不用 PDF 库：环境里没有 chromium/playwright，装一套无头浏览器只为截图
代价过大。HTML + 打印样式在任何浏览器里 Cmd+P → 存为 PDF 即可，效果可控，
而且报告本身还能直接当网页分享。

含三部分：核心指标、净值/基准曲线（内联 SVG，不依赖 JS）、年度与月度明细。
"""
from __future__ import annotations

import html
from datetime import datetime

W = 980
H = 320
PAD = 46


def _downsample(points: list[tuple[str, float]], limit: int = 720) -> list[tuple[str, float]]:
    if len(points) <= limit:
        return points
    step = len(points) / limit
    return [points[int(i * step)] for i in range(limit)]


def _svg(timeline: list[dict]) -> str:
    if not timeline:
        return "<p class='muted'>无净值数据</p>"

    eq = [(t["date"], float(t["equity"])) for t in timeline]
    bm = [(t["date"], float(t.get("benchmark") or t["equity"])) for t in timeline]
    eq, bm = _downsample(eq), _downsample(bm)

    lo = min(min(v for _, v in eq), min(v for _, v in bm))
    hi = max(max(v for _, v in eq), max(v for _, v in bm))
    span = (hi - lo) or 1.0
    n = max(len(eq) - 1, 1)

    def pts(series):
        return " ".join(
            f"{PAD + i * (W - 2 * PAD) / n:.1f},{(H - PAD) - (v - lo) / span * (H - 2 * PAD):.1f}"
            for i, (_, v) in enumerate(series)
        )

    grid = []
    for k in range(5):
        y = PAD / 2 + k * (H - PAD) / 4
        val = hi - k * span / 4
        grid.append(
            f"<line x1='{PAD}' y1='{y:.1f}' x2='{W - 18}' y2='{y:.1f}' stroke='#1e293b'/>"
            f"<text x='6' y='{y + 4:.1f}' fill='#64748b' font-size='11'>{val / 10000:.0f}万</text>"
        )

    return f"""
<svg viewBox="0 0 {W} {H}" width="100%" height="auto" role="img" aria-label="净值曲线">
  <rect width="{W}" height="{H}" fill="#0b1220"/>
  {''.join(grid)}
  <polyline points="{pts(bm)}" fill="none" stroke="#64748b" stroke-width="1.4" stroke-dasharray="4 3"/>
  <polyline points="{pts(eq)}" fill="none" stroke="#3b82f6" stroke-width="2"/>
  <text x="{W - 210}" y="20" fill="#94a3b8" font-size="12">— 策略净值</text>
  <text x="{W - 110}" y="20" fill="#64748b" font-size="12">-- 基准</text>
</svg>"""


def _pct(v) -> str:
    if v is None:
        return "—"
    return f"{v * 100:.2f}%"


def render(run: dict, metrics: dict, result: dict, shared: bool = False) -> str:
    strat = result.get("strategy") or {}
    name = html.escape(str(strat.get("name") or run.get("strategy_id") or ""))
    yearly = result.get("yearly") or []
    monthly = result.get("monthly") or []

    metrics_rows = [
        ("年化收益", _pct(metrics.get("annual_return"))),
        ("夏普比率", f"{metrics.get('sharpe', 0):.3f}"),
        ("最大回撤", _pct(metrics.get("max_drawdown"))),
        ("超额年化", _pct(metrics.get("excess_cagr"))),
        ("信息比率", f"{metrics.get('information_ratio', 0) or 0:.3f}"),
        ("年换手", f"{metrics.get('annual_turnover', 0) or 0:.1f}×"),
        ("交易笔数", f"{metrics.get('trade_count', 0):,}"),
        ("累计费用", f"{metrics.get('total_fees', 0):,.0f}"),
        ("基准年化", _pct(metrics.get("benchmark_cagr"))),
        ("期末权益", f"{metrics.get('final_equity', 0):,.0f}"),
    ]
    m_html = "".join(
        f"<div class='metric'><div class='k'>{k}</div><div class='v'>{v}</div></div>"
        for k, v in metrics_rows
    )

    y_html = "".join(
        f"<tr><td>{y.get('year')}</td><td class='{'pos' if (y.get('ret') or 0) >= 0 else 'neg'}'>"
        f"{_pct(y.get('ret'))}</td><td>{_pct(y.get('benchmark'))}</td>"
        f"<td class='neg'>{_pct(y.get('maxdd'))}</td></tr>"
        for y in yearly
    )

    years = sorted({m.get("year") for m in monthly})
    month_cells = []
    for y in years:
        row = {m["month"]: m["ret"] for m in monthly if m["year"] == y}
        cells = "".join(
            f"<td class='{'pos' if (row.get(i) or 0) >= 0 else 'neg'}'>"
            f"{(row[i] * 100):.1f}</td>" if i in row else "<td class='muted'>·</td>"
            for i in range(1, 13)
        )
        month_cells.append(f"<tr><td>{y}</td>{cells}</tr>")

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{name} · 回测报告 {run.get('id')}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; padding:28px 34px; background:#070d18; color:#e2e8f0;
         font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif; }}
  h1 {{ font-size:21px; margin:0 0 6px; }}
  .sub {{ color:#7f90b0; font-size:12.5px; margin-bottom:20px; }}
  .mono {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; }}
  .metrics {{ display:grid; grid-template-columns:repeat(5,1fr); gap:10px; margin:18px 0 22px; }}
  .metric {{ background:#0d1626; border:1px solid #16213a; border-radius:8px; padding:10px 12px; }}
  .metric .k {{ color:#7f90b0; font-size:11.5px; }}
  .metric .v {{ font-size:17px; margin-top:3px; font-variant-numeric:tabular-nums; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; margin-top:8px; }}
  th, td {{ padding:5px 8px; text-align:right; border-bottom:1px solid #131d33; }}
  th:first-child, td:first-child {{ text-align:left; }}
  th {{ color:#7f90b0; font-weight:500; }}
  .badge {{ font-size:11.5px; background:#1e3a5f; color:#93c5fd; border-radius:999px;
            padding:2px 9px; vertical-align:middle; margin-left:8px; }}
  .pos {{ color:#22c55e; }} .neg {{ color:#ef4444; }} .muted {{ color:#475569; }}
  h2 {{ font-size:14.5px; margin:24px 0 6px; color:#c7d2e0; }}
  .card {{ background:#0b1220; border:1px solid #16213a; border-radius:10px; padding:14px 16px; }}
  .foot {{ color:#475569; font-size:11.5px; margin-top:26px; border-top:1px solid #131d33; padding-top:10px; }}
  @media print {{
    body {{ background:#fff; color:#111; padding:0; }}
    .card, .metric {{ background:#fff; border-color:#ddd; }}
    .pos {{ color:#067a3a; }} .neg {{ color:#b91c1c; }}
    .muted, .foot, .sub {{ color:#666; }}
    table th, table td {{ border-color:#e5e5e5; }}
  }}
</style></head>
<body>
  <h1>{name} · 回测报告{' <span class="badge">只读分享</span>' if shared else ''}</h1>
  <div class="sub">
    <span class="mono">{run.get('id')}</span> ·
    {run.get('start_date')} ~ {run.get('end_date')} ·
    标的池 {html.escape(str(run.get('universe') or ''))} ·
    引擎 {html.escape(str(metrics.get('engine', 'loop')))} ·
    基准口径 {html.escape(str(metrics.get('benchmark_mode', 'ew_bh')))} ·
    数据快照 <span class="mono">{html.escape(str(run.get('data_snapshot') or ''))}</span>
  </div>

  <div class="metrics">{m_html}</div>

  <h2>净值与基准</h2>
  <div class="card">{_svg(result.get("timeline") or [])}</div>

  <h2>分年度</h2>
  <div class="card"><table>
    <thead><tr><th>年度</th><th>策略</th><th>基准</th><th>年内最大回撤</th></tr></thead>
    <tbody>{y_html or '<tr><td colspan="4" class="muted">无数据</td></tr>'}</tbody>
  </table></div>

  <h2>月度收益（%）</h2>
  <div class="card"><table>
    <thead><tr><th>年度</th>{''.join(f'<th>{i}月</th>' for i in range(1, 13))}</tr></thead>
    <tbody>{''.join(month_cells) or '<tr><td colspan="13" class="muted">无数据</td></tr>'}</tbody>
  </table></div>

  <div class="foot">
    由 QuantLab 生成 · {datetime.now().strftime('%Y-%m-%d %H:%M')} ·
    引擎版本 {html.escape(str(result.get('engine_version') or ''))} ·
    浏览器 Cmd/Ctrl+P 可直接存为 PDF
  </div>
</body></html>"""
