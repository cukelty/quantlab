import { ExperimentOutlined } from '@ant-design/icons'
import {
  Alert, Button, Card, Col, DatePicker, Form, InputNumber, Row, Select, Space, Statistic, Table, Tag, message,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useMemo, useState } from 'react'
import { api, fmtNum, fmtPct } from '../api/client'
import Chart from '../components/Chart'

/**
 * 因子实验室：验证"这个信号本身有没有预测力"。
 * IC 看每日横截面排序能力，分层看分组收益是否单调 —— 两者都立得住，才值得做成策略。
 */
export default function FactorLab() {
  const [factors, setFactors] = useState<any[]>([])
  const [result, setResult] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [form] = Form.useForm()

  useEffect(() => {
    api.factors().then((d) => {
      setFactors(d.factors)
      form.setFieldsValue({
        factor: 'mom_20',
        multi: [],
        range: [dayjs('2019-01-01'), dayjs()],
        horizon: 5,
        groups: 5,
      })
    })
  }, [])

  const multi = Form.useWatch('multi', form) || []

  const submit = async () => {
    const v = await form.validateFields()
    setLoading(true)
    try {
      const r = await api.analyzeFactor({
        factor: v.factor,
        factors: v.multi?.length ? v.multi : undefined,
        start: v.range[0].format('YYYY-MM-DD'),
        end: v.range[1].format('YYYY-MM-DD'),
        horizon: v.horizon,
        groups: v.groups,
        universe: 'demo',
      })
      setResult(r)
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setLoading(false)
    }
  }

  const icOption = useMemo(() => {
    if (!result) return {}
    const pts = result.ic_series
    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: { trigger: 'axis' },
      grid: { left: 54, right: 18, top: 24, bottom: 34 },
      xAxis: { type: 'category', data: pts.map((p: any) => p.date), axisLabel: { color: '#64748b' } },
      yAxis: {
        type: 'value', scale: true, splitLine: { lineStyle: { color: '#131d33' } },
        axisLabel: { color: '#64748b', formatter: (v: number) => v.toFixed(2) },
      },
      series: [
        {
          type: 'bar', data: pts.map((p: any) => p.ic), barWidth: '60%',
          itemStyle: { color: (p: any) => (p.data >= 0 ? '#22c55e' : '#ef4444'), opacity: 0.75 },
        },
        {
          type: 'line', smooth: true, showSymbol: false,
          data: pts.map((p: any, i: number) =>
            pts.slice(Math.max(0, i - 59), i + 1).reduce((a: number, b: any) => a + b.ic, 0) /
            Math.min(60, i + 1)),
          lineStyle: { width: 2, color: '#f59e0b' }, name: '60日滚动均值',
        },
      ],
    }
  }, [result])

  const layerOption = useMemo(() => {
    if (!result) return {}
    const nav = result.layers?.nav || []
    const keys = Object.keys(nav[0] || {}).filter((k) => k !== 'date')
    const palette = ['#ef4444', '#f59e0b', '#94a3b8', '#38bdf8', '#22c55e', '#8b5cf6']
    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: { trigger: 'axis' },
      legend: { data: keys, textStyle: { color: '#93a3c2' }, top: 0 },
      grid: { left: 54, right: 18, top: 34, bottom: 34 },
      xAxis: { type: 'category', data: nav.map((p: any) => p.date), axisLabel: { color: '#64748b' } },
      yAxis: {
        type: 'value', scale: true, splitLine: { lineStyle: { color: '#131d33' } },
        axisLabel: { color: '#64748b' },
      },
      series: keys.map((k, i) => ({
        name: k, type: 'line', showSymbol: false, data: nav.map((p: any) => p[k]),
        lineStyle: { width: i === keys.length - 1 ? 2.4 : 1.4, color: palette[i % palette.length] },
      })),
    }
  }, [result])

  const decayColumns = [
    { title: '持有期(日)', dataIndex: 'horizon', width: 100 },
    { title: 'IC 均值', dataIndex: 'ic_mean', render: (v: number) => fmtNum(v, 4) },
    { title: 'IR', dataIndex: 'ir', render: (v: number) => fmtNum(v, 3) },
    { title: 't 值', dataIndex: 't_stat', render: (v: number) => fmtNum(v, 2) },
    { title: '胜率(IC>0)', dataIndex: 'positive_ratio', render: (v: number) => fmtPct(v, 1) },
  ]

  return (
    <div>
      <h2 className="page-title">因子实验室</h2>
      <div className="page-desc">
        先判断信号本身有没有预测力，再谈做成策略。IC = 每日横截面秩相关；分层 = 按因子分组后各组净值。
      </div>
      <div style={{ color: '#7f90b0', fontSize: 12, marginTop: 6 }}>
        这里的因子全部来自行情（动量/波动/量价）。<b>PIT 财务数据已接入</b>（数据中心可看到入库进度），
        但财务因子要按公告日对齐才安全，所以它走的是策略侧：在内置策略「PIT 质量+成长（财务）」
        里用 <span className="ql-mono">ctx.data["fund_roe"]</span> 这类面板，用不到未来数据。
      </div>

      <Row gutter={[16, 16]} style={{ marginTop: 14 }}>
        <Col xs={24} lg={7}>
          <Card className="panel" title="分析设置">
            <Form form={form} layout="vertical">
              <Form.Item name="factor" label="因子">
                <Select
                  options={factors.map((f) => ({
                    value: f.name,
                    label: `${f.label}（${f.category}）`,
                  }))}
                  disabled={multi.length > 0}
                />
              </Form.Item>
              <Form.Item
                name="multi"
                label="多因子等权合成"
                tooltip="选中后上面的单因子失效：各因子横截面 z-score 后等权平均"
              >
                <Select
                  mode="multiple"
                  allowClear
                  placeholder="可选：选 2~4 个因子合成"
                  options={factors.map((f) => ({ value: f.name, label: f.label }))}
                />
              </Form.Item>
              <Form.Item name="range" label="区间">
                <DatePicker.RangePicker style={{ width: '100%' }} />
              </Form.Item>
              <Row gutter={12}>
                <Col span={12}>
                  <Form.Item name="horizon" label="持有期(日)">
                    <InputNumber style={{ width: '100%' }} min={1} max={60} />
                  </Form.Item>
                </Col>
                <Col span={12}>
                  <Form.Item name="groups" label="分层数">
                    <InputNumber style={{ width: '100%' }} min={3} max={10} />
                  </Form.Item>
                </Col>
              </Row>
              <Button type="primary" block icon={<ExperimentOutlined />} loading={loading} onClick={submit}>
                开始分析
              </Button>
              <div style={{ color: '#5d6c8a', fontSize: 12, marginTop: 12, lineHeight: 1.7 }}>
                经验刻度：|IC|&gt;0.03 且 |t|&gt;2 才值得进一步研究；分层单调性比绝对收益更重要。
              </div>
            </Form>
          </Card>
        </Col>

        <Col xs={24} lg={17}>
          {!result ? (
            <Card className="panel">
              <div style={{ color: '#64748b', padding: 40, textAlign: 'center' }}>
                选择因子后点击「开始分析」
              </div>
            </Card>
          ) : (
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card className="panel" title={`${result.label} · ${result.symbols} 只标的 · ${result.start} ~ ${result.end}`}>
                <Row gutter={16}>
                  <Col span={4}><Statistic title="IC 均值" value={fmtNum(result.ic.ic_mean, 4)} /></Col>
                  <Col span={4}><Statistic title="IR" value={fmtNum(result.ic.ir, 3)} /></Col>
                  <Col span={4}><Statistic title="t 值" value={fmtNum(result.ic.t_stat, 2)} /></Col>
                  <Col span={4}><Statistic title="IC>0 占比" value={fmtPct(result.ic.positive_ratio, 1)} /></Col>
                  <Col span={4}><Statistic title="样本天数" value={result.ic.days} /></Col>
                  <Col span={4}>
                    <div style={{ color: '#8b9bb8', fontSize: 12, marginBottom: 4 }}>分层结论</div>
                    <Tag color={result.layers.monotonicity.verdict.includes('无效') ? 'red' : 'green'}>
                      {result.layers.monotonicity.verdict}（ρ={fmtNum(result.layers.monotonicity.rank_corr, 2)}）
                    </Tag>
                  </Col>
                </Row>
                <Alert
                  style={{ marginTop: 14 }}
                  type={Math.abs(result.ic.t_stat || 0) >= 2 && result.layers.monotonicity.rank_corr >= 0.5 ? 'success' : 'warning'}
                  showIcon
                  message={verdictText(result)}
                />
              </Card>

              <Card className="panel" title="每日 IC（含 60 日滚动均值）">
                <Chart option={icOption} height={300} />
              </Card>

              <Card className="panel" title={`分层净值（按因子值从低到高，每 ${result.horizon} 日调仓）`}>
                <Chart option={layerOption} height={320} />
                <Table
                  style={{ marginTop: 12 }}
                  size="small"
                  rowKey={(r: any) => r.key}
                  pagination={false}
                  dataSource={Object.entries(result.layers.group_returns).map(([k, v]: any) => ({ key: k, group: k, ...v }))}
                  columns={[
                    { title: '分组', dataIndex: 'group', width: 80 },
                    { title: '累计收益', dataIndex: 'total_return', render: (v: number) => fmtPct(v) },
                    { title: '年化', dataIndex: 'annual_return', render: (v: number) => fmtPct(v) },
                    { title: '年化波动', dataIndex: 'annual_vol', render: (v: number) => fmtPct(v) },
                    { title: '夏普', dataIndex: 'sharpe', render: (v: number) => fmtNum(v, 2) },
                    { title: '最大回撤', dataIndex: 'max_drawdown', render: (v: number) => fmtPct(v) },
                  ]}
                />
              </Card>

              <Card className="panel" title="IC 衰减：信号多久失效">
                <Table
                  size="small"
                  rowKey="horizon"
                  pagination={false}
                  dataSource={result.ic_decay}
                  columns={decayColumns}
                />
              </Card>
            </Space>
          )}
        </Col>
      </Row>
    </div>
  )
}

function verdictText(r: any) {
  const t = Math.abs(r.ic.t_stat || 0)
  const rho = r.layers.monotonicity.rank_corr || 0
  if (t < 2) return 'IC 的 t 值未达 2，这个因子在这段区间内没有稳定预测力，不建议直接用于选股。'
  if (rho < 0.5) return 'IC 显著但分层不单调：说明信号只在一端有效（或多空两端不对称），用的时候只取头部而非整段排序。'
  return 'IC 显著且分层基本单调，方向一致：具备作为选股信号的初步条件，仍需样本外验证。'
}
