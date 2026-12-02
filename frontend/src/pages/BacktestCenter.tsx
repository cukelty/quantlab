import { AppstoreOutlined, DownOutlined, PlayCircleOutlined, PlusOutlined, ReloadOutlined, StarFilled, StarOutlined, UnorderedListOutlined, UpOutlined } from '@ant-design/icons'
import {
  Button, Card, Col, Collapse, DatePicker, Empty, Form, InputNumber, Row, Segmented, Select, Space, Table, Tag,
  message, Progress, Input,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, fmtNum, fmtPct, isAbortError, waitTask } from '../api/client'
import EngineApproxTag from '../components/EngineBadge'
import SchemaFields, { defaultsOf } from '../components/ParamForm'
import UniverseSelect, { DEFAULT_UNIVERSE } from '../components/UniverseSelect'

export default function BacktestCenter() {
  const nav = useNavigate()
  const [strategies, setStrategies] = useState<any[]>([])
  const [current, setCurrent] = useState<any>(null)
  const [runs, setRuns] = useState<any[]>([])
  const [running, setRunning] = useState(false)
  const [task, setTask] = useState<any>(null)
  const [mode, setMode] = useState<'stock' | 'index'>('stock')
  // 表单默认收起：回测记录是每天要看的东西，新建是偶尔。13 个表单字段在窄屏上
  // 会把整张列表挤到一屏之外，而"上次那条跑成什么样"才是打开这个页面的第一诉求。
  const [formOpen, setFormOpen] = useState(false)
  const [idxList, setIdxList] = useState<any[]>([])
  const [form] = Form.useForm()
  // 列表筛选：141 条记录横跨三个引擎版本、参数表单 bug 前后、两套基准口径。
  // 混在一起按年化排序是在比不同年份的体检报告，所以先把口径分开。
  const [kw, setKw] = useState('')
  const [eraF, setEraF] = useState<string>('all')
  const [engF, setEngF] = useState<string>('all')
  // 研究站里 155 条记录，翻页找不到"上次那条"。收藏和主题标签是唯一低成本的抓手。
  const [favOnly, setFavOnly] = useState(false)
  const [tagF, setTagF] = useState<string>('all')
  const [view, setView] = useState<'list' | 'topic'>('list')

  // 竞态保护：切换策略时旧的 schema 预览请求不得覆盖新选择。
  const pickSeqRef = useRef(0)
  const taskCtrlRef = useRef<AbortController | null>(null)
  useEffect(() => () => { taskCtrlRef.current?.abort() }, [])

  const loadRuns = () => api.runs(500).then(setRuns).catch(() => {})

  const eras = useMemo(
    () => Array.from(new Set(runs.map((r) => r.calc_era || 'pre1.6'))).sort().reverse(),
    [runs],
  )
  const engines = useMemo(
    () => Array.from(new Set(runs.map((r) => r.engine_version).filter(Boolean))).sort().reverse(),
    [runs],
  )
  const tagCount = useMemo(() => {
    const m = new Map<string, number>()
    for (const r of runs) {
      for (const t of String(r.tags || '').split(',').filter(Boolean)) m.set(t, (m.get(t) || 0) + 1)
    }
    return Array.from(m.entries()).sort((a, b) => b[1] - a[1])
  }, [runs])

  const shown = useMemo(() => {
    const k = kw.trim().toLowerCase()
    return runs.filter((r) => {
      if (eraF !== 'all' && (r.calc_era || 'pre1.6') !== eraF) return false
      if (engF !== 'all' && r.engine_version !== engF) return false
      if (favOnly && !r.favorite) return false
      if (tagF !== 'all' && !String(r.tags || '').split(',').includes(tagF)) return false
      if (!k) return true
      const hay = [r.id, r.strategy_id, r.engine_version, r.calc_era, r.universe,
        JSON.stringify(r.params || {}), r.start_date, r.end_date].join(' ').toLowerCase()
      return hay.includes(k)
    })
  }, [runs, kw, eraF, engF, favOnly, tagF])

  const toggleFav = async (r: any) => {
    const next = !r.favorite
    setRuns((prev) => prev.map((x) => (x.id === r.id ? { ...x, favorite: next ? 1 : 0 } : x)))
    try {
      await api.runMeta(r.id, { favorite: next })
    } catch {
      message.error('收藏没存上')
      loadRuns()
    }
  }

  const onTagsSaved = (id: string, tags: string[]) =>
    setRuns((prev) => prev.map((x) => (x.id === id ? { ...x, tags: tags.join(',') } : x)))

  /** 按主题分组：一个 run 有多个标签会出现在多节，这是主题视角的正常表现。 */
  const topicGroups = useMemo(() => {
    const m = new Map<string, any[]>()
    for (const r of shown) {
      const ts = String(r.tags || '').split(',').filter(Boolean)
      for (const t of (ts.length ? ts : ['未分类'])) {
        if (!m.has(t)) m.set(t, [])
        m.get(t)!.push(r)
      }
    }
    return Array.from(m.entries()).sort((a, b) => {
      if (a[0] === '未分类') return 1
      if (b[0] === '未分类') return -1
      return b[1].length - a[1].length
    })
  }, [shown])

  useEffect(() => {
    api.strategies().then((s) => {
      setStrategies(s)
      if (s.length) {
        form.setFieldsValue({ strategy_id: s[0].id })
        pick(s[0].id, s)
      }
    })
    loadRuns()
    api.indexList().then((l) => setIdxList(l.filter((x: any) => x.synced))).catch(() => {})
  }, [])

  // 指数清单是异步来的，到货后把区间对到这只指数的真实数据范围
  useEffect(() => {
    if (!idxList.length) return
    const meta = idxList.find((x: any) => x.code === form.getFieldValue('index'))
    if (meta) form.setFieldsValue({ range: [dayjs(meta.start), dayjs(meta.end)] })
  }, [idxList])

  const pick = async (sid: string, list = strategies) => {
    const seq = ++pickSeqRef.current
    const s = list.find((x) => x.id === sid) || (await api.strategy(sid))
    if (seq !== pickSeqRef.current) return
    setCurrent(s)
    const isIdx = s.market === 'index'
    const code = form.getFieldValue('index') || idxList[0]?.code
    const meta = idxList.find((x) => x.code === code)
    form.setFieldsValue({
      universe: DEFAULT_UNIVERSE,
      index: code,
      // 指数自己有上市日，默认区间跟着数据走，免得一提交就报"起点太早"
      range: isIdx
        ? [dayjs(meta?.start || '2019-01-01'), dayjs(meta?.end || dayjs())]
        : [dayjs('2019-01-01'), dayjs()],
      benchmark: 'index:000300',
      initial_cash: 1000000,
      commission_rate: 0.00025,
      slippage_bps: 5,
      cost_rate: 0.0008,
      // SchemaFields 的字段名是平的（name="window"），没有 params 这一层。
      // 写成 { params: {...} } 会让表单永远显示空、提交也永远传空对象。
      ...defaultsOf(s.params_schema),
    })
  }

  const switchMode = (m: 'stock' | 'index') => {
    setMode(m)
    const list = strategies.filter((s) => (m === 'index' ? s.market === 'index' : s.market !== 'index'))
    if (list.length) {
      form.setFieldsValue({ strategy_id: list[0].id })
      pick(list[0].id, list)
    } else {
      setCurrent(null)
      form.setFieldsValue({ strategy_id: undefined })
    }
  }

  const onIndexChange = (code: string) => {
    const meta = idxList.find((x) => x.code === code)
    if (meta) form.setFieldsValue({ range: [dayjs(meta.start), dayjs(meta.end)] })
  }

  const submit = async () => {
    const v = await form.validateFields()
    const ctrl = new AbortController()
    taskCtrlRef.current = ctrl
    setRunning(true)
    try {
      const range = {
        start: v.range[0].format('YYYY-MM-DD'),
        end: v.range[1].format('YYYY-MM-DD'),
      }
      // 策略参数和表单字段在同一层，挑出表单自己的字段，剩下的就是策略参数
      const {
        strategy_id, universe, index, benchmark, range: _r,
        initial_cash, commission_rate, slippage_bps, cost_rate, ...params
      } = v
      const { task_id } = mode === 'index'
        ? await api.runIndex({
          strategy_id, params, index, ...range,
          cost_rate,
          cost: { initial_cash },
        })
        : await api.runBacktest({
          strategy_id, params, benchmark, universe, ...range,
          cost: { initial_cash, commission_rate, slippage_bps },
        })
      const t = await waitTask(task_id, { signal: ctrl.signal, onProgress: (tk) => setTask(tk) })
      setTask(t)
      if (t.status === 'success') {
        message.success(t.result?.reused ? '命中相同配置的历史回测' : '回测完成')
        await loadRuns()
        nav(`/backtests/${t.result.run_id}`)
      } else {
        message.error(`失败：${(t.error || '').split('\n')[0].slice(0, 160)}`)
      }
    } catch (e: any) {
      if (!isAbortError(e)) message.error(e.message)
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
          <Card className="panel"
            title={<span>新建回测</span>}
            extra={
              <Button size="small" type="text" onClick={() => setFormOpen((v) => !v)}
                icon={formOpen ? <UpOutlined /> : <DownOutlined />}>
                {formOpen ? '收起' : '展开'}
              </Button>
            }>
            {!formOpen && (
              <div style={{ color: '#64748b', fontSize: 12.5, lineHeight: 1.7 }}>
                策略 {strategies.length} 个、标的池与成本参数在展开后可选。
                <div style={{ marginTop: 6 }}>
                  <Button type="primary" ghost size="small" icon={<PlusOutlined />} onClick={() => setFormOpen(true)}>
                    新建一次回测
                  </Button>
                </div>
              </div>
            )}
            <Form form={form} layout="vertical" style={{ display: formOpen ? 'block' : 'none' }}>
              <Segmented
                block
                value={mode}
                onChange={(v) => switchMode(v as 'stock' | 'index')}
                options={[
                  { label: '股票池', value: 'stock' },
                  { label: '单指数', value: 'index' },
                ]}
                style={{ marginBottom: 14 }}
              />
              <Form.Item name="strategy_id" label="策略" rules={[{ required: true }]}>
                <Select
                  options={(mode === 'index'
                    ? strategies.filter((s) => s.market === 'index')
                    : strategies.filter((s) => s.market !== 'index')
                  ).map((s) => ({ value: s.id, label: `${s.name} (${s.id})` }))}
                  onChange={(v) => pick(v)}
                />
              </Form.Item>

              {mode === 'index' ? (
                <>
                  <Row gutter={12}>
                    <Col span={11}>
                      <Form.Item
                        name="index" label="指数" rules={[{ required: true }]}
                        tooltip="只列已经同步到本地的指数。不在列表里的先去数据中心同步"
                      >
                        <Select
                          onChange={onIndexChange}
                          options={idxList.map((x) => ({ value: x.code, label: `${x.name} ${x.code}` }))}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={13}>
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
                    <Col span={12}>
                      <Form.Item
                        name="cost_rate" label="单边费率"
                        tooltip="每次换仓按 |仓位变化| × 当前净值收费。0.0008 ≈ 万八，含佣金+冲击的粗估"
                      >
                        <InputNum step={0.0001} max={0.01} />
                      </Form.Item>
                    </Col>
                  </Row>
                  <div style={{
                    color: '#7f90b0', fontSize: 12, lineHeight: 1.6, marginBottom: 12,
                    background: 'rgba(139,92,246,0.08)', border: '1px solid rgba(139,92,246,0.25)',
                    borderRadius: 6, padding: '8px 10px',
                  }}>
                    指数模式<b>不撮合</b>：按目标仓位 × 指数日收益复利，T 日收盘定仓、T+1 生效。
                    基准固定为<b>同一指数的买入持有</b>，超额就是"择时到底有没有用"。
                  </div>
                </>
              ) : (
                <>
                  <Row gutter={12}>
                    <Col span={10}>
                      <Form.Item name="universe" label="标的池"><UniverseSelect /></Form.Item>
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
                </>
              )}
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
          <Card className="panel" title="回测记录"
            extra={<span style={{ color: '#64748b', fontSize: 12 }}>
              共 {runs.length} 条{shown.length !== runs.length ? `，筛出 ${shown.length} 条` : ''}｜点击查看报告
            </span>}>
            <Row gutter={8} style={{ marginBottom: 8 }}>
              <Col span={9}>
                <Input allowClear placeholder="搜策略 / 参数 / 区间 / run_id"
                  value={kw} onChange={(e) => setKw(e.target.value)} />
              </Col>
              <Col span={5}>
                <Select style={{ width: '100%' }} value={eraF} onChange={setEraF}
                  options={[{ value: 'all', label: '全部口径' },
                    ...eras.map((e: any) => ({ value: e, label: e === 'pre1.6' ? 'pre1.6（旧：参数表单有 bug）' : `口径 ${e}` }))]} />
              </Col>
              <Col span={4}>
                <Select style={{ width: '100%' }} value={engF} onChange={setEngF}
                  options={[{ value: 'all', label: '全部引擎' },
                    ...engines.map((e: any) => ({ value: e, label: `引擎 ${e}` }))]} />
              </Col>
              <Col span={3}>
                <Segmented size="small" block value={favOnly ? 'fav' : 'all'}
                  onChange={(v) => setFavOnly(v === 'fav')}
                  options={[{ value: 'all', label: '全部' }, { value: 'fav', label: '★' }]} />
              </Col>
              <Col span={3}>
                <Segmented size="small" block value={view} onChange={(v) => setView(v as any)}
                  title={view === 'list' ? '列表视图' : '按主题分组'}
                  options={[
                    { value: 'list', label: <UnorderedListOutlined /> },
                    { value: 'topic', label: <AppstoreOutlined /> },
                  ]} />
              </Col>
            </Row>
            <Row gutter={8} style={{ marginBottom: 12 }}>
              <Col span={24}>
                <Select style={{ width: '100%' }} value={tagF} onChange={setTagF} allowClear={false}
                  options={[{ value: 'all', label: `全部主题（${runs.length} 条）` },
                    ...tagCount.map(([t, n]) => ({ value: t, label: `${t}（${n}）` }))]} />
              </Col>
            </Row>
            {view === 'topic' ? (
              <div>
                {topicGroups.length === 0 && <Empty description="没有符合条件的记录" />}
                {topicGroups.length > 0 && (
                  <Collapse
                    size="small"
                    defaultActiveKey={topicGroups.filter(([t]) => t !== '未分类').map(([t]) => t)}
                    items={topicGroups.map(([t, items]) => ({
                      key: t,
                      label: <span>{t} <span style={{ color: '#64748b', fontWeight: 400 }}>· {items.length}</span></span>,
                      children: (
                        <div>
                          {items.map((r) => (
                            <div key={r.id} onClick={() => nav(`/backtests/${r.id}`)}
                              style={{ display: 'flex', gap: 10, alignItems: 'center', cursor: 'pointer',
                                padding: '5px 0', borderBottom: '1px solid #1e293b', fontSize: 12 }}>
                              <span onClick={(e) => { e.stopPropagation(); toggleFav(r) }}
                                style={{ cursor: 'pointer', color: r.favorite ? '#fadb14' : '#475569' }}>
                                {r.favorite ? <StarFilled /> : <StarOutlined />}
                              </span>
                              <span className="ql-mono" style={{ width: 118 }}>{r.id}</span>
                              <span style={{ width: 120, color: '#94a3b8' }}>{r.strategy_id}</span>
                              <EngineApproxTag run={r} />
                              <span className={r.metrics?.annual_return >= 0 ? 'pos' : 'neg'} style={{ width: 66 }}>
                                {r.metrics?.annual_return === undefined ? '—' : fmtPct(r.metrics.annual_return)}
                              </span>
                              <span style={{ color: '#64748b' }}>{r.start_date} ~ {r.end_date}</span>
                            </div>
                          ))}
                        </div>
                      ),
                    }))}
                  />
                )}
              </div>
            ) : (
            <Table
              size="small"
              rowKey="id"
              dataSource={shown}
              scroll={{ x: 900 }}
              locale={{ emptyText: <Empty description="没有符合条件的记录" /> }}
              pagination={{ pageSize: 9, size: 'small', showSizeChanger: false }}
              onRow={(r) => ({ onClick: () => nav(`/backtests/${r.id}`), style: { cursor: 'pointer' } })}
              columns={[
                {
                  title: '', width: 34, fixed: 'left' as const,
                  render: (_, r: any) => (
                    <span onClick={(e) => { e.stopPropagation(); toggleFav(r) }}
                      title={r.favorite ? '取消收藏' : '收藏'}
                      style={{ cursor: 'pointer', color: r.favorite ? '#fadb14' : '#475569' }}>
                      {r.favorite ? <StarFilled /> : <StarOutlined />}
                    </span>
                  ),
                },
                { title: 'ID', dataIndex: 'id', width: 118, fixed: 'left' as const, render: (v) => <Link to={`/backtests/${v}`} className="ql-mono" style={{ fontSize: 12 }}>{v}</Link> },
                // 三个数字紧跟 ID：这是打开列表唯一必看的东西。主题/策略/区间往后排，
                // 窄屏滚动再远也不该把"年化多少"挤出首屏。
                {
                  title: '年化', width: 74,
                  render: (_, r: any) => {
                    const v = r.metrics?.annual_return
                    return v === undefined ? '—' : <span className={v >= 0 ? 'pos' : 'neg'}>{fmtPct(v)}</span>
                  },
                },
                { title: '夏普', width: 60, render: (_, r: any) => fmtNum(r.metrics?.sharpe) },
                { title: '回撤', width: 70, render: (_, r: any) => fmtPct(r.metrics?.max_drawdown) },
                {
                  title: '策略', dataIndex: 'strategy_id', width: 138, ellipsis: true,
                  render: (v, r) => (
                    <Space size={6} wrap={false}>
                      <span>{v}</span>
                      <EngineApproxTag run={r} />
                    </Space>
                  ),
                },
                {
                  // 一行放不下 19 个字符的日期（122px 里会折成两行、还把行高撑开），
                  // 改成上下两行、年份两位：宽度砍到 74px，读起来仍是"从哪到哪"。
                  title: '区间', width: 74, responsive: ['lg'],
                  render: (_, r: any) => (
                    <div className="ql-mono" style={{ fontSize: 11, lineHeight: '14px', color: '#94a3b8' }}
                      title={`${r.start_date} ~ ${r.end_date}`}>
                      <div>{String(r.start_date).slice(2)}</div>
                      <div style={{ color: '#5b6b8c' }}>{String(r.end_date).slice(2)}</div>
                    </div>
                  ),
                },
                {
                  title: '主题', width: 120,
                  render: (_, r: any) => <TagEditor run={r} onSaved={onTagsSaved} />,
                },
                {
                  // 口径决定两条 run 能不能比，但不需要占 96px——"1.6" 三个字符就够。
                  title: '口径', width: 62, responsive: ['xl'],
                  render: (_, r: any) => {
                    const era = r.calc_era || 'pre1.6'
                    const newEra = era !== 'pre1.6'
                    return (
                      <Tag color={newEra ? 'green' : 'default'}
                        title={newEra ? '参数表单已修、超额可扣分红' : '参数表单 bug 期间：界面改的参数没提交，跑的是默认值'}>
                        {era}
                      </Tag>
                    )
                  },
                },
                {
                  title: '状态', dataIndex: 'status', width: 78, responsive: ['xl'],
                  render: (s) => <Tag color={s === 'success' ? 'green' : s === 'running' ? 'blue' : 'red'}>{s}</Tag>,
                },
                { title: '创建', dataIndex: 'created_at', width: 88, responsive: ['md'], render: (v) => dayjs(v).format('MM-DD HH:mm') },
              ]}
            />
            )}
          </Card>
        </Col>
      </Row>
    </div>
  )
}

/** 标签编辑：一条 run 的研究主题。加/删都立刻落库，不用进详情页。 */
function TagEditor({ run, onSaved }: { run: any; onSaved: (id: string, tags: string[]) => void }) {
  const tags: string[] = String(run.tags || '').split(',').filter(Boolean)
  const [adding, setAdding] = useState(false)
  const [val, setVal] = useState('')

  const save = async (next: string[]) => {
    try {
      const r = await api.runMeta(run.id, { tags: next })
      onSaved(run.id, r.tags)
    } catch {
      message.error('标签没存上')
    }
  }

  return (
    <div onClick={(e) => e.stopPropagation()} style={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
      {tags.map((t) => (
        <Tag key={t} closable onClose={(e) => { e.preventDefault(); save(tags.filter((x) => x !== t)) }}
          style={{ marginInlineEnd: 0, fontSize: 11, lineHeight: '17px' }}>{t}</Tag>
      ))}
      {adding ? (
        <Input size="small" autoFocus value={val} onChange={(e) => setVal(e.target.value)}
          style={{ width: 88, height: 20, fontSize: 11 }}
          onPressEnter={() => {
            const t = val.trim()
            if (t && !tags.includes(t)) save([...tags, t])
            setVal('')
            setAdding(false)
          }}
          onBlur={() => { setVal(''); setAdding(false) }} />
      ) : (
        <Tag icon={<PlusOutlined />} onClick={() => setAdding(true)}
          style={{ cursor: 'pointer', borderStyle: 'dashed', marginInlineEnd: 0, fontSize: 11, lineHeight: '17px' }} />
      )}
    </div>
  )
}

/** 数字输入的小封装（避免每个字段重复 props） */
function InputNum(props: any) {
  return <InputNumber style={{ width: '100%' }} min={props.min ?? 0} {...props} />
}
