import { Card, Col, Row, Tag, Tooltip } from 'antd'
import { FINDINGS, VERDICT_META, type Verdict } from '../data/findings'

/**
 * 结论墙：这个项目"试过什么、结论是什么"的唯一入口。
 *
 * 排序刻意是 证伪 → 成立 → 待定：先看失败清单，才知道别重复做什么。
 */
export default function Findings() {
  const groups: Verdict[] = ['no', 'yes', 'open']
  const count = (v: Verdict) => FINDINGS.filter((f) => f.verdict === v).length

  return (
    <div>
      <div style={{ marginBottom: 16, color: '#93a3c2', fontSize: 13, lineHeight: 1.8 }}>
        每一条都带可复核的数字和文档出处。<b style={{ color: '#e2e8f0' }}>先看「证伪」</b>——
        已经证明不成立的东西，不要再试第二遍。
        <div style={{ color: '#5d6c8a', fontSize: 12, marginTop: 4 }}>
          维护规则见 <code style={{ color: '#7c8aa5' }}>frontend/src/data/findings.ts</code> 顶部注释：
          一条结论必须有 t 值 / ρ / 年化，以及能重跑的命令。
        </div>
      </div>

      <Row gutter={12} style={{ marginBottom: 16 }}>
        {groups.map((v) => (
          <Col span={8} key={v}>
            <Card className="panel" size="small">
              <div style={{ color: VERDICT_META[v].color, fontSize: 24, fontWeight: 600 }}>
                {count(v)}
              </div>
              <div style={{ color: '#93a3c2', fontSize: 12 }}>
                {VERDICT_META[v].label}的假设
              </div>
            </Card>
          </Col>
        ))}
      </Row>

      {groups.map((v) => {
        const meta = VERDICT_META[v]
        const items = FINDINGS.filter((f) => f.verdict === v)
        if (!items.length) return null
        return (
          <Card
            key={v}
            className="panel"
            title={<span style={{ color: meta.color }}>{meta.sign} {meta.label}（{items.length}）</span>}
            style={{ marginBottom: 16 }}
          >
            {items.map((f, i) => (
              <div
                key={i}
                style={{
                  padding: '10px 0',
                  borderTop: i ? '1px solid #131d33' : 'none',
                  display: 'flex', gap: 12, alignItems: 'flex-start',
                }}
              >
                <span style={{
                  flex: '0 0 auto', width: 20, height: 20, borderRadius: 4,
                  background: `${meta.color}22`, color: meta.color,
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontSize: 12, fontWeight: 700, marginTop: 2,
                }}>
                  {meta.sign}
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ color: '#e2e8f0', fontSize: 13.5, marginBottom: 3 }}>
                    {f.claim}
                  </div>
                  <div style={{ color: '#93a3c2', fontSize: 12.5, lineHeight: 1.75 }}>
                    {f.evidence}
                  </div>
                  <div style={{ marginTop: 4, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                    <Tag style={{ margin: 0, fontSize: 11, background: 'rgba(59,130,246,0.10)', border: '1px solid rgba(59,130,246,0.3)', color: '#93c5fd' }}>
                      {f.doc}
                    </Tag>
                    {f.repro && (
                      <Tooltip title="在 backend 目录下执行">
                        <span style={{ color: '#5d6c8a', fontSize: 11.5, fontFamily: 'ui-monospace, monospace' }}>
                          {f.repro}
                        </span>
                      </Tooltip>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </Card>
        )
      })}
    </div>
  )
}
