import { ArrowLeftOutlined, BranchesOutlined, HistoryOutlined, PlayCircleOutlined, SaveOutlined } from '@ant-design/icons'
import Editor from '@monaco-editor/react'
import {
  Alert, Button, Card, Col, DatePicker, Form, InputNumber, Modal, Progress,
  Row, Space, Table, Tabs, Tag, message,
} from 'antd'
import dayjs from 'dayjs'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, isAbortError, waitTask } from '../api/client'
import { ApplicabilityBar } from '../components/Applicability'
import StrategyGuide from '../components/StrategyGuide'
import UniverseSelect, { DEFAULT_UNIVERSE } from '../components/UniverseSelect'
import SchemaFields, { defaultsOf } from '../components/ParamForm'

export default function StrategyDetail() {
  const { id = '' } = useParams()
  const nav = useNavigate()
  const [data, setData] = useState<any>(null)
  const [code, setCode] = useState('')
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [runOpen, setRunOpen] = useState(false)
  const [running, setRunning] = useState(false)
  const [task, setTask] = useState<any>(null)
  const [diffOpen, setDiffOpen] = useState(false)
  const [diff, setDiff] = useState('')
  const [viewVersion, setViewVersion] = useState<{ open: boolean; code?: string; commit?: string }>({ open: false })
  const [form] = Form.useForm()

  // 竞态保护：切换策略时 abort 上一次请求，并用序号保证旧响应不覆盖新状态。
  const seqRef = useRef(0)
  const taskCtrlRef = useRef<AbortController | null>(null)

  useEffect(() => {
    const ctrl = new AbortController()
    const seq = ++seqRef.current
    api.strategy(id, ctrl.signal)
      .then((d) => {
        if (seq !== seqRef.current || ctrl.signal.aborted) return
        setData(d)
        setCode(d.code)
        setDirty(false)
        form.setFieldsValue(defaultsOf(d.params_schema))
      })
      .catch((e) => { if (!isAbortError(e)) message.error(e.message) })
    return () => { ctrl.abort() }
  }, [id, form])

  // 卸载时中断在跑的任务轮询，避免游离定时器回写已卸载组件。
  useEffect(() => () => { taskCtrlRef.current?.abort() }, [])

  const save = async () => {
    setSaving(true)
    try {
      const d = await api.saveCode(id, code, `strategy(${id}): UI 保存策略代码`)
      setData(d)
      setDirty(false)
      message.success(`已保存并提交 git（版本 ${d.version}）`)
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setSaving(false)
    }
  }

  const submitRun = async () => {
    const v = await form.validateFields()
    const { _universe, _range, _cash, _comm, _slip, ...params } = v
    const ctrl = new AbortController()
    taskCtrlRef.current = ctrl
    setRunning(true)
    try {
      const { task_id } = await api.runBacktest({
        strategy_id: id,
        params,
        universe: _universe,
        start: _range[0].format('YYYY-MM-DD'),
        end: _range[1].format('YYYY-MM-DD'),
        cost: { initial_cash: _cash, commission_rate: _comm, slippage_bps: _slip },
      })
      const t = await waitTask(task_id, { signal: ctrl.signal, onProgress: (tk) => setTask(tk) })
      setTask(t)
      if (t.status === 'success') {
        message.success('回测完成')
        setRunOpen(false)
        nav(`/backtests/${t.result.run_id}`)
      } else {
        message.error(`回测失败：${(t.error || '').slice(0, 300)}`)
      }
    } catch (e: any) {
      if (!isAbortError(e)) message.error(e.message)
    } finally {
      setRunning(false)
    }
  }

  const showDiff = async () => {
    const d = await api.diff(id)
    setDiff(d.diff || '（与最新提交无差异）')
    setDiffOpen(true)
  }

  const rollback = async (commit: string) => {
    const d = await api.strategyFile(id, commit)
    setCode(d.code)
    setDirty(true)
    message.info(`已载入版本 ${commit} 的代码，点击保存后生效`)
  }

  if (!data) return <div style={{ color: '#64748b' }}>加载中…</div>

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 14 }}>
        <div>
          <Link to="/strategies" style={{ color: '#64748b', fontSize: 12 }}>
            <ArrowLeftOutlined /> 返回策略列表
          </Link>
          <h2 className="page-title" style={{ marginTop: 6 }}>
            {data.name} <Tag color="geekblue" style={{ marginLeft: 8 }}>{data.version}</Tag>
          </h2>
          <div className="page-desc" style={{ margin: 0 }}>
            <span className="ql-mono">{id}</span> · {data.description}
          </div>
        </div>
        <Space>
          <Button icon={<BranchesOutlined />} onClick={showDiff}>查看改动</Button>
          <Button icon={<SaveOutlined />} onClick={save} loading={saving} disabled={!dirty}>
            {dirty ? '保存代码' : '已保存'}
          </Button>
          <Button type="primary" icon={<PlayCircleOutlined />} onClick={() => setRunOpen(true)}>
            运行回测
          </Button>
        </Space>
      </div>

      {dirty && <Alert type="warning" showIcon message="代码有未保存的修改" style={{ marginBottom: 12 }} />}

      <ApplicabilityBar app={data.applicability} />

      <Tabs
        defaultActiveKey="code"
        items={[
          {
            key: 'code',
            label: '策略代码',
            children: (
              <Card className="panel" styles={{ body: { padding: 0 } }}>
                <Editor
                  height={560}
                  defaultLanguage="python"
                  theme="vs-dark"
                  value={code}
                  onChange={(v) => { setCode(v || ''); setDirty(true) }}
                  options={{ fontSize: 13, minimap: { enabled: false }, scrollBeyondLastLine: false, tabSize: 4 }}
                />
              </Card>
            ),
          },
          {
            key: 'guide',
            label: '策略说明',
            children: (
              <Card className="panel">
                <StrategyGuide guide={data.guide} issues={data.guide_issues} />
              </Card>
            ),
          },
          {
            key: 'version',
            label: <span><HistoryOutlined /> 版本历史</span>,
            children: (
              <Card className="panel" styles={{ body: { padding: 0 } }}>
                <Table
                  size="small"
                  rowKey="commit"
                  pagination={false}
                  dataSource={data.history || []}
                  locale={{ emptyText: '暂无提交记录' }}
                  columns={[
                    { title: 'Commit', dataIndex: 'commit', width: 110, render: (v) => <span className="ql-mono">{v}</span> },
                    { title: '时间', dataIndex: 'date', width: 170 },
                    { title: '说明', dataIndex: 'message' },
                    {
                      title: '操作', width: 200,
                      render: (_, r: any) => (
                        <Space>
                          <Button size="small" onClick={async () => {
                            const d = await api.strategyFile(id, r.commit)
                            setViewVersion({ open: true, code: d.code, commit: r.commit })
                          }}>查看</Button>
                          <Button size="small" onClick={() => rollback(r.commit)}>回滚到此版本</Button>
                        </Space>
                      ),
                    },
                  ]}
                />
              </Card>
            ),
          },
          {
            key: 'params',
            label: '参数定义',
            children: (
              <Card className="panel">
                <div style={{ color: '#7f90b0', fontSize: 12.5, marginBottom: 12 }}>
                  参数 schema 随代码一起版本化；表单、校验、回测调用都由它驱动。
                </div>
                <pre className="ql-mono" style={{ color: '#93a3c2', fontSize: 12, lineHeight: 1.7, margin: 0 }}>
                  {JSON.stringify(data.params_schema, null, 2)}
                </pre>
              </Card>
            ),
          },
        ]}
      />

      <Modal
        open={runOpen}
        title={`运行回测 · ${data.name}`}
        onCancel={() => setRunOpen(false)}
        onOk={submitRun}
        okText={running ? '运行中…' : '开始回测'}
        confirmLoading={running}
        width={620}
      >
        <Form form={form} layout="vertical" initialValues={{
          _universe: DEFAULT_UNIVERSE,
          _range: [dayjs('2019-01-01'), dayjs()],
          _cash: 1000000,
          _comm: 0.00025,
          _slip: 5,
        }}>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="_universe" label="标的池">
                <UniverseSelect />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="_range" label="回测区间">
                <DatePicker.RangePicker style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <div style={{ borderTop: '1px solid #16213a', paddingTop: 12, marginBottom: 4, color: '#7f90b0', fontSize: 12 }}>
            策略参数
          </div>
          <SchemaFields schema={data.params_schema} />
          <div style={{ borderTop: '1px solid #16213a', paddingTop: 12, marginBottom: 4, color: '#7f90b0', fontSize: 12 }}>
            成本与资金
          </div>
          <Row gutter={12}>
            <Col span={8}><Form.Item name="_cash" label="初始资金"><InputNumber style={{ width: '100%' }} min={10000} step={100000} /></Form.Item></Col>
            <Col span={8}><Form.Item name="_comm" label="佣金率"><InputNumber style={{ width: '100%' }} min={0} max={0.01} step={0.00005} /></Form.Item></Col>
            <Col span={8}><Form.Item name="_slip" label="滑点(bps)"><InputNumber style={{ width: '100%' }} min={0} max={200} /></Form.Item></Col>
          </Row>
        </Form>
        {(task || running) && (
          <div style={{ marginTop: 8 }}>
            <Progress percent={Math.round(task?.progress || 0)} size="small" />
            <div style={{ color: '#64748b', fontSize: 12 }}>{task?.message || '排队中…'}</div>
          </div>
        )}
      </Modal>

      <Modal open={diffOpen} onCancel={() => setDiffOpen(false)} footer={null} width={760} title="未提交的改动">
        <pre className="ql-mono" style={{ fontSize: 12, lineHeight: 1.6, maxHeight: 460, overflow: 'auto' }}>{diff || '（无改动）'}</pre>
      </Modal>

      <Modal open={viewVersion.open} onCancel={() => setViewVersion({ open: false })} footer={null} width={820}
             title={`版本 ${viewVersion.commit}`}>
        <pre className="ql-mono" style={{ fontSize: 12, lineHeight: 1.6, maxHeight: 520, overflow: 'auto' }}>{viewVersion.code}</pre>
      </Modal>
    </div>
  )
}
