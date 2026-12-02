import { ApiOutlined, BookOutlined, GithubOutlined, IdcardOutlined, InfoCircleOutlined, LockOutlined, SyncOutlined } from '@ant-design/icons'
import { Alert, Button, Card, Descriptions, Form, Input, Modal, Popconfirm, Progress, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { api, auth } from '../api/client'
import GuideDrawer from '../components/GuideDrawer'

const TASK_LABEL: Record<string, string> = {
  'market.update': '更新行情',
  'market.fundamentals': '拉财务',
  'market.audit': '数据体检',
  'backtest.run': '回测',
  'backtest.sweep': '参数扫描',
  'backtest.walkforward': '样本外验证',
}

const TASK_STATUS: Record<string, { color: string; text: string }> = {
  queued: { color: 'default', text: '排队' },
  running: { color: 'processing', text: '运行中' },
  success: { color: 'green', text: '成功' },
  failed: { color: 'red', text: '失败' },
  cancelled: { color: 'default', text: '已取消' },
}

/** 秒数转人话：'3.2s' / '2m10s' / '1h05m' */
function dur(a?: string, b?: string): string {
  if (!a) return '—'
  const end = b ? new Date(b).getTime() : Date.now()
  const sec = Math.max(0, (end - new Date(a).getTime()) / 1000)
  // 库里时间戳只到秒，整数秒就别显示 "5.0s" 了
  if (sec < 60) return sec >= 1 && Number.isInteger(sec) ? `${sec}s` : `${sec.toFixed(1)}s`
  if (sec < 3600) return `${Math.floor(sec / 60)}m${String(Math.round(sec % 60)).padStart(2, '0')}s`
  return `${Math.floor(sec / 3600)}h${String(Math.round((sec % 3600) / 60)).padStart(2, '0')}m`
}

/** 定时任务的 detail 是结构体（bars/snapshots/indexes/paper/errors），直接渲染会让整页白屏 */
function jobSummary(d: any): string {
  if (!d) return '—'
  if (typeof d === 'string') return d
  const parts: string[] = []
  if (d.universe) parts.push(`池 ${d.universe}`)
  if (d.bars?.updated != null) parts.push(`更新 ${d.bars.updated} 只${d.bars.failed ? `，失败 ${d.bars.failed}` : ''}`)
  if (d.paper?.rebalanced?.length) parts.push(`模拟盘调仓 ${d.paper.rebalanced.length} 个`)
  if (d.errors?.length) parts.push(`错误 ${d.errors.length} 条`)
  if (d.finished_at) parts.push(`${String(d.finished_at).slice(11, 16)} 完成`)
  return parts.join(' · ') || '—'
}

export default function Settings() {
  const [cfg, setCfg] = useState<any>(null)
  const [jobs, setJobs] = useState<any>(null)
  const [tasks, setTasks] = useState<any[]>([])
  const [busy, setBusy] = useState(false)
  const [me, setMe] = useState<any>(null)
  const [users, setUsers] = useState<any[]>([])
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm()
  const [pwOpen, setPwOpen] = useState(false)
  const [guideOpen, setGuideOpen] = useState(false)
  const [pwForm] = Form.useForm()
  const [resetUid, setResetUid] = useState<string | null>(null)
  const [profileForm] = Form.useForm()
  const timersRef = useRef<number[]>([])
  useEffect(() => () => {
    timersRef.current.forEach((t) => { clearInterval(t); clearTimeout(t) })
  }, [])

  useEffect(() => {
    if (me?.authenticated) profileForm.setFieldsValue({ display_name: me.display_name })
  }, [me, profileForm])

  const loadUsers = () => {
    api.me().then(setMe).catch(() => {})
    api.users().then(setUsers).catch(() => setUsers([]))
  }

  const loadJobs = () => api.jobs().then(setJobs).catch(() => {})
  const loadTasks = () => api.tasks(30).then((t) => setTasks(Array.isArray(t) ? t : [])).catch(() => {})

  useEffect(() => {
    api.config().then(setCfg).catch(() => {})
    loadJobs()
    loadUsers()
    loadTasks()
    // 有任务在跑时靠这个刷新进度；4 秒对"看进度"够用，对浏览器又不算吵
    const timer = setInterval(loadTasks, 4000)
    return () => clearInterval(timer)
  }, [])

  const cost = cfg?.cost || {}

  return (
    <div>
      <h2 className="page-title">设置</h2>
      <div className="page-desc">成本模型、任务参数、接口文档入口。修改默认成本请编辑 backend/app/core/config.py 或 .env。</div>

      <Card
        className="panel"
        title={<span><IdcardOutlined /> 我的账户</span>}
        style={{ marginBottom: 16 }}
        extra={me?.authenticated
          ? <Tag color="purple">{me.role === 'admin' ? '管理员' : '成员'} · {me.username}</Tag>
          : <Tag>未登录</Tag>}
      >
        {me?.authenticated ? (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 24 }}>
            <div>
              <div className="ql-hint" style={{ marginBottom: 8 }}>显示名（改完立刻生效，右上角同步）</div>
              <Space.Compact style={{ width: '100%', maxWidth: 360 }}>
                <Form form={profileForm} style={{ flex: 1 }}>
                  <Form.Item name="display_name" noStyle>
                    <Input placeholder={me.username} maxLength={32} />
                  </Form.Item>
                </Form>
                <Button type="primary" onClick={async () => {
                  try {
                    const v = await profileForm.validateFields()
                    await api.updateProfile(v.display_name || '')
                    const m = await api.me()
                    setMe(m)
                    window.dispatchEvent(new Event('ql:me'))   // 让右上角同步
                    message.success('已保存')
                  } catch (e: any) { message.error(e.message) }
                }}>保存</Button>
              </Space.Compact>
              <div className="ql-hint" style={{ marginTop: 8 }}>
                用户名 {me.username} 不可改（改它要连带迁移策略仓库和回测归属）。
              </div>
            </div>
            <div>
              <div className="ql-hint" style={{ marginBottom: 8 }}>密码</div>
              <Button icon={<LockOutlined />} onClick={() => { pwForm.resetFields(); setPwOpen(true) }}>
                修改密码
              </Button>
              <div className="ql-hint" style={{ marginTop: 8 }}>
                改完会话全部失效，需要用新密码重新登录。
              </div>
            </div>
          </div>
        ) : (
          <Alert
            type="info" showIcon
            message="当前是免登录模式"
            description={<span>
              库里还没有用户，所有请求都按本地账户执行。要启用多用户（各自独立的策略仓库与回测），
              点右上角「登录」建第一个管理员。
            </span>}
          />
        )}
      </Card>

      <Card className="panel" title="系统信息" style={{ marginBottom: 16 }}>
        <Descriptions column={1} size="small" bordered labelStyle={{ width: 120, whiteSpace: 'nowrap' }} contentStyle={{ wordBreak: 'break-word' }} items={[
          { key: '1', label: '应用', children: cfg?.app },
          { key: '2', label: '版本', children: <Tag color="blue">{cfg?.version}</Tag> },
          { key: '3', label: '默认标的池', children: cfg?.default_universe },
          { key: '4', label: '默认数据源', children: cfg?.default_provider },
          { key: '5', label: '数据目录', children: <span className="ql-mono" style={{ wordBreak: 'break-all' }}>{cfg?.data_dir}</span> },
          { key: '6', label: '任务类型', children: (cfg?.task_types || []).join(' / ') },
        ]} />
      </Card>

      <Card
        className="panel"
        title="每日定时任务"
        style={{ marginBottom: 16 }}
        extra={<span style={{ color: '#64748b', fontSize: 12 }}>收盘后自动跑：增量行情 → 成分快照 → 纸面账户走一步</span>}
      >
        <Descriptions column={1} size="small" bordered labelStyle={{ width: 120, whiteSpace: 'nowrap' }} contentStyle={{ wordBreak: 'break-word' }} items={[
          { key: '1', label: '状态', children: jobs?.config?.enabled ? <Tag color="green">已启用</Tag> : <Tag>已关闭</Tag> },
          { key: '2', label: '触发时间', children: `${jobs?.config?.daily_time || '—'}（每天，周末跳过）` },
          { key: '3', label: '默认标的池', children: jobs?.config?.universe || '—' },
          { key: '4', label: '上次执行', children: jobs?.last?.run_date || '还没跑过' },
          { key: '5', label: '结果', children: jobs?.last?.status ? <Tag color={jobs.last.status === 'success' ? 'green' : 'red'}>{jobs.last.status}</Tag> : '—' },
          { key: '6', label: '说明', children: <span style={{ fontSize: 12 }}>{jobSummary(jobs?.last?.detail)}</span> },
        ]} />
        <Space style={{ marginTop: 12 }}>
          <Button icon={<SyncOutlined />} loading={busy} onClick={async () => {
            setBusy(true)
            try {
              await api.startJob()
              message.success('已开始，跑完这里会自动刷新')
              // 全市场拉数是分钟级的，后台跑、这边每 5 秒看一眼，最多 2 分钟
              let tries = 0
              const timer = window.setInterval(async () => {
                tries += 1
                await loadJobs()
                if (tries >= 24) { window.clearInterval(timer); setBusy(false) }
              }, 5000)
              timersRef.current.push(timer)
            } catch (e: any) { message.error(e.message); setBusy(false) }
          }}>立即补跑一次</Button>
          <span style={{ color: '#5d6c8a', fontSize: 12 }}>后台执行、不卡页面；同一天已成功过的会自动跳过。</span>
        </Space>
      </Card>

      <Card
        className="panel"
        title="后台任务"
        style={{ marginBottom: 16 }}
        extra={
          <Space size={8}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              运行中 {tasks.filter((t) => t.status === 'running').length} · 排队 {tasks.filter((t) => t.status === 'queued').length}
            </Typography.Text>
            <Popconfirm
              title="清理失败 / 已取消的记录"
              description="只删任务记录，不删回测结果文件；成功的记录保留。"
              onConfirm={async () => {
                const r = await api.purgeTasks()
                message.success(`已清理 ${r.removed} 条`)
                loadTasks()
              }}
            >
              <Button size="small" disabled={!tasks.some((t) => t.status === 'failed' || t.status === 'cancelled')}>
                清理历史失败
              </Button>
            </Popconfirm>
          </Space>
        }
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={tasks}
          pagination={{ pageSize: 8, size: 'small', showSizeChanger: false }}
          locale={{ emptyText: '还没有任务' }}
          columns={[
            { title: '任务', width: 110, render: (_: any, t: any) => <span>{TASK_LABEL[t.type] || t.type}</span> },
            {
              title: '状态', width: 160,
              render: (_: any, t: any) => {
                const st = TASK_STATUS[t.status] || { color: 'default', text: t.status }
                return t.status === 'running'
                  ? <Space size={6}><Tag color={st.color}>{st.text}</Tag>
                      <Progress percent={Math.round(t.progress || 0)} size="small" style={{ width: 56 }} showInfo={false} />
                    </Space>
                  : <Tag color={st.color}>{st.text}</Tag>
              },
            },
            { title: '开始', width: 86, render: (_: any, t: any) => <span className="ql-mono" style={{ fontSize: 12 }}>{(t.started_at || t.created_at || '').slice(11, 19) || '—'}</span> },
            { title: '耗时', width: 76, render: (_: any, t: any) => <span className="ql-mono" style={{ fontSize: 12 }}>{dur(t.started_at, t.finished_at)}</span> },
            {
              title: '说明',
              render: (_: any, t: any) => (
                <span style={{ fontSize: 12, color: t.status === 'failed' ? '#ff7875' : undefined }}>
                  {(t.error || t.message || '').slice(0, 70) || '—'}
                </span>
              ),
            },
            {
              title: '', width: 64,
              render: (_: any, t: any) => (t.status === 'queued' || t.status === 'running') ? (
                <Button size="small" type="text" danger onClick={async () => {
                  const r = await api.cancelTask(t.id)
                  message.success(r.cancelled ? '已发取消信号，会在下一个检查点停下' : '任务已结束，无需取消')
                  const timer = window.setTimeout(loadTasks, 600)
                  timersRef.current.push(timer)
                }}>取消</Button>
              ) : null,
            },
          ]}
        />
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
                title: '', width: 150,
                render: (_: any, r: any) => (
                  <Space size={4}>
                    <Button size="small" type="text" onClick={() => {
                      setResetUid(r.id)
                      pwForm.resetFields()
                      setPwOpen(true)
                    }}>重置密码</Button>
                    {r.id === me?.id ? <Tag>本人</Tag> : (
                      <Popconfirm title={`删除用户 ${r.username}？`} description="其回测记录会保留但不再可见。" onConfirm={async () => {
                        await api.deleteUser(r.id); loadUsers(); message.success('已删除')
                      }}>
                        <Button size="small" type="text" danger>删除</Button>
                      </Popconfirm>
                    )}
                  </Space>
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
        <Descriptions column={1} size="small" bordered labelStyle={{ width: 120, whiteSpace: 'nowrap' }} contentStyle={{ wordBreak: 'break-word' }} items={[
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

      <Card className="panel" title="使用手册" style={{ marginBottom: 16 }}>
        <Typography.Paragraph style={{ color: '#93a3c2', fontSize: 13 }}>
          <BookOutlined /> 手册正文就是仓库里的 <code style={{ color: '#a9c2e8' }}>docs/25-user-guide.md</code>，
          在页面上直接读，不另存一份。
        </Typography.Paragraph>
        <Space>
          <Button type="primary" icon={<BookOutlined />} onClick={() => setGuideOpen(true)}>
            打开使用手册
          </Button>
          <span style={{ color: '#64748b', fontSize: 12 }}>
            改手册改 docs 里那个文件，刷新即生效
          </span>
        </Space>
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

      <GuideDrawer open={guideOpen} onClose={() => setGuideOpen(false)} />

      <Modal
        title={resetUid ? '重置成员密码' : '修改我的密码'}
        open={pwOpen}
        onCancel={() => { setPwOpen(false); setResetUid(null) }}
        onOk={async () => {
          try {
            const v = await pwForm.validateFields()
            if (resetUid) {
              await api.resetPassword(resetUid, v.new_password)
              message.success('已重置，通知对方用新密码登录')
              setPwOpen(false); setResetUid(null)
            } else {
              await api.changeMyPassword(v.old_password, v.new_password)
              auth.clear()
              message.success('密码已改，请重新登录')
              setPwOpen(false)
              location.href = '/login'
            }
          } catch (e: any) { message.error(e.message) }
        }}
        okText="确定"
      >
        <Form form={pwForm} layout="vertical">
          {!resetUid ? (
            <Form.Item name="old_password" label="当前密码" rules={[{ required: true, message: '请输入当前密码' }]}>
              <Input.Password autoComplete="current-password" />
            </Form.Item>
          ) : null}
          <Form.Item name="new_password" label="新密码" rules={[{ required: true, min: 6, message: '至少 6 位' }]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="confirm" label="再输一次" dependencies={['new_password']}
            rules={[({ getFieldValue }) => ({
              validator(_, v) {
                return !v || v === getFieldValue('new_password') ? Promise.resolve() : Promise.reject(new Error('两次输入不一致'))
              },
            })]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>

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
