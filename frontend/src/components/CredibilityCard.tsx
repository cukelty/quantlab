import { useState } from 'react'

/**
 * 可信度卡片。
 *
 * 之前 11 条检查平铺，红的黄的绿的一起排，人只能读出"B"这一个字母，
 * 读不出"哪条是真问题、改哪条能升级"。这里按"硬伤 / 打折 / 通过"三组折叠：
 * 硬伤必须展开（不修就别用这个结论），通过项默认收起（不看也行）。
 */
export default function CredibilityCard({ cr }: { cr: any }) {
  const [showPassed, setShowPassed] = useState(false)
  if (!cr) return null

  const checks: any[] = cr.checks || []
  const hard = checks.filter((c) => !c.ok && c.level === 'high')
  const soft = checks.filter((c) => !c.ok && c.level !== 'high')
  const info = checks.filter((c) => c.ok && c.info)
  const passed = checks.filter((c) => c.ok && !c.info)

  const tone = cr.grade === 'A' ? '#22c55e' : cr.grade === 'B' ? '#f59e0b' : '#ef4444'
  const bg = cr.grade === 'A' ? 'rgba(34,197,94,0.10)'
    : cr.grade === 'B' ? 'rgba(245,158,11,0.10)' : 'rgba(239,68,68,0.10)'

  const row = (c: any, i: number) => (
    <div key={i} style={{ display: 'flex', gap: 7, alignItems: 'flex-start', lineHeight: 1.65 }}>
      <span style={{
        color: c.ok ? '#22c55e' : (c.level === 'high' ? '#f87171' : '#f59e0b'),
        flex: '0 0 auto', fontWeight: 600,
      }}>{c.ok ? '✓' : '✗'}</span>
      <span style={{ color: c.ok ? '#8fa3c4' : (c.level === 'high' ? '#fecaca' : '#fde68a') }}>
        {c.text}
      </span>
    </div>
  )

  return (
    <div style={{
      margin: '0 0 12px', padding: '10px 14px', borderRadius: 6,
      background: bg, border: `1px solid ${tone}55`, fontSize: 12,
    }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
        <b style={{ fontSize: 13, color: tone }}>可信度 {cr.grade}</b>
        <span style={{ color: '#93a3c2' }}>{cr.headline}</span>
        <span style={{ marginLeft: 'auto', color: '#5d6c8a', fontSize: 11.5 }}>
          {hard.length ? `${hard.length} 项硬伤` : ''}
          {hard.length && soft.length ? ' · ' : ''}
          {soft.length ? `${soft.length} 项打折` : ''}
          {(hard.length || soft.length) && passed.length ? ' · ' : ''}
          {passed.length ? `${passed.length} 项通过` : ''}
        </span>
      </div>

      {hard.length > 0 && (
        <div style={{ marginTop: 7 }}>
          <div style={{ color: '#f87171', fontSize: 11, marginBottom: 2, letterSpacing: 0.3 }}>
            必须先解决
          </div>
          {hard.map(row)}
        </div>
      )}

      {soft.length > 0 && (
        <div style={{ marginTop: 7 }}>
          <div style={{ color: '#f59e0b', fontSize: 11, marginBottom: 2, letterSpacing: 0.3 }}>
            知道就行，改不动就接受
          </div>
          {soft.map(row)}
        </div>
      )}

      {info.length > 0 && (
        <div style={{ marginTop: 7, color: '#7c8aa5' }}>
          {info.map((c, i) => <div key={i}>· {c.text}</div>)}
        </div>
      )}

      {passed.length > 0 && (
        <div style={{ marginTop: 8 }}>
          <span
            onClick={() => setShowPassed(!showPassed)}
            style={{ color: '#5d8fd6', cursor: 'pointer', userSelect: 'none' }}
          >
            {showPassed ? '▾' : '▸'} {passed.length} 项已通过
          </span>
          {showPassed && <div style={{ marginTop: 4 }}>{passed.map(row)}</div>}
        </div>
      )}

      {hard.length === 0 && soft.length === 0 && (
        <div style={{ marginTop: 6, color: '#86efac' }}>
          所有检查项通过，这个结论可以拿去决策。
        </div>
      )}
    </div>
  )
}
