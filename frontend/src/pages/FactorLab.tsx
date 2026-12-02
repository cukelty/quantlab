import { ExperimentOutlined } from '@ant-design/icons'
import {
  Alert, Button, Card, Col, DatePicker, Form, InputNumber, Row, Select, Space, Statistic, Table, Tag, message,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, fmtNum, fmtPct, isAbortError } from '../api/client'
import Chart from '../components/Chart'
import UniverseSelect, { DEFAULT_UNIVERSE } from '../components/UniverseSelect'

/**
 * 因子实验室：验证"这个信号本身有没有预测力"。
 * IC 看每日横截面排序能力，分层看分组收益是否单调 —— 两者都立得住，才值得做成策略。
 */
export default function FactorLab() {
  const [factors, setFactors] = useState<any[]>([])
  const [result, setResult] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [form] = Form.useForm()
  const seqRef = useRef(0)

  useEffect(() => {
    api.factors().then((d) => {
      setFactors(d.factors)
      form.setFieldsValue({
        factor: 'mom_20',
        multi: [],
        range: [dayjs('2019-01-01'), dayjs()],
        horizon: 5,
        groups: 5,
        universe: DEFAULT_UNIVERSE,
      })
    })
  }, [])

  const multi = Form.useWatch('multi', form) || []

  const submit = async () => {
    const v = await form.validateFields()
    const seq = ++seqRef.current
    setLoading(true)
    try {
      const r = await api.analyzeFactor({
        factor: v.factor,
        factors: v.multi?.length ? v.multi : undefined,
        start: v.range[0].format('YYYY-MM-DD'),
        end: v.range[1].format('YYYY-MM-DD'),
        horizon: v.horizon,
        groups: v.groups,
        universe: v.universe || DEFAULT_UNIVERSE,
      })
      if (seq === seqRef.current) setResult(r)
    } catch (e: any) {
      if (!isAbortError(e)) message.error(e.message)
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
          data: pts.map((_p: any, i: number) =>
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

  // 月度热力图：IC 均值压成一个数是看不出"哪几年活着"的，必须按年月摊开
  const monthOption = useMemo(() => {
    if (!result) return {}
    const rows = result.ic_monthly || []
    const years = rows.map((r: any) => String(r.year))
    const data: any[] = []
    rows.forEach((r: any, yi: number) => {
      for (let m = 1; m <= 12; m++) {
        const v = r[`m${m}`]
        if (v !== null && v !== undefined) data.push([m - 1, yi, Math.round(v * 1000) / 1000])
      }
    })
    const vals = data.map((d) => Math.abs(d[2]))
    const cap = Math.max(0.15, Math.min(0.6, vals.length ? Math.max(...vals) : 0.3))
    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: {
        formatter: (p: any) => `${years[p.value[1]]} 年 ${p.value[0] + 1} 月<br/>IC 均值 ${p.value[2].toFixed(4)}`,
      },
      grid: { left: 56, right: 76, top: 12, bottom: 46 },
      xAxis: {
        type: 'category', data: ['1月', '2月', '3月', '4月', '5月', '6月', '7月', '8月', '9月', '10月', '11月', '12月'],
        splitArea: { show: true }, axisLabel: { color: '#64748b' },
      },
      yAxis: { type: 'category', data: years, inverse: true, splitArea: { show: true }, axisLabel: { color: '#64748b' } },
      visualMap: {
        min: -cap, max: cap, calculable: false, orient: 'vertical', right: 6, top: 'middle',
        textStyle: { color: '#64748b', fontSize: 10 },
        inRange: { color: ['#ef4444', '#1e293b', '#22c55e'] },
      },
      series: [{
        type: 'heatmap', data,
        // 12 列在窄屏每格只有 30 多 px，硬写 0.12 会糊成一片；只标绝对值够大的
        label: {
          show: true, fontSize: 9, color: '#e2e8f0',
          formatter: (p: any) => (Math.abs(p.value[2]) >= 0.08 ? p.value[2].toFixed(2) : ''),
        },
        emphasis: { itemStyle: { shadowBlur: 6, shadowColor: 'rgba(0,0,0,0.6)' } },
      }],
    }
  }, [result])

  // 分布直方图：均值会被肥尾拽走，形状才说明问题
  const histOption = useMemo(() => {
    if (!result) return {}
    const h = result.ic_hist || {}
    const bins = h.bins || []
    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: {
        trigger: 'axis',
        formatter: (ps: any) => {
          const b = bins[ps[0].dataIndex]
          return `${b.lo} ~ ${b.hi}<br/>${b.count} 天`
        },
      },
      grid: { left: 54, right: 18, top: 22, bottom: 34 },
      xAxis: {
        type: 'category',
        data: bins.map((b: any) => b.lo.toFixed(2)),
        axisLabel: { color: '#64748b', interval: Math.max(1, Math.floor(bins.length / 8)) },
      },
      yAxis: { type: 'value', splitLine: { lineStyle: { color: '#131d33' } }, axisLabel: { color: '#64748b' } },
      series: [{
        type: 'bar', barWidth: '92%',
        data: bins.map((b: any) => ({
          value: b.count,
          itemStyle: { color: b.lo >= 0 ? '#22c55e' : '#ef4444', opacity: 0.8 },
        })),
        markLine: {
          symbol: 'none', silent: true,
          label: { color: '#f59e0b', fontSize: 10, formatter: '均值' },
          lineStyle: { color: '#f59e0b', type: 'dashed' },
          data: [{ xAxis: String(bins.findIndex((b: any) => b.lo <= h.mean && h.mean < b.hi)) }],
        },
      }],
    }
  }, [result])

  const decayColumns = [
    { title: '持有期(日)', dataIndex: 'horizon', width: 100 },
    { title: 'IC 均值', dataIndex: 'ic_mean', render: (v: number) => fmtNum(v, 4) },
    { title: 'IR', dataIndex: 'ir', render: (v: number) => fmtNum(v, 3) },
    { title: 't 值（naive）', dataIndex: 't_stat', render: (v: number) => fmtNum(v, 2) },
    {
      title: 't 值（NW 校正）', dataIndex: 't_stat_nw',
      render: (v: number) => (v == null ? '—' : <strong>{fmtNum(v, 2)}</strong>),
    },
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
              {/* 六个字段竖排占 450px，窄屏下会把结果整块推到首屏之外；
                  两列排布后压到 280px，分析按钮仍在首屏。 */}
              <Row gutter={12}>
                <Col span={12}>
                  <Form.Item name="factor" label="因子">
                    <Select
                      options={factors.map((f) => ({
                        value: f.name,
                        label: `${f.label}（${f.category}）`,
                      }))}
                      disabled={multi.length > 0}
                    />
                  </Form.Item>
                </Col>
                <Col span={12}>
                  <Form.Item
                    name="multi"
                    label="多因子等权合成"
                    tooltip="选中后上面的单因子失效：各因子横截面 z-score 后等权平均"
                  >
                    <Select
                      mode="multiple"
                      allowClear
                      maxTagCount="responsive"
                      placeholder="可选，2~4 个"
                      options={factors.map((f) => ({ value: f.name, label: f.label }))}
                    />
                  </Form.Item>
                </Col>
              </Row>
              <Form.Item name="universe" label="标的池">
                <UniverseSelect />
              </Form.Item>
              <Row gutter={12}>
                <Col span={14}>
                  <Form.Item name="range" label="区间">
                    <DatePicker.RangePicker style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col span={5}>
                  <Form.Item name="horizon" label="持有期(日)">
                    <InputNumber style={{ width: '100%' }} min={1} max={60} />
                  </Form.Item>
                </Col>
                <Col span={5}>
                  <Form.Item name="groups" label="分层数">
                    <InputNumber style={{ width: '100%' }} min={3} max={10} />
                  </Form.Item>
                </Col>
              </Row>
              <Button type="primary" block icon={<ExperimentOutlined />} loading={loading} onClick={submit}>
                开始分析
              </Button>
              <div style={{ color: '#5d6c8a', fontSize: 12, marginTop: 10, lineHeight: 1.7 }}>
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
                  <Col xs={12} sm={8} lg={4}><Statistic title="IC 均值" value={fmtNum(result.ic.ic_mean, 4)} /></Col>
                  <Col xs={12} sm={8} lg={4}><Statistic title="IR" value={fmtNum(result.ic.ir, 3)} /></Col>
                  <Col xs={12} sm={8} lg={4}>
                    <Statistic title="t 值 NW" value={fmtNum(nwT(result.ic), 2)} />
                    <div style={{ color: '#6b7b96', fontSize: 11, marginTop: -4 }}>
                      naive {fmtNum(result.ic.t_stat, 2)}
                    </div>
                  </Col>
                  <Col xs={12} sm={8} lg={4}><Statistic title="IC>0 占比" value={fmtPct(result.ic.positive_ratio, 1)} /></Col>
                  <Col xs={12} sm={8} lg={4}><Statistic title="样本天数" value={result.ic.days} /></Col>
                  <Col xs={12} sm={8} lg={4}>
                    <div style={{ color: '#8b9bb8', fontSize: 12, marginBottom: 4 }}>分层结论</div>
                    <Tag color={result.layers.monotonicity.verdict.includes('无效') ? 'red' : 'green'}>
                      {result.layers.monotonicity.verdict}（ρ={fmtNum(result.layers.monotonicity.rank_corr, 2)}）
                    </Tag>
                  </Col>
                </Row>
                <Alert
                  style={{ marginTop: 14 }}
                  type={
                    (Math.abs(nwT(result.ic)) >= 2 || Math.abs(result.layers.monotonicity.rank_corr || 0) >= 0.8)
                    && Math.abs(result.layers.monotonicity.rank_corr || 0) >= 0.5
                      ? 'success' : 'warning'
                  }
                  showIcon
                  message={verdictText(result)}
                  description={
                    result.horizon > 1
                      ? `${result.horizon} 日持有期的相邻样本重叠 ${result.horizon - 1} 天，IC 序列自相关，`
                        + `t = IR·√n 会虚高。上面的判定已改用 Newey-West（滞后 ${result.horizon - 1} 期）。`
                      : undefined
                  }
                />
              </Card>

              <Card className="panel" title="每日 IC（含 60 日滚动均值）">
                <Chart option={icOption} height={300} />
              </Card>

              <Card
                className="panel"
                title="IC 月度热力图"
              >
                <div style={{ color: '#6b7b96', fontSize: 12, marginBottom: 8 }}>
                  按年月摊开的 IC 均值。整行偏红说明那一年动量是反向的——全样本均值接近 0，往往就是红绿年份互相抵消。
                </div>
                <Chart option={monthOption} height={Math.max(150, (result.ic_monthly?.length || 6) * 34 + 70)} />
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

              <Card
                className="panel"
                title="IC 分布"
                extra={
                  result.ic_hist?.skew != null
                    ? <span style={{ color: '#6b7b96', fontSize: 12 }}>
                        偏度 {result.ic_hist.skew}{"\u3000"}中位数 {fmtNum(result.ic_hist.median, 4)}{"\u3000"}均值 {fmtNum(result.ic_hist.mean, 4)}
                        {Math.abs(result.ic_hist.mean) > Math.abs(result.ic_hist.median) * 2 && '（均值被左尾拖走，看中位数）'}
                      </span>
                    : null
                }
              >
                <Chart option={histOption} height={230} />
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

// 显著性一律读 NW 口径；horizon=1 时后端返回 null，退回 naive
const nwT = (o: any): number => o?.t_stat_nw ?? o?.t_stat ?? 0

function verdictText(r: any) {
  const t = Math.abs(nwT(r.ic || {}))
  const rho = Math.abs(r.layers.monotonicity.rank_corr || 0)
  const icAbs = Math.abs(r.ic?.ic_mean || 0)
  if (t >= 2 && rho >= 0.5) {
    return 'IC 显著且分层单调，方向一致：具备作为选股信号的初步条件，仍需样本外验证。'
  }
  if (t < 2 && rho >= 0.7) {
    // demo 池实测就是这样：IC 0.0205 / NW t 1.74，但 Q5 年化 22.6% vs Q1 1.5%、ρ=1.00。
    // 日度秩相关被极端日稀释，分层（持有 5 日的组合收益）才是钱真正落地的地方。
    return `IC 均值只有 ${icAbs.toFixed(4)}、NW 校正后 t 未过 2，但分层几乎完全单调（ρ=${rho.toFixed(2)}）：`
      + '信号被少数极端日稀释，日度 IC 低估了它。这种因子别按 IC 判死刑，看头部组合能不能持续跑赢，再用样本外确认。'
  }
  if (t < 2) {
    return 'IC 的 t 值（NW 校正后）未达 2，分层也不单调：这个因子在这段区间内没有稳定预测力，不建议直接用于选股。'
  }
  return 'IC 显著但分层不单调：说明信号只在一端有效（或多空两端不对称），用的时候只取头部而非整段排序。'
}
