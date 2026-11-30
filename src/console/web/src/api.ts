import { lockOut } from './lockout'

export interface Chip { state: string; evidence: string; hint?: string; model?: string; bot_qq_tail?: string }
// QQ 安全守卫的状态（控制台读 vl_guard 插件写的状态文件）。QQ 号一律只有后 4 位。
//   ok 守护中 / unbound 还没绑定 / mismatch 登录的不是绑定的那个小号 / danger 第一道防线没生效
//   warn 状态太久没刷新（vl_guard 插件可能被停用）/ unknown 还读不到状态文件
export interface GuardStatus {
  state: 'ok' | 'unbound' | 'mismatch' | 'danger' | 'warn' | 'unknown'
  evidence: string
  guard_ok: boolean | null; bound: boolean
  bot_qq_tail: string; master_qq_tail: string; connected_tails: string[]
  stale: boolean; written_at: number | null; written_at_text: string
  astrbot_version: string; aiocqhttp_version: string; constraint_active: boolean | null
}
export interface Status {
  ts: number
  qq: Chip; astrbot: Chip; brain: Chip; voice: Chip; dsh: Chip
  guard?: GuardStatus
  gate_enabled?: boolean
  wizard: { state: string; steps: Record<string, boolean> }
  version: string
}
export interface Diagnose {
  ts: number
  probes: Record<string, Chip>
  guard?: GuardStatus
  gate_enabled?: boolean
  logs: Record<string, string[]>
}
// AstrBot 网关对象（/api/v1/* 透传，壳持 JWT）
export interface AbProvider {
  id: string; provider: string; type: string; provider_type?: string
  api_base: string; model?: string; key?: string[]; enable: boolean
  timeout?: number; provider_source_id?: string
  [k: string]: unknown
}
export function providerList(data: AbProvider[] | { providers?: AbProvider[] }): AbProvider[] {
  return Array.isArray(data) ? data : data?.providers || []
}
export const MODEL_ENDPOINTS = [
  { name: 'DeepSeek', base: 'https://api.deepseek.com/v1' },
  { name: 'OpenAI', base: 'https://api.openai.com/v1' },
  { name: '火山方舟', base: 'https://ark.cn-beijing.volces.com/api/v3' },
] as const
export function approvedModelBase(base?: string): boolean {
  return MODEL_ENDPOINTS.some(endpoint => base === endpoint.base || base === `${endpoint.base}/`)
}
export function availableModel(p: AbProvider, type: string): boolean {
  return p.enable === true && p.type === type && approvedModelBase(p.api_base)
}
export interface AbPlugin {
  name: string; display_name?: string; desc?: string; author?: string
  version?: string; activated?: boolean; repo?: string
}
export interface AbPersona {
  persona_id: string; system_prompt?: string
  begin_dialogs?: unknown[]; folder_id?: string | null; sort_order?: number
}

/** 只有控制台会话被锁定时回登录页；上游错误与输错二次确认口令不会关闭会话。 */
export async function fetchApi(url: string, init: RequestInit = {}, timeoutMs = 30_000): Promise<Response> {
  const target = new URL(url, location.origin)
  if (target.origin !== location.origin || !target.pathname.startsWith('/api/console/')) throw new Error('无效的控制台地址')
  const r = await fetch(target, {
    ...init, credentials: 'same-origin', redirect: 'error', cache: 'no-store',
    signal: init.signal ?? (timeoutMs > 0 ? AbortSignal.timeout(timeoutMs) : undefined),
  })
  if (r.status === 401 && r.headers.get('X-VL-Gate') === 'locked') lockOut()
  return r
}

async function parseJson(r: Response): Promise<any> {
  let j: any
  try { j = await r.json() } catch { throw new Error(`响应格式不正确（HTTP ${r.status}）`) }
  if (!r.ok || j?.status === 'error' || j?.code === -1) throw new Error(j?.message || `HTTP ${r.status}`)
  return j
}
async function jget(url: string, headers: Record<string, string> = {}): Promise<any> {
  return parseJson(await fetchApi(url, { headers }))
}
async function jsend(url: string, method: string, body?: object, token?: string): Promise<any> {
  const r = await fetchApi(url, {
    method, headers: { 'Content-Type': 'application/json' },
    body: token === undefined && body === undefined ? undefined : JSON.stringify(token === undefined ? body : { ...body, current_token: token }),
  }, 120_000)
  return r.status === 204 ? {} : parseJson(r)
}

