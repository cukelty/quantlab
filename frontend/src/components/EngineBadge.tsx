import { Tag, Tooltip } from 'antd'

/**
 * 近似撮合引擎徽标。
 * 详情页标记在 result 里；列表行可能平铺在顶层，两处都读一遍。
 * engine_approximate === true 表示向量近似引擎：未模拟涨跌停/整手/停牌/量能，
 * 只能用来筛苗子，不能作为策略有效性结论。
 */
interface RunLike {
  engine_approximate?: boolean
  engine_note?: string
  result?: { engine_approximate?: boolean; engine_note?: string } | null
}

export function engineApprox(run: RunLike): boolean {
  return !!(run?.engine_approximate ?? run?.result?.engine_approximate)
}

export function engineNote(run: RunLike): string | undefined {
  return run?.engine_note ?? run?.result?.engine_note
}

export default function EngineApproxTag({ run }: { run: RunLike }) {
  if (!engineApprox(run)) return null
  const note = engineNote(run)
  return (
    <Tooltip title={note}>
      <Tag color="red" style={{ margin: 0, fontSize: 11 }}>近似撮合 · 不可用于结论</Tag>
    </Tooltip>
  )
}
