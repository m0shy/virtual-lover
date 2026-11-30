<script setup lang="ts">
// 性格与大脑：左列随 tab 联动（性格列表 / 大脑列表），右列编辑性格或管理思考模型 + 试聊沙盒。
// 这里管理审核过的对话与嵌入模型，不配置本机语音运行时。
import { ref, computed, onMounted, onUnmounted, watch, nextTick, reactive } from 'vue'
import {
  ab, fetchApi, editBrainProvider, stopChat, clearChatSession, uploadChatImage, listBrainModels,
  MODEL_ENDPOINTS, approvedModelBase, availableModel, providerList,
  type AbPersona, type AbProvider,
} from '../api'
import { st, refreshStatusNow } from '../statusStore'
import { ask, askToken } from '../confirm'
import { toast } from '../toast'
import { brainMeta, isVoiceProvider } from '../terms'
import SectionHead from '../components/SectionHead.vue'
import Btn from '../components/Btn.vue'
import Card from '../components/Card.vue'
import Badge from '../components/Badge.vue'
import Tabs from '../components/Tabs.vue'
import Field from '../components/Field.vue'
import Empty from '../components/Empty.vue'
import Icon from '../components/Icon.vue'
import UsagePanel from './UsagePanel.vue'
import Modal from '../components/Modal.vue'
import Drawer from '../components/Drawer.vue'

const props = defineProps<{ initialTab?: string }>()
const tab = ref<'persona' | 'brain' | 'usage'>(props.initialTab === 'brain' ? 'brain' : props.initialTab === 'usage' ? 'usage' : 'persona')
watch(() => props.initialTab, v => {
  if (v === 'brain' || v === 'persona' || v === 'usage') tab.value = v
})

const personas = ref<AbPersona[]>([])
const allProvs = ref<AbProvider[]>([])
const provs = computed(() => allProvs.value.filter(p => !isVoiceProvider(p)))
const fallbackChoices = computed(() => provs.value.filter(p => availableModel(p, 'openai_chat_completion')))
const err = ref('')
const msg = ref('')
const editing = ref<AbPersona | null>(null)
const isNew = ref(false)
const busy = ref('')
const tokens24h = ref<number | null>(null)
const srcKeyOk = ref<Record<string, boolean>>({})
const fallbackIds = ref<string[]>([])
const fallbackSaving = ref(false)

const dispName = (p: { persona_id: string }) => p.persona_id === 'default' ? '出厂性格（未命名）' : p.persona_id
const avatar = (p: AbPersona) => /[\u4e00-\u9fa5A-Za-z0-9]/.test(p.persona_id[0] || '') ? p.persona_id[0].toUpperCase() : '◎'

