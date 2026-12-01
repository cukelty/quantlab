/**
 * 结论墙的展示元数据与类型。
 *
 * 数据本身不在这里了：挪到后端 `data/meta/findings.json`，页面可直接增删改
 * （`GET/POST/PUT/DELETE /api/system/findings`）。写死在前端的话，改一条结论
 * 就得重新构建一次，这和研究笔记的使用方式冲突。
 *
 * 维护规则不变：一条结论必须有可复核的数字（t 值 / ρ / 年化）和文档出处，
 * 后端会校验 evidence / doc 非空。
 */

export type Verdict = 'yes' | 'no' | 'open'

export type Finding = {
  id: string
  claim: string
  verdict: Verdict
  evidence: string
  doc: string
  repro?: string | null
}

export const VERDICT_META: Record<Verdict, { label: string; color: string; sign: string }> = {
  yes: { label: '成立', color: '#22c55e', sign: '✓' },
  no: { label: '证伪', color: '#ef4444', sign: '✕' },
  open: { label: '待定', color: '#f59e0b', sign: '?' },
}
