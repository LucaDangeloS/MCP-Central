/**
 * Typed API client — all backend communication goes through here.
 * Never use fetch() directly in components or hooks.
 */

const BASE = '/api/v1'

// ------------------------------------------------------------------ //
// Types                                                                //
// ------------------------------------------------------------------ //

export interface Meta {
  timestamp: string
  total?: number
  page?: number
  page_size?: number
}

export interface ApiResponse<T> {
  data: T
  meta: Meta
}

export interface Server {
  id: number
  name: string
  description: string
  path: string
  entrypoint_module: string
  language: 'python' | 'javascript' | 'typescript'
  launch_command: string
  launch_args: string[]
  env_vars: Record<string, string>
  disabled_tools: string[]
  manifest_tools: McpTool[]
  python_version_constraint: string
  source_type: 'package' | 'single_file' | 'codebase' | 'proxy'
  upstream_url: string | null
  upstream_transport: 'streamable-http' | 'sse' | null
  upstream_token_header: string
  upstream_token_set: boolean
  rate_limit_rpm: number
  /** The setting. `api_key_required` also counts existing keys and, for servers, their groups. */
  require_api_key: boolean
  api_key_required: boolean
  api_key_count: number
  install_on_start: boolean
  git_sync: boolean
  git_url: string | null
  git_commit: string | null
  git_commit_message: string | null
  git_latest_commit: string | null
  git_checked_at: string | null
  git_error: string | null
  auto_start: boolean
  restart_on_error: boolean
  status: 'stopped' | 'starting' | 'running' | 'error' | 'restarting'
  pid: number | null
  restart_count: number
  last_error: string | null
  last_error_at: string | null
  group_ids: number[]
  can_edit: boolean
  created_at: string
  updated_at: string
}

export interface McpTool {
  name: string
  description?: string
  call_count?: number
  inputSchema?: {
    type: string
    properties?: Record<string, { type?: string; description?: string }>
    required?: string[]
  }
}

export type GroupColor =
  | 'blue' | 'orange' | 'green' | 'purple' | 'pink' | 'teal' | 'yellow' | 'red' | 'lime' | 'gray'

export interface Group {
  id: number
  name: string
  description: string
  /** The setting. `api_key_required` also counts existing keys and, for servers, their groups. */
  require_api_key: boolean
  api_key_required: boolean
  api_key_count: number
  hidden_tools: string[]
  rate_limit_rpm: number
  color: GroupColor
  can_edit: boolean
  created_at: string
  updated_at: string
}

export interface ApiKey {
  id: number
  label: string
  description: string
  key_prefix: string
  group_id: number | null
  server_id: number | null
  created_at: string
  last_used_at: string | null
  owner_name: string | null
  deleted_at: string | null
}

export interface ApiKeyCreated extends ApiKey {
  plaintext_key: string
}

export interface LogEntry {
  id: number
  server_name: string
  stream: 'stdout' | 'stderr' | 'hub'
  level: 'debug' | 'info' | 'warning' | 'error' | 'critical'
  message: string
  raw: string
  timestamp: string
}

export interface Stats {
  servers: {
    total: number
    running: number
    error: number
    stopped: number
    by_status: Record<string, number>
  }
  logs: {
    errors_last_hour: number
    activity_last_24h: Record<string, number>
  }
  tools: {
    total_calls: number
    calls_by_server: Record<string, number>
  }
}

export interface GitSyncSettings {
  enabled: boolean
  enabled_for_new_servers: boolean
  detect_repository: boolean
  interval_minutes: number
  repositories_url: string
  branch: string
  token_set: boolean
}

export type Role = 'admin' | 'user' | 'viewer'

export interface Me {
  username: string
  role: Role
  user_id: number | null
}

export interface LoginOptions {
  password_login: boolean
  sso_name: string | null
  problem: string | null
}

export type SsoField = 'enabled' | 'issuer_url' | 'client_id' | 'client_secret'

export interface SsoSettings {
  enabled: boolean
  display_name: string
  issuer_url: string
  client_id: string
  client_secret_set: boolean
  scopes: string
  groups_claim: string
  trust_email: boolean
  redirect_uri: string
  password_login: boolean
  admin_groups: string[]
  locked: SsoField[]
  problem: string | null
}

