import { PlayCircleOutlined, ReloadOutlined } from '@ant-design/icons'
import {
  Button, Card, Col, DatePicker, Form, InputNumber, Row, Select, Table, Tag, message, Progress,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, fmtNum, fmtPct, waitTask } from '../api/client'
import SchemaFields, { defaultsOf } from '../components/ParamForm'

export default function BacktestCenter() {
  const nav = useNavigate()
  const [strategies, setStrategies] = useState<any[]>([])
  const [current, setCurrent] = useState<any>(null)
  const [runs, setRuns] = useState<any[]>([])
  const [running, setRunning] = useState(false)
  const [task, setTask] = useState<any>(null)
  const [form] = Form.useForm()

  const loadRuns = () => api.runs(50).then(setRuns).catch(() => {})

  useEffect(() => {
    api.strategies().then((s) => {
      setStrategies(s)
      if (s.length) {
        form.setFieldsValue({ strategy_id: s[0].id })
        pick(s[0].id, s)
      }
    })
    loadRuns()
  }, [])

  const pick = async (sid: string, list = strategies) => {
    const s = list.find((x) => x.id === sid) || (await api.strategy(sid))
    setCurrent(s)
    form.setFieldsValue({
      universe: 'demo',
      range: [dayjs('2019-01-01'), dayjs()],
      benchmark: 'index:000300',
      initial_cash: 1000000,
      commission_rate: 0.00025,
      slippage_bps: 5,
      params: defaultsOf(s.params_schema),
    })
  }

  const submit = async () => {
    const v = await form.validateFields()
    setRunning(true)
    try {
      const { task_id } = await api.runBacktest({
        strategy_id: v.strategy_id,
        params: v.params || {},
        benchmark: v.benchmark,
        universe: v.universe,
        start: v.range[0].format('YYYY-MM-DD'),
        end: v.range[1].format('YYYY-MM-DD'),
        cost: {
          initial_cash: v.initial_cash,
          commission_rate: v.commission_rate,
          slippage_bps: v.slippage_bps,
        },
      })
      const t = await waitTask(task_id, (tk) => setTask(tk))
      setTask(t)
      if (t.status === 'success') {
        message.success(t.result?.reused ? '命中相同配置的历史回测' : '回测完成')
        await loadRuns()
        nav(`/backtests/${t.result.run_id}`)
      } else {
        message.error(`失败：${(t.error || '').split('\n')[0].slice(0, 160)}`)
      }
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setRunning(false)
    }
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
        <div>
          <h2 className="page-title">回测中心</h2>
          <div className="page-desc">异步执行 · A 股规则（T+1 / 涨跌停 / 整手 / 成交量约束 / 费用滑点）</div>
        </div>
        <Button icon={<ReloadOutlined />} onClick={loadRuns}>刷新列表</Button>
      </div>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={8}>
          <Card className="panel" title="新建回测">
            <Form form={form} layout="vertical">
              <Form.Item name="strategy_id" label="策略" rules={[{ required: true }]}>
                <Select
                  options={strategies.map((s) => ({ value: s.id, label: `${s.name} (${s.id})` }))}
                  onChange={(v) => pick(v)}
                />
              </Form.Item>
              <Row gutter={12}>
                <Col span={10}>
                  <Form.Item name="universe" label="标的池"><Select options={[{ value: 'demo', label: '样例池' }, { value: 'hs300', label: '沪深300' }]} /></Form.Item>
                </Col>
                <Col span={14}>
                  <Form.Item name="range" label="区间"><DatePicker.RangePicker style={{ width: '100%' }} /></Form.Item>
                </Col>
              </Row>
              <div style={{ color: '#7f90b0', fontSize: 12, margin: '2px 0 10px' }}>策略参数</div>
              {current && <SchemaFields schema={current.params_schema} />}
              <div style={{ color: '#7f90b0', fontSize: 12, margin: '2px 0 10px', borderTop: '1px solid #16213a', paddingTop: 10 }}>
                成本与资金
              </div>
              <Row gutter={12}>
                <Col span={12}><Form.Item name="initial_cash" label="初始资金"><InputNum /></Form.Item></Col>
                <Col span={12}><Form.Item name="slippage_bps" label="滑点(bps)"><InputNum max={200} /></Form.Item></Col>
              </Row>
              <Form.Item name="commission_rate" label="佣金率"><InputNum step={0.00005} max={0.01} /></Form.Item>
              <Form.Item
                name="benchmark"
                label="基准口径"
                tooltip="想判断「有没有跑赢大盘」就选沪深300 指数；ew_bh 只是你选的这篮子股票的等权组合，不是指数"
              >
                <Select
                  options={[
                    { value: 'index:000300', label: '沪深300 指数（真实基准）' },
                    { value: 'index:000905', label: '中证500 指数' },
                    { value: 'ew_bh', label: '池内等权买入持有（自建，非指数）' },
                    { value: 'ew_daily', label: '池内等权日度再平衡' },
                    { value: 'none', label: '不计算基准' },
                  ]}
                />
              </Form.Item>
              <Button type="primary" block icon={<PlayCircleOutlined />} loading={running} onClick={submit}>
                {running ? '回测执行中…' : '提交回测'}
              </Button>
              {(task || running) && (
                <div style={{ marginTop: 12 }}>
                  <Progress percent={Math.round(task?.progress || 0)} size="small" />
                  <div style={{ color: '#64748b', fontSize: 12 }}>{task?.message || '排队中…'}</div>
                </div>
              )}
            </Form>
          </Card>
        </Col>

        <Col xs={24} lg={16}>
          <Card className="panel" title="回测记录" extra={<span style={{ color: '#64748b', fontSize: 12 }}>点击查看报告</span>}>
            <Table
              size="small"
              rowKey="id"
              dataSource={runs}
              pagination={{ pageSize: 9, size: 'small' }}
              onRow={(r) => ({ onClick: () => nav(`/backtests/${r.id}`), style: { cursor: 'pointer' } })}
              columns={[
                { title: 'ID', dataIndex: 'id', width: 130, render: (v) => <Link to={`/backtests/${v}`} className="ql-mono">{v}</Link> },
                { title: '策略', dataIndex: 'strategy_id', width: 130 },
                { title: '区间', width: 180, render: (_, r: any) => `${r.start_date} ~ ${r.end_date}` },
                {
                  title: '年化', width: 80,
                  render: (_, r: any) => {
                    const v = r.metrics?.annual_return
                    return v === undefined ? '—' : <span className={v >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span>
                  },
                },
                { title: '夏普', width: 70, render: (_, r: any) => fmtNum(r.metrics?.sharpe) },
                { title: '回撤', width: 80, render: (_, r: any) => fmtPct(r.metrics?.max_drawdown) },
                {
                  title: '状态', dataIndex: 'status', width: 90,
                  render: (s) => <Tag color={s === 'success' ? 'green' : s === 'running' ? 'blue' : 'red'}>{s}</Tag>,
                },
                { title: '创建', dataIndex: 'created_at', width: 130, render: (v) => dayjs(v).format('MM-DD HH:mm') },
              ]}
            />
          </Card>
        </Col>
      </Row>
    </div>
  )
}

/** 数字输入的小封装（避免每个字段重复 props） */
function InputNum(props: any) {
  return <InputNumber style={{ width: '100%' }} min={props.min ?? 0} {...props} />
}
