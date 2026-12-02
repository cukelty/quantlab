import { SafetyCertificateOutlined } from '@ant-design/icons'
import {
  Alert, Button, Card, Col, DatePicker, Form, InputNumber, Input, Row, Select, Space, Statistic, Table, Tabs, Tag, message,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, fmtNum, fmtPct, isAbortError, waitTask } from '../api/client'
import Chart from '../components/Chart'
import UniverseSelect, { DEFAULT_UNIVERSE } from '../components/UniverseSelect'

/**
 * 验证工作台：回答三个问题
 * 1) 参数扫描 —— 收益是不是只在某一个点上才好（参数平原 vs 针尖）
 * 2) 样本内外 —— 同一组参数换一段时间还成不成立
 * 3) Walk-Forward —— 只用历史选参数，逐段向未来推，拼出真正的样本外净值
 */
export default function Validation() {
  const [strategies, setStrategies] = useState<any[]>([])
  const [sid, setSid] = useState<string>('')
  const [schema, setSchema] = useState<any>({})
  const [task, setTask] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<any>(null)
  const [mode, setMode] = useState<string>('sweep')

  const [form] = Form.useForm()
  const taskCtrlRef = useRef<AbortController | null>(null)
  useEffect(() => () => { taskCtrlRef.current?.abort() }, [])

  useEffect(() => {
    api.strategies().then((s) => {
      setStrategies(s)
      if (s.length) setSid(s[0].id)
    })
  }, [])

  useEffect(() => {
    if (!sid) return
    const s = strategies.find((x) => x.id === sid)
    setSchema(s?.params_schema || {})
  }, [sid, strategies])

  const numericKeys = useMemo(
    () => Object.entries(schema?.properties || {})
      .filter(([, v]: [string, any]) => v.type === 'integer' || v.type === 'number')
      .map(([k]) => k),
    [schema],
  )

  const parseGrid = (raw: Record<string, string | undefined>) => {
    const grid: Record<string, any[]> = {}
    Object.entries(raw || {}).forEach(([k, v]) => {
      if (!v || !String(v).trim()) return
      const vals = String(v).split(',').map((x) => x.trim()).filter(Boolean)
        .map((x) => (Number.isNaN(Number(x)) ? x : Number(x)))
      if (vals.length) grid[k] = vals
    })
    return grid
  }

  const run = async () => {
    const v = await form.validateFields()
    const start = v.range[0].format('YYYY-MM-DD')
    const end = v.range[1].format('YYYY-MM-DD')
    const ctrl = new AbortController()
    taskCtrlRef.current = ctrl
    setBusy(true)
    setResult(null)
    try {
      let taskId = ''
      if (mode === 'sweep') {
        const grid = parseGrid(v.grid || {})
        if (!Object.keys(grid).length) throw new Error('至少要为一个参数填写候选值，例如 5,10,20')
        taskId = (await api.sweep({
          strategy_id: sid, params: {}, param_grid: grid, universe: v.universe || DEFAULT_UNIVERSE,
          start, end, benchmark: v.benchmark,
        })).task_id
      } else {
        const grid = parseGrid(v.grid || {})
        taskId = (await api.walkforward({
          strategy_id: sid, params: {}, param_grid: grid, universe: v.universe || DEFAULT_UNIVERSE,
          start, end, benchmark: v.benchmark, mode: v.mode,
          n_splits: v.n_splits, train_months: v.train_months, test_months: v.test_months,
          split_ratio: v.split_ratio, objective: v.objective,
        })).task_id
      }
      const t = await waitTask(taskId, { signal: ctrl.signal, onProgress: setTask })
      setTask(t)
      if (t.status === 'success') {
        setResult(t.result)
        message.success('完成')
      } else {
        message.error(`失败：${(t.error || '').slice(0, 240)}`)
      }
    } catch (e: any) {
      if (!isAbortError(e)) message.error(e.message)
    } finally {
      setBusy(false)
    }
  }

  const oosOption = useMemo(() => {
    const pts = result?.oos_curve || []
    if (!pts.length) return {}
    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: { trigger: 'axis' },
      grid: { left: 62, right: 18, top: 20, bottom: 34 },
      xAxis: { type: 'category', data: pts.map((p: any) => p.date), axisLabel: { color: '#64748b' } },
      yAxis: {
        type: 'value', scale: true, splitLine: { lineStyle: { color: '#131d33' } },
        axisLabel: { color: '#64748b', formatter: (x: number) => `${(x / 10000).toFixed(0)}万` },
      },
      series: [{
        type: 'line', showSymbol: false, data: pts.map((p: any) => p.equity),
        lineStyle: { width: 2, color: '#f59e0b' }, areaStyle: { opacity: 0.1, color: '#f59e0b' },
      }],
    }
  }, [result])

  return (
    <div>
      <h2 className="page-title">验证工作台</h2>
      <div className="page-desc">
        回测能赚钱不等于策略有效。这里用参数平原、样本内外、Walk-Forward 三种方式，把"运气"和"能力"分开。
      </div>

      <Row gutter={[16, 16]} style={{ marginTop: 14 }}>
        <Col xs={24} lg={8}>
          <Card className="panel" title="配置">
            <Tabs
              size="small"
              activeKey={mode}
              onChange={(k) => { setMode(k); setResult(null) }}
              items={[
                { key: 'sweep', label: '参数扫描' },
                { key: 'walkforward', label: '样本外' },
              ]}
            />
            <Form
              form={form}
              layout="vertical"
              initialValues={{
                range: [dayjs('2019-01-01'), dayjs()],
                universe: DEFAULT_UNIVERSE,
                benchmark: 'index:000300',
                mode: 'walkforward',
                n_splits: 4,
                train_months: 24,
                test_months: 6,
                split_ratio: 0.7,
                objective: 'sharpe',
              }}
            >
              <Form.Item label="策略">
                <Select
                  value={sid}
                  onChange={setSid}
                  options={strategies.map((s) => ({ value: s.id, label: `${s.name} (${s.id})` }))}
                />
              </Form.Item>
              <Form.Item name="universe" label="标的池">
                <UniverseSelect />
              </Form.Item>
              <Form.Item name="range" label="区间">
                <DatePicker.RangePicker style={{ width: '100%' }} />
              </Form.Item>

              <div style={{ color: '#7f90b0', fontSize: 12, margin: '2px 0 8px' }}>
                参数候选值（逗号分隔，留空表示不扫这个参数）
              </div>
              {numericKeys.length === 0 && (
                <div style={{ color: '#64748b', fontSize: 12, marginBottom: 10 }}>该策略没有数值型参数</div>
              )}
              {numericKeys.map((k) => (
                <Form.Item key={k} name={['grid', k]} label={schema.properties[k]?.title || k}>
                  <Input placeholder="例如 5,10,20" />
                </Form.Item>
              ))}

              {mode === 'walkforward' && (
                <>
                  <Row gutter={12}>
                    <Col span={12}>
                      <Form.Item name="mode" label="方式">
                        <Select options={[
                          { value: 'walkforward', label: '滚动前推' },
                          { value: 'holdout', label: '简单 7/3 切分' },
                        ]} />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item name="objective" label="择优指标">
                        <Select options={[
                          { value: 'sharpe', label: '夏普' },
                          { value: 'annual_return', label: '年化' },
                          { value: 'calmar', label: 'Calmar' },
                        ]} />
                      </Form.Item>
                    </Col>
                  </Row>
                  <Row gutter={12}>
                    <Col span={8}>
                      <Form.Item name="n_splits" label="窗口数"><InputNumber style={{ width: '100%' }} min={1} max={20} /></Form.Item>
                    </Col>
                    <Col span={8}>
                      <Form.Item name="train_months" label="训练(月)"><InputNumber style={{ width: '100%' }} min={6} max={60} /></Form.Item>
                    </Col>
                    <Col span={8}>
                      <Form.Item name="test_months" label="测试(月)"><InputNumber style={{ width: '100%' }} min={1} max={24} /></Form.Item>
                    </Col>
                  </Row>
                </>
              )}

              <Form.Item name="benchmark" label="基准口径">
                <Select options={[
                  { value: 'index:000300', label: '沪深300 指数' },
                  { value: 'index:000905', label: '中证500 指数' },
                  { value: 'ew_bh', label: '池内等权买入持有' },
                  { value: 'none', label: '不计算' },
                ]} />
              </Form.Item>

              <Button type="primary" block icon={<SafetyCertificateOutlined />} loading={busy} onClick={run}>
                {busy ? `执行中 ${Math.round(task?.progress || 0)}%` : '开始验证'}
              </Button>
              {busy && <div style={{ color: '#64748b', fontSize: 12, marginTop: 8 }}>{task?.message || '排队中…'}</div>}
            </Form>
          </Card>
        </Col>

        <Col xs={24} lg={16}>
          {!result && (
            <Card className="panel">
              <div style={{ color: '#64748b', padding: 40, textAlign: 'center' }}>左侧配置后点击「开始验证」</div>
            </Card>
          )}

          {result?.mode === 'walkforward' && (
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card className="panel" title="样本外总结">
                <Row gutter={16}>
                  <Col span={5}><Statistic title="窗口数" value={result.summary.n_windows} /></Col>
                  <Col span={5}><Statistic title="样本外年化" value={fmtPct(result.summary.oos_annual_return)} /></Col>
                  <Col span={5}><Statistic title="训练段均值" value={fmtNum(result.summary.avg_train_score, 2)} /></Col>
                  <Col span={5}><Statistic title="测试段均值" value={fmtNum(result.summary.avg_test_sharpe, 2)} /></Col>
                  <Col span={4}><Statistic title="保留率" value={fmtNum(result.summary.retention, 2)} /></Col>
                </Row>
                {result.summary.pbo?.pbo !== undefined && result.summary.pbo?.pbo !== null && (
                  <Alert
                    style={{ marginTop: 12 }}
                    showIcon
                    type={result.summary.pbo.pbo <= 0.2 ? 'success' : result.summary.pbo.pbo <= 0.4 ? 'warning' : 'error'}
                    message={`PBO 过拟合概率 ≈ ${fmtNum(result.summary.pbo.pbo, 2)}（${result.summary.pbo.n_folds} 个窗口）`}
                    description={result.summary.pbo.note + ' 训练段选出的参数，在样本外排到后 50% 的窗口占比越高，越说明参数是在拟合噪声。'}
                  />
                )}
                <Alert
                  style={{ marginTop: 14 }}
                  showIcon
                  type={(result.summary.retention ?? 0) >= 0.7 ? 'success' : (result.summary.retention ?? 0) >= 0.3 ? 'warning' : 'error'}
                  message={retentionText(result.summary)}
                />
                {result.oos_curve?.length > 0 && <Chart option={oosOption} height={280} />}
              </Card>

              <Card className="panel" title="逐窗口明细">
                <Table
                  size="small"
                  rowKey={(r: any) => r.test_start}
                  pagination={false}
                  dataSource={result.windows}
                  columns={[
                    { title: '训练段', render: (_, r: any) => `${r.train_start} ~ ${r.train_end}`, width: 190 },
                    { title: '测试段', render: (_, r: any) => `${r.test_start} ~ ${r.test_end}`, width: 190 },
                    { title: '选中参数', dataIndex: 'best_label' },
                    { title: '训练得分', dataIndex: 'train_score', render: (v: number) => fmtNum(v, 2) },
                    { title: '测试年化', dataIndex: 'test_return', render: (v: number) => <span className={v >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span> },
                    { title: '测试夏普', dataIndex: 'test_sharpe', render: (v: number) => fmtNum(v, 2) },
                    { title: '测试回撤', dataIndex: 'test_maxdd', render: (v: number) => fmtPct(v) },
                  ]}
                />
              </Card>
            </Space>
          )}

          {result?.mode === 'holdout' && (
            <Card className="panel" title={`样本内外对比（切分日 ${result.split_date}）`}>
              <Row gutter={16}>
                <Col span={6}><Statistic title="样本内年化" value={fmtPct(result.in_sample.annual_return)} /></Col>
                <Col span={6}><Statistic title="样本内夏普" value={fmtNum(result.in_sample.sharpe, 2)} /></Col>
                <Col span={6}><Statistic title="样本外年化" value={fmtPct(result.out_of_sample.annual_return)} /></Col>
                <Col span={6}><Statistic title="样本外夏普" value={fmtNum(result.out_of_sample.sharpe, 2)} /></Col>
              </Row>
              <Alert style={{ marginTop: 14 }} showIcon
                type={result.retention >= 0.7 ? 'success' : result.retention >= 0.3 ? 'warning' : 'error'}
                message={result.verdict} description={`保留率 = 样本外夏普 / 样本内夏普 = ${fmtNum(result.retention, 2)}`} />
            </Card>
          )}

          {result?.rows && (
            <Card className="panel" title={`参数扫描（${result.rows.length} 组）`}>
              {result.significance && (
                <Alert
                  style={{ marginBottom: 12 }}
                  showIcon
                  type={(result.significance.dsr ?? 0) >= 0.95 ? 'success' : (result.significance.dsr ?? 0) >= 0.8 ? 'warning' : 'error'}
                  message={`多重检验校正 DSR = ${fmtNum(result.significance.dsr, 3)}（${result.significance.note}）`}
                  description={
                    `扫了 ${result.n_trials} 组参数，随机也能拿到年化夏普约 ${fmtNum(result.significance.sr0_ann, 2)}；`
                    + `最优组夏普 ${fmtNum(result.significance.sharpe_ann, 2)} 扣掉这个门槛后，`
                    + `显著性概率 ${fmtNum(result.significance.dsr, 3)}。`
                    + `低于 0.95 不要当"找到了策略"，只当"值得再验一遍"。`
                  }
                />
              )}
              <Table
                size="small"
                rowKey={(r: any) => JSON.stringify(r.params)}
                pagination={{ pageSize: 12, size: 'small' }}
                dataSource={result.rows}
                columns={[
                  ...result.keys.map((k: string) => ({
                    title: k, width: 100,
                    render: (_: any, r: any) => (r.error ? <Tag color="red">失败</Tag> : r.params?.[k]),
                  })),
                  { title: '年化', render: (_: any, r: any) => r.error ? '—' : <span className={r.annual_return >= 0 ? 'pos' : 'neg'}>{fmtPct(r.annual_return)}</span> },
                  { title: '夏普', render: (_: any, r: any) => fmtNum(r.sharpe, 2) },
                  { title: '回撤', render: (_: any, r: any) => fmtPct(r.max_drawdown) },
                  { title: '超额年化', render: (_: any, r: any) => fmtPct(r.excess_cagr) },
                  { title: '报告', render: (_: any, r: any) => r.run_id ? <a href={`/backtests/${r.run_id}`} className="ql-mono">{r.run_id}</a> : '—' },
                ]}
              />
            </Card>
          )}
        </Col>
      </Row>
    </div>
  )
}

function retentionText(s: any) {
  const r = s.retention ?? 0
  if (r >= 0.7) return `样本外保留了 ${(r * 100).toFixed(0)}% 的夏普，参数不算过拟合。`
  if (r >= 0.3) return `样本外只保留 ${(r * 100).toFixed(0)}% 的夏普，存在过拟合约。实盘预期要大幅打折。`
  return `样本外保留率 ${(r * 100).toFixed(0)}%，策略基本是拟合历史的产物，不建议投入真金。`
}
