import { PlusOutlined, SearchOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { Button, Card, Input, Modal, Form, Select, Tag, Tooltip, message } from 'antd'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { ApplicabilityTag } from '../components/Applicability'

export default function StrategyCenter() {
  const nav = useNavigate()
  const [list, setList] = useState<any[]>([])
  const [q, setQ] = useState('')
  const [templates, setTemplates] = useState<any[]>([])
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm()

  const load = () => api.strategies().then(setList).catch((e) => message.error(e.message))

  useEffect(() => {
    load()
    api.templates().then(setTemplates).catch(() => {})
  }, [])

  const create = async () => {
    const v = await form.validateFields()
    try {
      const s = await api.createStrategy(v)
      message.success('已创建，并写入首个 git 版本')
      setOpen(false)
      form.resetFields()
      await load()
      nav(`/strategies/${s.id}`)
    } catch (e: any) {
      message.error(e.message)
    }
  }

  const filtered = list.filter((s) => !q || s.id.includes(q) || (s.name || '').includes(q))

  return (
    <div>
      {/* flex-wrap：窄屏时按钮换到下一行，而不是压着说明文字 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
        <div style={{ minWidth: 240, flex: '1 1 320px' }}>
          <h2 className="page-title">策略中心</h2>
          <div className="page-desc">策略是代码文件，保存即 git 提交，版本可回滚；参数表单由 schema 自动生成。</div>
        </div>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>新建策略</Button>
      </div>

      <Input
        allowClear
        prefix={<SearchOutlined />}
        placeholder="搜索策略 ID / 名称"
        style={{ maxWidth: 320, marginBottom: 14 }}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 12 }}>
        {filtered.map((s) => (
          <Link to={`/strategies/${s.id}`} key={s.id} style={{ color: 'inherit' }}>
            <Card className="panel" hoverable styles={{ body: { padding: 16 } }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 15, fontWeight: 650 }}>
                  <ThunderboltOutlined style={{ color: '#a855f7', marginRight: 8 }} />
                  {s.name}
                </span>
                <span style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  {s.owned === false ? <Tag style={{ margin: 0, fontSize: 11 }}>共享·只读</Tag> : null}
                  <Tooltip title={`代码指纹 ${s.version || 'untracked'}`}>
                    <Tag color="geekblue" style={{ margin: 0 }}>
                      {s.version_seq ? `v${s.version_seq}` : '未提交'}
                    </Tag>
                  </Tooltip>
                </span>
              </div>
              <div className="ql-mono" style={{ color: '#62718f', fontSize: 12, margin: '4px 0 8px' }}>{s.id}</div>
              <div style={{ color: '#93a3c2', fontSize: 12.5, minHeight: 36, lineHeight: 1.6 }}>
                {s.thesis || '缺少说明'}
              </div>
              {s.description && s.thesis && (
                <div style={{ color: '#62718f', fontSize: 11.5, lineHeight: 1.5, marginTop: 2 }}>{s.description}</div>
              )}
              <div style={{ marginTop: 10, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <ApplicabilityTag app={s.applicability} />
                {(s.tags || []).map((t: string) => (
                  <Tag key={t} style={{ fontSize: 11 }}>{t}</Tag>
                ))}
                {s.market === 'index'
                  ? <Tag color="purple" style={{ fontSize: 11 }}>单指数</Tag>
                  : <Tag style={{ fontSize: 11 }}>股票池/{s.freq}</Tag>}
                <Tag color="cyan" style={{ fontSize: 11 }}>
                  {Object.keys(s.params_schema?.properties || {}).length} 个参数
                </Tag>
                {s.owned === false ? (
                  <Tag
                    color="orange" style={{ fontSize: 11, cursor: 'pointer' }}
                    onClick={async (e) => {
                      e.preventDefault()
                      e.stopPropagation()
                      try {
                        const copy = `${s.id}_mine`
                        await api.forkStrategy(s.id, copy)
                        message.success(`已复制为 ${copy}，可以随便改了`)
                        load()
                      } catch (err: any) { message.error(err.message) }
                    }}
                  >
                    复制到我的
                  </Tag>
                ) : null}
              </div>
            </Card>
          </Link>
        ))}
      </div>

      <Modal open={open} title="新建策略" onCancel={() => setOpen(false)} onOk={create} okText="创建">
        <Form form={form} layout="vertical" initialValues={{ template: 'mom_20d' }}>
          <Form.Item name="id" label="策略 ID" rules={[{ required: true, pattern: /^[a-z0-9_-]{2,40}$/, message: '小写字母/数字/下划线' }]}>
            <Input placeholder="例如 value_momentum" />
          </Form.Item>
          <Form.Item name="name" label="名称"><Input placeholder="留空则用模板名称" /></Form.Item>
          <Form.Item name="template" label="模板" rules={[{ required: true }]}>
            <Select options={templates.map((t) => ({ value: t.id, label: `${t.name} — ${t.description}` }))} />
          </Form.Item>
          <Form.Item name="description" label="描述"><Input placeholder="一句话说明这个策略想赚什么钱" /></Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
