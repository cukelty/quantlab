import { ExperimentOutlined, LineChartOutlined } from '@ant-design/icons'
import { Button, Card, Col, Form, Input, Progress, Row, Select, Table, Tag, message } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtNum, fmtPct, waitTask } from '../api/client'
import Chart from '../components/Chart'

export default function Experiments() {
  const [runs, setRuns] = useState<any[]>([])
  const [chosen, setChosen] = useState<string[]>([])
  const [cmp, setCmp] = useState<any>(null)
  const [strategies, setStrategies] = useState<any[]>([])
  const [current, setCurrent] = useState<any>(null)
  const [sweeping, setSweeping] = useState(false)
  const [task, setTask] = useState<any>(null)
  const [sweepRows, setSweepRows] = useState<any[]>([])
  const [form] = Form.useForm()

  useEffect(() => {
    api.runs(50).then(setRuns)
    api.strategies().then((s) => {
      setStrategies(s)
      if (s.length) {
        form.setFieldsValue({ strategy_id: s[0].id })
        setCurrent(s[0])
      }
    })
  }, [])

  const doCompare = async () => {
    if (chosen.length < 2) return message.warning('至少选择 2 条回测')
    setCmp(await api.compare(chosen))
  }

  const submitSweep = async () => {
    const v = await form.validateFields()
    const schema = current?.params_schema?.properties || {}
    const spec = schema[v.param]
    if (!spec) return message.error('参数不存在')
    const values = String(v.values).split(',').map((x) => x.trim()).filter(Boolean)
      .map((x) => (spec.type === 'integer' ? parseInt(x) : spec.type === 'number' ? parseFloat(x) : x))
    if (values.length < 2) return message.warning('至少给 2 个取值')

    setSweeping(true)
    try {
      const { task_id } = await api.sweep({
        strategy_id: v.strategy_id,
        params: {},
        param_grid: { [v.param]: values },
        universe: 'demo',
        start: '2019-01-01',
        end: new Date().toISOString().slice(0, 10),
      })
      const t = await waitTask(task_id, (tk) => setTask(tk))
      setTask(t)
      if (t.status === 'success') {
        setSweepRows(t.result.rows || [])
        message.success('扫描完成')
        api.runs(50).then(setRuns)
      } else message.error((t.error || '').slice(0, 200))
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setSweeping(false)
    }
  }

  const curveOption = useMemo(() => {
    const curves = cmp?.curves || {}
    const ids = Object.keys(curves)
    const dates = ids.length ? curves[ids[0]].map((p: any) => p.date) : []
    return {
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis' },
      legend: { data: ids, textStyle: { color: '#93a3c2' } },
      grid: { left: 60, right: 20, top: 40, bottom: 30 },
      xAxis: { type: 'category', data: dates, axisLabel: { color: '#64748b' } },
      yAxis: { type: 'value', scale: true, splitLine: { lineStyle: { color: '#131d33' } }, axisLabel: { color: '#64748b' } },
      series: ids.map((id) => ({
        name: id, type: 'line', showSymbol: false,
        data: (curves[id] || []).map((p: any) => p.equity),
      })),
    }
  }, [cmp])

  const compareColumns = (cmp?.metric_keys || []).map((k: string) => ({
    title: k, dataIndex: k,
    render: (v: any) => (typeof v === 'number' ? (Math.abs(v) < 1 ? fmtPct(v) : fmtNum(v)) : v ?? '—'),
  }))

  return (
    <div>
      <h2 className="page-title">实验对比</h2>
      <div className="page-desc">把不同参数、不同策略的回测放到同一张表里看；参数扫描用来判断「参数平原」而不是单点最优。</div>

      <Card className="panel" title={<span><ExperimentOutlined /> 参数扫描</span>} style={{ marginBottom: 16 }}>
        <Form form={form} layout="inline" initialValues={{ universe: 'demo' }}>
          <Form.Item name="strategy_id" label="策略">
            <Select style={{ width: 220 }} options={strategies.map((s) => ({ value: s.id, label: s.name }))}
              onChange={(v) => setCurrent(strategies.find((s) => s.id === v))} />
          </Form.Item>
          <Form.Item name="param" label="参数">
            <Select style={{ width: 160 }} options={Object.entries(current?.params_schema?.properties || {})
              .map(([k, v]: [string, any]) => ({ value: k, label: v.title || k }))} />
          </Form.Item>
          <Form.Item name="values" label="取值（逗号分隔）" initialValue="5,10,20,30">
            <Input style={{ width: 180 }} placeholder="5,10,20,30" />
          </Form.Item>
          <Form.Item>
            <Button type="primary" loading={sweeping} onClick={submitSweep} icon={<LineChartOutlined />}>
              开始扫描
            </Button>
          </Form.Item>
        </Form>
        {(task || sweeping) && (
          <div style={{ marginTop: 10, maxWidth: 520 }}>
            <Progress percent={Math.round(task?.progress || 0)} size="small" />
            <div style={{ color: '#64748b', fontSize: 12 }}>{task?.message || '排队中…'}</div>
          </div>
        )}
        {sweepRows.length > 0 && (
          <Table
            style={{ marginTop: 14 }}
            size="small"
            rowKey={(r: any) => JSON.stringify(r.params)}
            dataSource={sweepRows}
            pagination={false}
            columns={[
              { title: '参数', render: (_, r: any) => <span className="ql-mono">{JSON.stringify(r.params)}</span> },
              { title: '年化', dataIndex: 'annual_return', render: (v) => (v !== undefined ? <span className={v >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span> : '—') },
              { title: '夏普', dataIndex: 'sharpe', render: (v) => fmtNum(v) },
              { title: '回撤', dataIndex: 'max_drawdown', render: (v) => fmtPct(v) },
              { title: '回测', dataIndex: 'run_id', render: (v) => (v ? <Link to={`/backtests/${v}`} className="ql-mono">{v}</Link> : '—') },
            ]}
          />
        )}
      </Card>

      <Card className="panel" title="多回测对比" extra={<Button onClick={doCompare} disabled={chosen.length < 2}>对比选中（{chosen.length}）</Button>}>
        <Table
          size="small"
          rowKey="id"
          dataSource={runs.filter((r) => r.status === 'success')}
          pagination={{ pageSize: 6, size: 'small' }}
          rowSelection={{ selectedRowKeys: chosen, onChange: (k) => setChosen(k as string[]) }}
          columns={[
            { title: 'ID', dataIndex: 'id', width: 130, render: (v) => <Link className="ql-mono" to={`/backtests/${v}`}>{v}</Link> },
            { title: '策略', dataIndex: 'strategy_id' },
            {
              title: '可信度', width: 100,
              render: (_, r: any) => {
                const c = r.credibility
                if (!c) return <span style={{ color: '#64748b' }}>—</span>
                const color = c.grade === 'A' ? 'green' : c.grade === 'B' ? 'gold' : 'red'
                return (
                  <span title={[c.headline, ...(c.blockers || [])].join('\n')}>
                    <Tag color={color}>{c.grade}</Tag>
                  </span>
                )
              },
            },
            { title: '区间', render: (_, r: any) => `${r.start_date} ~ ${r.end_date}` },
            { title: '年化', render: (_, r: any) => fmtPct(r.metrics?.annual_return) },
            { title: '夏普', render: (_, r: any) => fmtNum(r.metrics?.sharpe) },
            { title: '回撤', render: (_, r: any) => fmtPct(r.metrics?.max_drawdown) },
            { title: '参数', render: (_, r: any) => <span className="ql-mono" style={{ fontSize: 11.5, color: '#7f90b0' }}>{JSON.stringify(r.params)}</span> },
          ]}
        />

        {cmp && (
          <>
            <div style={{ marginTop: 16 }}>
              <Chart option={curveOption} height={340} />
            </div>
            <Table
              style={{ marginTop: 14 }}
              size="small"
              rowKey="run_id"
              pagination={false}
              dataSource={cmp.rows}
              scroll={{ x: 900 }}
              columns={[
                { title: '回测', dataIndex: 'run_id', fixed: 'left', width: 140, render: (v) => <Link className="ql-mono" to={`/backtests/${v}`}>{v}</Link> },
                { title: '策略', dataIndex: 'strategy', width: 130 },
                ...compareColumns.map((c: any) => ({ ...c, width: 110 })),
              ]}
            />
          </>
        )}
      </Card>

      <Card className="panel" style={{ marginTop: 16 }} title="怎么读这些数字">
        <ul style={{ color: '#93a3c2', fontSize: 12.5, lineHeight: 2, margin: 0, paddingLeft: 18 }}>
          <li><b>参数平原</b>：扫描结果里，好参数应该是连成一片的，而不是孤零零一个峰值。单点最优 = 大概率过拟合。</li>
          <li><b>超额年化 / 信息比率</b>：先看能不能跑赢等权基准，再谈绝对收益。</li>
          <li><b>换手</b>：年换手超过 20 倍时，成本敏感性会把收益吃掉，务必把滑点调到 2 倍再跑一次。</li>
          <li><b>样本内外</b>：前 70% 调参、后 30% 只验证一次；两者差异过大说明策略不稳。</li>
        </ul>
      </Card>
    </div>
  )
}
