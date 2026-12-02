/** 后端 API 封装。约定：所有请求走 /api（开发态由 vite 代理到 8000）。 */

const BASE = ''

/**
 * 会话走 HttpOnly cookie，前端不保存 token，也就没有"XSS 偷 localStorage"这条路。
 * 401 时统一跳登录页，避免每个页面各写一遍。
 */
let redirecting = false

export const auth = {
  clear: () => {},
  onUnauthorized: () => {
    // 并发请求同时 401 时只跳转一次：多次 location.href 会往历史栈里塞多条记录，
    // 回退键按几次都回不到原页面。
    if (redirecting) return
    if (location.pathname.startsWith('/login')) return
    redirecting = true
    location.href = `/login?from=${encodeURIComponent(location.pathname)}`
  },
}

interface ReqInit {
  method?: string
  body?: unknown
  signal?: AbortSignal
  headers?: Record<string, string>
}

async function req<T = any>(path: string, init?: ReqInit): Promise<T> {
  const res = await fetch(BASE + path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    method: init?.method,
    body: init?.body === undefined ? undefined : JSON.stringify(init.body),
    signal: init?.signal,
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

const get = <T = any>(p: string, signal?: AbortSignal) => req<T>(p, { signal })
const post = <T = any>(p: string, body?: unknown, signal?: AbortSignal) =>
  req<T>(p, { method: 'POST', body, signal })
const put = <T = any>(p: string, body?: unknown, signal?: AbortSignal) =>
  req<T>(p, { method: 'PUT', body, signal })
const del = <T = any>(p: string, signal?: AbortSignal) => req<T>(p, { method: 'DELETE', signal })
const patch = <T = any>(p: string, body?: unknown, signal?: AbortSignal) =>
  req<T>(p, { method: 'PATCH', body, signal })

/** 判断错误是不是主动取消（AbortController / signal）导致的，调用方据此静默收尾。 */
export function isAbortError(e: unknown): boolean {
  return e instanceof DOMException && e.name === 'AbortError'
}

export const api = {
  // 账户
  authStatus: () => get('/api/auth/status'),
  me: (signal?: AbortSignal) => get('/api/auth/me', signal),
  login: (username: string, password: string) => post('/api/auth/login', { username, password }),
  logout: () => post('/api/auth/logout'),
  users: (signal?: AbortSignal) => get('/api/auth/users', signal),
  createUser: (body: any) => post('/api/auth/users', body),
  resetPassword: (uid: string, password: string) => post(`/api/auth/users/${uid}/password`, { password }),
  updateProfile: (display_name: string) => patch('/api/auth/me', { display_name }),
  changeMyPassword: (old_password: string, new_password: string) =>
    post('/api/auth/me/password', { old_password, new_password }),
  deleteUser: (uid: string) => del(`/api/auth/users/${uid}`),

  // 系统
  health: () => get('/api/system/health'),
  config: () => get('/api/system/config'),
  dashboard: (signal?: AbortSignal) => get('/api/system/dashboard', signal),
  tasks: (limit = 30, signal?: AbortSignal) => get(`/api/system/tasks?limit=${limit}`, signal),
  task: (id: string, signal?: AbortSignal) => get(`/api/system/tasks/${id}`, signal),
  cancelTask: (id: string) => post(`/api/system/tasks/${id}/cancel`),
  purgeTasks: (status = 'failed,cancelled') => del(`/api/system/tasks?status=${encodeURIComponent(status)}`),

  // 行情
  providers: (signal?: AbortSignal) => get('/api/market/providers', signal),
  marketOverview: (signal?: AbortSignal) => get('/api/market/overview', signal),
  symbols: (universe = 'demo') => get(`/api/market/symbols?universe=${universe}`),
  symbolStats: (signal?: AbortSignal) => get('/api/market/symbols/stats', signal),
  bars: (symbol: string, start = '1990-01-01', end = '2099-12-31', signal?: AbortSignal) =>
    get(`/api/market/bars?symbol=${symbol}&start=${start}&end=${end}`, signal),
  updateData: (body: any) => post('/api/market/update', body),

  // 策略
  templates: () => get('/api/strategy/templates'),
  strategies: (signal?: AbortSignal) => get('/api/strategy', signal),
  strategy: (id: string, signal?: AbortSignal) => get(`/api/strategy/${id}`, signal),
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
         filter?: { era?: string; engine?: string; q?: string; tag?: string; favoriteOnly?: boolean },
         signal?: AbortSignal) => {
    const p = new URLSearchParams({ limit: String(limit) })
    if (strategyId) p.set('strategy_id', strategyId)
    if (filter?.era) p.set('era', filter.era)
    if (filter?.engine) p.set('engine', filter.engine)
    if (filter?.q) p.set('q', filter.q)
    if (filter?.tag) p.set('tag', filter.tag)
    if (filter?.favoriteOnly) p.set('favorite_only', 'true')
    return get(`/api/backtest/runs?${p.toString()}`, signal)
  },
  runMeta: (id: string, body: { favorite?: boolean; tags?: string[] }) =>
    patch(`/api/backtest/runs/${id}/meta`, body),
  findings: () => get('/api/system/findings'),
  createFinding: (body: any) => post('/api/system/findings', body),
  updateFinding: (id: string, body: any) => put(`/api/system/findings/${id}`, body),
  deleteFinding: (id: string) => del(`/api/system/findings/${id}`),
  exportFindings: () => post('/api/system/findings/export'),
  guide: () => get('/api/system/guide'),
  run: (id: string, signal?: AbortSignal) => get(`/api/backtest/runs/${id}`, signal),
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
  syncSymbols: () => post('/api/market/symbols/sync'),
  snapshotUniverse: (indexCode = '000300') => post(`/api/market/universe/snapshot?index_code=${indexCode}`),
  indexList: () => get('/api/market/index/list'),
  syncIndex: (code = '000300') => post(`/api/market/index/sync?code=${code}`),
  syncIndexMany: (codes: string[]) =>
    post(`/api/market/index/sync-many?codes=${encodeURIComponent(codes.join(','))}`),
  fundStatus: (signal?: AbortSignal) => get('/api/market/fundamentals/status', signal),
  syncFund: (y0 = 2019, y1?: number) => post(`/api/market/fundamentals/sync?start_year=${y0}${y1 ? `&end_year=${y1}` : ''}`),
  jobs: (signal?: AbortSignal) => get('/api/system/jobs', signal),
  runJob: () => post('/api/system/jobs/run'),
  startJob: () => post('/api/system/jobs/run?background=true'),
  auditSummary: (signal?: AbortSignal) => get('/api/market/audit/summary', signal),
  auditRun: (symbols?: string) => post(`/api/market/audit/run${symbols ? `?symbols=${symbols}` : ''}`),

  // 纸面交易
  paperAccounts: (signal?: AbortSignal) => get('/api/paper/accounts', signal),
  paperAccount: (id: string, signal?: AbortSignal) => get(`/api/paper/accounts/${id}`, signal),
  createPaperAccount: (body: any) => post('/api/paper/accounts', body),
  paperRebalance: (id: string) => post(`/api/paper/accounts/${id}/rebalance`),

  // 实盘 P0：只生成清单，不碰券商
  livePreview: (account_id: string, persist = false) => post('/api/live/preview', { account_id, persist }),
  liveOrders: (account_id: string, status?: string, signal?: AbortSignal) =>
    get(`/api/live/orders?account_id=${encodeURIComponent(account_id)}${status ? `&status=${status}` : ''}`, signal),
  liveFill: (id: string, body: { shares: number; price: number }) =>
    post(`/api/live/orders/${encodeURIComponent(id)}/fill`, body),
  liveCancel: (id: string) => post(`/api/live/orders/${encodeURIComponent(id)}/cancel`, {}),
  liveExport: (account_id: string) => get(`/api/live/orders/${encodeURIComponent(account_id)}/export`),
  liveAudit: (limit = 100, signal?: AbortSignal) =>
    get(`/api/live/audit?limit=${limit}`, signal),
  liveAuditVerify: (signal?: AbortSignal) => get('/api/live/audit/verify', signal),
  liveLimits: () => get('/api/live/limits'),

  // 实验
  compare: (ids: string[], signal?: AbortSignal) =>
    get(`/api/experiment/compare?run_ids=${ids.join(',')}`, signal),
  savedExperiments: () => get('/api/experiment/saved'),
  saveExperiment: (body: any) => post('/api/experiment/saved', body),
}

const TERMINAL_TASKS = ['success', 'failed', 'cancelled']

export interface WaitTaskOptions {
  /** 整体轮询超时（毫秒），超时抛错而不是无限等下去。 */
  timeout?: number
  /** 轮询间隔（毫秒）。 */
  interval?: number
  /** 每次拿到任务快照后的回调（更新进度条/文案）。 */
  onProgress?: (t: any) => void
  /** 外部取消信号：组件卸载或手动取消时中断轮询。 */
  signal?: AbortSignal
}

/**
 * 轮询任务直到终态（success / failed / cancelled）。
 * - 超时明确报错；signal 取消时清掉待触发的定时器，不残留游离 setTimeout。
 * - 返回终态任务对象；失败/取消由调用方按 t.status 展示错误。
 */
export async function waitTask(taskId: string, opts: WaitTaskOptions = {}): Promise<any> {
  const { timeout = 180_000, interval = 900, onProgress, signal } = opts
  const deadline = Date.now() + timeout
  let timer: ReturnType<typeof setTimeout> | undefined

  const sleep = (ms: number) =>
    new Promise<void>((resolve, reject) => {
      timer = setTimeout(resolve, ms)
      signal?.addEventListener('abort', () => {
        clearTimeout(timer)
        reject(new DOMException('已取消', 'AbortError'))
      }, { once: true })
    })

  try {
    for (;;) {
      if (signal?.aborted) throw new DOMException('已取消', 'AbortError')
      const t = await api.task(taskId, signal)
      onProgress?.(t)
      if (TERMINAL_TASKS.includes(t.status)) return t
      if (Date.now() > deadline) {
        throw new Error(`任务轮询超时（${Math.round(timeout / 1000)}s），请稍后在后台任务里查看结果`)
      }
      await sleep(interval)
    }
  } finally {
    if (timer) clearTimeout(timer)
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