const load = async () => {
  // 三份清单互不依赖，同时取。性格、大脑两份清单任何一份取不到都算出错（页面主体就靠它们）；
  // 连接配置取不到只是「密钥是否已配置」那一栏退回「见连接配置」，不算出错，也不拖住另外两份。
  const [p, d, ss] = await Promise.allSettled([
    ab.get<AbPersona[]>('personas'),
    ab.get<AbProvider[] | { providers?: AbProvider[] }>('providers'),
    ab.get<{ provider_sources: AbProvider[] }>('provider-sources'),
  ])
  if (p.status === 'fulfilled') personas.value = p.value
  if (d.status === 'fulfilled') allProvs.value = providerList(d.value)
  if (ss.status === 'fulfilled') {
    const list = ss.value?.provider_sources || []
    const m: Record<string, boolean> = Object.create(null)
    const found: Record<string, { api_base: string; type: string }> = Object.create(null)
    for (const s of list || []) {
      if (s && typeof s === 'object' && s.id) {
        const k = s.key
        m[s.id] = !!(Array.isArray(k) ? k.some(x => String(x || '').trim()) : String(k || '').trim())
        found[s.id] = { api_base: String(s.api_base || ''), type: String(s.type || '') }
      }
    }
    srcKeyOk.value = m
    sources.value = found
  } else { srcKeyOk.value = {}; sources.value = {} }
  const failed = p.status === 'rejected' ? p : (d.status === 'rejected' ? d : null)
  if (failed) { err.value = '取不到：' + (failed.reason as Error).message; return }
  err.value = ''
  if (!editing.value && !isNew.value && personas.value.length) openEdit(personas.value[0])
}
const loadUsage = async () => {
  try {
    const d = await ab.get<{ trend?: { total_series?: Array<[number, number]> } }>('stats/provider-tokens?days=1')
    const s = d?.trend?.total_series || []
    tokens24h.value = s.length ? s[s.length - 1][1] : 0
  } catch { tokens24h.value = null }
}
const loadFallback = async () => {
  try {
    const d = await ab.get<any>('config-profiles/default')
    const cfg = d?.config && typeof d.config === 'object' ? d.config : d
    const ids = cfg?.agent_runner?.config?.model?.fallback_provider_ids
    fallbackIds.value = Array.isArray(ids) ? ids.map(String) : []
  } catch { fallbackIds.value = [] }
}
const saveFallback = async () => {
  const selected = fallbackIds.value.filter(id => fallbackChoices.value.some(p => p.id === id))
  const expected_models = Object.fromEntries(fallbackChoices.value.filter(p => selected.includes(p.id)).map(p => [p.id, p.api_base]))
  const destinations = selected.map(id => `${id}：${expected_models[id]}`)
  const token = await askToken(destinations.length
    ? `主模型失败后，对话内容可能发给以下模型：\n${destinations.join('\n')}`
    : '清空备用模型列表？', { okText: '保存备用模型' })
  if (token === null) return
  fallbackSaving.value = true
  try {
    await ab.send('PUT', 'config-profiles/default', {
      agent_runner: { config: { model: { fallback_provider_ids: selected } } },
      expected_models,
    }, token)
    fallbackIds.value = selected
    toast.ok('备用模型顺序已保存——主模型失败时会按顺序切换')
    refreshStatusNow()
  } catch (e) { toast.bad('保存失败：' + (e as Error).message) }
  fallbackSaving.value = false
}
const createNew = () => { isNew.value = true; editing.value = { persona_id: '', system_prompt: '', begin_dialogs: [] }; msg.value = '' }
const openEdit = (p: AbPersona) => { isNew.value = false; editing.value = JSON.parse(JSON.stringify(p)); msg.value = '' }
const save = async () => {
  const p = editing.value
  if (!p || !p.persona_id.trim()) { toast.bad('名字不能为空'); return }
  const body = { persona_id: p.persona_id.trim(), system_prompt: p.system_prompt || '', begin_dialogs: p.begin_dialogs || [] }
  const token = await askToken(`保存性格「${body.persona_id}」？`, { okText: '保存性格' })
  if (token === null) return
  try {
    if (isNew.value) await ab.send('POST', 'personas', body, token)
    else await ab.send('PUT', `personas/${encodeURIComponent(p.persona_id)}`, body, token)
    toast.ok(`已保存性格「${dispName(p)}」`); editing.value = null
  } catch (e) { toast.bad(`保存失败：${(e as Error).message}`) }
  await load()
}
const remove = async (p: AbPersona) => {
  const token = await askToken(`删除性格「${dispName(p)}」？不可撤销。`, { danger: true, okText: '删除' })
  if (token === null) return
  try { await ab.send('DELETE', `personas/${encodeURIComponent(p.persona_id)}`, undefined, token); toast.ok('已删除') }
  catch (e) { toast.bad(`删除失败：${(e as Error).message}`) }
  if (editing.value?.persona_id === p.persona_id) editing.value = null
  await load()
}
const toggleBrain = async (p: AbProvider) => {
  const enabled = !p.enable
  if (enabled && !approvedModelBase(p.api_base)) return
  const token = await askToken(enabled ? `启用「${p.id}」？后续请求可能向 ${p.api_base} 发送内容。`
    : `停用「${p.id}」？依赖它的功能可能暂停。`, { okText: enabled ? '启用' : '停用' })
  if (token === null) return
  busy.value = p.id
  try {
    await ab.send('PATCH', `providers/${encodeURIComponent(p.id)}/enabled`, { enabled, ...(enabled ? { expected_endpoint: p.api_base } : {}) }, token)
    toast.ok(`「${p.id}」已${p.enable ? '停用' : '启用'}`)
  } catch (e) { toast.bad(`切换失败：${(e as Error).message}`) }
  await load(); busy.value = ''
}
const testBrain = async (p: AbProvider) => {
  if (!p.enable || !approvedModelBase(p.api_base)) return
  const token = await askToken(`向 ${p.api_base} 发起「${p.id}」的连接测试，并使用该连接的 API Key？`, { okText: '测试连接' })
  if (token === null) return
  busy.value = p.id; msg.value = `正在测试 ${p.id}…`
  try {
    await ab.send('POST', `providers/${encodeURIComponent(p.id)}/test`, { expected_endpoint: p.api_base }, token)
    msg.value = `测试 ${p.id}：通过`
    toast.ok(`${p.id} 测试通过`)
  } catch (e) { msg.value = `测试 ${p.id}：失败 · ${(e as Error).message}`; toast.bad(`${p.id} 测试失败`) }
  busy.value = ''
}
const keyState = (p: AbProvider): string => {
  if (p.key && p.key.length && p.key.some(k => String(k || '').trim())) return '已配置'
  if (p.provider_source_id) return srcKeyOk.value[p.provider_source_id] === undefined
    ? '见连接配置' : (srcKeyOk.value[p.provider_source_id] ? '已配置' : '未配置')
  return '未配置'
}
const focusBrain = (id: string) => {
  const el = document.getElementById('brain-' + id)
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    el.classList.remove('flash')
    void (el as HTMLElement).offsetWidth
    el.classList.add('flash')
  }
}