export type SsoSettingsUpdate = Partial<
  Pick<SsoSettings, 'enabled' | 'display_name' | 'issuer_url' | 'client_id' | 'scopes' | 'groups_claim' | 'trust_email'>
> & { client_secret?: string }

export interface SsoCheckResult {
  name: string
  status: 'ok' | 'warning' | 'error'
  detail: string
}

export type AccessLevel = 'none' | 'view' | 'edit'

export interface SsoGrant {
  id: number
  level: AccessLevel
}

export interface SsoRuleInput {
  kind: 'group' | 'email'
  value: string
  role: Role
  everything: AccessLevel
  groups: SsoGrant[]
  servers: SsoGrant[]
}

export interface SsoRule extends SsoRuleInput {
  id: number
}

export interface SsoUser {
  id: number
  username: string
  name: string
  email: string
  email_verified: boolean
  groups: string[]
  role: Role | null
  blocked: boolean
  last_login_at: string
}

export interface RuntimeConfig {
  service_url: string
}

// ------------------------------------------------------------------ //
// Auth                                                                 //
// ------------------------------------------------------------------ //

let _token: string | null = localStorage.getItem('access_token')

export function setToken(token: string) {
  _token = token
  localStorage.setItem('access_token', token)
}

export function clearToken() {
  _token = null
  localStorage.removeItem('access_token')
}

export function getToken(): string | null {
  return _token
}

// ------------------------------------------------------------------ //
// Fetch wrapper                                                        //
// ------------------------------------------------------------------ //

function errorMessage(body: { detail?: unknown }): string {
  const { detail } = body
  if (typeof detail === 'string') return detail
  // Validation errors: show the reasons rather than the raw structure
  if (Array.isArray(detail) && detail.every((item) => typeof item?.msg === 'string')) {
    return detail.map((item: { msg: string }) => item.msg.replace(/^Value error, /, '')).join('. ')
  }
  return JSON.stringify(detail ?? body)
}

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  }

  if (_token) {
    headers['Authorization'] = `Bearer ${_token}`
  }

  const res = await fetch(`${BASE}${path}`, { ...options, headers })

  if (res.status === 401) {
    clearToken()
    window.location.href = '/login'
    throw new Error('Unauthorized')
  }

  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }))
    throw new Error(errorMessage(body))
  }

  if (res.status === 204) return undefined as T
  return res.json()
}

// ------------------------------------------------------------------ //
// Auth API                                                             //
// ------------------------------------------------------------------ //

export const authApi = {
  login: async (username: string, password: string): Promise<{ access_token: string; refresh_token: string }> => {
    const form = new URLSearchParams({ username, password })
    const res = await fetch(`${BASE}/auth/token`, {
      method: 'POST',
      body: form,
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    })
    if (!res.ok) throw new Error('Invalid credentials')
    return res.json()
  },
  options: () => request<ApiResponse<LoginOptions>>('/auth/options'),
  me: () => request<ApiResponse<Me>>('/auth/me'),
  ssoLoginUrl: `${BASE}/auth/sso/login`,
  /** Collect the session the hub prepared while the browser returned from the provider. */
  ssoSession: async (): Promise<string> => {
    const res = await fetch(`${BASE}/auth/sso/session`, { method: 'POST' })
    if (!res.ok) throw new Error('The sign-in expired. Try again.')
    const body: ApiResponse<{ access_token: string }> = await res.json()
    return body.data.access_token
  },
}

// ------------------------------------------------------------------ //
// Servers API                                                          //
// ------------------------------------------------------------------ //

export type ServerUpdate = Partial<Pick<Server, 'description' | 'entrypoint_module' | 'language' | 'launch_command' | 'launch_args' | 'env_vars' | 'disabled_tools' | 'auto_start' | 'restart_on_error' | 'group_ids' | 'git_sync' | 'rate_limit_rpm' | 'require_api_key' | 'upstream_transport' | 'upstream_token_header'>> & { upstream_url?: string; upstream_token?: string | null; git_url?: string }

