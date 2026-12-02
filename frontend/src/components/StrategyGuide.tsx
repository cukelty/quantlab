import { Alert, Table } from 'antd'

/**
 * 策略说明书展示。guide 是后端 meta.json 里的结构化中文说明：
 * thesis / logic / params / works_when / fails_when / risks / evidence。
 * 一律按纯文本渲染（white-space: pre-wrap），不做 HTML 注入。
 */
export interface StrategyGuideData {
  thesis?: string
  logic?: string
  works_when?: string
  fails_when?: string
  risks?: string
  params?: Record<string, string>
  evidence?: string[]
}

const SECTIONS: [keyof Pick<StrategyGuideData, 'thesis' | 'logic' | 'works_when' | 'fails_when' | 'risks'>, string][] = [
  ['thesis', '一句话逻辑'],
  ['logic', '策略逻辑'],
  ['works_when', '什么时候有效'],
  ['fails_when', '什么时候失效'],
  ['risks', '主要风险'],
]

function TextBlock({ label, text }: { label: string; text?: string }) {
  if (!text || !String(text).trim()) return null
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ color: '#7f90b0', fontSize: 12, marginBottom: 4 }}>{label}</div>
      <div style={{ color: '#c8d3e6', fontSize: 13, lineHeight: 1.8, whiteSpace: 'pre-wrap' }}>
        {String(text)}
      </div>
    </div>
  )
}

export default function StrategyGuide({ guide, issues }: {
  guide: StrategyGuideData | null | undefined
  issues?: string[]
}) {
  if (!guide || typeof guide !== 'object') {
    return <div style={{ color: '#64748b' }}>缺少说明</div>
  }

  const params = guide.params && typeof guide.params === 'object' ? guide.params : {}
  const evidence: string[] = Array.isArray(guide.evidence) ? guide.evidence : []

  return (
    <div>
      {issues && issues.length > 0 && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message="这份说明与 schema 不一致"
          description={(
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {issues.map((i, k) => <li key={k}>{i}</li>)}
            </ul>
          )}
        />
      )}

      {SECTIONS.map(([k, label]) => <TextBlock key={k} label={label} text={guide[k]} />)}

      {Object.keys(params).length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <div style={{ color: '#7f90b0', fontSize: 12, marginBottom: 4 }}>参数说明</div>
          <Table
            size="small"
            rowKey="k"
            pagination={false}
            dataSource={Object.entries(params).map(([k, v]) => ({ k, v }))}
            columns={[
              { title: '参数', dataIndex: 'k', width: 160, render: (v) => <span className="ql-mono">{v}</span> },
              { title: '说明', dataIndex: 'v', render: (v: string) => String(v ?? '') },
            ]}
          />
        </div>
      )}

      {evidence.length > 0 && (
        <div>
          <div style={{ color: '#7f90b0', fontSize: 12, marginBottom: 4 }}>证据 / 实测记录</div>
          <ul style={{ margin: 0, paddingLeft: 18, color: '#c8d3e6', fontSize: 13, lineHeight: 1.8 }}>
            {evidence.map((e, k) => <li key={k}>{e}</li>)}
          </ul>
        </div>
      )}
    </div>
  )
}