const newBrain = ref({ open: false, name: '', base: String(MODEL_ENDPOINTS[0].base), type: 'openai_chat_completion', key: '', model: '' })
const creating = ref(false)
const sources = ref<Record<string, { api_base: string; type: string }>>({})
const modelOptions = ref<string[]>([])
const loadingModels = ref(false)
const pullModels = async () => {
  const { base, key } = newBrain.value
  if (!approvedModelBase(base) || !key.trim()) { toast.info('先选择服务商并输入 Key'); return }
  const token = await askToken(`将输入的 API Key 发给 ${base} 以查询模型列表？`, { okText: '查询列表' })
  if (token === null) return
  loadingModels.value = true
  try {
    const models = await listBrainModels(base, key.trim(), token)
    if (newBrain.value.base === base) modelOptions.value = models
    if (!modelOptions.value.length) toast.info('该服务未返回模型列表——直接手填模型名即可')
  } catch { modelOptions.value = []; toast.info('模型列表拉取失败——请手动填写模型名') }
  loadingModels.value = false
}
const openNewBrain = () => {
  newBrain.value = { open: true, name: '', base: MODEL_ENDPOINTS[0].base, type: 'openai_chat_completion', key: '', model: '' }
  modelOptions.value = []
  msg.value = ''
}
const closeNewBrain = () => { newBrain.value.open = false; newBrain.value.key = '' }
const reuseSource = computed(() => {
  const f = newBrain.value
  const saved = sources.value[`${f.name.trim()}_source`]
  return !!saved && saved.api_base === f.base && saved.type === f.type
})
const createBrain = async () => {
  const f = { ...newBrain.value }
  const existing = reuseSource.value
  if (!f.name.trim() || !approvedModelBase(f.base) || !f.model.trim() || (!existing && !f.key.trim())) {
    toast.bad('填写名字、服务商、模型和 API Key（已有连接可复用）'); return
  }
  const token = await askToken(existing ? `为 ${f.base} 的现有连接添加模型？不会更换已有 Key。`
    : `将 ${f.base} 与 API Key 保存为新连接？模型默认停用。`, { okText: '保存连接' })
  if (token === null) return
  creating.value = true
  newBrain.value.key = ''
  const sid = `${f.name.trim()}_source`
  let sourceCreated = existing
  try {
    if (!existing) await ab.send('POST', 'provider-sources', {
      config: {
        id: sid, provider: 'openai', type: f.type,
        api_base: f.base, key: [f.key.trim()], timeout: 120,
      },
    }, token)
    sourceCreated = true
    await ab.send('POST', 'providers', {
      id: f.name.trim(), provider_source_id: sid, enable: false, model: f.model.trim(), expected_endpoint: f.base,
    }, token)
    toast.ok(`「${f.name.trim()}」已接入，当前停用`)
    closeNewBrain()
  } catch (e) {
    toast.bad(`接入未完成：${(e as Error).message}${sourceCreated ? '；连接已保留，可复用后重试。' : ''}`)
  }
  creating.value = false
  await load()
}

const rmBrain = async (p: AbProvider) => {
  const token = await askToken(`删除模型「${p.id}」？它的连接和其他模型会保留。`, { danger: true, okText: '删除模型' })
  if (token === null) return
  try {
    await ab.send('DELETE', `providers/${encodeURIComponent(p.id)}`, undefined, token)
    toast.ok(`「${p.id}」已删除`)
  } catch (e) { toast.bad('删除失败：' + (e as Error).message) }
  await load()
}

// 编辑大脑：模型名在模型条目上；地址、Key、超时是它的连接配置。真 Key 永远到不了浏览器，输入框留空就是不改。
const edit = ref({ open: false, p: null as AbProvider | null, model: '', timeout: '', key: '', saving: false, err: '' })
const closeEditBrain = () => { edit.value.open = false; edit.value.key = '' }
const EDIT_FIELD = { model: '模型', api_base: 'API 地址', timeout: '超时', key: 'Key' } as const
const openEditBrain = (p: AbProvider) => {
  edit.value = {
    open: true, p, model: String(p.model || ''),
    timeout: p.timeout === undefined || p.timeout === null ? '' : String(p.timeout), key: '', saving: false, err: '',
  }
}
// 同一个连接配置还被几个别的大脑用着：改地址 / Key / 超时它们会一起变，保存前说清楚
const sharedCount = computed(() => {
  const sid = edit.value.p?.provider_source_id
  return sid ? allProvs.value.filter(x => x.id !== edit.value.p?.id && x.provider_source_id === sid).length : 0
})
const keyPlaceholder = computed(() => {
  const p = edit.value.p
  if (!p) return ''
  const state = keyState(p)
  return state === '未配置' ? '还没有 Key——粘贴后保存' : state === '已配置' ? '已配置——留空表示不修改' : '留空表示不修改'
})
const saveEditBrain = async () => {
  const e = edit.value
  const p = e.p
  if (!p || e.saving) return
  e.err = ''
  // 只提交真的动过的字段；没动的不重发，服务端也就不会去改它
  const changes: Parameters<typeof editBrainProvider>[1] = {}
  const model = e.model.trim()
  if (model !== String(p.model || '')) changes.model = model
  const base = p.api_base
  const timeoutText = e.timeout.trim()
  const before = p.timeout === undefined || p.timeout === null ? '' : String(p.timeout)
  if (timeoutText !== before) {
    const seconds = Number(timeoutText)
    if (!timeoutText || !Number.isFinite(seconds) || seconds < 5 || seconds > 600) {
      e.err = '超时要填 5 到 600 之间的秒数'; return
    }
    changes.timeout = seconds
  }
  if (e.key.trim()) changes.key = e.key.trim()
  const names = Object.keys(changes)
  if (!names.length) { edit.value.open = false; toast.info('没有改动'); return }
  if (!approvedModelBase(base)) { e.err = '仅支持列出的 HTTPS 服务商'; return }
  const token = await askToken(`保存「${p.id}」指向的连接：${base}？${sharedCount.value ? ` 还有 ${sharedCount.value} 个模型共用此连接。` : ''}`, { okText: '保存模型' })
  if (token === null) return
  e.saving = true
  e.key = ''
  try {
    const d = await editBrainProvider(p.id, changes, base, token)
    toast.ok(`「${brainMeta(p).name}」已保存，立即生效`)
    msg.value = `编辑 ${p.id}：${d.changed.map(k => EDIT_FIELD[k as keyof typeof EDIT_FIELD] || k).join('、')}已更新，立即生效`
      + (d.key_changed ? '（Key 已更换）' : '')
    edit.value.open = false
    await load()
    refreshStatusNow()
  } catch (err2) { e.err = (err2 as Error).message }
  e.saving = false
}