export const serversApi = {
  createProxy: (data: {
    name: string
    description: string
    auto_start: boolean
    remote: {
      url: string
      transport: 'streamable-http' | 'sse'
      token?: string
      token_header?: string
      rate_limit_rpm: number
      require_api_key: boolean
    }
  }) => request<ApiResponse<Server>>('/servers', { method: 'POST', body: JSON.stringify(data) }),
  list: (params?: { page?: number; page_size?: number; group_id?: number }) => {
    const q = new URLSearchParams()
    if (params?.page) q.set('page', String(params.page))
    if (params?.page_size) q.set('page_size', String(params.page_size))
    if (params?.group_id) q.set('group_id', String(params.group_id))
    return request<ApiResponse<Server[]>>(`/servers?${q}`)
  },
  get: (name: string) => request<ApiResponse<Server>>(`/servers/${name}`),
  create: (data: { name: string; path: string; description?: string; entrypoint_module?: string; language?: Server['language']; launch_command?: string; launch_args?: string[]; auto_start?: boolean; restart_on_error?: boolean; group_ids?: number[]; env_vars?: Record<string, string> }) =>
    request<ApiResponse<Server>>('/servers', { method: 'POST', body: JSON.stringify(data) }),
  update: (name: string, data: ServerUpdate) =>
    request<ApiResponse<Server>>(`/servers/${name}`, { method: 'PATCH', body: JSON.stringify(data) }),
  delete: (name: string) => request<void>(`/servers/${name}`, { method: 'DELETE' }),
  start: (name: string) => request<ApiResponse<Server>>(`/servers/${name}/start`, { method: 'POST' }),
  stop: (name: string) => request<ApiResponse<Server>>(`/servers/${name}/stop`, { method: 'POST' }),
  restart: (name: string) => request<ApiResponse<Server>>(`/servers/${name}/restart`, { method: 'POST' }),
  detectRepository: (name: string) =>
    request<ApiResponse<{ git_url: string | null }>>(`/servers/${name}/detected-repository`),
  tools: (name: string) => request<ApiResponse<McpTool[]>>(`/servers/${name}/tools`),
}

// ------------------------------------------------------------------ //
// Groups API                                                           //
// ------------------------------------------------------------------ //

export const groupsApi = {
  list: () => request<ApiResponse<Group[]>>('/groups?page_size=200'),
  get: (name: string) => request<ApiResponse<Group>>(`/groups/${name}`),
  create: (data: { name: string; description?: string; require_api_key?: boolean; rate_limit_rpm?: number }) =>
    request<ApiResponse<Group>>('/groups', { method: 'POST', body: JSON.stringify(data) }),
  update: (name: string, data: Partial<Group>) =>
    request<ApiResponse<Group>>(`/groups/${name}`, { method: 'PATCH', body: JSON.stringify(data) }),
  delete: (name: string) => request<void>(`/groups/${name}`, { method: 'DELETE' }),
}

// ------------------------------------------------------------------ //
// API Keys                                                             //
// ------------------------------------------------------------------ //

export const keysApi = {
  list: (params?: { group_id?: number; server_id?: number }) => {
    const q = new URLSearchParams()
    if (params?.group_id) q.set('group_id', String(params.group_id))
    if (params?.server_id) q.set('server_id', String(params.server_id))
    const suffix = q.toString()
    return request<ApiResponse<ApiKey[]>>(`/keys${suffix ? `?${suffix}` : ''}`)
  },
  create: (data: { label: string; description?: string; group_id?: number; server_id?: number }) =>
    request<ApiResponse<ApiKeyCreated>>('/keys', { method: 'POST', body: JSON.stringify(data) }),
  revoke: (id: number) => request<void>(`/keys/${id}`, { method: 'DELETE' }),
}

// ------------------------------------------------------------------ //
// Logs API                                                             //
// ------------------------------------------------------------------ //

export const logsApi = {
  query: (params?: { server_name?: string; level?: string; stream?: string; page?: number; page_size?: number }) => {
    const q = new URLSearchParams()
    if (params?.server_name) q.set('server_name', params.server_name)
    if (params?.level) q.set('level', params.level)
    if (params?.stream) q.set('stream', params.stream)
    if (params?.page) q.set('page', String(params.page))
    if (params?.page_size) q.set('page_size', String(params.page_size))
    return request<ApiResponse<LogEntry[]>>(`/logs?${q}`)
  },
  streamUrl: (server_name?: string) => {
    const q = new URLSearchParams()
    if (server_name) q.set('server_name', server_name)
    const suffix = q.toString()
    return `${BASE}/logs/stream${suffix ? `?${suffix}` : ''}`
  },
}

