import { Card, Statistic } from 'antd'
import type { ReactNode } from 'react'

export default function StatCard({
  title, value, suffix, prefix, precision, color, hint, icon,
}: {
  title: string
  value: ReactNode
  suffix?: string
  prefix?: ReactNode
  precision?: number
  color?: string
  hint?: string
  icon?: ReactNode
}) {
  return (
    <Card className="stat-card" styles={{ body: { padding: '18px 20px' } }}>
      <div className="stat-head">
        <span>{title}</span>
        {icon}
      </div>
      <div className="stat-value" style={{ color }}>
        <Statistic
          value={value as any}
          precision={precision}
          suffix={suffix}
          prefix={prefix}
          valueStyle={{ color: color || 'inherit', fontSize: 26, fontWeight: 600 }}
        />
      </div>
      {hint && <div className="stat-hint">{hint}</div>}
    </Card>
  )
}