export async function fetchStatus(fresh = false): Promise<Status> {
  // 主动刷新时带一个自定义请求头，让后端跳过它那 2 秒的短缓存。不改 URL：既有的 mock 路由按
  // 路径匹配状态接口，加查询串会对不上。
  return jget('/api/console/status', fresh ? { 'X-VL-Fresh': '1' } : {})
}
export async function fetchDiagnose(): Promise<Diagnose> {
  return jget('/api/console/diagnose')
}
export async function fetchQr(): Promise<string> {
  const j = await jget('/api/console/qq/qrcode')
  return (j.data && j.data.url) || ''
}
// （审查 P2-4：fetchNapcatLink 已删——专家直连页退役后全站零调用，
//  服务端 /api/console/napcat/deeplink 端点同步移除，双向死配对清零。）
export async function markStep(step: string, done: boolean) {
  const r = await fetchApi('/api/console/wizard/step', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ step, done }),
  })
  if (!r.ok) throw new Error('HTTP ' + r.status)
  return r.json()
}

// ---------- R18 网关封装：前端只跟壳说话，凭据永不出现在浏览器 ----------
export const ab = {
  async get<T = any>(path: string): Promise<T> {
    const j = await jget('/api/console/astrbot/' + path)
    if (j.status === 'error') throw new Error(j.message || '上游错误')
    return j.data as T
  },
  async send<T = any>(method: string, path: string, body?: object, token?: string): Promise<T> {
    const j = await jsend('/api/console/astrbot/' + path, method, body, token)
    return (j.data ?? j) as T
  },
}
export const nc = {
  status: () => jsend('/api/console/napcat/QQLogin/CheckLoginStatus', 'POST') as Promise<{ data: { isLogin: boolean; loginPhase: string } }>,
  quick: () => jsend('/api/console/napcat/QQLogin/GetQuickLoginListNew', 'POST') as Promise<{ data: { bot_qq_tail: string; binding_ref: string } }>,
  login: (binding_ref: string, token: string) => jsend('/api/console/napcat/QQLogin/SetQuickLogin', 'POST', { binding_ref }, token),
}

// ---------- QQ 安全守卫：状态与主号绑定 ----------
export async function fetchGuard(): Promise<GuardStatus> {
  return jget('/api/console/guard')
}
// 绑定后服务端顺带做的两处同步各自的结果。failed 不影响绑定本身——守卫那边已经生效了
export interface SyncResult { state: 'done' | 'already' | 'failed' | 'not_installed'; detail: string }
export interface BindingResult {
  bot_qq_tail: string; master_qq_tail: string
  synced?: Record<'admins' | 'master_aware', SyncResult>       // 老版本服务端不带回这一项
}
// 绑定小号和主号。服务端只改这两项，配置里的其他字段原样保留；返回的也只有后 4 位。
export async function saveGuardBinding(botQq: string, masterQq: string, token: string): Promise<BindingResult> {
  const j = await jsend('/api/console/guard/binding', 'PUT', { bot_qq: botQq, master_qq: masterQq }, token)
  if (j.code !== 0) throw new Error(j.message || '保存失败')
  return j.data
}
// 安全守卫的「允许主动发消息与定时提醒」开关。读和写都经服务端：守卫配置里有完整的 QQ 号，不出服务端。
export async function fetchGuardProactive(): Promise<boolean> {
  const j = await jget('/api/console/guard/proactive')
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data.allow_proactive_tools === true
}
export async function setGuardProactive(allow: boolean, token: string): Promise<boolean> {
  const j = await jsend('/api/console/guard/proactive', 'PUT', { allow }, token)
  if (j.code !== 0) throw new Error(j.message || '保存失败')
  return j.data.allow_proactive_tools === true
}