// ------------------------------------------------------------------ //
// Stats API                                                            //
// ------------------------------------------------------------------ //

export const statsApi = {
  get: () => request<ApiResponse<Stats>>('/stats'),
}

// ------------------------------------------------------------------ //
// Runtime config                                                       //
// ------------------------------------------------------------------ //

export const configApi = {
  get: () => request<ApiResponse<RuntimeConfig>>('/config'),
}

// ------------------------------------------------------------------ //
// Updates from Git                                                     //
// ------------------------------------------------------------------ //

export const gitSyncApi = {
  get: () => request<ApiResponse<GitSyncSettings>>('/git-sync'),
  update: (data: Partial<Omit<GitSyncSettings, 'token_set'>> & { token?: string }) =>
    request<ApiResponse<GitSyncSettings>>('/git-sync', { method: 'PATCH', body: JSON.stringify(data) }),
}

// ------------------------------------------------------------------ //
// Single sign-on                                                       //
// ------------------------------------------------------------------ //

export const ssoApi = {
  get: () => request<ApiResponse<SsoSettings>>('/sso'),
  update: (data: SsoSettingsUpdate) =>
    request<ApiResponse<SsoSettings>>('/sso', { method: 'PATCH', body: JSON.stringify(data) }),
  check: () => request<ApiResponse<SsoCheckResult[]>>('/sso/check', { method: 'POST' }),
  rules: () => request<ApiResponse<SsoRule[]>>('/sso/rules'),
  saveRule: (id: number | null, data: SsoRuleInput) =>
    request<ApiResponse<SsoRule>>(id === null ? '/sso/rules' : `/sso/rules/${id}`, {
      method: id === null ? 'POST' : 'PUT',
      body: JSON.stringify(data),
    }),
  deleteRule: (id: number) => request<void>(`/sso/rules/${id}`, { method: 'DELETE' }),
  users: (page: number) => request<ApiResponse<SsoUser[]>>(`/sso/users?page=${page}`),
  setBlocked: (id: number, blocked: boolean) =>
    request<ApiResponse<SsoUser>>(`/sso/users/${id}`, { method: 'PATCH', body: JSON.stringify({ blocked }) }),
  deleteUser: (id: number) => request<void>(`/sso/users/${id}`, { method: 'DELETE' }),
}

// ------------------------------------------------------------------ //
// Upload API                                                           //
// ------------------------------------------------------------------ //

export const uploadApi = {
  upload: async (file: File): Promise<ApiResponse<{ server: Server; manifest: Record<string, unknown>; message: string }>> => {
    const form = new FormData()
    form.append('file', file)
    const res = await fetch(`${BASE}/upload`, {
      method: 'POST',
      headers: _token ? { Authorization: `Bearer ${_token}` } : {},
      body: form,
    })
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body))
    }
    return res.json()
  },
  uploadCodebase: async (
    file: File,
    options?: { auto_start?: boolean; replace_existing?: boolean },
  ): Promise<ApiResponse<{ server: Server; manifest: Record<string, unknown>; message: string }>> => {
    const form = new FormData()
    form.append('file', file)
    const q = new URLSearchParams()
    if (options?.auto_start !== undefined) q.set('auto_start', String(options.auto_start))
    if (options?.replace_existing !== undefined) q.set('replace_existing', String(options.replace_existing))
    const res = await fetch(`${BASE}/upload/codebase${q.toString() ? `?${q}` : ''}`, {
      method: 'POST',
      headers: _token ? { Authorization: `Bearer ${_token}` } : {},
      body: form,
    })
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body))
    }
    return res.json()
  },
  createSingleFile: (data: {
    name: string
    description?: string
    code: string
    requirements?: string
    manifest?: Record<string, unknown>
    env_vars?: Record<string, string>
    auto_start?: boolean
  }) => request<ApiResponse<{ server: Server; manifest: Record<string, unknown>; message: string }>>(
    '/upload/single-file',
    { method: 'POST', body: JSON.stringify(data) },
  ),
}
