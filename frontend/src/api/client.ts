/** 后端 API 封装。约定：所有请求走 /api（开发态由 vite 代理到 8000）。 */

const BASE = ''
const TOKEN_KEY = 'ql_token'

export const auth = {
  token: () => localStorage.getItem(TOKEN_KEY) || '',
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
  /** 未登录时会话过期：统一在这里跳登录页，避免每个页面各写一遍 */
  onUnauthorized: () => {
    auth.clear()
    if (!location.pathname.startsWith('/login')) {
      location.href = `/login?from=${encodeURIComponent(location.pathname)}`
    }
  },
}

async function req<T = any>(path: string, init?: RequestInit): Promise<T> {
  const token = auth.token()
  const res = await fetch(BASE + path, {
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    ...init,
  })
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    auth.onUnauthorized()
  }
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
const patch = <T = any>(p: string, body?: any) => req<T>(p, { method: 'PATCH', body: JSON.stringify(body ?? {}) })

export const api = {
  // 账户
  authStatus: () => get('/api/auth/status'),
  me: () => get('/api/auth/me'),
  login: (username: string, password: string) => post('/api/auth/login', { username, password }),
  logout: () => post('/api/auth/logout'),
  users: () => get('/api/auth/users'),
  createUser: (body: any) => post('/api/auth/users', body),
  resetPassword: (uid: string, password: string) => post(`/api/auth/users/${uid}/password`, { password }),
  updateProfile: (display_name: string) => patch('/api/auth/me', { display_name }),
  changeMyPassword: (old_password: string, new_password: string) =>
    post('/api/auth/me/password', { old_password, new_password }),
  deleteUser: (uid: string) => del(`/api/auth/users/${uid}`),

  // 系统
  health: () => get('/api/system/health'),
  config: () => get('/api/system/config'),
  dashboard: () => get('/api/system/dashboard'),
  tasks: (limit = 30) => get(`/api/system/tasks?limit=${limit}`),
  task: (id: string) => get(`/api/system/tasks/${id}`),
  cancelTask: (id: string) => post(`/api/system/tasks/${id}/cancel`),
  purgeTasks: (status = 'failed,cancelled') => del(`/api/system/tasks?status=${encodeURIComponent(status)}`),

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
  runIndex: (body: any) => post('/api/backtest/run-index', body),
  sweep: (body: any) => post('/api/backtest/sweep', body),
  runs: (limit = 50, strategyId?: string,
         filter?: { era?: string; engine?: string; q?: string; tag?: string; favoriteOnly?: boolean }) => {
    const p = new URLSearchParams({ limit: String(limit) })
    if (strategyId) p.set('strategy_id', strategyId)
    if (filter?.era) p.set('era', filter.era)
    if (filter?.engine) p.set('engine', filter.engine)
    if (filter?.q) p.set('q', filter.q)
    if (filter?.tag) p.set('tag', filter.tag)
    if (filter?.favoriteOnly) p.set('favorite_only', 'true')
    return get(`/api/backtest/runs?${p.toString()}`)
  },
  runMeta: (id: string, body: { favorite?: boolean; tags?: string[] }) =>
    patch(`/api/backtest/runs/${id}/meta`, body),
  findings: () => get('/api/system/findings'),
  createFinding: (body: any) => post('/api/system/findings', body),
  updateFinding: (id: string, body: any) => put(`/api/system/findings/${id}`, body),
  deleteFinding: (id: string) => del(`/api/system/findings/${id}`),
  exportFindings: () => post('/api/system/findings/export'),
  guide: () => get('/api/system/guide'),
  run: (id: string) => get(`/api/backtest/runs/${id}`),
  forkStrategy: (sid: string, newId: string) => post(`/api/strategy/${sid}/fork`, { new_id: newId }),
  deleteRun: (id: string) => del(`/api/backtest/runs/${id}`),
  shares: (id: string) => get(`/api/backtest/runs/${id}/shares`),
  createShare: (id: string, ttl = 7) => post(`/api/backtest/runs/${id}/share?ttl_days=${ttl}`),
  revokeShare: (token: string) => del(`/api/backtest/share/${token}`),

  // 因子
  factors: () => get('/api/factors'),
  analyzeFactor: (body: any) => post('/api/factors/analyze', body),

  // 方法论验证
  walkforward: (body: any) => post('/api/backtest/walkforward', body),
  costSensitivity: (id: string) => get(`/api/backtest/runs/${id}/cost-sensitivity`),
  capacity: (id: string) => get(`/api/backtest/runs/${id}/capacity`),

  // 标的域 / 定时任务 / 分享
  symbolsStats: () => get('/api/market/symbols/stats'),
  syncSymbols: () => post('/api/market/symbols/sync'),
  snapshotUniverse: (indexCode = '000300') => post(`/api/market/universe/snapshot?index_code=${indexCode}`),
  indexList: () => get('/api/market/index/list'),
  syncIndex: (code = '000300') => post(`/api/market/index/sync?code=${code}`),
  syncIndexMany: (codes: string[]) =>
    post(`/api/market/index/sync-many?codes=${encodeURIComponent(codes.join(','))}`),
  fundStatus: () => get('/api/market/fundamentals/status'),
  syncFund: (y0 = 2019, y1?: number) => post(`/api/market/fundamentals/sync?start_year=${y0}${y1 ? `&end_year=${y1}` : ''}`),
  jobs: () => get('/api/system/jobs'),
  runJob: () => post('/api/system/jobs/run'),
  startJob: () => post('/api/system/jobs/run?background=true'),
  auditSummary: () => get('/api/market/audit/summary'),
  auditRun: (symbols?: string) => post(`/api/market/audit/run${symbols ? `?symbols=${symbols}` : ''}`),

  // 纸面交易
  paperAccounts: () => get('/api/paper/accounts'),
  paperAccount: (id: string) => get(`/api/paper/accounts/${id}`),
  createPaperAccount: (body: any) => post('/api/paper/accounts', body),
  paperRebalance: (id: string) => post(`/api/paper/accounts/${id}/rebalance`),

  // 实盘 P0：只生成清单，不碰券商
  livePreview: (account_id: string, persist = false) => post('/api/live/preview', { account_id, persist }),
  liveOrders: (account_id: string, status?: string) =>
    get(`/api/live/orders?account_id=${encodeURIComponent(account_id)}${status ? `&status=${status}` : ''}`),
  liveFill: (id: string, body: { shares: number; price: number }) =>
    post(`/api/live/orders/${encodeURIComponent(id)}/fill`, body),
  liveCancel: (id: string) => post(`/api/live/orders/${encodeURIComponent(id)}/cancel`, {}),
  liveExport: (account_id: string) => get(`/api/live/orders/${encodeURIComponent(account_id)}/export`),
  liveAudit: (limit = 100, action?: string) =>
    get(`/api/live/audit?limit=${limit}${action ? `&action=${action}` : ''}`),
  liveAuditVerify: () => get('/api/live/audit/verify'),
  liveLimits: () => get('/api/live/limits'),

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