// ---------- 素材库（表情包 / 相册图片；与 vl_qq_native 插件同一对目录） ----------
export interface MediaItem { name: string; size: number; mtime: number; emotion: string; added_at: number | null }
export async function fetchMedia(kind: 'stickers' | 'images'): Promise<MediaItem[]> {
  const j = await jget(`/api/console/media/${kind}`)
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data.items as MediaItem[]
}
/** 上传一张素材图（正文就是图片字节）。emotion 是可选的情绪标签。 */
export async function uploadMedia(kind: 'stickers' | 'images', file: File, emotion = ''): Promise<MediaItem> {
  const r = await fetchApi(`/api/console/media/${kind}/${encodeURIComponent(file.name)}` + (emotion ? `?emotion=${encodeURIComponent(emotion)}` : ''),
    { method: 'PUT', headers: { 'Content-Type': 'application/octet-stream' }, body: file }, 120_000)
  await parseJson(r)
  return { name: file.name, size: file.size, mtime: Math.floor(Date.now() / 1000), emotion, added_at: null }
}
export async function setMediaEmotion(kind: 'stickers' | 'images', name: string, emotion: string): Promise<void> {
  const j = await jsend(`/api/console/media/${kind}/${encodeURIComponent(name)}/emotion`, 'PUT', { emotion })
  if (j.code !== 0) throw new Error(j.message || '保存失败')
}
export async function deleteMedia(kind: 'stickers' | 'images', name: string, token: string): Promise<void> {
  const j = await jsend(`/api/console/media/${kind}/${encodeURIComponent(name)}`, 'DELETE', undefined, token)
  if (j.code !== 0) throw new Error(j.message || '删除失败')
}
export const mediaUrl = (kind: 'stickers' | 'images', name: string) => `/api/console/media/${kind}/${encodeURIComponent(name)}`

// ---------- 控制台访问口令（仅已解锁会话可用） ----------
export interface GateTokenState { enabled: boolean; is_initial?: boolean }
export async function fetchGateToken(): Promise<GateTokenState> {
  const j = await jget('/api/console/gate/token')
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data
}
export async function saveGateToken(token: string, currentToken: string): Promise<GateTokenState> {
  const j = await jsend('/api/console/gate/token', 'PUT', { token }, currentToken)
  if (j.code !== 0) throw new Error(j.message || '保存失败')
  return j.data
}
/** 主动上锁：服务端清掉开门 cookie，之后刷新页面就是门锁页。 */
export async function lockGate(): Promise<void> {
  const r = await fetchApi('/api/console/gate/lock', { method: 'POST' })
  if (!r.ok) throw new Error('HTTP ' + r.status)
}

// ---------- 大脑在线编辑（PATCH /api/console/brain/providers/{id}） ----------
// 只传要改的字段。key 留空、不传或等于清单里的 "****" 都表示不换 Key：真 Key 由服务端原样保留，
// 浏览器从头到尾拿不到它，响应里也只有一个「有没有 Key」。
export interface BrainEdit {
  id: string; model: string; api_base: string; timeout: number | null
  key_set: boolean | null          // null：服务端这次没读到连接配置，说不清
  key_changed: boolean; changed: string[]
}
export async function editBrainProvider(id: string, changes: { model?: string; timeout?: number; key?: string }, endpoint: string, token: string): Promise<BrainEdit> {
  const j = await jsend('/api/console/brain/providers/' + encodeURIComponent(id), 'PATCH', { ...changes, expected_endpoint: endpoint }, token)
  if (j.code !== 0) throw new Error(j.message || '保存失败')
  return j.data
}

export async function listBrainModels(base: string, key: string, token: string): Promise<string[]> {
  const j = await jsend('/api/console/brain/models', 'POST', { base, key }, token)
  return Array.isArray(j.models) ? j.models : []
}

// ---------- 试聊台：让管家停止生成、清掉沙盒记录 ----------
// 只作用于试聊台自己的那个网页沙盒会话，碰不到 QQ 对话。
export async function stopChat(sessionId: string): Promise<void> {
  await ab.send('POST', `chat/sessions/${encodeURIComponent(sessionId)}/stop`)
}
export async function clearChatSession(sessionId: string): Promise<void> {
  await ab.send('DELETE', `chat/sessions/${encodeURIComponent(sessionId)}`)
}

export interface OfficeStatus { configured: boolean; qq_enabled: boolean; state: string; evidence: string }
export async function fetchOfficeStatus(): Promise<OfficeStatus> {
  return (await jget('/api/console/dsh/status')).data
}
export async function setOfficeQq(enable: boolean, token: string): Promise<{ qq_enabled: boolean; detail: string }> {
  return (await jsend('/api/console/dsh/config', 'PUT', { qq_enabled: enable }, token)).data
}

// ---------- 后台任务登记 ----------
export interface JobItem { id: string; title: string; status: string; progress: number; detail?: string }
export async function fetchJobs(): Promise<{ items: JobItem[] }> {
  const j = await jget('/api/console/jobs')
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data as { items: JobItem[] }
}

