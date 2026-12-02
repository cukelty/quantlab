import { ArrowLeftOutlined, DeleteOutlined, DownloadOutlined, LinkOutlined } from '@ant-design/icons'
import CredibilityCard from '../components/CredibilityCard'
import VerdictCard from '../components/VerdictCard'
import PositionChart from '../components/PositionChart'
import { Alert, Button, Card, Col, Descriptions, Input, Modal, Popconfirm, Row, Space, Table, Tabs, Tag, message } from 'antd'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, fmtMoney, fmtNum, fmtPct, isAbortError } from '../api/client'
import { poolName } from '../components/Applicability'
import Chart from '../components/Chart'
import EngineApproxTag from '../components/EngineBadge'

const METRICS: [string, string, 'pct' | 'num' | 'int'][] = [
  ['annual_return', '年化收益', 'pct'],
  ['total_return', '累计收益', 'pct'],
  ['sharpe', '夏普比率', 'num'],
  ['sortino', '索提诺', 'num'],
  ['max_drawdown', '最大回撤', 'pct'],
  ['calmar', 'Calmar', 'num'],
  ['excess_cagr', '超额年化', 'pct'],
  ['excess_cagr_vs_ew', '超额(同池等权)', 'pct'],
  ['information_ratio', '信息比率', 'num'],
  ['annual_turnover', '年换手(倍)', 'num'],
  ['trade_count', '交易笔数', 'int'],
  ['total_fees', '累计费用', 'int'],
]

// 指数模式没有"同池等权"这回事：基准就是这只指数自己，超额 = 跑赢买入持有的部分。
// 换成基准的绝对水平更有用——择时策略通常靠降回撤换收益，两边都要看见。
const METRICS_INDEX: [string, string, 'pct' | 'num' | 'int'][] = [
  ['annual_return', '年化收益', 'pct'],
  ['total_return', '累计收益', 'pct'],
  ['sharpe', '夏普比率', 'num'],
  ['sortino', '索提诺', 'num'],
  ['max_drawdown', '最大回撤', 'pct'],
  ['calmar', 'Calmar', 'num'],
  ['excess_cagr', '超额(对买入持有)', 'pct'],
  ['benchmark_cagr', '基准年化', 'pct'],
  ['benchmark_mdd', '基准最大回撤', 'pct'],
  ['annual_turnover', '年换手(倍)', 'num'],
  ['trade_count', '调仓次数', 'int'],
  ['total_fees', '累计费用', 'int'],
]

