import { DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import {
  Button, Card, Col, Empty, Form, Input, Modal, Popconfirm, Row, Select, Spin, Tag, Tooltip, message,
} from 'antd'
import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import { VERDICT_META, type Finding, type Verdict } from '../data/findings'

const GROUPS: Verdict[] = ['no', 'yes', 'open']

/**
 * 结论墙：这个项目"试过什么、结论是什么"的唯一入口。
 *
 * 排序刻意是 证伪 → 成立 → 待定：先看失败清单，才知道别重复做什么。
 * 数据从 /api/system/findings 来，页面可直接增删改——改一条结论不该需要重新构建前端。
 */
export default function Findings() {
  const [items, setItems] = useState<Finding[]>([])
  const [scope, setScope] = useState<string>('global')
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState<Finding | 'new' | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()

  const load = useCallback(() => {
    setLoading(true)
    api.findings()
      .then((d: any) => { setItems(d.items || []); setScope(d.scope || 'global') })
      .catch(() => message.error('结论加载失败'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => { load() }, [load])

  const count = (v: Verdict) => items.filter((f) => f.verdict === v).length

  const openNew = () => {
    form.resetFields()
    form.setFieldsValue({ verdict: 'open' })
    setEditing('new')
  }

  const openEdit = (f: Finding) => {
    form.setFieldsValue({ verdict: f.verdict, claim: f.claim, evidence: f.evidence, doc: f.doc, repro: f.repro || '' })
    setEditing(f)
  }

  const save = async () => {
    const v = await form.validateFields()
    setSaving(true)
    try {
      if (editing === 'new') await api.createFinding(v)
      else if (editing) await api.updateFinding(editing.id, v)
      message.success('已保存')
      setEditing(null)
      load()
    } catch (e: any) {
      message.error(`保存失败：${e?.message || '后端拒绝了这次修改'}`)
    } finally {
      setSaving(false)
    }
  }

  const exportMd = async () => {
    try {
      const r = await api.exportFindings()
      message.success(`已写入 ${r.path}（${r.count} 条），记得 commit`)
    } catch {
      message.error('导出失败')
    }
  }

  const remove = async (id: string) => {
    try {
      await api.deleteFinding(id)
      message.success('已删除')
      load()
    } catch {
      message.error('删除失败')
    }
  }

  return (
    <div>
      <div style={{ marginBottom: 16, color: '#93a3c2', fontSize: 13, lineHeight: 1.8 }}>
        <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
          <div style={{ flex: 1 }}>
            每一条都带可复核的数字和文档出处。<b style={{ color: '#e2e8f0' }}>先看「证伪」</b>——
            已经证明不成立的东西，不要再试第二遍。
            <div style={{ color: '#5d6c8a', fontSize: 12, marginTop: 4 }}>
              {scope === 'global' && <>全局共享：所有账号看到同一份结论，编辑会互相覆盖。 </>}
              存在 <code style={{ color: '#7c8aa5' }}>data/meta/findings.json</code>，页面上就能改。
              规则：一条结论必须有 t 值 / ρ / 年化，以及能追到的文档出处（后端会拦空 evidence）。
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <Tooltip title="渲染成 docs/findings.md，commit 后结论就有版本历史">
              <Button icon={<DownloadOutlined />} onClick={exportMd}>导出</Button>
            </Tooltip>
            <Button icon={<PlusOutlined />} onClick={openNew}>新增结论</Button>
          </div>
        </div>
      </div>

      <Row gutter={12} style={{ marginBottom: 16 }}>
        {GROUPS.map((v) => (
          <Col span={8} key={v}>
            <Card className="panel" size="small">
              <div style={{ color: VERDICT_META[v].color, fontSize: 24, fontWeight: 600 }}>
                {count(v)}
              </div>
              <div style={{ color: '#93a3c2', fontSize: 12 }}>
                {VERDICT_META[v].label}的假设
              </div>
            </Card>
          </Col>
        ))}
      </Row>

      <Spin spinning={loading}>
        {!loading && items.length === 0 && <Empty description="还没有结论" />}
        {GROUPS.map((v) => {
          const meta = VERDICT_META[v]
          const rows = items.filter((f) => f.verdict === v)
          if (!rows.length) return null
          return (
            <Card
              key={v}
              className="panel"
              title={<span style={{ color: meta.color }}>{meta.sign} {meta.label}（{rows.length}）</span>}
              style={{ marginBottom: 16 }}
            >
              {rows.map((f, i) => (
                <div
                  key={f.id}
                  style={{
                    padding: '10px 0',
                    borderTop: i ? '1px solid #131d33' : 'none',
                    display: 'flex', gap: 12, alignItems: 'flex-start',
                  }}
                >
                  <span style={{
                    flex: '0 0 auto', width: 20, height: 20, borderRadius: 4,
                    background: `${meta.color}22`, color: meta.color,
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                    fontSize: 12, fontWeight: 700, marginTop: 2,
                  }}>
                    {meta.sign}
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ color: '#e2e8f0', fontSize: 13.5, marginBottom: 3 }}>
                      {f.claim}
                    </div>
                    <div style={{ color: '#93a3c2', fontSize: 12.5, lineHeight: 1.75 }}>
                      {f.evidence}
                    </div>
                    <div style={{ marginTop: 4, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                      <Tag style={{ margin: 0, fontSize: 11, background: 'rgba(59,130,246,0.10)', border: '1px solid rgba(59,130,246,0.3)', color: '#93c5fd' }}>
                        {f.doc}
                      </Tag>
                      {f.repro && (
                        <Tooltip title="在 backend 目录下执行">
                          <span style={{ color: '#5d6c8a', fontSize: 11.5, fontFamily: 'ui-monospace, monospace' }}>
                            {f.repro}
                          </span>
                        </Tooltip>
                      )}
                    </div>
                  </div>
                  <div style={{ flex: '0 0 auto', display: 'flex', gap: 2 }}>
                    <Tooltip title="编辑">
                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => openEdit(f)} />
                    </Tooltip>
                    <Popconfirm title="删掉这条结论？" description="会记进 findings_deleted.jsonl，但页面上撤不回"
                      okText="删" cancelText="算了" onConfirm={() => remove(f.id)}>
                      <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                    </Popconfirm>
                  </div>
                </div>
              ))}
            </Card>
          )
        })}
      </Spin>

      <Modal
        open={editing !== null}
        title={editing === 'new' ? '新增一条结论' : '改一条结论'}
        onCancel={() => setEditing(null)}
        onOk={save}
        okText="保存"
        cancelText="取消"
        confirmLoading={saving}
        width={620}
      >
        <Form form={form} layout="vertical" style={{ marginTop: 12 }}>
          <Form.Item name="verdict" label="结论" rules={[{ required: true }]}>
            <Select options={GROUPS.map((v) => ({ value: v, label: `${VERDICT_META[v].sign} ${VERDICT_META[v].label}` }))} />
          </Form.Item>
          <Form.Item name="claim" label="一句话结论"
            rules={[{ required: true, message: '写清楚证明了什么' }]}>
            <Input placeholder="例：3% 切换缓冲能把状态择时从成本里救回来" />
          </Form.Item>
          <Form.Item name="evidence" label="证据（必须有数字）"
            rules={[{ required: true, message: '没有数字的结论不算结论' }]}
            extra="t 值 / ρ / 年化 / 回撤，至少给一个可复核的数">
            <Input.TextArea rows={4} placeholder="例：无缓冲年化 7.04%、换手 8.19；加 3% 缓冲后 28.57%、换手 1.43。" />
          </Form.Item>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="doc" label="文档出处"
                rules={[{ required: true, message: '要能追到文档' }]}>
                <Input placeholder="docs/26" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="repro" label="重跑命令（可选）">
                <Input placeholder="scripts/state_split.py --ma 200" />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Modal>
    </div>
  )
}
