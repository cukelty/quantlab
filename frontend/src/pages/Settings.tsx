import { ApiOutlined, GithubOutlined, InfoCircleOutlined, SyncOutlined } from '@ant-design/icons'
import { Button, Card, Descriptions, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useEffect, useState } from 'react'
import { api } from '../api/client'

export default function Settings() {
  const [cfg, setCfg] = useState<any>(null)
  const [jobs, setJobs] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [me, setMe] = useState<any>(null)
  const [users, setUsers] = useState<any[]>([])
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm()

  const loadUsers = () => {
    api.me().then(setMe).catch(() => {})
    api.users().then(setUsers).catch(() => setUsers([]))
  }

  const loadJobs = () => api.jobs().then(setJobs).catch(() => {})

  useEffect(() => {
    api.config().then(setCfg).catch(() => {})
    loadJobs()
    loadUsers()
  }, [])

  const cost = cfg?.cost || {}

  return (
    <div>
      <h2 className="page-title">设置</h2>
      <div className="page-desc">成本模型、任务参数、接口文档入口。修改默认成本请编辑 backend/app/core/config.py 或 .env。</div>

      <Card className="panel" title="系统信息" style={{ marginBottom: 16 }}>
        <Descriptions column={2} size="small" bordered items={[
          { key: '1', label: '应用', children: cfg?.app },
          { key: '2', label: '版本', children: <Tag color="blue">{cfg?.version}</Tag> },
          { key: '3', label: '默认标的池', children: cfg?.default_universe },
          { key: '4', label: '默认数据源', children: cfg?.default_provider },
          { key: '5', label: '数据目录', children: <span className="ql-mono">{cfg?.data_dir}</span> },
          { key: '6', label: '任务类型', children: (cfg?.task_types || []).join(' / ') },
        ]} />
      </Card>

      <Card
        className="panel"
        title="每日定时任务"
        style={{ marginBottom: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>收盘后自动跑：增量行情 → 成分快照 → 纸面账户走一步</span>}
      >
        <Descriptions column={3} size="small" bordered items={[
          { key: '1', label: '状态', children: jobs?.config?.enabled ? <Tag color="green">已启用</Tag> : <Tag>已关闭</Tag> },
          { key: '2', label: '触发时间', children: `${jobs?.config?.daily_time || '—'}（每天，周末跳过）` },
          { key: '3', label: '默认标的池', children: jobs?.config?.universe || '—' },
          { key: '4', label: '上次执行', children: jobs?.last?.run_date || '还没跑过' },
          { key: '5', label: '结果', children: jobs?.last?.status ? <Tag color={jobs.last.status === 'success' ? 'green' : 'red'}>{jobs.last.status}</Tag> : '—' },
          { key: '6', label: '说明', children: <span style={{ fontSize: 12 }}>{jobs?.last?.detail || '—'}</span> },
        ]} />
        <Space style={{ marginTop: 12 }}>
          <Button icon={<SyncOutlined />} loading={busy} onClick={async () => {
            setBusy(true)
            try {
              await api.startJob()
              message.success('已开始，跑完这里会自动刷新')
              // 全市场拉数是分钟级的，后台跑、这边每 5 秒看一眼，最多 2 分钟
              let tries = 0
              const timer = setInterval(async () => {
                tries += 1
                await loadJobs()
                if (tries >= 24) { clearInterval(timer); setBusy(false) }
              }, 5000)
            } catch (e: any) { message.error(e.message); setBusy(false) }
          }}>立即补跑一次</Button>
          <span style={{ color: '#5d6c8a', fontSize: 12 }}>后台执行、不卡页面；同一天已成功过的会自动跳过。</span>
        </Space>
      </Card>

      {me?.authenticated && me?.role === 'admin' ? (
        <Card
          className="panel"
          title="账户与成员"
          style={{ marginBottom: 16 }}
          extra={<Button size="small" onClick={() => { form.resetFields(); setOpen(true) }}>新建用户</Button>}
        >
          <Table
            size="small" rowKey="id" pagination={false} dataSource={users}
            columns={[
              { title: '用户名', dataIndex: 'username' },
              { title: '显示名', dataIndex: 'display_name' },
              { title: '角色', dataIndex: 'role', width: 90, render: (v: string) => <Tag color={v === 'admin' ? 'purple' : 'default'}>{v === 'admin' ? '管理员' : '成员'}</Tag> },
              { title: '回测数', dataIndex: 'runs', width: 80 },
              { title: '创建时间', dataIndex: 'created_at', width: 170 },
              {
                title: '', width: 70,
                render: (_: any, r: any) => r.id === me?.id ? <Tag>本人</Tag> : (
                  <Popconfirm title={`删除用户 ${r.username}？`} description="其回测记录会保留但不再可见。" onConfirm={async () => {
                    await api.deleteUser(r.id); loadUsers(); message.success('已删除')
                  }}>
                    <Button size="small" type="text" danger>删除</Button>
                  </Popconfirm>
                ),
              },
            ]}
          />
          <div style={{ color: '#5d6c8a', fontSize: 11.5, marginTop: 10, lineHeight: 1.7 }}>
            每个用户有独立的策略仓库、回测记录和纸面账户；内置策略对成员只读，成员复制一份再改。
            管理员能看到全部回测。
          </div>
        </Card>
      ) : null}

      <Card className="panel" title="默认成本模型（A 股）" style={{ marginBottom: 16 }}>
        <Descriptions column={3} size="small" bordered items={[
          { key: '1', label: '初始资金', children: Number(cost.initial_cash || 0).toLocaleString() },
          { key: '2', label: '佣金率', children: cost.commission_rate },
          { key: '3', label: '单笔最低佣金', children: `${cost.commission_min} 元` },
          { key: '4', label: '印花税（卖出）', children: cost.stamp_duty_rate },
          { key: '5', label: '过户费', children: cost.transfer_fee_rate },
          { key: '6', label: '滑点', children: `${cost.slippage_bps} bps` },
          { key: '7', label: '成交量参与上限', children: `${(cost.max_volume_participation || 0) * 100}%` },
          { key: '8', label: '最小交易金额', children: `${cost.min_trade_value} 元` },
          { key: '9', label: '最小交易单位', children: `${cost.lot_size} 股` },
        ]} />
      </Card>

      <Card className="panel" title="接口与文档">
        <Typography.Paragraph style={{ color: '#93a3c2', fontSize: 13 }}>
          <ApiOutlined /> 自动生成的 OpenAPI 文档：<a href="/docs" target="_blank" rel="noreferrer">/docs</a>（Swagger UI），
          JSON Schema：<a href="/openapi.json" target="_blank" rel="noreferrer">/openapi.json</a>
        </Typography.Paragraph>
        <Typography.Paragraph style={{ color: '#93a3c2', fontSize: 13 }}>
          <GithubOutlined /> 代码仓库：本地 Git 管理，策略每次保存自动提交；
          远端可推送到 Gitee / GitHub（见 README「推送到远端仓库」一节）。
        </Typography.Paragraph>
        <Typography.Paragraph style={{ color: '#64748b', fontSize: 12.5 }}>
          <InfoCircleOutlined /> 提醒：本平台默认只做研究与回测，不接券商交易接口。
          把回测跑通、纸面验证过再谈实盘，是成本最低的顺序。
        </Typography.Paragraph>
      </Card>

      <Modal
        title="新建用户"
        open={open}
        onCancel={() => setOpen(false)}
        onOk={async () => {
          const v = await form.validateFields()
          try {
            await api.createUser(v)
            message.success(`已创建 ${v.username}`)
            setOpen(false)
            loadUsers()
          } catch (e: any) { message.error(e.message) }
        }}
        okText="创建"
      >
        <Form form={form} layout="vertical" initialValues={{ role: 'member' }}>
          <Form.Item name="username" label="用户名" rules={[{ required: true, min: 2 }]}>
            <Input placeholder="英文小写，比如 zhang" />
          </Form.Item>
          <Form.Item name="display_name" label="显示名"><Input placeholder="可选" /></Form.Item>
          <Form.Item name="password" label="初始密码" rules={[{ required: true, min: 6, message: '至少 6 位' }]}>
            <Input.Password />
          </Form.Item>
          <Form.Item name="role" label="角色">
            <Select options={[
              { value: 'member', label: '成员（只看自己的数据）' },
              { value: 'admin', label: '管理员（能看所有人）' },
            ]} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
