import { AuditOutlined, DownloadOutlined, ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons'
import {
  Alert, Button, Card, Col, Descriptions, Empty, InputNumber, Modal, Row, Select, Space,
  Statistic, Table, Tag, Tooltip, message,
} from 'antd'
import { useEffect, useRef, useState } from 'react'
import { api, fmtMoney } from '../api/client'

/**
 * 实盘 P0：只出清单，不下单。
 *
 * 这一页存在的理由不是"省事"，是让"信号 → 股数 → 真实账户能不能下单"
 * 这条链在花真钱之前先跑一遍。纸面交易永远撞不到"一手都买不起"这种坑。
 */
export default function Live() {
  const [accounts, setAccounts] = useState<any[]>([])
  const [accountId, setAccountId] = useState<string>('')
  const [preview, setPreview] = useState<any>(null)
  const [orders, setOrders] = useState<any[]>([])
  const [audit, setAudit] = useState<any[]>([])
  const [verify, setVerify] = useState<any>(null)
  const [limits, setLimits] = useState<any>(null)
  const [busy, setBusy] = useState('')
  const [filling, setFilling] = useState<any>(null)
  const [fillShares, setFillShares] = useState<number>(0)
  const [fillPrice, setFillPrice] = useState<number>(0)
  const ordersSeqRef = useRef(0)

  const loadAudit = async () => {
    const [a, v] = await Promise.all([api.liveAudit(80), api.liveAuditVerify()])
    setAudit(a)
    setVerify(v)
  }

  useEffect(() => {
    api.paperAccounts().then((xs) => {
      setAccounts(xs)
      if (xs[0]) setAccountId(xs[0].id)
    }).catch(() => {})
    api.liveLimits().then(setLimits).catch(() => {})
    loadAudit()
  }, [])

  const loadOrders = (id: string) => {
    if (!id) return
    const seq = ++ordersSeqRef.current
    api.liveOrders(id)
      .then((xs) => { if (seq === ordersSeqRef.current) setOrders(xs) })
      .catch(() => {})
  }

  useEffect(() => { loadOrders(accountId) }, [accountId])

  const doPreview = async (persist: boolean) => {
    setBusy(persist ? 'persist' : 'preview')
    try {
      const r = await api.livePreview(accountId, persist)
      setPreview(r)
      if (persist) {
        message.success(`已生成 ${r.orders.length} 条待执行订单`)
        loadOrders(accountId)
      }
      loadAudit()
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setBusy('')
    }
  }

  const openFill = (row: any) => {
    setFilling(row)
    setFillShares(row.shares - (row.filled_shares || 0))
    setFillPrice(row.ref_price)
  }

  const submitFill = async () => {
    try {
      await api.liveFill(filling.id, { shares: fillShares, price: fillPrice })
      message.success('已回填成交')
      setFilling(null)
      loadOrders(accountId)
      loadAudit()
    } catch (e: any) {
      message.error(e.message)
    }
  }

  const exportCsv = async () => {
    const r = await api.liveExport(accountId)
    const blob = new Blob(['\ufeff' + r.csv], { type: 'text/csv;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `实盘清单-${new Date().toISOString().slice(0, 10)}.csv`
    a.click()
    message.success('已导出，拿去对着券商 APP 下单')
  }

  const previewCols = [
    { title: '代码', dataIndex: 'symbol', width: 110 },
    {
      title: '方向', dataIndex: 'side', width: 70,
      render: (v: string) => <Tag color={v === 'buy' ? 'red' : 'green'}>{v === 'buy' ? '买入' : '卖出'}</Tag>,
    },
    { title: '股数', dataIndex: 'shares', align: 'right' as const, width: 80 },
    { title: '参考价', dataIndex: 'ref_price', align: 'right' as const, render: (v: number) => v?.toFixed(3) },
    { title: '金额', dataIndex: 'amount', align: 'right' as const, render: (v: number) => fmtMoney(v) },
  ]

  const orderCols = [
    { title: '代码', dataIndex: 'symbol', width: 100 },
    {
      title: '方向', dataIndex: 'side', width: 66,
      render: (v: string) => (v === 'buy' ? '买入' : '卖出'),
    },
    { title: '委托', dataIndex: 'shares', align: 'right' as const, width: 64 },
    { title: '已成交', dataIndex: 'filled_shares', align: 'right' as const, width: 72 },
    {
      title: '状态', dataIndex: 'status', width: 88,
      render: (v: string) => {
        const map: Record<string, [string, string]> = {
          pending: ['待执行', 'orange'], partial: ['部分成交', 'blue'],
          filled: ['已成交', 'green'], cancelled: ['已撤销', 'default'],
          rejected: ['已拒绝', 'red'], submitted: ['已提交', 'blue'],
        }
        const [t, c] = map[v] || [v, 'default']
        return <Tag color={c}>{t}</Tag>
      },
    },
    { title: '参考价', dataIndex: 'ref_price', align: 'right' as const, width: 72,
      render: (v: number) => v?.toFixed(3) },
    { title: '成交价', dataIndex: 'filled_price', align: 'right' as const, width: 72,
      render: (v: number) => (v ? v.toFixed(3) : '—') },
    {
      title: '操作', width: 130,
      render: (_: any, r: any) => (
        <Space size={4}>
          {['pending', 'partial'].includes(r.status) && (
            <Button size="small" type="link" onClick={() => openFill(r)}>回填成交</Button>
          )}
          {r.status === 'pending' && (
            <Button size="small" type="link" danger onClick={async () => {
              await api.liveCancel(r.id)
              loadOrders(accountId)
              loadAudit()
            }}>撤销</Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <Space direction="vertical" size={14} style={{ width: '100%' }}>
      <Alert
        type="warning"
        showIcon
        message="这是 P0 人工单：系统只生成清单，不会连接券商、不会下任何单"
        description="对着导出的 CSV 在券商 APP 手动下单，回来点「回填成交」记账。所有动作（包括只看一眼清单）都写进链式审计，事后可校验没被改过。"
      />

      <Card
        className="panel"
        title="生成下单清单"
        extra={
          <Space>
            <Select
              style={{ width: 260 }}
              value={accountId || undefined}
              placeholder="选择纸面账户（复用它的策略与持仓）"
              onChange={setAccountId}
              options={accounts.map((a) => ({
                value: a.id, label: `${a.strategy_id} · ${a.id.slice(0, 6)}`,
              }))}
            />
            <Button icon={<ReloadOutlined />} onClick={() => { loadOrders(accountId); loadAudit() }}>刷新</Button>
            <Button loading={busy === 'preview'} onClick={() => doPreview(false)}>预览</Button>
            <Button type="primary" loading={busy === 'persist'} onClick={() => doPreview(true)}>
              生成订单
            </Button>
            <Button icon={<DownloadOutlined />} onClick={exportCsv} disabled={!orders.some((o) => o.status === 'pending')}>
              导出 CSV
            </Button>
          </Space>
        }
      >
        {!preview ? (
          <Empty description="先点「预览」看这次要买卖什么" />
        ) : (
          <>
            <Row gutter={16} style={{ marginBottom: 12 }}>
              <Col xs={12} sm={6}><Statistic title="信号日" value={preview.signal_date} /></Col>
              <Col xs={12} sm={6}><Statistic title="净值" value={fmtMoney(preview.equity)} /></Col>
              <Col xs={12} sm={6}><Statistic title="可用资金" value={fmtMoney(preview.cash)} /></Col>
              <Col xs={12} sm={6}>
                <Statistic title="数据滞后" value={preview.stale_days} suffix="天"
                  valueStyle={{ color: preview.stale_days > 5 ? '#f59e0b' : undefined }} />
              </Col>
            </Row>

            {preview.warnings?.length > 0 && (
              <Alert type="warning" showIcon style={{ marginBottom: 12 }}
                message="小资金提醒"
                description={<ul style={{ margin: 0, paddingLeft: 18 }}>
                  {preview.warnings.map((w: string, i: number) => <li key={i}>{w}</li>)}
                </ul>} />
            )}

            <Table rowKey="symbol" size="small" pagination={false} columns={previewCols}
              dataSource={preview.orders} locale={{ emptyText: '没有需要调仓的标的' }} />

            {preview.rejected?.length > 0 && (
              <div style={{ marginTop: 14 }}>
                <div style={{ color: '#f59e0b', marginBottom: 6 }}>
                  被风控拦下 {preview.rejected.length} 条
                </div>
                {preview.rejected.map((r: any, i: number) => (
                  <Alert key={i} type="error" showIcon style={{ marginBottom: 6 }}
                    message={`${r.symbol} ${r.side === 'buy' ? '买入' : '卖出'} ${r.shares} 股（${fmtMoney(r.amount)}）`}
                    description={r.reasons.join('；')} />
                ))}
              </div>
            )}
          </>
        )}
      </Card>

      <Card className="panel" title={`待执行 / 历史订单（${orders.length}）`}>
        <Table rowKey="id" size="small" columns={orderCols} dataSource={orders}
          pagination={{ pageSize: 12, size: 'small' }}
          locale={{ emptyText: '还没有订单，点上面的「生成订单」' }} />
      </Card>

      <Card
        className="panel"
        title={<Space><AuditOutlined />审计日志</Space>}
        extra={
          verify ? (
            <Tooltip title={`校验了 ${verify.checked} 条，latest hash 逐条重算`}>
              <Tag color={verify.ok ? 'green' : 'red'} icon={<SafetyCertificateOutlined />}>
                {verify.ok ? `链完整（${verify.checked} 条）` : `链在 #${verify.broken_at} 断开`}
              </Tag>
            </Tooltip>
          ) : null
        }
      >
        <Descriptions size="small" column={4} style={{ marginBottom: 12 }}
          items={(limits ? [
            { key: 'a', label: '单笔上限', children: fmtMoney(limits.max_order_value) },
            { key: 'b', label: '单日上限', children: fmtMoney(limits.max_daily_value) },
            { key: 'c', label: '单票上限', children: `${(limits.max_position_pct * 100).toFixed(0)}%` },
            { key: 'd', label: '价格偏离', children: `${(limits.max_price_deviation * 100).toFixed(0)}%` },
          ] : [])} />

        <Table
          rowKey="seq"
          size="small"
          dataSource={audit}
          pagination={{ pageSize: 10, size: 'small' }}
          columns={[
            { title: '#', dataIndex: 'seq', width: 60 },
            { title: '时间', dataIndex: 'ts', width: 160 },
            { title: '动作', dataIndex: 'action', width: 100 },
            {
              title: '摘要', dataIndex: 'detail',
              render: (d: any) => {
                if (d.passed) return `通过 ${d.passed.length} 条 / 拒 ${d.rejected?.length || 0} 条`
                if (d.symbol) return `${d.symbol} ${d.side === 'buy' ? '买' : '卖'} ${d.shares} @ ${d.price}`
                if (d.count) return `提交 ${d.count} 条，共 ${fmtMoney(d.total_value)}`
                if (d.diffs) return d.diffs.length ? `发现 ${d.diffs.length} 处不一致` : '对账一致'
                return JSON.stringify(d).slice(0, 60)
              },
            },
            {
              title: '哈希', dataIndex: 'hash_short', width: 110,
              render: (h: string) => <code style={{ fontSize: 11, color: '#64748b' }}>{h}</code>,
            },
          ]}
        />
      </Card>

      <Modal
        title="回填成交"
        open={!!filling}
        onCancel={() => setFilling(null)}
        onOk={submitFill}
        okText="确认回填"
      >
        {filling && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <div style={{ color: '#94a3b8' }}>
              {filling.symbol} · {filling.side === 'buy' ? '买入' : '卖出'} · 委托 {filling.shares} 股，
              已成交 {filling.filled_shares || 0} 股
            </div>
            <div>
              本次成交股数
              <InputNumber min={1} max={filling.shares - (filling.filled_shares || 0)}
                value={fillShares} onChange={(v) => setFillShares(Number(v))} style={{ width: 160, marginLeft: 8 }} />
            </div>
            <div>
              成交均价
              <InputNumber min={0.001} step={0.001} value={fillPrice}
                onChange={(v) => setFillPrice(Number(v))} style={{ width: 160, marginLeft: 8 }} />
            </div>
            <div style={{ color: '#6b7b96', fontSize: 12 }}>
              部分成交可以分多次回填，累计到委托量才会标为「已成交」。
            </div>
          </Space>
        )}
      </Modal>
    </Space>
  )
}
