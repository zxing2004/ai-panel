/** 统一 API 客户端：凭证走 Cookie，401 自动跳登录 */
const BASE = ''

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

async function request(path, { method = 'GET', body, signal } = {}) {
  const res = await fetch(BASE + path, {
    method,
    credentials: 'include',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
    signal,
  })

  if (res.status === 401) {
    if (!location.pathname.startsWith('/login')) {
      location.href = '/login'
    }
    throw new ApiError('未登录', 401)
  }

  const text = await res.text()
  let data = null
  if (text) {
    try { data = JSON.parse(text) } catch { data = text }
  }

  if (!res.ok) {
    const detail = (data && data.detail) || `请求失败 (${res.status})`
    throw new ApiError(typeof detail === 'string' ? detail : JSON.stringify(detail), res.status)
  }
  return data
}

export const api = {
  login: (username, password) => request('/api/auth/login', { method: 'POST', body: { username, password } }),
  logout: () => request('/api/auth/logout', { method: 'POST' }),
  me: () => request('/api/auth/me'),
  changePassword: (old_password, new_password) =>
    request('/api/auth/password', { method: 'POST', body: { old_password, new_password } }),
  users: () => request('/api/auth/users'),
  createUser: (username, password, role) =>
    request('/api/auth/users', { method: 'POST', body: { username, password, role } }),
  deleteUser: (username) => request(`/api/auth/users/${username}`, { method: 'DELETE' }),

  systemStatus: () => request('/api/system/status'),
  assessment: () => request('/api/system/assessment'),

  store: (category = '') => request(`/api/store${category ? '?category=' + category : ''}`),
  myServices: () => request('/api/services'),
  install: (id, method, confirmScript = false) =>
    request(`/api/services/${id}/install`, { method: 'POST', body: { method, confirm_script: confirmScript } }),
  uninstall: (id) => request(`/api/services/${id}/uninstall`, { method: 'POST' }),
  action: (id, action) => request(`/api/services/${id}/action`, { method: 'POST', body: { action } }),

  updates: () => request('/api/updates'),
  updatesScan: () => request('/api/updates/scan', { method: 'POST' }),
  upgrade: (id) => request(`/api/updates/${id}/upgrade`, { method: 'POST' }),
  setAutoUpgrade: (id, enabled) => request(`/api/updates/${id}/auto`, { method: 'PATCH', body: { enabled } }),

  tasks: (limit = 20) => request(`/api/tasks?limit=${limit}`),
  task: (id) => request(`/api/tasks/${id}`),
  taskLog: (id, offset = 0) => request(`/api/tasks/${id}/log?offset=${offset}`),

  dockerStatus: () => request('/api/docker/status'),
  dockerInstall: () => request('/api/docker/install', { method: 'POST' }),
  mirrorTest: () => request('/api/docker/mirrors/test'),
  mirrorApply: (mirrors) => request('/api/docker/mirrors/apply', { method: 'POST', body: { mirrors } }),

  healthCheck: (autoRepair = false) => request(`/api/health/check?auto_repair=${autoRepair}`),
  healthReport: () => request('/api/health/report'),
  repair: (id, action) => request(`/api/health/${id}/repair`, { method: 'POST', body: { action } }),
  repairLog: () => request('/api/health/repair-log'),

  discoveryScan: () => request('/api/discovery/scan', { method: 'POST' }),
  adopt: (serviceId, mode = 'external') =>
    request('/api/discovery/adopt', { method: 'POST', body: { service_id: serviceId, mode } }),

  envGpu: () => request('/api/env/gpu'),
  envPlan: (vendor, part = 'all') => request(`/api/env/gpu/plan?vendor=${vendor}&part=${part}`),
  envInstall: (vendor, part) => request('/api/env/gpu/install', { method: 'POST', body: { vendor, part } }),

  sourcesStatus: () => request('/api/sources/status'),
  sourcesProbeAll: () => request('/api/sources/probe-all', { method: 'POST' }),
  aptStatus: () => request('/api/sources/apt'),
  aptApply: (base = '') => request(`/api/sources/apt/apply${base ? '?base=' + encodeURIComponent(base) : ''}`, { method: 'POST' }),

  tuningInspect: () => request('/api/tuning/inspect'),
  tuningApply: (payload) => request('/api/tuning/apply', { method: 'POST', body: payload }),
}
