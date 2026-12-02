import { useMemo } from 'react'

/**
 * 首屏结论卡：把"这个结果最容易被误读的地方"直接摆在最上面。
 *
 * 不是手写文案——所有数字都从 timeline / yearly 现算，任何一次回测都适用：
 * 1. 收益是不是靠某一年（剔除最好的一年，年化还剩多少）
 * 2. 钱有没有在市场里（多少交易日真的持仓、最长空仓多久）
 *
 * 这两条是"年化 28%"最容易骗人的地方，之前要翻到分年度图和热力图才能看出来。
 */
export default function VerdictCard({ res, metrics }: { res: any; metrics: any }) {
  const v = useMemo(() => {
    const tl: any[] = res?.timeline || []
    if (!tl.length) return null

    const years: any[] = (res?.yearly || []).filter((y: any) => typeof y.ret === 'number')
    const total = Number(metrics?.total_return ?? 0)
    const days = tl.length

    // 年数从 metrics 自己的年化反推，而不是自己按 244 天除。
    // 自己算会得到 28.80%，指标卡上是 28.57%，同一页两个数打架。
    const annTotal = Number(metrics?.annual_return ?? 0)
    const yearsSpan = total > -1 && annTotal > -0.999 && total > -1
      ? Math.log(1 + total) / Math.log(1 + annTotal)
      : days / 244

    // 剔除最好的一年：把那一年的收益置 0，其余不变，再按原跨度年化。
    // 不用"删掉那一年再缩短时间"——那等于假装那一年不存在，会高估。
    let best: any = null
    for (const y of years) if (!best || y.ret > best.ret) best = y
    const exBest = best && best.ret > -1 ? (1 + total) / (1 + best.ret) - 1 : total
    const annExBest = yearsSpan > 0 ? Math.pow(1 + exBest, 1 / yearsSpan) - 1 : 0

    // 仓位：现金等于权益就是空仓。用 cash/equity 判断，比 positions>0 稳
    // （期末持仓为 0 但当天有成交的情况不会误判）。
    let invested = 0
    let flat = 0
    let longestFlat = 0
    for (const d of tl) {
      const eq = Number(d.equity) || 0
      const cash = Number(d.cash) || 0
      const inMarket = eq > 0 && cash / eq < 0.98
      if (inMarket) { invested++; flat = 0 } else { flat++; if (flat > longestFlat) longestFlat = flat }
    }

    return {
      best: best ? { year: best.year, ret: best.ret } : null,
      total,
      exBest,
      annTotal,
      annExBest,
      investedPct: invested / days,
      longestFlat,
      days,
    }
  }, [res, metrics])

  if (!v) return null

  const concentration = v.best && v.best.ret > 0.3 && v.annTotal - v.annExBest > 0.03
  const flatHeavy = v.investedPct < 0.6

  const pct = (x: number) => `${(x * 100).toFixed(2)}%`

  return (
    <div style={{
      margin: '0 0 12px', padding: '12px 16px', borderRadius: 8,
      background: 'linear-gradient(180deg, rgba(37,99,235,0.10), rgba(37,99,235,0.03))',
      border: '1px solid rgba(59,130,246,0.28)', fontSize: 12.5, lineHeight: 1.9,
    }}>
      <div style={{ color: '#93a3c2', fontSize: 11, letterSpacing: 0.4, marginBottom: 4 }}>
        先看这三行，再看下面的图
      </div>

      <div style={{ color: '#dbeafe' }}>
        <b style={{ color: '#60a5fa' }}>收益</b>
        {' '}年化 {pct(v.annTotal)}，累计 {pct(v.total)}。
        {concentration ? (
          <span style={{ color: '#fbbf24' }}>
            {' '}但 <b>{v.best!.year} 一年就贡献 {pct(v.best!.ret)}</b>，
            剔除后年化只剩 <b>{pct(v.annExBest)}</b>——这个结果不能当成"每年都能赚这么多"。
          </span>
        ) : (
          <span style={{ color: '#86efac' }}> 没有单一年份贡献超过三成，收益分布相对均匀。</span>
        )}
      </div>

      <div style={{ color: '#dbeafe' }}>
        <b style={{ color: '#60a5fa' }}>仓位</b>
        {' '}只有 <b>{pct(v.investedPct)}</b> 的交易日真的持有股票，最长连续空仓 <b>{v.longestFlat}</b> 个交易日。
        {flatHeavy ? (
          <span style={{ color: '#fbbf24' }}>
            {' '}空仓期间收益按 0 计（没有货币基金利息），所以"低回撤"里有一部分是"没在场"。
          </span>
        ) : (
          <span style={{ color: '#8fa3c4' }}> 基本全程在场。</span>
        )}
      </div>

      {v.best && concentration && (
        <div style={{ marginTop: 4, color: '#7c8aa5', fontSize: 11.5 }}>
          注意：剔除口径是"把 {v.best.year} 年收益置 0、其余不变"，
          不是删掉那一年再缩短时间（那样会高估）。
        </div>
      )}
    </div>
  )
}
