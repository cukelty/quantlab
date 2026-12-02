import { Tag, Tooltip } from 'antd'

// 策略的"适用域"展示：同一个组件被策略卡片、策略详情、回测详情共用，
// 免得三个页面各写一套判定文案，迟早对不上。

export const VERDICT: Record<string, { color?: string; label: string; bar: string }> = {
  robust: { color: 'green', label: '跨池通过', bar: '#22c55e' },
  pool_specific: { color: 'gold', label: '仅特定池', bar: '#f59e0b' },
  negative: { color: undefined, label: '负结果', bar: '#94a3b8' },
  benchmark: { color: 'blue', label: '基准', bar: '#3b82f6' },
}

const POOL_NAMES: Record<string, string> = {
  'index:000300': '沪深300',
  'index:000905': '中证500',
  'index:000852': '中证1000',
  'idx:000300': '沪深300指数',
  'idx:000688': '科创50',
  'idx:INX': '标普500',
  'idx:NDX': '纳指100',
  demo: '演示池',
  all: '全市场',
}

export const poolName = (p: string) => POOL_NAMES[p] || p

const detail = (app: any) => (
  <div style={{ maxWidth: 300 }}>
    <div>{app.summary}</div>
    <div style={{ opacity: 0.75, marginTop: 4 }}>
      实测池子：{(app.pools || []).map(poolName).join('、') || '不限'}
      {app.uncertainty ? ` · 误差 ${app.uncertainty}` : ''}
    </div>
  </div>
)

export function ApplicabilityTag({ app }: { app?: any }) {
  if (!app?.verdict) return null
  const v = VERDICT[app.verdict] || { color: '#94a3b8', label: app.verdict, bar: '#94a3b8' }
  return (
    <Tooltip title={detail(app)}>
      <Tag color={v.color} style={{ fontSize: 11, margin: 0 }}>{v.label}</Tag>
    </Tooltip>
  )
}

export function ApplicabilityBar({ app }: { app?: any }) {
  if (!app?.summary) return null
  const v = VERDICT[app.verdict] || { color: '#94a3b8', label: app.verdict, bar: '#94a3b8' }
  return (
    <div style={{
      display: 'flex', gap: 8, margin: '0 0 10px', padding: '8px 12px', borderRadius: 4,
      background: 'rgba(148,163,184,0.06)', borderLeft: `3px solid ${v.bar}`,
      fontSize: 12, lineHeight: 1.75, color: '#93a3c2',
    }}>
      <div>
        <b style={{ color: '#cbd5e1', marginRight: 6 }}>适用域 · {v.label}</b>
        {app.summary}
        <div style={{ marginTop: 2, opacity: 0.8 }}>
          实测：{(app.pools || []).map(poolName).join('、') || '不限'}
          {app.window?.length === 2 ? ` · ${app.window[0]} ~ ${app.window[1]}` : ''}
          {app.uncertainty ? ` · 误差 ${app.uncertainty}` : ''}
        </div>
      </div>
    </div>
  )
}