// 试聊调试台（webchat 通道，不进 QQ 记录）：回复是流式推送的，来一段贴一段；管家要是不支持流式，就是整段一次到。
// 这条流里的帧（以 AstrBot 4.29 网页通道的实际实现为准）：
//   {"type":"plain","data":…,"streaming":…,"chain_type":…}
//     chain_type 为空                              正文。streaming 为 true 是增量，往后接；否则是整段，
//                                                   替换正在累积的这一段（上游保存消息时就是这样合并的）
//     chain_type 为 reasoning                      思考过程，单独放
//     chain_type 为 tool_call / tool_call_result   工具调用和结果。它们也是 Json 组件、同样被标成 plain 推过来，
//                                                   正文是一串 JSON：不进回复，只记一笔调用了几次
//   {"type":"end"} 这一轮结束；{"type":"error"} 出错；其余（session_id、complete、message_saved…）不用管
interface LabMsg { role: 'me' | 'her'; text: string; think?: string; tools?: number; ms?: number; stopped?: boolean; error?: boolean }
const LAB_SESSION = 'webchat!astrbot!console_lab'      // 试聊台专用的沙盒会话
const labOpen = ref(false)
const labMsgs = ref<LabMsg[]>([])
const labInput = ref('')
const labFile = ref<HTMLInputElement | null>(null)
const labImageFile = ref<HTMLInputElement | null>(null)
const labAttachment = ref<{ path: string; name: string } | null>(null)
const labUploading = ref(false)
const labBusy = ref(false)
const labElapsed = ref(0)                              // 这一回复到现在的秒数
const labBox = ref<HTMLElement | null>(null)
let labCtl: AbortController | null = null
let labStopping = false
let labTimer = 0
const scrollLab = async () => {
  await nextTick()
  const el = labBox.value
  if (el) el.scrollTop = el.scrollHeight
}
const openLab = () => {
  labOpen.value = true
  if (!labMsgs.value.length)
    labMsgs.value.push({ role: 'her', text: '这里是试聊沙盒——对话不会进入 QQ 记录，随时发一句话测测思维状态。' })
  void scrollLab()
}
const uploadLabImage = async (e: Event) => {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  labUploading.value = true
  try { labAttachment.value = await uploadChatImage(file); toast.ok('图片已附上，发送时会一起交给大脑') }
  catch (err2) { toast.bad('图片上传失败：' + (err2 as Error).message) }
  labUploading.value = false
  ;(e.target as HTMLInputElement).value = ''
}
const labSend = async () => {
  const text = labInput.value.trim()
  if ((!text && !labAttachment.value) || labBusy.value) return
  const targets = [...new Set(provs.value.filter(p => p.enable && p.type === 'openai_chat_completion').map(p => p.api_base || p.id))]
  if (!await ask(`将试聊内容${labAttachment.value ? '和附图' : ''}交给当前模型？配置中的对话连接：\n${targets.join('\n') || '未读到，请先检查模型配置。'}`, { okText: '发送试聊' })) return
  labInput.value = ''
  labMsgs.value.push({ role: 'me', text })
  const reply = reactive<LabMsg>({ role: 'her', text: '' })
  labMsgs.value.push(reply)
  labBusy.value = true
  labStopping = false
  const started = performance.now()
  window.clearInterval(labTimer)
  labTimer = window.setInterval(() => { labElapsed.value = (performance.now() - started) / 1000 }, 100)
  const ctl = new AbortController()
  labCtl = ctl
  let done = ''                   // 已经说定的部分：被思考或工具调用打断之前的正文
  let pending = ''                // 正在累积的这一段
  let think = ''
  let tools = 0
  const flush = () => { done += pending; pending = '' }
  const paint = () => { reply.text = done + pending; reply.think = think; reply.tools = tools || undefined }
  try {
    // 这是一条流式回复，不给整体超时（本地模型出第一个字可能要等一会儿）；401 照样走统一的上锁处理
    const r = await fetchApi('/api/console/astrbot/chat', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: labAttachment.value
        ? [{ type: 'plain', text }, { type: 'image', path: labAttachment.value.path }]
        : text, session_id: LAB_SESSION, username: 'astrbot', enable_streaming: true }),
      // eslint-disable-next-line no-undef
      signal: ctl.signal,
    }, 0)
    const isStream = (r.headers.get('content-type') || '').includes('text/event-stream')
    if (!r.ok || !isStream) {
      // 状态码不对，或者管家没给数据流而是直接回了一句话（多半是请求有问题）：把原因带出来
      let why = ''
      try { why = String((await r.json()).message || '') } catch { /* 不是 JSON：只报状态码 */ }
      throw new Error(why || 'HTTP ' + r.status)
    }
    if (!r.body) throw new Error('没有数据流')
    const reader = r.body.getReader()
    const dec = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()              // 点「停止」时这里抛 AbortError
      if (done) break
      buf = (buf + dec.decode(value, { stream: true })).replace(/\r/g, '')
      const frames = buf.split('\n\n')
      buf = frames.pop() || ''
      for (const frame of frames) {
        const data = frame.split('\n').find(l => l.startsWith('data:'))
        if (!data) continue                                     // 心跳是注释行（: heartbeat），没有 data
        let ev: any
        try { ev = JSON.parse(data.slice(5)) } catch { continue }
        if (ev.type === 'error') throw new Error(String(ev.data || '生成失败'))
        if (ev.type !== 'plain' || typeof ev.data !== 'string') continue
        if (ev.chain_type === 'reasoning') { flush(); think += ev.data }
        else if (ev.chain_type === 'tool_call' || ev.chain_type === 'tool_call_result') {
          flush()                                      // 工具前后的正文各算一段，拼起来才是完整的回复
          if (ev.chain_type === 'tool_call' && ev.data.trimStart().startsWith('{')) tools++
        }
        else if (ev.streaming === true) pending += ev.data                   // 流式增量：往后接
        else if (ev.data) pending = ev.data                                    // 非流式整段：替换这一段；空串不算，免得把已经流出来的字抹掉
        paint()
      }
      if (frames.length) void scrollLab()
    }
    if (!reply.text && !reply.think && !labStopping) {
      reply.text = tools ? '（调用了工具，但没有返回文字）' : '（没有返回文字——请检查大脑是否已启用）'
    }
  } catch (e) {
    if (labStopping) reply.stopped = true
    else { reply.error = true; reply.text = '大脑未响应：' + (e as Error).message }
  }
  reply.ms = Math.max(0, Math.round(performance.now() - started))
  labAttachment.value = null
  window.clearInterval(labTimer)
  labBusy.value = false
  labCtl = null
  void scrollLab()
}
const importLabFile = async (e: Event) => {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (file.size > 200 * 1024) { toast.bad('文本文件最多 200 KB'); return }
  try {
    const text = await file.text()
    labInput.value = `【文件：${file.name}】\n${text}`.slice(0, 20000)
    toast.ok('文本已填入输入框，确认后发送')
  } catch { toast.bad('这个文件读不出来') }
  ;(e.target as HTMLInputElement).value = ''
}
const labStop = async () => {
  labStopping = true
  labCtl?.abort()                                               // 先不再读，界面立刻停下来
  await stopChat(LAB_SESSION).catch(() => {})                   // 再让管家那边也停下，不再白跑；沙盒还没建起来时它说不存在，不用管
}
// 清空记录：屏幕上的，和伴生体在沙盒里记住的这段上下文一起清掉，下次从零聊。只动试聊台自己的沙盒会话。
const labClear = async () => {
  if (labBusy.value) await labStop()
  labMsgs.value = []
  await clearChatSession(LAB_SESSION).catch(() => {})
}
const labClose = () => {
  labOpen.value = false
  if (labBusy.value) void labStop()                             // 没人看了就别让它继续跑
}
onMounted(() => { load(); loadUsage(); loadFallback() })
onUnmounted(() => {
  window.clearInterval(labTimer)
  labStopping = true
  labCtl?.abort()
  if (labBusy.value) void stopChat(LAB_SESSION).catch(() => {})   // 没人看了：让它也停下，别接着白跑
})
</script>

