/**
 * 研究结论墙。
 *
 * 这个项目最值钱的资产不是代码，是"试过、发现不行"的清单：
 * 15 个信号在无条件横截面上没有一个按常规方向有效。
 * 这些结论散在 docs/16–26 里，每次要重新翻，翻完还会忘。
 *
 * 维护规则：
 * - 一条结论必须有可复核的数字（t 值 / ρ / 年化）和文档出处
 * - 只写"已验证成什么样"，不写"将来可能怎样"
 * - 新增一条就要能回答"重跑哪条命令能复现"
 */

export type Verdict = 'yes' | 'no' | 'open'

export type Finding = {
  claim: string
  verdict: Verdict
  evidence: string
  doc: string
  repro?: string
}

export const FINDINGS: Finding[] = [
  // ---------- 成立 ----------
  {
    claim: '20 日动量存在状态依赖：涨势里有效，跌势里反向',
    verdict: 'yes',
    evidence: '沪深300 在 MA200 上方：ρ=+0.90、多空 +18.74%/年、t=+5.04；下方：ρ=−1.00、−29.99%/年、t=−9.30。换 120/250 日均线结论不变。',
    doc: 'docs/24',
    repro: 'scripts/state_split.py --ma 200',
  },
  {
    claim: '3% 切换缓冲能把状态择时从"被交易成本吃掉"救回来',
    verdict: 'yes',
    evidence: '无缓冲年化 7.04%、年换手 8.19、费用 8.7 万；加 3% 缓冲后 28.57%、换手 1.43、费用 2.7 万。差 21.5pp，机制是少交易而不是信号变准。',
    doc: 'docs/26',
    repro: 'state_switch_mom，buffer=0 vs 0.03',
  },
  {
    claim: '趋势择时降低回撤，但不增加收益',
    verdict: 'yes',
    evidence: '纯择时（上行持有全池等权、下行空仓）年化 4.99%、超额 0.79%，和买入持有指数 4.21% 差不多；但回撤从 −45.6% 压到 −12.5%。',
    doc: 'docs/26',
  },
  {
    claim: '同池等权是比"市值加权指数"更干净的对照基准',
    verdict: 'yes',
    evidence: 'hs300 池内等权买入本身比全市场等权每年多赚 5.59%，这部分是池子效应不是选股能力。对指数的"超额 24.37%"里很大一块是等权 vs 市值加权。',
    doc: 'docs/16',
  },
  {
    claim: 'ROE 反向不是数据滞后造成的，是市场事实',
    verdict: 'yes',
    evidence: '用公告日版本重跑，roe_ttm 的 t 从 −8.08 变 −8.56（几乎一致）；而 PB 的 ρ 从 −0.90 变 +0.30（散掉），说明时点错配真正毁掉的是 PB。',
    doc: 'docs/22',
  },

  // ---------- 证伪 ----------
  {
    claim: '20 日动量在全样本横截面上有预测力',
    verdict: 'no',
    evidence: 'ρ=0.00、多空不显著。原因是上行 +18.74% 与下行 −29.99% 互相抵消——"无效"是状态混合的假象。',
    doc: 'docs/19 / docs/24',
  },
  {
    claim: '低波动组合跑赢高波动',
    verdict: 'no',
    evidence: '强分离但方向反了：波动最低组比最高组每年少赚 13.25%，t=−3.80。',
    doc: 'docs/19',
  },
  {
    claim: '高 ROE 组合跑赢',
    verdict: 'no',
    evidence: '多空 t=−7.66、最高组超额 −7.14%（t=−8.08）。且上行/下行两种状态都是负的，不存在"某种行情下有效"。',
    doc: 'docs/22 / docs/24',
  },
  {
    claim: '高毛利、高成长、现金流质量有效',
    verdict: 'no',
    evidence: 'gross_margin ρ=−0.30；g_ttm ρ=−0.70、t=−5.08；ocf_to_profit ρ=+0.10。7 个财务因子 0 个正向。',
    doc: 'docs/22',
  },
  {
    claim: '买便宜股（低 PB）能跑赢',
    verdict: 'no',
    evidence: '方向是对的（ρ=−0.90，便宜的好），但多空 t 只有 1.34，不显著；换成公告日口径后 ρ 直接散到 +0.30。',
    doc: 'docs/22',
  },
  {
    claim: '多因子打分（动量+波动+换手）有效',
    verdict: 'no',
    evidence: 'ρ=−0.80、t=−3.15，整体反向。加权合成没有把三个因子的方向问题修好。',
    doc: 'docs/19',
  },
  {
    claim: 'RSI 超卖反转有效',
    verdict: 'no',
    evidence: 'ρ=−0.30，五分组不单调。',
    doc: 'docs/19',
  },
  {
    claim: '策略超额来自小市值暴露',
    verdict: 'no',
    evidence: 'β_smb=−0.06、多空 t=−0.32；top10 持仓市值中位 373 亿 vs 全样本 347 亿——反而更大。小市值解释不了。',
    doc: 'docs/18',
  },
  {
    claim: 'mom_20d 的样本内表现能在样本外延续',
    verdict: 'no',
    evidence: 'walk-forward 样本外夏普为负，保留率 −0.43。',
    doc: 'docs/17',
  },
  {
    claim: '把这套逻辑放进更多参数里扫，能找到稳定最优',
    verdict: 'no',
    evidence: '库里 28 组参数，相对 α 达到 |t|≥2 的 0 组；超额极差 24.9pp；显著性还取决于截止日期（2025-12 时 t=0.79，延到 2026-11 变 t=2.21）。',
    doc: 'docs/17',
  },

  // ---------- 待定 ----------
  {
    claim: '状态切换策略的 α（37%/年，t=3.53）是真实 alpha',
    verdict: 'open',
    evidence: '四因子只解释了 39% 的波动，策略一半时间空仓、β 是时变的；它的两个组成部分单独看 t 只有 0.89 和 1.55。更像"模型不适用"，不是"发现 alpha"。',
    doc: 'docs/26',
  },
  {
    claim: '高波动状态里动量仍然有效',
    verdict: 'open',
    evidence: '预注册的高波动格子只有 16 个月，样本不足，无法判定。放宽分位阈值属于改规则，需要重新预注册。',
    doc: 'docs/23',
  },
  {
    claim: '2025 年 +101% 来自策略能力而非单边行情',
    verdict: 'open',
    evidence: '剔除 2025 后年化从 28.6% 降到 17.8%；样本外四折夏普 0.00 / −0.63 / 1.18 / 3.82，两折不赚钱。收益的时间分布不支持外推。',
    doc: 'docs/26',
  },
]

export const VERDICT_META: Record<Verdict, { label: string; color: string; sign: string }> = {
  yes: { label: '成立', color: '#22c55e', sign: '✓' },
  no: { label: '证伪', color: '#ef4444', sign: '✕' },
  open: { label: '待定', color: '#f59e0b', sign: '?' },
}
