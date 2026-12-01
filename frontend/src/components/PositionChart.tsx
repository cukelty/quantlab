import { useMemo } from 'react'
import Chart from './Chart'

/**
 * 仓位曲线。
 *
 * 择时/状态切换策略最重要的信息是"什么时候不在场"，但之前整页看不到：
 * 净值图看不出（空仓时净值是平的），持仓表只有期末那一天。
 * 2022 年热力图一整行 0.0，读者会以为是数据缺失，其实是空仓。
 *
 * 用 cash/equity 反推仓位，不依赖引擎额外记录——timeline 每天都有这两个数。
 */
export default function PositionChart({ timeline }: { timeline: any[] }) {
  const { option, avg, flatDays, maxFlat } = useMemo(() => {
    const dates: string[] = []
    const pos: number[] = []
    let sum = 0
    let flat = 0
    let run = 0
    let maxRun = 0

    for (const d of timeline || []) {
      const eq = Number(d.equity) || 0
      const cash = Number(d.cash) || 0
      const p = eq > 0 ? Math.min(1, Math.max(0, 1 - cash / eq)) : 0
      dates.push(d.date)
      pos.push(Number(p.toFixed(4)))
      sum += p
      if (p < 0.02) {
        flat++
        run++
        if (run > maxRun) maxRun = run
      } else {
        run = 0
      }
    }

    return {
      avg: pos.length ? sum / pos.length : 0,
      flatDays: flat,
      maxFlat: maxRun,
      option: {
        backgroundColor: 'transparent',
        grid: { left: 52, right: 18, top: 18, bottom: 30 },
        tooltip: {
          trigger: 'axis',
          formatter: (ps: any[]) => {
            const p = ps?.[0]
            return `${p?.axisValue}<br/>仓位 ${(Number(p?.value) * 100).toFixed(1)}%`
          },
        },
        xAxis: {
          type: 'category', data: dates, boundaryGap: false,
          axisLabel: { color: '#64748b', fontSize: 10 },
          axisLine: { lineStyle: { color: '#1e2a44' } },
        },
        yAxis: {
          type: 'value', min: 0, max: 1,
          axisLabel: { color: '#64748b', fontSize: 10, formatter: (v: number) => `${Math.round(v * 100)}%` },
          splitLine: { lineStyle: { color: '#131d33' } },
        },
        series: [{
          name: '仓位', type: 'line', data: pos, showSymbol: false,
          lineStyle: { width: 1, color: '#3b82f6' },
          areaStyle: { color: 'rgba(59,130,246,0.22)' },
          itemStyle: { color: '#3b82f6' },
        }],
      },
    }
  }, [timeline])

  if (!timeline?.length) return null

  return (
    <div>
      <Chart option={option} height={170} />
      <div style={{ color: '#64748b', fontSize: 12, marginTop: 4 }}>
        平均仓位 <b style={{ color: '#93c5fd' }}>{(avg * 100).toFixed(1)}%</b>
        ，空仓 <b style={{ color: '#93c5fd' }}>{flatDays}</b> 个交易日
        （最长连续 <b style={{ color: '#93c5fd' }}>{maxFlat}</b> 天）
        。仓位 = 1 − 现金 / 总权益；空仓期收益按 0 计，没有货币基金利息。
      </div>
    </div>
  )
}