<template>
  <SectionHead title="性格 & 大脑" sub="写它的性格设定、接上思考模型，还能随时在试聊台里聊两句试试看。">
    <template #right><Tabs v-model="tab" :tabs="[{ key: 'persona', label: '性格设定' }, { key: 'brain', label: '大脑模型' }, { key: 'usage', label: '用量与成本' }]" /></template>
  </SectionHead>

  <div class="l-work">
    <Card class="plist">
      <template v-if="tab === 'persona'">
        <div class="pl-head">
          <span>{{ personas.length }} 份性格</span>
          <Btn variant="primary" @click="createNew"><Icon name="plus" :size="14" />新建</Btn>
        </div>
        <div v-for="p in personas" :key="p.persona_id" class="pitem" :class="{ cur: editing?.persona_id === p.persona_id }"
             role="button" tabindex="0" @click="openEdit(p)" @keydown.enter="openEdit(p)"
             @keydown.space.prevent="openEdit(p)">
          <span class="pava">{{ avatar(p) }}</span>
          <div class="pm"><b>{{ dispName(p) }}</b><span class="pv">{{ (p.system_prompt || '（空）').slice(0, 22) }}…</span></div>
          <button class="pdel" aria-label="删除性格" @click.stop="remove(p)"><Icon name="trash" :size="13" /></button>
        </div>
        <Empty v-if="!personas.length && !err" icon="rest" text="“我还没有自我说明书”" sub="写下第一段性格设定，让它知道自己是谁、以什么节奏观察世界。" />
      </template>
      <template v-else-if="tab === 'brain'">
        <div class="pl-head"><span>{{ provs.length }} 个大脑</span></div>
        <div v-for="p in provs" :key="p.id" class="pitem" role="button" tabindex="0"
             @click="focusBrain(p.id)" @keydown.enter="focusBrain(p.id)"
             @keydown.space.prevent="focusBrain(p.id)">
          <span class="pava" :class="{ on: p.enable }">{{ p.enable ? '●' : '○' }}</span>
          <div class="pm"><b>{{ brainMeta(p).name }}</b><span class="pv">{{ p.enable ? '使用中' : '备用' }} · {{ p.model || '未设模型' }}</span></div>
        </div>
        <Empty v-if="!provs.length && !err" icon="rest" text="还没有接入大脑" sub="在右侧卡片接入第一个思考模型。" />
      </template>
    </Card>

    <template v-if="tab === 'persona'">
      <Card class="pedit">
        <template v-if="editing">
          <h3>{{ isNew ? '新建性格' : '编辑 ' + dispName(editing) }}</h3>
          <Field label="代号 / 名字" v-model="editing.persona_id" :disabled="!isNew" />
          <Field label="性格说明书" type="textarea" v-model="editing.system_prompt" />
          <div class="acts"><Btn variant="primary" @click="save">保存</Btn><Btn @click="editing = null">取消</Btn></div>
        </template>
        <Empty v-else icon="rest" text="性格编辑台" sub="从左侧选择一份性格进行调整&#10;性格说明书决定了伴生体的语调、边界与自我认知" />
      </Card>
    </template>

    <template v-else-if="tab === 'brain'">
      <div class="brains">
        <Card v-for="p in provs" :id="'brain-' + p.id" :key="p.id" :active="p.enable" :class="{ off: !p.enable }">
          <div class="row1">
            <b>{{ brainMeta(p).name }}</b>
            <span v-if="p.enable && brainMeta(p).kind !== '记忆引擎'"
                  class="rl" :class="st?.brain.state === 'ready' ? 'on' : 'rest'">
              {{ st?.brain.state === 'ready' ? '清醒中' : '休眠中' }}
            </span>
            <Badge :tone="p.enable ? 'ok' : 'mute'">{{ p.enable ? '使用中' : '备用' }}</Badge>
          </div>
          <p class="meta">{{ brainMeta(p).kind }}{{ brainMeta(p).provider ? ' · ' + brainMeta(p).provider : '' }} · 模型 {{ p.model || '（未设）' }} · 密钥 {{ keyState(p) }}
            <template v-if="p.enable && tokens24h !== null"> · 今日 {{ tokens24h.toLocaleString() }} tokens</template></p>
          <p v-if="p.api_base || p.timeout" class="meta sub">{{ p.api_base }}<template v-if="p.timeout"> · 超时 {{ p.timeout }} 秒</template></p>
          <div class="acts">
            <Btn v-if="!p.enable" variant="primary" :disabled="!approvedModelBase(p.api_base)" :loading="busy === p.id" @click="toggleBrain(p)">启用</Btn>
            <Btn v-else :loading="busy === p.id" @click="toggleBrain(p)">停用</Btn>
            <Btn @click="openEditBrain(p)">编辑</Btn>
            <Btn :loading="busy === p.id" :disabled="!p.enable || !approvedModelBase(p.api_base)" @click="testBrain(p)">测试</Btn>
            <Btn variant="danger" @click="rmBrain(p)">删除</Btn>
          </div>
        </Card>
        <Card class="ghostcard" hoverable role="button" tabindex="0" @click="openNewBrain" @keydown.enter="openNewBrain">
          <div class="row1"><span class="g-ic"><Icon name="plus" :size="18" /><b>接入新大脑</b></span></div>
          <p class="meta">DeepSeek · OpenAI · 火山方舟</p>
        </Card>
        <!-- 这张卡片别再挂 lab 类：抽屉里的内容容器也叫 .lab（高 100%、最小 420px），挂在卡片上会把它撑成一个大空框 -->
        <Card class="ghostcard" hoverable role="button" tabindex="0" @click="openLab" @keydown.enter="openLab">
          <div class="row1"><span class="g-ic"><Icon name="chat" :size="18" /><b>试聊调试台</b></span></div>
          <p class="meta">独立沙盒通道，不进入 QQ 聊天记录——随时说句话验证思维与性格效果</p>
        </Card>
        <Card class="fallback-card" data-testid="brain-fallback">
          <div class="c-h">故障切换 · 备用模型</div>
          <p class="c-m">主模型请求失败时，管家按这里的顺序切到备用模型。只选对话模型，不选语音/记忆引擎。</p>
          <label v-for="p in fallbackChoices" :key="'fb-' + p.id" class="fb-row">
            <input v-model="fallbackIds" type="checkbox" :value="p.id" />
            <span>{{ brainMeta(p).name }}</span>
            <span class="fb-model">{{ p.model || '未设模型' }}</span>
          </label>
          <div class="acts"><Btn :loading="fallbackSaving" @click="saveFallback">保存备用顺序</Btn></div>
        </Card>
        <Card class="console"><div class="c-h">连接测试输出</div><p class="c-m">{{ msg || '点击任意「测试」，向模型发一次真实探活，结果显示在这里。' }}</p></Card>
      </div>
    </template>

    <template v-else>
      <UsagePanel embedded />
    </template>
  </div>

  <Modal :open="newBrain.open" title="接入新大脑" @close="closeNewBrain">
    <div class="nb">
      <label class="nb-lb">服务商
        <select v-model="newBrain.base" @change="newBrain.key = ''; modelOptions = []">
          <option v-for="p in MODEL_ENDPOINTS" :key="p.base" :value="p.base">{{ p.name }}</option>
        </select>
      </label>
      <label class="nb-lb">模型用途
        <select v-model="newBrain.type"><option value="openai_chat_completion">对话</option><option value="openai_embedding">资料索引（嵌入）</option></select>
      </label>
      <Field label="起个名字（如 my-brain）" v-model="newBrain.name" placeholder="my-brain" />
      <label v-if="!reuseSource" class="nb-lb">API Key
        <input v-model="newBrain.key" type="password" class="nb-min nb-full" autocomplete="off" placeholder="粘贴你的密钥" />
      </label>
      <p v-else class="nb-tip">复用已有连接，不替换其密钥。</p>
      <div class="nb-model">
        <label class="nb-lb">模型名
          <div class="nb-mrow">
            <input v-model="newBrain.model" class="nb-min" placeholder="服务商提供的模型名"
                   :list="modelOptions.length ? 'vl-model-opts' : undefined" />
            <datalist v-if="modelOptions.length" id="vl-model-opts">
              <option v-for="m in modelOptions" :key="m" :value="m" />
            </datalist>
            <Btn v-if="!reuseSource" :loading="loadingModels" @click="pullModels">拉取列表</Btn>
          </div>
        </label>
      </div>
      <p class="nb-tip">接入后默认停用——先「测试」通过再启用，不影响当前运行中的大脑。</p>
    </div>
    <template #foot>
      <Btn variant="primary" :loading="creating" @click="createBrain">接入</Btn>
      <Btn @click="closeNewBrain">取消</Btn>
    </template>
  </Modal>

  <Modal :open="edit.open" :title="`编辑${edit.p ? '「' + brainMeta(edit.p).name + '」' : '大脑'}`" @close="closeEditBrain">
    <div class="nb">
      <Field label="模型名" v-model="edit.model" placeholder="直接填服务商给出的模型名" />
      <label class="nb-lb">API 地址
        <input :value="edit.p?.api_base || '未核验'" readonly />
      </label>
      <Field label="超时（秒）" v-model="edit.timeout" placeholder="120（5 到 600 之间）" />
      <label class="nb-lb">API Key
        <input v-model="edit.key" type="password" class="nb-min nb-full" autocomplete="off" :placeholder="keyPlaceholder" />
      </label>
      <p class="nb-tip">Key 留空不会改动已经保存的密钥——它从头到尾不会出现在这个页面里。保存后立即生效，不用重启管家。</p>
      <p v-if="sharedCount" class="nb-tip warn">
        API 地址、Key 和超时是这个大脑的连接配置：同一个服务商下还有 {{ sharedCount }} 个大脑在共用，会一起变。
      </p>
      <p v-if="edit.err" class="nb-err" role="alert">{{ edit.err }}</p>
    </div>
    <template #foot>
      <Btn variant="primary" :loading="edit.saving" @click="saveEditBrain">保存</Btn>
      <Btn @click="closeEditBrain">取消</Btn>
    </template>
  </Modal>

  <Drawer :open="labOpen" title="试聊调试台" width="480px" @close="labClose">
    <div class="lab">
      <div ref="labBox" class="lab-msgs" aria-live="polite">
        <div v-for="(m, i) in labMsgs" :key="i" class="lb" :class="[m.role, { err: m.error }]">
          <details v-if="m.think" class="think">
            <summary>想了想 · {{ m.think.length }} 字</summary>
            <div class="think-body">{{ m.think }}</div>
          </details>
          <span v-if="m.text || m.role === 'me'" class="txt">{{ m.text }}</span>
          <span v-else class="txt dim">思考中…</span><span v-if="i === labMsgs.length - 1 && labBusy" class="caret" aria-hidden="true">▍</span>
          <span v-if="m.tools" class="stamp tool">中途调用了工具 {{ m.tools }} 次</span>
          <span v-if="m.ms !== undefined" class="stamp">{{ m.stopped ? '已停止 · ' : m.error ? '没收到回复 · ' : '' }}{{ (m.ms / 1000).toFixed(1) }} 秒</span>
          <span v-else-if="i === labMsgs.length - 1 && labBusy" class="stamp">{{ labElapsed.toFixed(1) }} 秒</span>
        </div>
      </div>
      <div class="lab-bar">
        <p class="lab-tip">走独立沙盒通道：不占 QQ 消息、不写入 QQ 聊天记录。</p>
        <Btn v-if="labMsgs.length" variant="flat" @click="labClear"><Icon name="eraser" :size="13" />清空记录</Btn>
        <input ref="labFile" type="file" accept=".txt,.md,.csv,.json,.log" hidden @change="importLabFile" />
        <input ref="labImageFile" type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden @change="uploadLabImage" />
        <Btn variant="flat" :loading="labUploading" @click="labImageFile?.click()"><Icon name="chat" :size="13" />附图</Btn>
        <Btn variant="flat" @click="labFile?.click()"><Icon name="archive" :size="13" />导入文本</Btn>
      </div>
      <div class="lab-in">
        <input v-model="labInput" placeholder="输入一句测试消息…" :disabled="labBusy" @keydown.enter="labSend" />
        <Btn v-if="labBusy" variant="danger" @click="labStop"><Icon name="stop" :size="12" />停止</Btn>
        <Btn v-else variant="primary" @click="labSend">发送</Btn>
      </div>
    </div>
  </Drawer>
