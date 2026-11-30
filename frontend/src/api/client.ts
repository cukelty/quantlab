/** 后端 API 封装。约定：所有请求走 /api（开发态由 vite 代理到 8000）。 */

const BASE = ''

async function req<T = any>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail || body.message || JSON.stringify(body)
    } catch {
      /* ignore */
    }
    throw new Error(`[${res.status}] ${detail}`)
  }
  return res.json()
}

const get = <T = any>(p: string) => req<T>(p)
const post = <T = any>(p: string, body?: any) => req<T>(p, { method: 'POST', body: JSON.stringify(body ?? {}) })
const put = <T = any>(p: string, body?: any) => req<T>(p, { method: 'PUT', body: JSON.stringify(body ?? {}) })
const del = <T = any>(p: string) => req<T>(p, { method: 'DELETE' })

export const api = {
  // 系统
  health: () => get('/api/system/health'),
  config: () => get('/api/system/config'),
  dashboard: () => get('/api/system/dashboard'),
  tasks: (limit = 30) => get(`/api/system/tasks?limit=${limit}`),
  task: (id: string) => get(`/api/system/tasks/${id}`),
  cancelTask: (id: string) => post(`/api/system/tasks/${id}/cancel`),

  // 行情
  providers: () => get('/api/market/providers'),
  marketOverview: () => get('/api/market/overview'),
  symbols: (universe = 'demo') => get(`/api/market/symbols?universe=${universe}`),
  bars: (symbol: string, start = '1990-01-01', end = '2099-12-31') =>
    get(`/api/market/bars?symbol=${symbol}&start=${start}&end=${end}`),
  updateData: (body: any) => post('/api/market/update', body),

  // 策略
  templates: () => get('/api/strategy/templates'),
  strategies: () => get('/api/strategy'),
  strategy: (id: string) => get(`/api/strategy/${id}`),
  createStrategy: (body: any) => post('/api/strategy', body),
  saveCode: (id: string, code: string, message = '') => put(`/api/strategy/${id}/code`, { code, message }),
  saveSchema: (id: string, schema: any) => put(`/api/strategy/${id}/schema`, { params_schema: schema }),
  saveInfo: (id: string, name: string, description: string) =>
    put(`/api/strategy/${id}/info`, { name, description }),
  versions: (id: string) => get(`/api/strategy/${id}/versions`),
  strategyFile: (id: string, commit: string) => get(`/api/strategy/${id}/file?commit=${commit}`),
  diff: (id: string) => get(`/api/strategy/${id}/diff`),

  // 回测
  runBacktest: (body: any) => post('/api/backtest/run', body),
  sweep: (body: any) => post('/api/backtest/sweep', body),
  runs: (limit = 50, strategyId?: string) =>
    get(`/api/backtest/runs?limit=${limit}${strategyId ? `&strategy_id=${strategyId}` : ''}`),
  run: (id: string) => get(`/api/backtest/runs/${id}`),
  deleteRun: (id: string) => del(`/api/backtest/runs/${id}`),

  // 因子
  factors: () => get('/api/factors'),
  analyzeFactor: (body: any) => post('/api/factors/analyze', body),

  // 方法论验证
  walkforward: (body: any) => post('/api/backtest/walkforward', body),
  costSensitivity: (id: string) => get(`/api/backtest/runs/${id}/cost-sensitivity`),
  capacity: (id: string) => get(`/api/backtest/runs/${id}/capacity`),

  // 纸面交易
  paperAccounts: () => get('/api/paper/accounts'),
  paperAccount: (id: string) => get(`/api/paper/accounts/${id}`),
  createPaperAccount: (body: any) => post('/api/paper/accounts', body),
  paperRebalance: (id: string) => post(`/api/paper/accounts/${id}/rebalance`),

  // 标的池 PIT
  universeCoverage: (name = 'demo') => get(`/api/universe/${name}/coverage`),
  universeAsof: (name = 'demo', date?: string) =>
    get(`/api/universe/${name}/asof${date ? `?date=${date}` : ''}`),
  markets: () => get('/api/market/markets'),
  pitCoverage: () => get('/api/market/pit/coverage'),

  // 实验
  compare: (ids: string[]) => get(`/api/experiment/compare?run_ids=${ids.join(',')}`),
  savedExperiments: () => get('/api/experiment/saved'),
  saveExperiment: (body: any) => post('/api/experiment/saved', body),
}

/** 轮询任务直到结束（返回最终任务对象）。 */
export async function waitTask(taskId: string, onTick?: (t: any) => void, interval = 900) {
  for (;;) {
    const t = await api.task(taskId)
    onTick?.(t)
    if (['success', 'failed', 'cancelled'].includes(t.status)) return t
    await new Promise((r) => setTimeout(r, interval))
  }
}

export function fmtPct(v?: number | null, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

export function fmtNum(v?: number | null, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  return v.toFixed(digits)
}

export function fmtMoney(v?: number | null) {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  if (Math.abs(v) >= 1e8) return `${(v / 1e8).toFixed(2)} 亿`
  if (Math.abs(v) >= 1e4) return `${(v / 1e4).toFixed(1)} 万`
  return v.toFixed(0)
}
