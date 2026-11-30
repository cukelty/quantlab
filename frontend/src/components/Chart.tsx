import * as echarts from 'echarts'
import { useEffect, useRef } from 'react'

type Props = {
  option: any
  height?: number | string
  onReady?: (chart: echarts.ECharts) => void
}

/** 极简 ECharts 容器：负责初始化、resize、销毁。 */
export default function Chart({ option, height = 320, onReady }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)

  useEffect(() => {
    if (!ref.current) return
    const chart = echarts.init(ref.current, 'dark', { renderer: 'canvas' })
    chartRef.current = chart
    onReady?.(chart)
    const ro = new ResizeObserver(() => chart.resize())
    ro.observe(ref.current)
    return () => {
      ro.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [])

  useEffect(() => {
    chartRef.current?.setOption(option, true)
  }, [option])

  return <div ref={ref} style={{ width: '100%', height }} />
}
