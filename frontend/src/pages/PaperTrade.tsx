import { PlayCircleOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import {
  Alert, Button, Card, Col, Empty, Form, InputNumber, Row, Select, Space, Statistic, Table, Tag, message,
} from 'antd'
import { useEffect, useRef, useState } from 'react'
import { api, fmtMoney, fmtPct } from '../api/client'
import UniverseSelect, { DEFAULT_UNIVERSE } from '../components/UniverseSelect'

/**
 * 纸面交易：每天只走一步，检验策略在真实时间流里能不能落地。
 * 与回测的区别不是收益算法，而是"只看到今天为止的数据、只成交今天能成交的量"。
 */
export default function PaperTrade() {
  const [strategies, setStrategies] = useState<any[]>([])
  const [accounts, setAccounts] = useState<any[]>([])
  const [current, setCurrent] = useState<any>(null)
  const [busy, setBusy] = useState('')
  const [form] = Form.useForm()
  const seqRef = useRef(0)

  const loadAccounts = () => api.paperAccounts().then(setAccounts).catch(() => {})

  useEffect(() => {
    api.strategies().then((s) => {
      setStrategies(s)
      form.setFieldsValue({ strategy_id: s[0]?.id, cash: 1000000, universe: DEFAULT_UNIVERSE })
    })
    loadAccounts()
  }, [])

  const create = async () => {
    const v = await form.validateFields()
    setBusy('create')
    try {
      const acc = await api.createPaperAccount({
        strategy_id: v.strategy_id, params: {}, universe: v.universe || DEFAULT_UNIVERSE, cash: v.cash,
      })
      message.success('账户已创建')
      setCurrent(acc)
      await loadAccounts()
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setBusy('')
    }
  }

  const step = async (id: string) => {
    setBusy(id)
    try {
      const acc = await api.paperRebalance(id)
      setCurrent(acc)
      if (acc.note) message.warning(acc.note)
      else message.success(`已按 ${acc.signal_date} 行情撮合`)
      await loadAccounts()
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setBusy('')
    }
  }

  return (
    <div>
      <h2 className="page-title">纸面交易</h2>
      <div className="page-desc">
        没有真金白银，但有真实约束：只看到今天为止的数据、按当日开盘价成交、涨停买不进就空着。
      </div>

      <Row gutter={[16, 16]} style={{ marginTop: 14 }}>
        <Col xs={24} lg={7}>
          <Card className="panel" title="新建账户">
            <Form form={form} layout="vertical">
              <Form.Item name="strategy_id" label="策略" rules={[{ required: true }]}>
                <Select options={strategies.map((s) => ({ value: s.id, label: `${s.name} (${s.id})` }))} />
              </Form.Item>
              <Form.Item name="universe" label="标的池">
                <UniverseSelect />
              </Form.Item>
              <Form.Item name="cash" label="初始资金">
                <InputNumber style={{ width: '100%' }} min={10000} step={100000} />
              </Form.Item>
              <Button type="primary" block icon={<PlusOutlined />} loading={busy === 'create'} onClick={create}>
                创建
              </Button>
            </Form>
          </Card>

          <Card className="panel" title="账户" style={{ marginTop: 16 }} extra={<Button size="small" icon={<ReloadOutlined />} onClick={loadAccounts} />}>
            {accounts.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有账户" />}
            <Space direction="vertical" style={{ width: '100%' }}>
              {accounts.map((a) => (
                <div
                  key={a.id}
                  onClick={() => {
                    const seq = ++seqRef.current
                    api.paperAccount(a.id)
                      .then((acc) => { if (seq === seqRef.current) setCurrent(acc) })
                      .catch(() => {})
                  }}
                  style={{
                    cursor: 'pointer', padding: '8px 10px', borderRadius: 6,
                    border: `1px solid ${current?.id === a.id ? '#2563eb' : '#16213a'}`,
                    background: current?.id === a.id ? '#101a30' : 'transparent',
                  }}
                >
                  <div className="ql-mono" style={{ fontSize: 12 }}>{a.id}</div>
                  <div style={{ color: '#7f90b0', fontSize: 12 }}>
                    {a.strategy_id} · 资金 {fmtMoney(a.cash)}
                  </div>
                </div>
              ))}
            </Space>
          </Card>
        </Col>

        <Col xs={24} lg={17}>
          {!current ? (
            <Card className="panel"><div style={{ color: '#64748b', padding: 40, textAlign: 'center' }}>选择或创建一个账户</div></Card>
          ) : (
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <Card
                className="panel"
                title={<span>账户 <span className="ql-mono" style={{ fontSize: 13 }}>{current.id}</span></span>}
                extra={
                  <Button type="primary" icon={<PlayCircleOutlined />} loading={busy === current.id} onClick={() => step(current.id)}>
                    走一步（生成信号并撮合）
                  </Button>
                }
              >
                <Row gutter={16}>
                  <Col span={6}><Statistic title="总权益" value={fmtMoney(current.equity)} /></Col>
                  <Col span={6}><Statistic title="现金" value={fmtMoney(current.cash)} /></Col>
                  <Col span={6}><Statistic title="持仓市值" value={fmtMoney(current.market_value)} /></Col>
                  <Col span={6}><Statistic title="持仓数" value={current.holdings?.length || 0} /></Col>
                </Row>
                <div style={{ color: '#64748b', fontSize: 12, marginTop: 10 }}>
                  策略 {current.strategy_id} · 标的池 {current.universe} · 账户创建于 {current.created_at?.slice(0, 16)}
                </div>
                {current.note && <Alert style={{ marginTop: 10 }} type="warning" showIcon message={current.note} />}
              </Card>

              <Card className="panel" title="当前持仓">
                <Table
                  size="small" rowKey="symbol" pagination={false}
                  dataSource={current.holdings || []}
                  columns={[
                    { title: '代码', dataIndex: 'symbol', render: (v) => <span className="ql-mono">{v}</span> },
                    { title: '股数', dataIndex: 'shares', render: (v: number) => v.toLocaleString() },
                    { title: '现价', dataIndex: 'price' },
                    { title: '市值', dataIndex: 'value', render: (v: number) => fmtMoney(v) },
                    {
                      title: '占总权益', render: (_: any, r: any) =>
                        fmtPct(current.equity ? r.value / current.equity : 0, 1),
                    },
                  ]}
                />
              </Card>

              <Card className="panel" title="订单流水">
                <Table
                  size="small" rowKey="id" pagination={{ pageSize: 10, size: 'small' }}
                  dataSource={current.orders || []}
                  columns={[
                    { title: '日期', dataIndex: 'trade_date', width: 110 },
                    { title: '代码', dataIndex: 'symbol', width: 90, render: (v) => <span className="ql-mono">{v}</span> },
                    {
                      title: '方向', dataIndex: 'side', width: 70,
                      render: (v) => <Tag color={v === 'buy' ? 'red' : 'green'}>{v === 'buy' ? '买入' : '卖出'}</Tag>,
                    },
                    { title: '股数', dataIndex: 'shares', render: (v: number) => v.toLocaleString() },
                    { title: '价格', dataIndex: 'price' },
                    { title: '金额', dataIndex: 'amount', render: (v: number) => fmtMoney(v) },
                    {
                      title: '状态', dataIndex: 'status', width: 90,
                      render: (v) => <Tag color={v === 'filled' ? 'green' : v === 'pending' ? 'gold' : 'default'}>{v}</Tag>,
                    },
                  ]}
                />
              </Card>
            </Space>
          )}
        </Col>
      </Row>
    </div>
  )
}