export default function RunDetail() {
  const { id = '' } = useParams()
  const nav = useNavigate()
  const [run, setRun] = useState<any>(null)
  const [cost, setCost] = useState<any[] | null>(null)
  const [costVerdict, setCostVerdict] = useState<any>(null)
  const [cap, setCap] = useState<any[] | null>(null)
  const [capNote, setCapNote] = useState<string | null>(null)
  const [busy, setBusy] = useState<string>('')
  const [shareOpen, setShareOpen] = useState(false)
  const [shares, setShares] = useState<any[]>([])
  const seqRef = useRef(0)

  useEffect(() => {
    const ctrl = new AbortController()
    const seq = ++seqRef.current
    api.run(id, ctrl.signal)
      .then((r) => { if (seq === seqRef.current) setRun(r) })
      .catch((e) => { if (!isAbortError(e)) message.error(e.message) })
    return () => ctrl.abort()
  }, [id])

  const res = run?.result
  const metrics = run?.metrics || {}
  const isIdx = res?.engine === 'index'
  const idxName = res?.index?.name || String(res?.benchmark || '').replace('index:', '')
  const ccy = res?.index?.currency === 'USD' ? '美元' : '人民币'
  const timeline = res?.timeline || []
  // 图例必须说实话：跑的是真指数就写指数名，自建等权就别让人误以为是沪深300
  const benchLabel = res?.benchmark_is_index
    ? `${String(res?.benchmark || '').replace('index:', '')} 指数`
    : (res?.benchmark === 'ew_daily' ? '池内等权（每日再平衡）' : '池内等权（自建，非指数）')

  // 净值和基准必须归一化到同一起点。直接画绝对金额时，策略从 100 万涨到 730 万、
  // 基准只到 138 万，基准线会被压在坐标轴底部成一条直线——"跑赢了多少"恰恰看不出来。
  // 除以首日净值后两条线都从 1.0 出发，纵轴读作"几倍"。
  const baseEquity = timeline[0]?.equity || 1
  const baseBench = timeline[0]?.benchmark || 0

  const option = useMemo(() => ({
    backgroundColor: 'transparent',
    animation: false,
    tooltip: {
      trigger: 'axis',
      valueFormatter: (v: any) => (typeof v === 'number' ? `${v.toFixed(2)}×` : '—'),
    },
    legend: {
      data: ['策略', benchLabel], textStyle: { color: '#93a3c2' }, top: 0,
      left: 8, right: 8, type: 'scroll', itemGap: 16,
    },
    grid: [
      { left: 60, right: 20, top: 36, height: '44%' },
      { left: 60, right: 20, top: '68%', height: '18%' },
    ],
    xAxis: [
      { type: 'category', gridIndex: 0, data: timeline.map((t: any) => t.date), axisLabel: { show: false } },
      { type: 'category', gridIndex: 1, data: timeline.map((t: any) => t.date), axisLabel: { color: '#64748b' } },
    ],
    yAxis: [
      {
        // 归一化后纵轴读作"几倍"，1.0 是本金的自然基准线；不能从 0 起（那样 1.0→1.1
        // 会被画成大波动），也不能用 dataMin（策略跌破净值时 1.0 基准线会消失）。
        gridIndex: 0, min: (v: any) => Math.min(1, Math.floor(v.min * 10) / 10),
        splitLine: { lineStyle: { color: '#131d33' } },
        axisLabel: { color: '#64748b', formatter: (v: number) => `${v.toFixed(1)}×` },
      },
      {
        gridIndex: 1, max: 0, splitLine: { show: false },
        axisLabel: { color: '#64748b', formatter: (v: number) => `${(v * 100).toFixed(0)}%` },
      },
    ],
    series: [
      {
        name: '策略', type: 'line', showSymbol: false,
        data: timeline.map((t: any) => (baseEquity ? t.equity / baseEquity : null)),
        lineStyle: { width: 2, color: '#3b82f6' }, areaStyle: { opacity: 0.12, color: '#3b82f6' },
      },
      {
        name: benchLabel, type: 'line', showSymbol: false,
        data: timeline.map((t: any) => (baseBench ? t.benchmark / baseBench : null)),
        lineStyle: { width: 1.2, color: '#94a3b8', type: 'dashed' },
      },
      {
        name: '回撤', type: 'line', xAxisIndex: 1, yAxisIndex: 1, showSymbol: false,
        data: timeline.map((t: any) => t.drawdown),
        lineStyle: { width: 1, color: '#ef4444' },
        areaStyle: { color: 'rgba(239,68,68,0.25)' },
      },
    ],
  }), [timeline, benchLabel, baseEquity, baseBench])

  const yearlyOption = useMemo(() => ({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', valueFormatter: (v: any) => `${(v * 100).toFixed(1)}%` },
    legend: { data: ['策略', '基准'], textStyle: { color: '#93a3c2' } },
    grid: { left: 46, right: 16, top: 34, bottom: 24 },
    xAxis: { type: 'category', data: (res?.yearly || []).map((y: any) => y.year), axisLabel: { color: '#64748b' } },
    yAxis: { type: 'value', axisLabel: { color: '#64748b', formatter: (v: number) => `${(v * 100).toFixed(0)}%` }, splitLine: { lineStyle: { color: '#131d33' } } },
    series: [
      { name: '策略', type: 'bar', data: (res?.yearly || []).map((y: any) => y.ret), itemStyle: { color: '#3b82f6' } },
      { name: '基准', type: 'bar', data: (res?.yearly || []).map((y: any) => y.benchmark), itemStyle: { color: '#475569' } },
    ],
  }), [res])

  // 哪几个月是"空仓"：整月平均仓位低于 10% 就算。
  // 热力图上的 0.0 有两种含义——"空仓没参与"和"满仓但收益为零"，
  // 不区分的话，2022 一整行 0.0 会被读成数据缺失。
  const flatMonths = useMemo(() => {
    const acc: Record<string, { n: number; held: number }> = {}
    for (const d of res?.timeline || []) {
      const ym = String(d.date).slice(0, 7)
      const eq = Number(d.equity) || 0
      const cash = Number(d.cash) || 0
      const a = acc[ym] || (acc[ym] = { n: 0, held: 0 })
      a.n += 1
      if (eq > 0 && 1 - cash / eq > 0.02) a.held += 1
    }
    const out = new Set<string>()
    for (const [k, v] of Object.entries(acc)) if (v.n && v.held / v.n < 0.1) out.add(k)
    return out
  }, [res])

  const heat = useMemo(() => {
    const rows: any[] = []
    const monthly = res?.monthly || []
    const years = Array.from(new Set(monthly.map((m: any) => m.year))) as number[]
    years.forEach((y) => {
      const row: any = { year: y }
      monthly.filter((m: any) => m.year === y).forEach((m: any) => { row[`m${m.month}`] = m.ret })
      rows.push(row)
    })
    return rows
  }, [res])

  if (!run) return <div style={{ color: '#64748b' }}>加载中…</div>

  const colorOf = (v?: number) => {
    if (v === undefined) return 'transparent'
    const a = Math.min(Math.abs(v) / 0.08, 1) * 0.65
    return v >= 0 ? `rgba(34,197,94,${a})` : `rgba(239,68,68,${a})`
  }

  return (
    <div>
      <Link to="/backtests" style={{ color: '#64748b', fontSize: 12 }}><ArrowLeftOutlined /> 返回回测列表</Link>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', margin: '6px 0 14px' }}>
        <div>
          <h2 className="page-title">
            {res?.strategy?.name || run.strategy_id}
            <span className="ql-mono" style={{ fontSize: 13, color: '#5b6a88', marginLeft: 10 }}>{run.id}</span>
          </h2>
          <div className="page-desc" style={{ margin: 0 }}>
            {run.start_date} ~ {run.end_date} ·{' '}
            {isIdx ? `标的 ${idxName}（${ccy}计价）` : `标的 ${res?.symbols?.length ?? 0} 只`} ·
            数据快照 <span className="ql-mono">{run.data_snapshot}</span> ·
            策略版本 <Tag style={{ marginLeft: 4 }}>{run.strategy_version}</Tag>
            {res?.engine === 'index' ? (
              <Tag color="purple" style={{ marginLeft: 6 }}>指数净值模拟（不撮合）</Tag>
            ) : res?.engine === 'vector' ? (
              <Tag color="gold" style={{ marginLeft: 6 }}>向量化引擎（快，近似）</Tag>
            ) : res?.engine ? (
              <Tag style={{ marginLeft: 6 }}>逐日引擎（慢，精确）</Tag>
            ) : null}
            <span style={{ marginLeft: 6 }}><EngineApproxTag run={run} /></span>
          </div>
        </div>
        <Space>
          <Button onClick={() => window.open(`/report/${run.id}`, '_blank')}>打印报告</Button>
          <Button icon={<LinkOutlined />} onClick={async () => {
            setShareOpen(true)
            api.shares(id).then(setShares).catch(() => {})
          }}>分享</Button>
          <Button icon={<DownloadOutlined />} onClick={() => {
            const blob = new Blob([JSON.stringify(run, null, 2)], { type: 'application/json' })
            const a = document.createElement('a')
            a.href = URL.createObjectURL(blob)
            a.download = `${run.id}.json`
            a.click()
          }}>导出</Button>
          <Popconfirm title="删除这次回测？" onConfirm={async () => { await api.deleteRun(run.id); nav('/backtests') }}>
            <Button danger icon={<DeleteOutlined />}>删除</Button>
          </Popconfirm>
        </Space>
      </div>

      <VerdictCard res={res} metrics={metrics} />

      {run?.applicability && run.applicability.match === false ? (
        <NoteBar tone="amber" title="适用域">
          这个策略只在 <b>{(run.applicability.pools || []).map(poolName).join('、') || '未标注'}</b> 上实测过，
          当前跑的是 <b>{run.universe}</b>，属于外推 —— 结果变差不代表策略失效，变好也不代表它有效。
          {run.applicability.summary ? <> 已知结论：{run.applicability.summary}</> : null}
        </NoteBar>
      ) : null}

      {res?.engine_approximate && (
        <NoteBar tone="red" title="近似撮合 · 不可用于结论">
          {res.engine_note || '向量近似撮合：未模拟涨跌停/整手/停牌/量能，仅用于筛苗子，不得作为策略有效性结论。'}
        </NoteBar>
      )}

      {!isIdx && res?.engine_rules && !res.engine_rules.limit_up_down ? (
        <NoteBar tone="red" title="向量引擎">
          {res.engine_rules.note}。同一策略换逐日引擎结论可能明显变差，别把这里的夏普直接当可交易收益。
        </NoteBar>
      ) : null}

      {res?.data_bias?.quality?.note ? (
        <NoteBar tone="red" title="数据体检">
          {res.data_bias.quality.note}
          {res.data_bias.quality.blocked?.length ? `（已排除 ${res.data_bias.quality.blocked.slice(0, 6).join('、')}${res.data_bias.quality.blocked_n > 6 ? ' 等' : ''}）` : ''}
          {res.data_bias.quality.st_hint ? <div style={{ marginTop: 4 }}>{res.data_bias.quality.st_hint}</div> : null}
        </NoteBar>
      ) : null}

      {res?.data_bias?.universe_note ? (
        <NoteBar tone={res.data_bias.universe_is_current_snapshot ? 'amber' : 'green'} title="成分口径">
          {res.data_bias.universe_note}
        </NoteBar>
      ) : null}

      {!isIdx && res?.benchmark && String(res.benchmark).startsWith('index:') && metrics.excess_cagr_vs_ew !== undefined ? (
        <NoteBar tone="amber" title="基准口径">
          基准是<b>市值加权指数</b>（{res.benchmark}）。等权组合去比它，2019–2026 天然多出约 <b>12 个百分点/年</b>，
          所以「超额年化 {fmtPct(metrics.excess_cagr)}」里大部分不是策略能力。
          同口径（对比同池等权买入持有）是 <b>{fmtPct(metrics.excess_cagr_vs_ew)}</b>
          —— 这个数字才是"有没有跑赢买了不动"。
        </NoteBar>
      ) : null}

      <CredibilityCard cr={res?.credibility} />

      {res?.holdout?.contaminated ? (
        <NoteBar tone="amber" title="留出集">
          {res.holdout.note}——这段以后不能再当"没见过的数据"用。
        </NoteBar>
      ) : null}

      {metrics?.benchmark_warning ? (
        <NoteBar tone="amber" title="基准">
          {metrics.benchmark_warning}
        </NoteBar>
      ) : null}

      {res?.data_bias?.note ? (
        <NoteBar tone={isIdx ? 'violet' : 'amber'} title={isIdx ? '口径' : '数据缺口'}>
          {isIdx
            ? res.data_bias.note
            : <>{res.data_bias.note}（缺 {res.data_bias.missing} 只，其中退市 {res.data_bias.missing_delisted} 只）</>}
        </NoteBar>
      ) : null}

      <div className="metric-grid">
        {(isIdx ? METRICS_INDEX : METRICS).map(([k, label, kind]) => {
          const v = metrics[k]
          let text = '—'
          let cls = ''
          if (v !== undefined && v !== null) {
            if (kind === 'pct') { text = fmtPct(v); cls = v >= 0 ? 'pos' : 'neg' }
            else if (kind === 'int') text = Number(v).toLocaleString()
            else text = fmtNum(v)
          }
          // 分红口径：策略净值含分红（adj_factor 补股数），基准是价格指数不含。
          // 这行小字就是"超额该扣多少"，数字来自中证官方估值表，不是估的。
          const bd = res?.benchmark_dividend
          let sub = ''
          if (k === 'excess_cagr' && bd?.yield) {
            sub = bd.same_side
              ? `基准股息率 ${fmtPct(bd.yield)}，两边同为价格指数`
              : `基准不含分红，扣 ${fmtPct(bd.yield)} 后 ${fmtPct(bd.excess_adj)}`
          }
          return (
            <div className="metric-cell" key={k}>
              <div className="k">{label}</div>
              <div className={`v ${cls}`}>{text}</div>
              {sub ? (
                <div className="k" style={{ marginTop: 2, lineHeight: 1.3, whiteSpace: 'normal' }}>{sub}</div>
              ) : null}
            </div>
          )
        })}
      </div>

      <Card className="panel" title="仓位（钱有多少在市场里）" style={{ marginTop: 16 }}>
        <PositionChart timeline={timeline} />
      </Card>

      <Card className="panel" title="净值与回撤" style={{ marginTop: 16 }}
        extra={
          <span style={{ color: '#64748b', fontSize: 12 }}>
            起点归一化为 1.00×，末值 {baseEquity ? (timeline[timeline.length - 1]?.equity / baseEquity).toFixed(2) : '—'}×
            {baseBench ? ` / 基准 ${(timeline[timeline.length - 1]?.benchmark / baseBench).toFixed(2)}×` : ''}
          </span>
        }>
        <Chart option={option} height={420} />
        <div style={{ color: '#64748b', fontSize: 12 }}>
          {isIdx ? (
            <>
              划重点：<b>扣费后（单边 {fmtPct(Number(res?.stats?.cost_rate ?? 0))}）</b>，
              T 日收盘定仓、T+1 生效；不撮合、不含分红。基准：
              <Tag color="blue" style={{ marginLeft: 6 }}>{idxName} 买入持有</Tag>
            </>
          ) : (
            <>
              划重点：<b>扣费后、含滑点、按次日开盘成交</b>。基准：
              {res?.benchmark_is_index
                ? <Tag color="blue" style={{ marginLeft: 6 }}>{String(res?.benchmark || '').replace('index:', '')} 指数</Tag>
                : <Tag style={{ marginLeft: 6 }}>池内等权（自建，非指数）</Tag>}
            </>
          )}
        </div>
      </Card>


      {/* 收益归因：超额到底是因子 beta 给的，还是真本事 */}
      {res?.attribution ? (() => {
        const a: any = res.attribution
        if (!a.applicable) {
          return (
            <Card className="panel" title="收益归因" style={{ marginTop: 16 }}>
              <div style={{ color: '#93a3c2', fontSize: 13 }}>{a.reason || '未做归因'}</div>
            </Card>
          )
        }
        const color: Record<string, string> = {
          '真 alpha': '#22c55e', '真 alpha + size 暴露': '#22c55e',
          'size beta 复刻': '#f59e0b', '分不清': '#93a3c2', '无超额可归因': '#60a5fa',
        }
        const c = color[a.verdict] || '#93a3c2'
        const b = a.betas || {}, t = a.t_stats || {}, cf = a.contrib_annual || {}
        const parts: [string, number][] = [
          ['无风险', cf.rf], ['市场', cf.mkt], ['规模', cf.smb], ['价值', cf.hml], ['动量', cf.mom], ['α', cf.alpha],
        ]
        const total = parts.reduce((x, y) => x + (y[1] || 0), 0)
        return (
          <Card className="panel" title="收益归因（月度四因子）" style={{ marginTop: 16 }}>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 14, flexWrap: 'wrap' }}>
              <Tag color={c} style={{ fontSize: 13, padding: '2px 10px' }}>{a.verdict}</Tag>
              <span>α <b className={(a.alpha_annual || 0) >= 0 ? 'pos' : 'neg'}>{fmtPct(a.alpha_annual)}</b>/年</span>
              <span style={{ color: '#93a3c2' }}>t = {fmtNum(a.alpha_t)}</span>
              {a.alpha_mde ? (
                <span style={{ color: '#64748b' }}>检出下限 {fmtPct(a.alpha_mde)}/年</span>
              ) : null}
              <span style={{ color: '#93a3c2' }}>{a.months} 个月（{a.start} ~ {a.end}）</span>
              <span style={{ color: '#93a3c2' }}>R² {fmtNum(a.r2, 2)}</span>
            </div>
            <div style={{ marginTop: 10, color: '#c8d3e6', fontSize: 13 }}>
              {Object.entries(b).map(([k, v]: any) => (
                <span key={k} style={{ marginRight: 16 }}>
                  β<sub>{k}</sub> {fmtNum(v, 2)}
                  <span style={{ color: '#64748b' }}> (t {fmtNum(t[k])})</span>
                </span>
              ))}
            </div>
            {a.alpha_excess_annual !== undefined && a.alpha_excess_annual !== null ? (
              <div style={{ marginTop: 8, fontSize: 13, color: '#c8d3e6' }}>
                相对同池等权的超额再回归一遍：
                α <b className={a.alpha_excess_annual >= 0 ? 'pos' : 'neg'}>{fmtPct(a.alpha_excess_annual)}</b>/年
                <span style={{ color: '#93a3c2' }}>（t = {fmtNum(a.alpha_excess_t)}，
                  {a.alpha_excess_months} 个月）</span>
                <Tag style={{ marginLeft: 8 }}>{a.verdict_vs_ew}</Tag>
                {a.alpha_excess_mde ? (
                  <div style={{ marginTop: 4, fontSize: 12, color: '#64748b' }}>
                    {Math.abs(a.alpha_excess_annual || 0) < a.alpha_excess_mde
                      ? `这个样本量只能可靠检出 ±${fmtPct(a.alpha_excess_mde)}/年，`
                        + `观测到的 ${fmtPct(a.alpha_excess_annual)} 落在噪声范围内——`
                        + `“不显著”是测不出来，不等于没有。`
                      : `检出下限 ±${fmtPct(a.alpha_excess_mde)}/年，观测值已越过这条线。`}
                  </div>
                ) : null}
              </div>
            ) : null}
            <div style={{ marginTop: 10, fontSize: 13, color: '#93a3c2', lineHeight: 1.8 }}>
              年化拆解：
              {parts.map(([k, v], i) => (
                <span key={k}>
                  {i > 0 ? ' + ' : ''}{k} <span className={(v || 0) >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span>
                </span>
              ))}
              {' ≈ '}<b>{fmtPct(total)}</b>
            </div>
            {a.alpha_vs_pool !== null && a.alpha_vs_pool !== undefined ? (
              <div style={{ marginTop: 6, fontSize: 12, color: '#93a3c2' }}>
                其中“池子效应”占 {fmtPct(a.pool_alpha)}（在这个池子里等权买入本身就能拿到的），
                扣掉后相对同池的选股 α 是 {fmtPct(a.alpha_vs_pool)}
                {a.alpha_excess_annual !== undefined && a.alpha_excess_annual !== null
                  ? `；直接对超额序列回归得 ${fmtPct(a.alpha_excess_annual)}，两条路径一致`
                  : ''}。
              </div>
            ) : null}
            {a.vif && Math.max(...Object.values(a.vif).map(Number)) > 5 ? (
              <div style={{ marginTop: 6, fontSize: 12, color: '#f59e0b' }}>
                注意：{Object.entries(a.vif).filter(([, v]) => Number(v) > 5).map(([k]) => k).join('、')}
                {' '}的 VIF 大于 5，和其它因子高度共线，它的 β/t 要打折看。
              </div>
            ) : null}
            <div style={{ marginTop: 8, fontSize: 12, color: '#64748b' }}>{a.note}</div>
          </Card>
        )
      })() : null}

      {metrics.fill_quality && !metrics.fill_quality.note ? (() => {
        const fq = metrics.fill_quality
        const cells: [string, string][] = [
          ['卖出被阻断', `${fmtNum(fq.sell_blocked_pct)}%`],
          ['买入被阻断', `${fmtNum(fq.buy_blocked_pct)}%`],
          ['卖：停牌', String(fq.sell_suspended ?? 0)],
          ['买：停牌', String(fq.buy_suspended ?? 0)],
          ['卖：跌停', String(fq.sell_limit_down ?? 0)],
          ['买：涨停', String(fq.buy_limit_up ?? 0)],
          ['成交量受限', String(fq.capped_by_volume ?? 0)],
          ['现金不足', String(fq.capped_by_cash ?? 0)],
          ['小额调仓跳过', String(fq.skipped_small_adjust ?? 0)],
          ['停牌日估值', `${fmtNum(fq.stale_valuation_pct)}%`],
          ['退市/断行情清算', String(fq.delisted_liquidations ?? 0)],
        ]
        return (
          <Card
            className="panel"
            title="成交质量（这些单子当时真能成交吗）"
            style={{ marginTop: 16 }}
            extra={<span style={{ color: '#64748b', fontSize: 12 }}>
              尝试卖出 {fq.sell_attempts ?? 0} 次 / 买入 {fq.buy_attempts ?? 0} 次，下面是没能成交的原因
            </span>}
          >
            <div className="metric-grid">
              {cells.map(([k, v]) => (
                <div className="metric-cell" key={k}>
                  <div className="k">{k}</div>
                  <div className="v">{v}</div>
                </div>
              ))}
            </div>
            <div style={{ color: '#64748b', fontSize: 12, marginTop: 8 }}>
              「被阻断」只统计停牌与涨跌停这类<b>市场不给成交</b>的情况；小额调仓跳过是引擎主动省钱，不算成本。
              停牌日估值指当天没有收盘价、用最近价估算的市值占比 —— 它越高，净值就越「虚」。
            </div>
          </Card>
        )
      })() : null}

      <Card
        className="panel"
        title="稳健性检查"
        style={{ marginTop: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>改成本 / 改资金规模各重跑一遍，看结论是否还站得住</span>}
      >
        <Space style={{ marginBottom: 12 }}>
          <Button
            loading={busy === 'cost'}
            onClick={async () => {
              setBusy('cost')
              try {
                const r = await api.costSensitivity(run.id)
                setCost(r.rows)
                setCostVerdict(r)
              } catch (e: any) {
                message.error(e.message)
              } finally {
                setBusy('')
              }
            }}
          >
            成本敏感性（1× / 2× / 3×）
          </Button>
          <Button
            loading={busy === 'cap'}
            onClick={async () => {
              setBusy('cap')
              try {
                const r = await api.capacity(run.id)
                setCap(r.rows)
                setCapNote(r.applicable === false ? r.reason : null)
              } catch (e: any) {
                message.error(e.message)
              } finally {
                setBusy('')
              }
            }}
          >
            容量分析（1M→50M）
          </Button>
        </Space>
        <Row gutter={[16, 16]}>
          <Col xs={24} lg={12}>
            {costVerdict && (
              <Alert
                style={{ marginBottom: 10 }}
                showIcon
                type={typeof costVerdict.breakeven_multiple === 'number' && costVerdict.breakeven_multiple >= 3 ? 'success'
                  : (costVerdict.excess_at_base ?? 0) <= 0 ? 'error' : 'warning'}
                message={`成本盈亏平衡点：${costVerdict.breakeven_multiple ?? '—'}×（${costVerdict.verdict}）`}
                description={costVerdict.note}
              />
            )}
            {cost && (
              <Table
                size="small"
                rowKey="cost_multiple"
                pagination={false}
                dataSource={cost}
                columns={[
                  { title: '成本倍数', dataIndex: 'cost_multiple', render: (v) => `${v}×` },
                  { title: '年化', dataIndex: 'annual_return', render: (v: number) => <span className={v >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span> },
                  { title: '夏普', dataIndex: 'sharpe', render: (v: number) => fmtNum(v, 2) },
                  { title: '超额年化', dataIndex: 'excess_cagr', render: (v: number) => <span className={(v ?? 0) >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span> },
                  { title: '费用/本金', dataIndex: 'fee_pct_of_capital', render: (v: number) => `${fmtNum(v, 1)}%` },
                  { title: '年化拖累', dataIndex: 'fee_drag_annual', render: (v: number) => fmtPct(v) },
                ]}
              />
            )}
          </Col>
          <Col xs={24} lg={12}>
            {capNote ? (
              <Alert type="info" showIcon message="容量分析不适用" description={capNote} />
            ) : cap && (
              <Table
                size="small"
                rowKey="multiple"
                pagination={false}
                dataSource={cap}
                columns={[
                  { title: '资金规模', dataIndex: 'capital', render: (v) => fmtMoney(v) },
                  { title: '年化', dataIndex: 'annual_return', render: (v: number) => <span className={v >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span> },
                  { title: '夏普', dataIndex: 'sharpe', render: (v: number) => fmtNum(v, 2) },
                  { title: '累计费用', dataIndex: 'fees', render: (v) => fmtMoney(v) },
                ]}
              />
            )}
          </Col>
        </Row>
        {cost && (
          <div style={{ color: '#64748b', fontSize: 12, marginTop: 8 }}>
            成本翻倍后年化衰减 {(Math.abs(cost[1]?.annual_return - cost[0]?.annual_return) * 100).toFixed(2)} 个百分点；
            衰减越快，说明收益越依赖低费率假设。
          </div>
        )}
      </Card>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={10}>
          <Card className="panel" title="分年度收益">
            <Chart option={yearlyOption} height={260} />
          </Card>
        </Col>
        <Col xs={24} lg={14}>
          <Card className="panel" title="月度收益热力图" extra={<span style={{ color: '#5d6c8a', fontSize: 11.5 }}>斜纹「空」= 当月空仓，与 0.0% 收益不是一回事</span>}>
            <div style={{ overflowX: 'auto' }}>
              <table style={{ borderCollapse: 'separate', borderSpacing: 3, width: '100%', fontSize: 11.5 }}>
                <thead>
                  <tr style={{ color: '#64748b' }}>
                    <th style={{ padding: '2px 6px' }}></th>
                    {Array.from({ length: 12 }, (_, i) => <th key={i} style={{ padding: '2px 6px' }}>{i + 1}月</th>)}
                    <th style={{ padding: '2px 6px' }}>全年</th>
                  </tr>
                </thead>
                <tbody>
                  {heat.map((row) => {
                    const yr = res?.yearly?.find((y: any) => y.year === row.year)
                    return (
                      <tr key={row.year}>
                        <td style={{ color: '#93a3c2', padding: '2px 6px' }}>{row.year}</td>
                        {Array.from({ length: 12 }, (_, i) => {
                          const v = row[`m${i + 1}`]
                          const flat = flatMonths.has(`${row.year}-${String(i + 1).padStart(2, '0')}`)
                          const showFlat = flat && (v === undefined || Math.abs(v) < 0.005)
                          return (
                            <td key={i} title={showFlat ? '这个月空仓（或基本没持仓）' : undefined} style={{
                              background: showFlat
                                ? 'repeating-linear-gradient(45deg, rgba(100,116,139,0.16), rgba(100,116,139,0.16) 4px, transparent 4px, transparent 8px)'
                                : colorOf(v),
                              textAlign: 'center', padding: '3px 6px', borderRadius: 4,
                              color: showFlat ? '#5d6c8a' : (v === undefined ? '#334' : '#e2e8f0'),
                            }}>
                              {showFlat ? '空' : (v === undefined ? '·' : `${(v * 100).toFixed(1)}`)}
                            </td>
                          )
                        })}
                        <td style={{ textAlign: 'center', color: (yr?.ret ?? 0) >= 0 ? '#22c55e' : '#ef4444' }}>
                          {yr ? `${(yr.ret * 100).toFixed(1)}%` : '—'}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        </Col>
      </Row>

      <Card className="panel" style={{ marginTop: 16 }}>
        <Tabs
          items={[
            {
              key: 'pos', label: '期末持仓',
              children: (
                <Table size="small" rowKey="symbol" pagination={false} dataSource={res?.positions || []}
                  columns={[
                    { title: '代码', dataIndex: 'symbol', render: (v) => <span className="ql-mono">{v}</span> },
                    { title: '持股', dataIndex: 'shares', render: (v) => v.toLocaleString() },
                    { title: '现价', dataIndex: 'price' },
                    { title: '市值', dataIndex: 'value', render: (v) => v.toLocaleString() },
                    { title: '权重', dataIndex: 'weight', render: (v) => fmtPct(v, 1) },
                  ]} />
              ),
            },
            {
              key: 'trades', label: `成交明细（${res?.trades?.length || 0}）`,
              children: (
                <Table size="small" rowKey={(r: any) => `${r.date}-${r.symbol}-${r.side}-${r.shares}`}
                  dataSource={res?.trades || []} pagination={{ pageSize: 12, size: 'small' }}
                  columns={[
                    { title: '日期', dataIndex: 'date', width: 110 },
                    { title: '代码', dataIndex: 'symbol', width: 90, render: (v) => <span className="ql-mono">{v}</span> },
                    { title: '方向', dataIndex: 'side', width: 70, render: (v) => <Tag color={v === 'buy' ? 'red' : 'green'}>{v === 'buy' ? '买入' : '卖出'}</Tag> },
                    { title: '股数', dataIndex: 'shares', width: 90, render: (v) => v.toLocaleString() },
                    { title: '成交价', dataIndex: 'price' },
                    { title: '金额', dataIndex: 'amount', render: (v) => v.toLocaleString() },
                    { title: '费用', dataIndex: 'fee' },
                  ]} />
              ),
            },
            {
              key: 'config', label: '参数与成本',
              children: (
                <>
                  <Descriptions size="small" column={3} bordered items={[
                    { key: '1', label: '策略', children: res?.strategy?.id },
                    { key: '2', label: '版本', children: res?.strategy?.version },
                    { key: '3', label: isIdx ? '标的' : '标的池',
                      children: isIdx ? idxName : run.universe },
                    { key: '4', label: '初始资金', children: Number(run.cost_config?.initial_cash || 0).toLocaleString() },
                    ...(isIdx ? [
                      // 指数模式只有一条单边费率，列佣金/印花税/滑点是编的
                      { key: '5', label: '单边费率', children: fmtPct(Number(res?.stats?.cost_rate ?? 0)) },
                      { key: '6', label: '合计费用', children: Number(res?.stats?.fees || 0).toLocaleString() },
                      { key: '7', label: '计价货币', children: ccy },
                    ] : [
                      { key: '5', label: '佣金率', children: run.cost_config?.commission_rate },
                      { key: '6', label: '印花税', children: run.cost_config?.stamp_duty_rate },
                      { key: '7', label: '滑点', children: `${run.cost_config?.slippage_bps} bps` },
                      { key: '8', label: '成交量上限', children: `${(run.cost_config?.max_volume_participation || 0) * 100}%` },
                    ]),
                    { key: '9', label: '数据快照', children: run.data_snapshot },
                  ]} />
                  <div style={{ marginTop: 12, color: '#7f90b0', fontSize: 12 }}>策略参数</div>
                  <pre className="ql-mono" style={{ fontSize: 12, color: '#93a3c2' }}>{JSON.stringify(run.params, null, 2)}</pre>
                </>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title="只读分享链接"
        open={shareOpen}
        onCancel={() => setShareOpen(false)}
        footer={null}
        width={560}
      >
        <div style={{ color: '#7f90b0', fontSize: 12, marginBottom: 12, lineHeight: 1.7 }}>
          分享出去的是<b>这一次回测的报告页</b>：对方能看到资金曲线、指标、成交，看不到代码、数据、任务列表，也改不了任何东西。
          默认 7 天过期，可随时撤销。
        </div>
        <Space style={{ marginBottom: 12 }}>
          <Button type="primary" icon={<LinkOutlined />} loading={busy === 'share'} onClick={async () => {
            setBusy('share')
            try {
              const r = await api.createShare(id, 7)
              const full = `${window.location.origin}${r.url}`
              try { await navigator.clipboard.writeText(full); message.success('已生成并复制到剪贴板') }
              catch { message.success('已生成') }
              setShares(await api.shares(id))
            } catch (e: any) { message.error(e.message) } finally { setBusy('') }
          }}>生成新链接</Button>
        </Space>
        <Table
          size="small" rowKey="token" pagination={false} dataSource={shares}
          locale={{ emptyText: '还没有分享链接' }}
          columns={[
            {
              title: '链接', dataIndex: 'url',
              render: (v: string) => <Input size="small" readOnly value={`${window.location.origin}${v}`} />,
            },
            { title: '访问', dataIndex: 'views', width: 60 },
            { title: '过期', dataIndex: 'expires_at', width: 110, render: (v: string) => v?.slice(5, 16) },
            {
              title: '', width: 60,
              render: (_: any, r: any) => (
                <Button size="small" type="text" danger onClick={async () => {
                  await api.revokeShare(r.token)
                  setShares(await api.shares(id))
                  message.success('已撤销')
                }}>撤销</Button>
              ),
            },
          ]}
        />
      </Modal>
    </div>
  )
}

/**
 * 口径说明条。详情页有六条同类提示（向量引擎、数据体检、成分口径、基准口径、留出集、
 * 数据缺口），过去每条都是满框 + 饱和底色，连成一片后反而分不清哪条要紧。
 * 改成左侧 3px 色条 + 一档更淡的底：颜色仍表示严重度，重量降一档。
 */
function NoteBar({ tone = 'amber', title, children }: {
  tone?: 'red' | 'amber' | 'green' | 'blue' | 'violet'
  title?: string
  children: ReactNode
}) {
  const C = {
    red: { fg: '#fca5a5', bg: 'rgba(239,68,68,0.06)', bar: '#ef4444' },
    amber: { fg: '#fbbf24', bg: 'rgba(245,158,11,0.055)', bar: '#f59e0b' },
    green: { fg: '#86efac', bg: 'rgba(34,197,94,0.05)', bar: '#22c55e' },
    blue: { fg: '#93c5fd', bg: 'rgba(59,130,246,0.055)', bar: '#3b82f6' },
    violet: { fg: '#c4b5fd', bg: 'rgba(139,92,246,0.055)', bar: '#8b5cf6' },
  }[tone]
  return (
    <div style={{
      display: 'flex', gap: 8, margin: '0 0 8px', padding: '7px 12px 7px 10px',
      borderRadius: 4, background: C.bg, borderLeft: `3px solid ${C.bar}`,
      color: C.fg, fontSize: 12, lineHeight: 1.7,
    }}>
      <div>
        {title ? <b style={{ marginRight: 6, fontWeight: 600 }}>{title}</b> : null}
        {children}
      </div>
    </div>
  )
}