// ---------- 上游版本登记（只读） ----------
export async function fetchUpstream(): Promise<{ current: string; registry: any }> {
  const j = await jget('/api/console/upstream')
  return j as any
}

// ---------- 联网与数据范围 ----------
export interface PrivacyFeature {
  id: string
  name: string
  domains: string[]
  state: 'on' | 'off' | 'controlled' | 'unknown'
  detail: string
}
export async function fetchPrivacy(): Promise<{ features: PrivacyFeature[]; note: string }> {
  const j = await jget('/api/console/privacy')
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data as { features: PrivacyFeature[]; note: string }
}

// ---------- 试聊台图片上传 ----------
export async function uploadChatImage(file: File): Promise<{ path: string; name: string }> {
  const r = await fetchApi(`/api/console/chat/upload/${encodeURIComponent(file.name)}`, {
    method: 'PUT', headers: { 'Content-Type': file.type || 'application/octet-stream' }, body: file,
  }, 60_000)
  const text = await r.text()
  let j: any = {}
  try { j = JSON.parse(text) } catch { throw new Error(`HTTP ${r.status}: ${text.slice(0, 80)}`) }
  if (!r.ok || j.code !== 0) throw new Error(j.message || '上传失败')
  return j.data
}

// ---------- 资料书架：本地文件上传 ----------
export async function uploadKbDocument(kbId: string, file: File, embeddingProvider: string, endpoint: string, token: string): Promise<void> {
  const r = await fetchApi(`/api/console/kb/${encodeURIComponent(kbId)}/documents/${encodeURIComponent(file.name)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/octet-stream', 'X-VL-Current-Token': token,
      'X-VL-Embedding-Provider': encodeURIComponent(embeddingProvider), 'X-VL-Embedding-Endpoint': endpoint }, body: file,
  }, 120_000)
  await parseJson(r)
}

// ---------- 记忆时间线（只读） ----------
export interface MemoryTimelineItem {
  id: number
  type: string
  subject: string
  content: string
  importance?: number | null
  occurred_at?: number | null
  created_at?: number | null
  tags?: string
}
export interface MemoryTimeline {
  available: boolean
  reason?: string
  items: MemoryTimelineItem[]
  total: number
}
export async function deleteMemory(id: number, token: string): Promise<void> {
  const j = await jsend(`/api/console/memory/${id}/delete`, 'POST', undefined, token)
  if (j.code !== 0) throw new Error(j.message || '删除失败')
}
export async function fetchMemoryDaily(date: string, limit = 100): Promise<MemoryTimeline> {
  const j = await jget(`/api/console/memory/daily?date=${encodeURIComponent(date)}&limit=${limit}`)
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data as MemoryTimeline
}
export async function fetchMemoryTimeline(limit = 30, offset = 0, q = ''): Promise<MemoryTimeline> {
  const j = await jget(`/api/console/memory/timeline?limit=${limit}&offset=${offset}&q=${encodeURIComponent(q)}`)
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data as MemoryTimeline
}

// ---------- 用量与成本（B1） ----------
export interface UsageModel { provider_model: string; tokens: number }
export interface UsageProvider { provider_id: string; tokens: number }
export interface UsagePrices {
  currency: string
  models: Record<string, { per_million: number }>
  daily_budget: number
  monthly_budget: number
}
export interface UsageData {
  days: number
  today: { tokens: number; calls: number; cost: number | null }
  range: { tokens: number; calls: number; cost: number | null }
  today_by_model: UsageModel[]
  range_by_provider: UsageProvider[]
  trend: Array<[number, number]>
  prices: UsagePrices
  unpriced_models: string[]
  note: string
}
export async function fetchUsage(days = 7): Promise<UsageData> {
  const j = await jget(`/api/console/usage?days=${days}`)
  if (j.code !== 0) throw new Error(j.message || '读取失败')
  return j.data as UsageData
}
export async function saveUsagePrices(body: UsagePrices): Promise<UsagePrices> {
  const j = await jsend('/api/console/usage/prices', 'PUT', body)
  if (j.code !== 0) throw new Error(j.message || '保存失败')
  return (j.data.prices || body) as UsagePrices
}

// ---------- 轻办公：TXT / CSV / DOCX / XLSX 的查看、确定性计算与导出 ----------
export async function runOffice(body: object, token?: string): Promise<Record<string, unknown>> {
  return (await jsend('/api/console/dsh/office', 'POST', body, token)).data.result
}