</template>

<style scoped>
.plist { display: flex; flex-direction: column; gap: 4px; padding: var(--sp-2); }
.pl-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 6px 8px; font-size: var(--fs-1); color: var(--text-faint); font-weight: 600;
}
.pitem {
  display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: var(--r-s);
  cursor: pointer; border: 1px solid transparent; transition: all var(--dur-1) var(--ease);
}
.pitem:hover { background: var(--surface-2); }
.pitem.cur { border-color: var(--accent-line); background: var(--surface-tint); box-shadow: var(--shadow-1); }
.pava {
  width: 34px; height: 34px; border-radius: 50%; background: var(--accent-soft);
  color: var(--accent-deep); font-weight: 700; display: grid; place-items: center;
  font-size: var(--fs-2); flex: none;
}
.pava.on { color: var(--ok); background: var(--ok-soft); }
.rl { font-size: var(--fs-0); display: inline-flex; align-items: center; gap: 5px; }
.rl::before { content: ''; width: 7px; height: 7px; border-radius: 50%; }
.rl.on { color: var(--ok); } .rl.on::before { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); animation: breathe 2.8s infinite; }
.rl.rest { color: var(--warn); } .rl.rest::before { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); }
.brains .card.flash { animation: brainflash 1.1s var(--ease); }
@keyframes brainflash {
  0% { box-shadow: 0 0 0 4px var(--accent-ring); }
  100% { box-shadow: var(--shadow-1); }
}
.pm { display: flex; flex-direction: column; min-width: 0; }
.pm b { font-size: var(--fs-2); color: var(--text); }
.pv { font-size: var(--fs-0); color: var(--text-faint); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pdel {
  margin-left: auto; border: 0; background: none; color: var(--text-faint);
  cursor: pointer; padding: 6px; border-radius: var(--r-s);
}
.pdel:hover { color: var(--bad); background: var(--bad-soft); }
.pedit { min-height: 320px; }
.pedit h3 { color: var(--accent-deep); margin: 0 0 var(--sp-3); font-size: var(--fs-3); }
.pedit :deep(.field) { margin-bottom: var(--sp-3); }
.acts { display: flex; gap: var(--sp-1); margin-top: var(--sp-2); flex-wrap: wrap; }
.brains { display: flex; flex-direction: column; gap: var(--sp-3); }
.row1 { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.g-ic { display: inline-flex; align-items: center; gap: 8px; color: var(--accent-deep); }
.meta { color: var(--text-dim); font-size: var(--fs-1); margin: 6px 0 0; }
.meta.sub { margin-top: 2px; font-family: var(--font-mono); font-size: var(--fs-0); word-break: break-all; }
.off { opacity: 0.78; }
.ghostcard { border-style: dashed; background: var(--grad-tint); }
.console .c-h { font-size: var(--fs-0); font-weight: 700; color: var(--text-faint); letter-spacing: 0.08em; }
.fb-row { display: flex; align-items: center; gap: 8px; padding: 6px 2px; font-size: var(--fs-1); color: var(--text); }
.fb-row input { accent-color: var(--accent); }
.fb-model { margin-left: auto; color: var(--text-faint); font-size: var(--fs-0); font-family: var(--font-mono); }
.console .c-m { font-family: var(--font-mono); font-size: var(--fs-1); color: var(--text-dim); margin: 6px 0 0; white-space: pre-wrap; }

.nb { display: flex; flex-direction: column; gap: var(--sp-3); }
.nb-lb { display: block; font-size: var(--fs-1); font-weight: 600; color: var(--text-dim); }
.nb-lb select {
  display: block; width: 100%; margin-top: 6px;
  background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: 9px 12px; font-size: var(--fs-2); font-family: inherit;
}
.nb-tip { font-size: var(--fs-1); color: var(--text-faint); line-height: 1.6; margin: 0; }
.nb-tip.warn { color: var(--warn); }
.nb-err { font-size: var(--fs-1); color: var(--bad); margin: 0; }
.nb-full { display: block; width: 100%; margin-top: 6px; }
.nb-model .nb-mrow { display: flex; gap: var(--sp-1); margin-top: 6px; }
.nb-min {
  flex: 1; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: 9px 12px; font-size: var(--fs-2); font-family: inherit;
}
.nb-min:focus { border-color: var(--accent-main); outline: none; }

.lab { display: flex; flex-direction: column; height: 100%; min-height: 420px; }
.lab-msgs { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: var(--sp-2); padding-bottom: var(--sp-3); }
.lb {
  max-width: 84%; padding: 10px 14px; border-radius: 14px;
  font-size: var(--fs-2); line-height: 1.7; white-space: pre-wrap; word-break: break-word;
}
.lb.her {
  font-family: var(--font-voice);
  background: var(--grad-tint); border: 1px solid var(--bubble-line);
  border-bottom-left-radius: 5px; align-self: flex-start;
}
.lb.me {
  background: var(--surface-solid); border: 1px solid var(--line);
  border-bottom-right-radius: 5px; align-self: flex-end;
}
.lb.err { border-color: var(--bad-line); }
.lb .txt.dim { color: var(--text-faint); animation: breathe 1.4s infinite; }
.lb .caret { color: var(--accent); animation: breathe 0.9s infinite; }
.lb .stamp {
  display: block; margin-top: 4px; font-family: var(--font-mono);
  font-size: var(--fs-0); color: var(--text-faint);
}
.lb .stamp.tool { color: var(--accent-deep); }
.think { margin-bottom: 6px; font-family: var(--font-mono); font-size: var(--fs-0); color: var(--text-faint); }
.think summary { cursor: pointer; }
.think-body {
  margin-top: 4px; padding: 6px 10px; border-left: 2px solid var(--line);
  white-space: pre-wrap; max-height: 160px; overflow: auto; line-height: 1.6;
}
.lab-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.lab-bar .lab-tip { margin: 0; }
.lab-in { display: flex; gap: var(--sp-1); }
.lab-in input {
  flex: 1; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-p); padding: 9px 16px; font-size: var(--fs-2); font-family: inherit;
}
.lab-in input:focus { border-color: var(--accent-main); outline: none; }
.lab-tip { color: var(--text-faint); font-size: var(--fs-0); margin: var(--sp-2) 0 0; }
</style>
