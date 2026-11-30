import { ArrowLeftOutlined, DeleteOutlined, DownloadOutlined, LinkOutlined } from '@ant-design/icons'
import { Button, Card, Col, Descriptions, Input, Modal, Popconfirm, Row, Space, Table, Tabs, Tag, message } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, fmtMoney, fmtNum, fmtPct } from '../api/client'
import Chart from '../components/Chart'

const METRICS: [string, string, 'pct' | 'num' | 'int'][] = [
  ['annual_return', '年化收益', 'pct'],
  ['sharpe', '夏普比率', 'num'],
  ['sortino', '索提诺', 'num'],
  ['max_drawdown', '最大回撤', 'pct'],
  ['calmar', 'Calmar', 'num'],
  ['excess_cagr', '超额年化', 'pct'],
  ['information_ratio', '信息比率', 'num'],
  ['annual_turnover', '年换手(倍)', 'num'],
  ['trade_count', '交易笔数', 'int'],
  ['total_fees', '累计费用', 'int'],
]

export default function RunDetail() {
  const { id = '' } = useParams()
  const nav = useNavigate()
  const [run, setRun] = useState<any>(null)
  const [cost, setCost] = useState<any[] | null>(null)
  const [cap, setCap] = useState<any[] | null>(null)
  const [busy, setBusy] = useState<string>('')
  const [shareOpen, setShareOpen] = useState(false)
  const [shares, setShares] = useState<any[]>([])

  useEffect(() => {
    api.run(id).then(setRun).catch((e) => message.error(e.message))
  }, [id])

  const res = run?.result
  const metrics = run?.metrics || {}
  const timeline = res?.timeline || []

  const option = useMemo(() => ({
    backgroundColor: 'transparent',
    animation: false,
    tooltip: { trigger: 'axis' },
    legend: { data: ['策略净值', '等权基准'], textStyle: { color: '#93a3c2' }, top: 0 },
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
        gridIndex: 0, scale: true, splitLine: { lineStyle: { color: '#131d33' } },
        axisLabel: { color: '#64748b', formatter: (v: number) => `${(v / 10000).toFixed(0)}万` },
      },
      {
        gridIndex: 1, max: 0, splitLine: { show: false },
        axisLabel: { color: '#64748b', formatter: (v: number) => `${(v * 100).toFixed(0)}%` },
      },
    ],
    series: [
      {
        name: '策略净值', type: 'line', showSymbol: false, data: timeline.map((t: any) => t.equity),
        lineStyle: { width: 2, color: '#3b82f6' }, areaStyle: { opacity: 0.12, color: '#3b82f6' },
      },
      {
        name: '等权基准', type: 'line', showSymbol: false, data: timeline.map((t: any) => t.benchmark),
        lineStyle: { width: 1.2, color: '#94a3b8', type: 'dashed' },
      },
      {
        name: '回撤', type: 'line', xAxisIndex: 1, yAxisIndex: 1, showSymbol: false,
        data: timeline.map((t: any) => t.drawdown),
        lineStyle: { width: 1, color: '#ef4444' },
        areaStyle: { color: 'rgba(239,68,68,0.25)' },
      },
    ],
  }), [timeline])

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
            {run.start_date} ~ {run.end_date} · 标的 {res?.symbols?.length ?? 0} 只 ·
            数据快照 <span className="ql-mono">{run.data_snapshot}</span> ·
            策略版本 <Tag style={{ marginLeft: 4 }}>{run.strategy_version}</Tag>
            {res?.engine ? (
              <Tag color={res.engine === 'vector' ? 'gold' : 'default'} style={{ marginLeft: 6 }}>
                {res.engine === 'vector' ? '向量化引擎（快，近似）' : '逐日引擎（慢，精确）'}
              </Tag>
            ) : null}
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

      <div className="metric-grid">
        {METRICS.map(([k, label, kind]) => {
          const v = metrics[k]
          let text = '—'
          let cls = ''
          if (v !== undefined && v !== null) {
            if (kind === 'pct') { text = fmtPct(v); cls = v >= 0 ? 'pos' : 'neg' }
            else if (kind === 'int') text = Number(v).toLocaleString()
            else text = fmtNum(v)
          }
          return (
            <div className="metric-cell" key={k}>
              <div className="k">{label}</div>
              <div className={`v ${cls}`}>{text}</div>
            </div>
          )
        })}
      </div>

      <Card className="panel" title="净值与回撤" style={{ marginTop: 16 }}>
        <Chart option={option} height={420} />
        <div style={{ color: '#64748b', fontSize: 12 }}>
          划重点：<b>扣费后、含滑点、按次日开盘成交</b>。基准为同标的池等权买入持有。
        </div>
      </Card>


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
                  { title: '超额年化', dataIndex: 'excess_cagr', render: (v: number) => fmtPct(v) },
                ]}
              />
            )}
          </Col>
          <Col xs={24} lg={12}>
            {cap && (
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
          <Card className="panel" title="月度收益热力图">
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
                          return (
                            <td key={i} style={{ background: colorOf(v), textAlign: 'center', padding: '3px 6px', borderRadius: 4, color: v === undefined ? '#334' : '#e2e8f0' }}>
                              {v === undefined ? '·' : `${(v * 100).toFixed(1)}`}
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
                    { key: '3', label: '标的池', children: run.universe },
                    { key: '4', label: '初始资金', children: Number(run.cost_config?.initial_cash || 0).toLocaleString() },
                    { key: '5', label: '佣金率', children: run.cost_config?.commission_rate },
                    { key: '6', label: '印花税', children: run.cost_config?.stamp_duty_rate },
                    { key: '7', label: '滑点', children: `${run.cost_config?.slippage_bps} bps` },
                    { key: '8', label: '成交量上限', children: `${(run.cost_config?.max_volume_participation || 0) * 100}%` },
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
