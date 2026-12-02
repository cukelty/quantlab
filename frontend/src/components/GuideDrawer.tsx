import { BookOutlined } from '@ant-design/icons'
import { Drawer, Empty, Input, Spin } from 'antd'
import { useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api } from '../api/client'

/** 从 Markdown 抽 h2 做目录，跳过代码块里的伪标题。 */
function extractToc(md: string): string[] {
  const out: string[] = []
  let inCode = false
  for (const line of md.split('\n')) {
    if (line.trimStart().startsWith('```')) { inCode = !inCode; continue }
    if (!inCode && line.startsWith('## ')) out.push(line.slice(3).trim())
  }
  return out
}

const CSS = `
.guide-body { color: #c8d4ea; font-size: 13.5px; line-height: 1.85; }
.guide-body h1 { color: #f1f5f9; font-size: 22px; margin: 0 0 14px; }
.guide-body h2 { color: #e2e8f0; font-size: 17px; margin: 30px 0 10px; padding-bottom: 6px;
  border-bottom: 1px solid #1e293b; scroll-margin-top: 8px; }
.guide-body h3 { color: #dbe4f5; font-size: 14.5px; margin: 20px 0 8px; }
.guide-body p { margin: 8px 0; }
.guide-body ul, .guide-body ol { margin: 8px 0; padding-left: 22px; }
.guide-body li { margin: 3px 0; }
.guide-body a { color: #60a5fa; }
.guide-body code { background: rgba(99,132,190,0.16); padding: 1px 5px; border-radius: 3px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: #a9c2e8; }
.guide-body pre { background: #0b1424; border: 1px solid #1a2740; border-radius: 6px;
  padding: 10px 12px; overflow: auto; }
.guide-body pre code { background: none; padding: 0; color: #b6c8e4; font-size: 12px; }
.guide-body table { border-collapse: collapse; margin: 10px 0; font-size: 12.5px; display: block;
  overflow: auto; max-width: 100%; }
.guide-body th, .guide-body td { border: 1px solid #1e293b; padding: 5px 9px; text-align: left; }
.guide-body th { background: #101c30; color: #dbe4f5; font-weight: 600; }
.guide-body blockquote { margin: 10px 0; padding: 6px 12px; border-left: 3px solid #2b3f60;
  color: #93a3c2; background: rgba(30,45,70,0.35); }
.guide-body hr { border: none; border-top: 1px solid #1e293b; margin: 22px 0; }
.guide-body strong { color: #f1f5f9; }
`

/**
 * 使用手册：直接渲染 docs/25-user-guide.md。
 *
 * 不做成独立页面也不复制一份内容——手册只有一份，改 docs 里那个文件就生效，
 * 页面只是把它显示出来。目录按 h2 抽，点一下滚过去。
 */
export default function GuideDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [md, setMd] = useState('')
  const [meta, setMeta] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [kw, setKw] = useState('')
  const bodyRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open || md) return
    setLoading(true)
    api.guide()
      .then((d: any) => { setMd(d.markdown || ''); setMeta(d) })
      .catch(() => setMd(''))
      .finally(() => setLoading(false))
  }, [open, md])

  const toc = useMemo(() => extractToc(md).map((t, i) => ({ t, i })), [md])
  const shownToc = useMemo(
    () => (kw.trim() ? toc.filter((x) => x.t.includes(kw.trim())) : toc),
    [toc, kw],
  )

  const jump = (i: number) => {
    const nodes = bodyRef.current?.querySelectorAll('h2')
    nodes?.[i]?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={980}
      title={<span><BookOutlined /> 使用手册
        {meta && <span style={{ color: '#64748b', fontSize: 12, marginLeft: 10, fontWeight: 400 }}>
          {meta.lines} 行 · 更新于 {String(meta.updated_at).replace('T', ' ')}
        </span>}
      </span>}
      styles={{ body: { padding: '14px 18px' } }}
    >
      <style>{CSS}</style>
      <Spin spinning={loading}>
        {!md && !loading && <Empty description="手册读取失败" />}
        <div style={{ display: 'flex', gap: 22, alignItems: 'flex-start' }}>
          <div style={{ flex: '0 0 190px', position: 'sticky', top: 0 }}>
            <Input size="small" allowClear placeholder="过滤章节" value={kw}
              onChange={(e) => setKw(e.target.value)} style={{ marginBottom: 8 }} />
            <div style={{ maxHeight: '74vh', overflow: 'auto', fontSize: 12.5 }}>
              {shownToc.map(({ t, i }) => (
                <div key={i} onClick={() => jump(i)} title={t}
                  style={{ padding: '3px 6px', borderRadius: 4, cursor: 'pointer', color: '#93a3c2',
                    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
                  onMouseEnter={(e) => { e.currentTarget.style.background = 'rgba(59,130,246,0.12)'; e.currentTarget.style.color = '#bfdbfe' }}
                  onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.color = '#93a3c2' }}>
                  {t}
                </div>
              ))}
            </div>
          </div>
          <div ref={bodyRef} className="guide-body" style={{ flex: 1, minWidth: 0 }}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{md}</ReactMarkdown>
          </div>
        </div>
      </Spin>
    </Drawer>
  )
}
