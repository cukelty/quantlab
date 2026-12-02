import { CloudDownloadOutlined, DatabaseOutlined, SyncOutlined } from '@ant-design/icons'
import {
  Button, Card, Col, DatePicker, Descriptions, Drawer, Form, InputNumber, Progress, Row, Select,
  Space, Table, Tag, message,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useRef, useState } from 'react'
import { api, isAbortError, waitTask } from '../api/client'
import Chart from '../components/Chart'
import StatCard from '../components/StatCard'
import { UNIVERSE_OPTIONS, DEFAULT_UNIVERSE } from '../components/UniverseSelect'

// 用户点名要的那几个 + 美股两条，同步一次几十秒
const DEFAULT_IDX = ['000300', '000905', '000688', 'NDX', 'INX']

export default function DataCenter() {
  const [overview, setOverview] = useState<any>({ coverage: {}, datasets: [] })
  const [fund, setFund] = useState<any>({})
  const [audit, setAudit] = useState<any>({})
  const [stats, setStats] = useState<any>(null)
  const [, setSynced] = useState<any>(null)
  const [busy, setBusy] = useState('')
  const [idx, setIdx] = useState<any[]>([])

  const syncMany = async (codes: string[]) => {
    if (!codes.length) return
    setBusy(codes.length > 1 ? (codes.length === DEFAULT_IDX.length ? 'idxc' : 'idxall') : `idx${codes[0]}`)
    try {
      const rows = await api.syncIndexMany(codes)
      const bad = rows.filter((r: any) => !r.ok)
      const good = rows.filter((r: any) => r.ok)
      if (good.length) {
        message.success(good.map((r: any) => `${r.name} ${r.rows} 行`).join('，'))
      }
      if (bad.length) {
        message.error(bad.map((r: any) => `${r.name || r.code}：${r.error || '失败'}`).join('；'))
      }
      setIdx(await api.indexList())
    } catch (e: any) { message.error(e.message) } finally { setBusy('') }
  }
  const [providers, setProviders] = useState<any[]>([])
  const [task, setTask] = useState<any>(null)
  const [running, setRunning] = useState(false)
  const [form] = Form.useForm()
  const [drawer, setDrawer] = useState<{ open: boolean; symbol?: string }>({ open: false })
  const [bars, setBars] = useState<any[]>([])
  const [barsLoading, setBarsLoading] = useState(false)

  // 轮询定时器与在跑请求：卸载时统一 abort / clear，不残留游离回调。
  const timersRef = useRef<number[]>([])
  const taskCtrlRef = useRef<AbortController | null>(null)
  const barsSeqRef = useRef(0)
  useEffect(() => () => {
    timersRef.current.forEach((t) => clearInterval(t))
    taskCtrlRef.current?.abort()
  }, [])

  const load = async () => {
    const [o, p, f, au, il, st] = await Promise.all([
      api.marketOverview(), api.providers(), api.fundStatus(), api.auditSummary(),
      api.indexList(), api.symbolStats(),
    ])
    setOverview(o)
    setProviders(p)
    setFund(f)
    setAudit(au)
    setIdx(il)
    setStats(st)
  }

  useEffect(() => {
    load()
  }, [])

  const startUpdate = async () => {
    const v = await form.validateFields()
    const ctrl = new AbortController()
    taskCtrlRef.current = ctrl
    setRunning(true)
    try {
      const { task_id } = await api.updateData({
        universe: v.universe,
        provider: v.provider,
        start: v.start.format('YYYY-MM-DD'),
        sample_size: v.size,
      })
      const t = await waitTask(task_id, { signal: ctrl.signal, onProgress: (tk) => setTask(tk) })
      setTask(t)
      if (t.status === 'success') {
        const r = t.result || {}
        message.success(`更新完成：${r.updated} 只成功，${r.failed} 只失败（数据源 ${r.provider}）`)
        if (r.fallback) message.warning('真实数据源不可用，已降级为合成演示数据')
      } else {
        message.error(`更新失败：${(t.error || '').split('\n')[0].slice(0, 160)}`)
      }
      await load()
    } catch (e: unknown) {
      if (!isAbortError(e)) message.error(e instanceof Error ? e.message : String(e))
    } finally {
      setRunning(false)
    }
  }

  const openBars = async (symbol: string) => {
    const seq = ++barsSeqRef.current
    setDrawer({ open: true, symbol })
    setBarsLoading(true)
    try {
      const rows = await api.bars(symbol)
      if (seq === barsSeqRef.current) setBars(rows)
    } catch (e: unknown) {
      if (!isAbortError(e)) message.error(e instanceof Error ? e.message : String(e))
    } finally {
      if (seq === barsSeqRef.current) setBarsLoading(false)
    }
  }

  const cov = overview.coverage || {}

  const klineOption = {
    backgroundColor: 'transparent',
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
    grid: [
      { left: 56, right: 16, top: 20, height: '58%' },
      { left: 56, right: 16, top: '74%', height: '16%' },
    ],
    xAxis: [
      { type: 'category', data: bars.map((b) => b.date), boundaryGap: true, axisLine: { lineStyle: { color: '#22314d' } } },
      { type: 'category', gridIndex: 1, data: bars.map((b) => b.date), axisLabel: { show: false } },
    ],
    yAxis: [
      { scale: true, splitLine: { lineStyle: { color: '#131d33' } } },
      { gridIndex: 1, scale: true, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } },
    ],
    dataZoom: [{ type: 'inside', xAxisIndex: [0, 1], start: 55, end: 100 }],
    series: [
      {
        name: 'K线', type: 'candlestick',
        data: bars.map((b) => [b.open, b.close, b.low, b.high]),
        itemStyle: { color: '#ef4444', color0: '#22c55e', borderColor: '#ef4444', borderColor0: '#22c55e' },
      },
      {
        name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1,
        data: bars.map((b) => b.volume),
        itemStyle: { color: '#3b82f6' },
      },
    ],
  }

  return (
    <div>
      <h2 className="page-title">数据中心</h2>
      <div className="page-desc">免费数据源接入 · 增量落地 · 质量分级。数据存本地 Parquet，DuckDB 查询。</div>

      <Row gutter={[16, 16]}>
        <Col xs={12} md={6}>
          <StatCard title="标的数量" value={cov.symbols ?? 0} suffix="只" icon={<DatabaseOutlined style={{ color: '#3b82f6' }} />} />
        </Col>
        <Col xs={12} md={6}>
          <StatCard title="日线条数" value={(cov.rows ?? 0).toLocaleString()} hint={`占用 ${cov.total_mb ?? 0} MB`} />
        </Col>
        <Col xs={12} md={6}>
          <StatCard title="起始日期" value={cov.start || '—'} />
        </Col>
        <Col xs={12} md={6}>
          <StatCard title="最新日期" value={cov.end || '—'} color="#22c55e" />
        </Col>
      </Row>

      <div style={{ marginTop: 12, color: '#94a3b8', fontSize: 12 }}>
        已登记 {cov.registered ?? '—'} 只（其中退市 {cov.delisted_registered ?? 0} 只），
        本地有行情 {cov.symbols ?? 0} 只，覆盖 {cov.coverage_pct ?? '—'}%；
        退市股中已有行情 <b style={{ color: (cov.delisted_with_bars ?? 0) > 0 ? '#22c55e' : '#f59e0b' }}>{cov.delisted_with_bars ?? 0}</b> 只。
        {(cov.delisted_registered ?? 0) > 0 && (cov.delisted_with_bars ?? 0) === 0 ? (
          <div style={{ marginTop: 4, color: '#f59e0b' }}>
            注意：退市股一只行情都没有 —— 回测里它们等于不存在，结论会偏乐观（幸存者偏差）。
            免费源（新浪/腾讯/东财）对已退市代码普遍返回空，这一项短期内补不齐；
            引擎会在持仓连续 10 个交易日无行情时按最后有效价清仓，避免"僵尸持仓"冻结净值。
          </div>
        ) : null}
      </div>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={9}>
          <Card className="panel" title="更新行情数据">
            <Form form={form} layout="vertical" initialValues={{ universe: DEFAULT_UNIVERSE, provider: 'akshare', start: dayjs('2019-01-01'), size: 30 }}>
              <Form.Item name="universe" label="标的池">
                <Select options={UNIVERSE_OPTIONS} />
              </Form.Item>
              <Form.Item name="provider" label="数据源" tooltip="auto 会依次尝试可用源，都不可用时降级为合成数据">
                <Select options={providers.map((p) => ({
                  value: p.name,
                  label: `${p.name} ${p.available ? '· 可用' : '· 不可用'}`,
                  disabled: !p.available && p.name !== 'synthetic',
                }))} />
              </Form.Item>
              <Row gutter={12}>
                <Col span={13}>
                  <Form.Item name="start" label="起始日期"><DatePicker style={{ width: '100%' }} /></Form.Item>
                </Col>
                <Col span={11}>
                  <Form.Item name="size" label="取样数量"><InputNumber min={1} max={300} style={{ width: '100%' }} /></Form.Item>
                </Col>
              </Row>
              <Button type="primary" block icon={<CloudDownloadOutlined />} loading={running} onClick={startUpdate}>
                {running ? '更新中…' : '开始更新'}
              </Button>
            </Form>

            {(task || running) && (
              <div style={{ marginTop: 16 }}>
                <Progress percent={Math.round(task?.progress || 0)} size="small"
                          status={task?.status === 'failed' ? 'exception' : task?.status === 'success' ? 'success' : 'active'} />
                <div style={{ color: '#64748b', fontSize: 12, marginTop: 4 }}>{task?.message || '排队中…'}</div>
              </div>
            )}
          </Card>
        </Col>

        <Col xs={24} lg={15}>
          <Card className="panel" title="已落地数据" extra={<span style={{ color: '#64748b', fontSize: 12 }}>点击行查看 K 线</span>}>
            <Table
              size="small"
              rowKey="symbol"
              dataSource={overview.datasets || []}
              pagination={{ pageSize: 10, size: 'small' }}
              onRow={(r: any) => ({ onClick: () => openBars(r.symbol), style: { cursor: 'pointer' } })}
              columns={[
                { title: '代码', dataIndex: 'symbol', width: 92, render: (v) => <span className="ql-mono">{v}</span> },
                { title: '区间', render: (_, r: any) => `${r.start_date} ~ ${r.end_date}` },
                { title: '行数', dataIndex: 'rows', width: 80 },
                { title: '源', dataIndex: 'source', width: 90 },
                {
                  title: '质量', dataIndex: 'quality', width: 80,
                  render: (q) => <Tag color={q === 'ok' ? 'green' : q === 'warn' ? 'gold' : 'red'}>{q}</Tag>,
                },
              ]}
            />
          </Card>
        </Col>
      </Row>

      <Drawer
        open={drawer.open}
        onClose={() => setDrawer({ open: false })}
        width={880}
        title={<span>K 线 <span className="ql-mono" style={{ color: '#7f90b0' }}>{drawer.symbol}</span></span>}
      >
        {barsLoading ? <div>加载中…</div> : bars.length ? (
          <Chart option={klineOption} height={460} />
        ) : (
          <div style={{ color: '#64748b' }}>该标的暂无本地数据</div>
        )}
        <div style={{ marginTop: 12, color: '#64748b', fontSize: 12 }}>
          提示：图表使用未复权价格；回测收益使用复权价（close × adj_factor），避免除权跳空造成的假信号。
        </div>
      </Drawer>

      <Card
        className="panel"
        title="标的域：全市场清单与成分快照"
        style={{ marginTop: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>成分快照每天累积，才是真正的 PIT</span>}
      >
        <Row gutter={[16, 16]}>
          <Col xs={24} lg={12}>
            <Space wrap style={{ marginBottom: 10 }}>
              <Button icon={<SyncOutlined />} loading={busy === 'sync'} onClick={async () => {
                setBusy('sync')
                try { const r = await api.syncSymbols(); setSynced(r); message.success(`清单 ${r.symbols.total_in_table} 只，退市 ${r.delisted.total_delisted_in_table} 只`) }
                catch (e: any) { message.error(e.message) } finally { setBusy('') }
              }}>同步全市场清单 + 退市名单</Button>
              <Button loading={busy === 'hs300'} onClick={async () => {
                setBusy('hs300')
                try { const r = await api.snapshotUniverse('000300'); message.success(`沪深300：在池 ${r.members}，新增 ${r.added_count}，退出 ${r.removed_count}`) }
                catch (e: any) { message.error(e.message) } finally { setBusy('') }
              }}>拍沪深300成分快照</Button>
              <Button loading={busy === 'zz500'} onClick={async () => {
                setBusy('zz500')
                try { const r = await api.snapshotUniverse('000905'); message.success(`中证500：在池 ${r.members}，新增 ${r.added_count}，退出 ${r.removed_count}`) }
                catch (e: any) { message.error(e.message) } finally { setBusy('') }
              }}>拍中证500成分快照</Button>
            </Space>
            <Descriptions size="small" column={2} bordered items={[
              { key: '1', label: '清单总数', children: `${stats?.symbols_total ?? '—'} 只` },
              { key: '2', label: '在市', children: `${stats?.symbols_active ?? '—'} 只` },
              { key: '3', label: '已退市', children: `${stats?.symbols_delisted ?? '—'} 只` },
              { key: '4', label: '有行情', children: `${stats?.symbols_with_bars ?? '—'} 只` },
            ]} />
          </Col>
          <Col xs={24} lg={12}>
            <div style={{ color: '#7f90b0', fontSize: 12, marginBottom: 6 }}>已建立时点区间的池</div>
            <Table
              size="small" rowKey="universe" pagination={false}
              dataSource={stats?.universes || []} locale={{ emptyText: '还没有快照，先点上面的按钮' }}
              columns={[
                { title: '池', dataIndex: 'universe', render: (v: string) => <span className="ql-mono">{v}</span> },
                { title: '成分' , dataIndex: 'members', width: 80 },
                { title: '快照批次', dataIndex: 'snapshots', width: 90 },
                { title: '起始', dataIndex: 'since', width: 110 },
              ]}
            />
            <div style={{ color: '#5d6c8a', fontSize: 11.5, marginTop: 8, lineHeight: 1.6 }}>
              免费源只提供"当前成分"，没有历史成分。所以这里靠每天拍一张快照累积：
              今天拍、明天拍，一年后你就有了一年的真实调仓记录。
              没有快照的日期区间，回测会明确标记"存在幸存者偏差"。
            </div>
          </Col>
        </Row>
      </Card>

      <Card
        className="panel"
        title="指数日线"
        style={{ marginTop: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>
          单指数回测用的数据；也是股票回测里"跑赢沪深300"的那条基准
        </span>}
      >
        <Space wrap style={{ marginBottom: 10 }}>
          <Button type="primary" ghost loading={busy === 'idxc'} onClick={() => syncMany(DEFAULT_IDX)}>
            同步常用 5 个
          </Button>
          <Button loading={busy === 'idxall'} onClick={() => syncMany(idx.map((x: any) => x.code))}>
            全部同步
          </Button>
          <span style={{ color: '#64748b', fontSize: 12 }}>
            东财接口常断，会自动重试并退回新浪源；美股走新浪，只有近十来年
          </span>
        </Space>
        <Table
          size="small" rowKey="code" pagination={false} dataSource={idx}
          locale={{ emptyText: '列表为空' }}
          columns={[
            { title: '代码', dataIndex: 'code', width: 90, render: (v) => <span className="ql-mono">{v}</span> },
            { title: '名称', dataIndex: 'name', width: 120 },
            {
              title: '市场', dataIndex: 'market', width: 70,
              render: (m) => <Tag color={m === 'us' ? 'blue' : 'default'}>{m === 'us' ? '美股' : 'A 股'}</Tag>,
            },
            { title: '行数', dataIndex: 'rows', width: 80, render: (v) => v || '—' },
            { title: '起始', dataIndex: 'start', width: 105, render: (v) => v || '—' },
            { title: '最新', dataIndex: 'end', width: 105, render: (v) => v || '—' },
            {
              title: '状态', width: 80,
              render: (_, r: any) => r.synced ? <Tag color="green">可用</Tag> : <Tag>未同步</Tag>,
            },
            {
              title: '', width: 70,
              render: (_, r: any) => (
                <Button
                  size="small" type="link" loading={busy === `idx${r.code}`}
                  onClick={() => syncMany([r.code])}
                >
                  {r.synced ? '更新' : '同步'}
                </Button>
              ),
            },
          ]}
        />
        <div style={{ color: '#7f90b0', fontSize: 12, marginTop: 8 }}>
          硬限制：纳指100 数据只到 2014-02、科创50 只到 2020-01（指数自身的发布日），
          更早的区间不存在，不是没下全。这些都是<b>价格指数</b>，不含分红，所以"跑赢指数"这件事
          天然含约 2 个百分点/年的水分。
        </div>
      </Card>

      <Card
        className="panel"
        title="PIT 财务数据（按公告日入库）"
        style={{ marginTop: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>
          年报 4 月才公布，所以财务因子只能用"当时已宣布"的数字
        </span>}
      >
        <Space wrap style={{ marginBottom: 10 }}>
          <Button loading={busy === 'fund'} onClick={async () => {
            setBusy('fund')
            try {
              const r = await api.syncFund(2019)
              message.success(`已排队：${r.task_id}，跑完这里会自动刷新`)
              let n = 0
              const timer = window.setInterval(async () => {
                n += 1
                try { setFund(await api.fundStatus()) } catch { /* 下一轮再试 */ }
                if (n >= 40) { window.clearInterval(timer); setBusy('') }
              }, 5000)
              timersRef.current.push(timer)
            } catch (e: any) { message.error(e.message); setBusy('') }
          }}>同步 2019 至今</Button>
          <span style={{ color: '#5d6c8a', fontSize: 12 }}>
            已入库 {(fund.rows ?? 0).toLocaleString()} 条 · {(fund.symbols ?? 0)} 只 · {(fund.periods ?? 0)} 个报告期
            {fund.period_start ? `（${fund.period_start} ~ ${fund.period_end}）` : ''}
          </span>
        </Space>
        <Table
          size="small" rowKey="item" pagination={false}
          dataSource={Object.entries(fund.items || {}).map(([k, v]) => ({ item: k, label: (fund.item_labels || {})[k] || k, rows: v }))}
          locale={{ emptyText: '还没有财务数据，先点上面按钮（约 28 个报告期，几分钟）' }}
          columns={[
            { title: '字段', dataIndex: 'item', width: 140 },
            { title: '含义', dataIndex: 'label' },
            { title: '条数', dataIndex: 'rows', width: 120, render: (v: number) => v.toLocaleString() },
          ]}
        />
      </Card>

      <Card
        className="panel"
        title="数据体检（回测门禁）"
        style={{ marginTop: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>
          判为 broken 的标的会直接挡在回测外，warn 的放行但写进结果
        </span>}
      >
        <Space wrap style={{ marginBottom: 10 }}>
          <Button loading={busy === 'audit'} onClick={async () => {
            setBusy('audit')
            try {
              const r = await api.auditRun()
              message.success(`体检已排队：${r.task_id}`)
              let n = 0
              const timer = window.setInterval(async () => {
                n += 1
                try { setAudit(await api.auditSummary()) } catch { /* 下一轮再试 */ }
                if (n >= 60) { window.clearInterval(timer); setBusy('') }
              }, 5000)
              timersRef.current.push(timer)
            } catch (e: any) { message.error(e.message); setBusy('') }
          }}>体检全部标的</Button>
          {(['ok', 'warn', 'broken'] as const).map((g) => (
            <Tag key={g} color={g === 'ok' ? 'green' : g === 'warn' ? 'orange' : 'red'}>
              {g} {(audit.counts?.[g]?.n ?? 0)}
            </Tag>
          ))}
        </Space>
        <Table
          size="small" rowKey="symbol" pagination={{ pageSize: 8 }} dataSource={audit.examples || []}
          locale={{ emptyText: '没有发现问题标的 —— 或还没跑过体检' }}
          columns={[
            { title: '标的', dataIndex: 'symbol', width: 100, className: 'ql-mono' },
            { title: '问题', dataIndex: 'issues', render: (v: string[]) => (v || []).join('；') || '—' },
          ]}
        />
      </Card>

      <Card className="panel" title="数据源说明" style={{ marginTop: 16 }}>
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          {providers.map((p) => (
            <div key={p.name} style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
              <Tag color={p.available ? 'green' : 'default'}>{p.available ? '在线' : '离线'}</Tag>
              <span className="ql-mono" style={{ width: 90 }}>{p.name}</span>
              <span style={{ color: '#7f90b0' }}>{p.message}</span>
            </div>
          ))}
        </Space>
        <div style={{ marginTop: 14, color: '#64748b', fontSize: 12, lineHeight: 1.8 }}>
          免费源的现实：接口会限流、会改字段、会临时挂掉。平台的处理方式是
          <b> 数据源适配层 + 失败可见 + 自动降级</b>：失败标的会明确列出，已落地的数据不受影响；
          将来换 Tushare Pro / 米筐，只需新增一个 Provider，不改上层一行代码。
        </div>
      </Card>
    </div>
  )
}
