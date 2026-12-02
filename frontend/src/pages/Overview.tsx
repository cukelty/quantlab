import {
  AreaChartOutlined, DatabaseOutlined, ExperimentOutlined, ReloadOutlined,
  RiseOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { Button, Card, Col, Empty, Row, Space, Table, Tag, message } from 'antd'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtNum, fmtPct } from '../api/client'
import Chart from '../components/Chart'
import StatCard from '../components/StatCard'

export default function Overview() {
  const [dash, setDash] = useState<any>(null)
  const [providers, setProviders] = useState<any[]>([])
  const [latestRun, setLatestRun] = useState<any>(null)
  const [loading, setLoading] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      const d = await api.dashboard()
      setDash(d)
      // 收藏优先（后端已把 favorite 的挑出来），没有收藏才回落到最近一条成功回测。
      const ok = d.featured_run || (d.recent_runs || []).find((r: any) => r.status === 'success')
      if (ok) setLatestRun(await api.run(ok.id))
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setLoading(false)
    }
    // 数据源探测在后端要 40–60 秒（baostock 登录超时）。它只影响底部那张状态卡，
    // 绝不能放在关键路径上——放前面会把"最近表现"整块卡成空白。
    api.providers().then(setProviders).catch(() => setProviders([]))
  }

  useEffect(() => {
    load()
  }, [])

  const cov = dash?.coverage || {}
  const res = latestRun?.result
  const metrics = latestRun?.metrics || {}

  const equityOption = {
    backgroundColor: 'transparent',
    grid: { left: 46, right: 16, top: 16, bottom: 24 },
    xAxis: { type: 'category', data: (res?.timeline || []).map((t: any) => t.date), show: false },
    yAxis: { type: 'value', splitLine: { lineStyle: { color: '#131d33' } }, axisLabel: { formatter: (v: number) => `${(v / 10000).toFixed(0)}万` } },
    series: [
      {
        type: 'line', showSymbol: false, smooth: true,
        data: (res?.timeline || []).map((t: any) => t.equity),
        lineStyle: { width: 2, color: '#3b82f6' },
        areaStyle: {
          opacity: 0.18,
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: '#3b82f6' }, { offset: 1, color: 'rgba(59,130,246,0)' }],
          },
        },
      },
    ],
    tooltip: { trigger: 'axis' },
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div>
          <h2 className="page-title">平台总览</h2>
          <div className="page-desc">
            行情 → 策略 → 回测 → 实验，一条闭环。数据区间 {cov.start || '—'} ~ {cov.end || '—'}
          </div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>
          刷新
        </Button>
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={12} md={6}>
          <StatCard title="数据标的" value={cov.symbols ?? 0} suffix="只"
                    icon={<DatabaseOutlined style={{ color: '#3b82f6' }} />}
                    hint={`累计 ${(cov.rows ?? 0).toLocaleString()} 条日线 · ${cov.total_mb ?? 0} MB`} />
        </Col>
        <Col xs={12} md={6}>
          <StatCard title="策略数量" value={dash?.strategies ?? 0} suffix="个"
                    icon={<ThunderboltOutlined style={{ color: '#a855f7' }} />} hint="含系统内置模板" />
        </Col>
        <Col xs={12} md={6}>
          <StatCard title="回测记录" value={dash?.runs ?? 0} suffix="次"
                    icon={<AreaChartOutlined style={{ color: '#22d3ee' }} />}
                    hint={`${dash?.running_tasks ?? 0} 个任务执行中`} />
        </Col>
        <Col xs={12} md={6}>
          <StatCard title={dash?.featured_run ? '收藏回测年化' : '最近回测年化'} value={metrics.annual_return !== undefined ? `${(metrics.annual_return * 100).toFixed(1)}%` : '—'}
                    icon={<RiseOutlined style={{ color: '#22c55e' }} />}
                    color={(metrics.annual_return ?? 0) >= 0 ? '#22c55e' : '#ef4444'}
                    hint={latestRun ? `${latestRun.strategy_id} · ${latestRun.start_date} 起` : '暂无回测'} />
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={15}>
          <Card className="panel" title={latestRun ? `最近表现 · ${res?.strategy?.name || latestRun.strategy_id}` : '最近表现'}
                extra={<Link to="/backtests">查看全部</Link>}>
            {res ? (
              <>
                <Chart option={equityOption} height={260} />
                <Row gutter={16} style={{ marginTop: 6 }}>
                  {[
                    ['年化收益', fmtPct(metrics.annual_return)],
                    ['夏普', fmtNum(metrics.sharpe)],
                    ['最大回撤', fmtPct(metrics.max_drawdown)],
                    ['超额年化', fmtPct(metrics.excess_cagr)],
                  ].map(([k, v]) => (
                    <Col span={6} key={k}>
                      <div className="metric-cell">
                        <div className="k">{k}</div>
                        <div className="v">{v}</div>
                      </div>
                    </Col>
                  ))}
                </Row>
              </>
            ) : (
              <Empty description="还没有回测结果，去回测中心跑一次" />
            )}
          </Card>
        </Col>
        <Col xs={24} lg={9}>
          <Card className="panel" title="数据源状态">
            <Space direction="vertical" style={{ width: '100%' }} size={10}>
              {providers.map((p) => (
                <div key={p.name} style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <span>
                    <Tag color={p.available ? 'green' : 'default'} style={{ marginRight: 8 }}>
                      {p.available ? '可用' : '不可用'}
                    </Tag>
                    <span className="ql-mono" style={{ fontSize: 12.5 }}>{p.name}</span>
                  </span>
                  <span style={{ color: '#64748b', fontSize: 11.5, maxWidth: 150, textAlign: 'right' }}>
                    {p.message?.slice(0, 40)}
                  </span>
                </div>
              ))}
            </Space>
            <div style={{ marginTop: 16, paddingTop: 14, borderTop: '1px solid #16213a', color: '#64748b', fontSize: 12 }}>
              免费数据源为主；任一源不可用时，平台自动降级到本地合成数据，保证流程不中断。
            </div>
          </Card>
        </Col>
      </Row>

      <Card className="panel" title="最近回测" style={{ marginTop: 16 }}>
        <Table
          size="small"
          pagination={false}
          dataSource={dash?.recent_runs || []}
          rowKey="id"
          columns={[
            { title: '回测 ID', dataIndex: 'id', render: (v) => <Link to={`/backtests/${v}`} className="ql-mono">{v}</Link> },
            { title: '策略', dataIndex: 'strategy_id' },
            { title: '区间', render: (_, r: any) => `${r.start_date} ~ ${r.end_date}` },
            {
              title: '年化', dataIndex: 'metrics',
              render: (m: any) => (m?.annual_return !== undefined ? <span className={(m.annual_return >= 0 ? 'pos' : 'neg')}>{fmtPct(m.annual_return)}</span> : '—'),
            },
            { title: '夏普', render: (_, r: any) => fmtNum(r.metrics?.sharpe) },
            { title: '回撤', render: (_, r: any) => fmtPct(r.metrics?.max_drawdown) },
            {
              title: '状态', dataIndex: 'status',
              render: (s) => <Tag color={s === 'success' ? 'green' : s === 'running' ? 'blue' : 'red'}>{s}</Tag>,
            },
            { title: '时间', dataIndex: 'created_at', render: (v) => dayjs(v).format('MM-DD HH:mm') },
          ]}
        />
      </Card>

      <div style={{ marginTop: 16, display: 'flex', gap: 12 }}>
        <Link to="/data"><Button icon={<DatabaseOutlined />}>去更新数据</Button></Link>
        <Link to="/strategies"><Button icon={<ThunderboltOutlined />}>写一个策略</Button></Link>
        <Link to="/experiments"><Button icon={<ExperimentOutlined />}>对比实验结果</Button></Link>
      </div>
    </div>
  )
}
