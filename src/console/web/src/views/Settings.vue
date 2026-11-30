<script setup lang="ts">
// 日常配置只提交改动过的白名单字段，不能整份回写中枢配置。
import { ref, computed, onMounted, watch } from 'vue'
import { ab, fetchGateToken, saveGateToken, fetchGuardProactive, setGuardProactive, fetchPrivacy, fetchUpstream, fetchJobs, type PrivacyFeature, type JobItem } from '../api'
import { refreshStatusNow } from '../statusStore'
import { toast } from '../toast'
import { askToken } from '../confirm'
import SectionHead from '../components/SectionHead.vue'
import Card from '../components/Card.vue'
import Badge from '../components/Badge.vue'
import Btn from '../components/Btn.vue'
import Tabs from '../components/Tabs.vue'
import Icon from '../components/Icon.vue'

const props = defineProps<{ embedded?: boolean; mode?: 'switches' | 'system' }>()
const tab = ref<'switches' | 'system'>(props.mode || 'switches')
watch(() => props.mode, m => { if (m) tab.value = m })

const version = ref<any>(null)
const storage = ref<any>(null)
const cleaning = ref(false)
const gateEnabled = ref<boolean | null>(null)
const gateDraft = ref('')
const gateSaving = ref(false)
const privacy = ref<{ features: PrivacyFeature[]; note: string } | null>(null)
const upstream = ref<any>(null)
const jobs = ref<JobItem[]>([])

const loadGate = async () => {
  try {
    const d = await fetchGateToken()
    gateEnabled.value = !!d.enabled
  } catch { gateEnabled.value = null }
}
const applyGateToken = async () => {
  if (gateSaving.value) return
  const tok = gateDraft.value.trim()
  if (!/^[!-~]{16,64}$/.test(tok)) {
    toast.bad('新口令须为 16–64 位可打印 ASCII 字符，不含空格')
    return
  }
  const current = await askToken('更新访问口令会使其他会话失效。', { okText: '更换口令' })
  if (current === null) return
  gateSaving.value = true
  gateDraft.value = ''
  try {
    const d = await saveGateToken(tok, current)
    gateEnabled.value = d.enabled
    refreshStatusNow()
    toast.ok('口令已更换。当前浏览器保持登录，其他会话需重新解锁。')
  } catch (e) { toast.bad('保存失败：' + (e as Error).message) }
  gateSaving.value = false
}

const loadInfo = async () => {
  try { version.value = await ab.get<any>('stats/version') } catch {}
  try { storage.value = await ab.get<any>('stats/storage') } catch {}
  try { privacy.value = await fetchPrivacy() } catch { privacy.value = null }
  try { upstream.value = await fetchUpstream() } catch { upstream.value = null }
  try { jobs.value = (await fetchJobs()).items } catch { jobs.value = [] }
  await loadGate()
}
const cleanup = async () => {
  const token = await askToken('清理 AstrBot 的缓存与临时文件？', { okText: '清理' })
  if (token === null) return
  cleaning.value = true
  try { await ab.send('POST', 'stats/storage/cleanup', undefined, token); toast.ok('清理完成'); await loadInfo() }
  catch (e) { toast.bad('清理失败：' + (e as Error).message) }
  cleaning.value = false
}
const fmtMB = (b?: number) => b === undefined ? '—' : (b / 1048576).toFixed(1) + ' MB'

interface Sw { key: string; label: string; desc: string; group: string; get: (c: any) => boolean; set: (c: any, v: boolean) => void }
const GROUPS = [
  { key: 'talk', name: '表达节奏', desc: '回复怎么发、发多快——只关乎它和你的私聊' },
  { key: 'know', name: '感知与主动性', desc: '它知道些什么，以及能不能主动来找你' },
]
const SWITCHES: Sw[] = [
  {
    key: 'seg', label: '像真人分段打字', desc: '不太长的回复拆成几条短消息连发，一截一截自然出现',
    group: 'talk',
    get: c => !!c.platform_settings?.segmented_reply?.enable,
    set: (c, v) => { c.platform_settings = c.platform_settings || {}; c.platform_settings.segmented_reply = c.platform_settings.segmented_reply || {}; c.platform_settings.segmented_reply.enable = v },
  },
  {
    key: 'quote', label: '回复带引用', desc: '引用你的原话再回应，对话脉络更清楚',
    group: 'talk',
    get: c => !!c.platform_settings?.reply_with_quote,
    set: (c, v) => { c.platform_settings = c.platform_settings || {}; c.platform_settings.reply_with_quote = v },
  },
  {
    key: 'reasoning', label: '展示模型思考过程', desc: '把模型下结论前的思考也一并发出来，看得见它是怎么想的',
    group: 'talk',
    get: c => !!c.provider_settings?.display_reasoning_text,
    set: (c, v) => { c.provider_settings = c.provider_settings || {}; c.provider_settings.display_reasoning_text = v },
  },
  {
    key: 'datetime', label: '感知当下时间', desc: '清楚当前日期、时刻与节气，问候与记忆时间线不错位',
    group: 'know',
    get: c => !!c.provider_settings?.datetime_system_prompt,
    set: (c, v) => { c.provider_settings = c.provider_settings || {}; c.provider_settings.datetime_system_prompt = v },
  },
]
const cfg = ref<any>(null)
const dirty = ref<string[]>([])
const saving = ref(false)
const mark = (key: string) => { if (!dirty.value.includes(key)) dirty.value.push(key) }
const loadCfg = async () => {
  try {
    const d = await ab.get<any>('config-profiles/default')
    cfg.value = (d && typeof d === 'object' && 'config' in d && d.config && typeof d.config === 'object') ? d.config : d
    dirty.value = []
  } catch (e) { toast.bad('配置读取失败：' + (e as Error).message) }
}
const flip = (s: Sw) => {
  if (!cfg.value || saving.value) return
  s.set(cfg.value, !s.get(cfg.value))
  mark(s.key)
}

// 「允许主动发消息与定时提醒」不在中枢配置里，它是安全守卫插件自己的开关：单独读写，保存时排在最后。
// 读不到（管家没起来、守卫插件不在）时是 null：开关灰着，旁边说明原因，不猜一个默认值。
const proactive = ref<boolean | null>(null)
const proactiveDirty = ref(false)
const proactiveErr = ref('')
const loadProactive = async () => {
  try { proactive.value = await fetchGuardProactive(); proactiveErr.value = '' }
  catch (e) { proactive.value = null; proactiveErr.value = '读不到安全守卫的这个开关：' + (e as Error).message }
}
const flipProactive = () => {
  if (proactive.value === null || saving.value) return
  proactive.value = !proactive.value
  proactiveDirty.value = true
}
const changeCount = computed(() => dirty.value.length + (proactiveDirty.value ? 1 : 0))

// 分段打字的两个参数：开关开着时才露出来。改了就写回 cfg，跟其他开关一起保存
const segWords = ref<number | null>(null)
const segInterval = ref('')
const segErr = ref('')
const segOn = computed(() => !!cfg.value?.platform_settings?.segmented_reply?.enable)
const segParams = (c: any) => c?.platform_settings?.segmented_reply || {}
const loadSegParams = () => {
  const p = segParams(cfg.value)
  segWords.value = Number.isFinite(Number(p.words_count_threshold)) ? Number(p.words_count_threshold) : null
  segInterval.value = typeof p.interval === 'string' ? p.interval : ''
  segErr.value = ''
}
const onSegParams = () => {
  if (!cfg.value) return
  const p = segParams(cfg.value)
  segErr.value = ''
  if (segWords.value === null || !Number.isInteger(segWords.value) || segWords.value < 1 || segWords.value > 5000) {
    segErr.value = '分段字数阈值须为 1–5000 的整数'
    return
  }
  const m = /^\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*$/.exec(segInterval.value)
  if (!m || Number(m[1]) > Number(m[2]) || Number(m[2]) > 60) {
    segErr.value = '分段间隔要写成「最小,最大」，例如 1.5,3.5'
    return
  }
  if (p.words_count_threshold !== segWords.value) { p.words_count_threshold = segWords.value; mark('seg_words') }
  if (p.interval !== segInterval.value.trim()) { p.interval = segInterval.value.trim(); mark('seg_interval') }
}

// 两处各记各的结果：中枢配置和守卫开关是两次独立的写入，一处成了另一处没成是常有的事。
const saveSwitches = async () => {
  if (saving.value || segErr.value || !changeCount.value) return
  const token = await askToken('保存所选日常习惯？只修改本次变动的设置。', { okText: '保存修改' })
  if (token === null) return
  saving.value = true
  if (dirty.value.length) {
    const patch: any = {}
    for (const s of SWITCHES) if (dirty.value.includes(s.key)) s.set(patch, s.get(cfg.value))
    for (const [key, field] of [['seg_words', 'words_count_threshold'], ['seg_interval', 'interval']] as const) {
      if (!dirty.value.includes(key)) continue
      patch.platform_settings ??= {}
      patch.platform_settings.segmented_reply ??= {}
      patch.platform_settings.segmented_reply[field] = segParams(cfg.value)[field]
    }
    try {
      await ab.send('PUT', 'config-profiles/default', patch, token)
      dirty.value = []
      toast.ok('日常习惯已保存')
      await loadCfg(); loadSegParams()
    } catch (e) { toast.bad('保存失败：' + (e as Error).message) }
  }
  if (proactiveDirty.value && proactive.value !== null) {
    const allow = proactive.value
    try {
      await setGuardProactive(allow, token)
      proactiveDirty.value = false                            // 存下了才算数；没存下就留着重试
      toast.ok(allow ? '已允许主动发消息与定时提醒：底层守卫照旧在，只会发给你这个主号' : '已关上主动发消息与定时提醒：它只在你先开口时回复')
    } catch (e) { toast.bad('主动发消息开关保存失败：' + (e as Error).message) }
  }
  saving.value = false
}
onMounted(() => { void loadProactive(); void loadInfo(); void loadCfg().then(loadSegParams) })
</script>

<template>
  <SectionHead v-if="!embedded" title="日常 & 日志" sub="伴生体的日常习惯与运行维护——开关直接对应中枢真实配置。">
    <template #right>
      <Tabs v-model="tab" :tabs="[{ key: 'switches', label: '日常习惯' }, { key: 'system', label: '系统维护' }]" />
    </template>
  </SectionHead>

  <div v-if="tab === 'switches'" class="l-band">
    <div class="groups">
      <section v-for="g in GROUPS" :key="g.key" class="grp">
        <div class="g-head"><b>{{ g.name }}</b><span class="g-desc">{{ g.desc }}</span></div>

        <div v-if="!cfg" class="sws"><div class="skel-sw" /><div class="skel-sw" /><div class="skel-sw" /></div>

        <template v-else>
          <div class="sws">
            <Card v-for="s in SWITCHES.filter(x => x.group === g.key)" :key="s.key" class="sw" :class="{ on: s.get(cfg) }">
              <div class="sm">
                <b>{{ s.label }}</b>
                <p>{{ s.desc }}</p>
              </div>
              <button class="tgl" role="switch" :class="{ on: s.get(cfg) }" :aria-checked="s.get(cfg)" :disabled="saving" @click="flip(s)" :aria-label="s.label">
                <span class="knob" />
              </button>
            </Card>
            <!-- 这个开关是安全守卫插件自己的，不在中枢配置里：单独读写，和上面的开关一起点保存 -->
            <Card v-if="g.key === 'know'" class="sw" :class="{ on: proactive === true, off: proactive === null }" data-testid="guard-proactive">
              <div class="sm">
                <b>允许主动发消息与定时提醒</b>
                <p v-if="proactive === null">{{ proactiveErr || '正在读取安全守卫的这个开关…' }}</p>
                <p v-else-if="proactive">已打开：你先不开口时，它也可以给你发私聊、按日程提醒你。底层守卫照旧在——只可能发给你这个主号，别的号码和群聊一律拦下。</p>
                <p v-else>关着：它只在你先开口时回复，「日程提醒」到了点也不会自己发消息。</p>
              </div>
              <button class="tgl" role="switch" :class="{ on: proactive === true }" :aria-checked="proactive === true"
                      :disabled="proactive === null || saving" @click="flipProactive" aria-label="允许主动发消息与定时提醒">
                <span class="knob" />
              </button>
            </Card>
          </div>
          <!-- 分段打字的两个参数：开关开着才露出来 -->
          <Card v-if="g.key === 'talk' && segOn" class="segbox" data-testid="segmented-params">
            <div class="segrow">
              <label class="segf">分段字数阈值
                <input v-model.number="segWords" type="number" class="tin" min="1" max="5000" step="1"
                       aria-label="分段字数阈值" :disabled="saving" @input="onSegParams" />
              </label>
              <label class="segf">分段间隔范围（秒）
                <input v-model="segInterval" class="tin" aria-label="分段间隔范围" placeholder="1.5,3.5" :disabled="saving" @input="onSegParams" />
              </label>
            </div>
            <p class="hint">字数不超过阈值的回复才会拆成几条发，超过的整段发出；间隔写「最小,最大」，每两条之间随机等这么久。</p>
            <p v-if="segErr" class="perr" role="alert">{{ segErr }}</p>
          </Card>
        </template>
      </section>
    </div>

    <div class="sact">
      <Btn variant="primary" :loading="saving" :disabled="!changeCount || !!segErr" @click="saveSwitches">
        {{ changeCount ? `保存 ${changeCount} 项修改` : '无未保存修改' }}
      </Btn>
    </div>
  </div>

  <div v-else class="l-band">
    <!-- 控制台访问口令管理（仅已登录会话可见可改，不暴露在未登录门锁页） -->
    <Card class="gate-card" data-testid="gate-token-card">
      <div class="gc-head">
        <div>
          <h3>控制台访问口令（门锁）</h3>
          <p>当前口令不会显示。首次设置或遗忘口令须经本机受控初始化流程处理。</p>
        </div>
        <Badge :tone="gateEnabled ? 'ok' : 'warn'">{{ gateEnabled ? '门锁已开启' : '无法核验门锁' }}</Badge>
      </div>

      <div class="gc-edit">
        <input v-model="gateDraft" class="tin gc-in" type="password" maxlength="64" autocomplete="new-password"
               aria-label="新控制台口令" placeholder="16–64 位，不含空格" :disabled="gateEnabled !== true || gateSaving" @keydown.enter="applyGateToken" />
        <Btn variant="primary" :loading="gateSaving" :disabled="gateEnabled !== true || !gateDraft.trim()" @click="applyGateToken">保存新口令</Btn>
      </div>
    </Card>

    <Card v-if="privacy" class="privacy-card" data-testid="privacy-card">
      <div class="gc-head"><div><h3>联网与数据范围</h3><p>{{ privacy.note }}</p></div><Badge tone="mute">本地优先</Badge></div>
      <div class="privacy-rows">
        <div v-for="f in privacy.features" :key="f.id" class="privacy-row">
          <Badge :tone="f.state === 'on' ? 'warn' : f.state === 'off' ? 'ok' : 'mute'">{{ f.state === 'on' ? '开启' : f.state === 'off' ? '关闭' : f.state === 'controlled' ? '按配置' : '未知' }}</Badge>
          <b>{{ f.name }}</b><code>{{ f.domains.join(' · ') }}</code><p>{{ f.detail }}</p>
        </div>
      </div>
    </Card>

    <div class="trio stagger">
      <Card>
        <div class="r"><b>中枢版本</b><Badge tone="ok">{{ version?.version || '—' }}</Badge></div>
        <p class="ev">管理面板 {{ version?.dashboard_version || '—' }}</p>
      </Card>
      <Card>
        <div class="r"><b>运行环境</b><Badge tone="mute">{{ version?.runtime?.os || '—' }}</Badge></div>
        <p class="ev">{{ version?.runtime?.python || '' }} · {{ version?.runtime?.arch || '' }}</p>
      </Card>
      <Card>
        <div class="r"><b>缓存占用</b><Badge tone="warn">{{ fmtMB(storage?.cache?.size_bytes) }}</Badge></div>
        <p class="ev">临时文件 {{ storage?.cache?.file_count ?? '—' }} 个</p>
      </Card>
      <Card v-if="upstream">
        <div class="r"><b>版本登记</b><Badge tone="mute">只读</Badge></div>
        <p class="ev">当前控制台 {{ upstream.current }} · AstrBot {{ upstream.registry?.astrbot?.pinned || '—' }} · DSH {{ upstream.registry?.dsh?.pinned || '—' }}</p>
      </Card>
      <Card v-if="jobs.length">
        <div class="r"><b>最近任务</b><Badge tone="mute">{{ jobs.length }}</Badge></div>
        <p v-for="j in jobs.slice(0, 5)" :key="j.id" class="ev">{{ j.title }} · {{ j.status }}<template v-if="j.progress"> · {{ j.progress }}%</template><template v-if="j.detail"> · {{ j.detail }}</template></p>
      </Card>
    </div>
    <div class="sact">
      <Btn :loading="cleaning" @click="cleanup"><Icon name="trash" :size="13" />清理缓存</Btn>
      <span class="hint">升级走 Docker 镜像钉版流程，面板内不提供升级按钮（防止误触破坏钉版）</span>
    </div>
  </div>

</template>

<style scoped>
.groups { display: flex; flex-direction: column; gap: var(--sp-5); }
.g-head { display: flex; align-items: baseline; gap: var(--sp-3); margin-bottom: var(--sp-2); flex-wrap: wrap; }
.g-head b { font-size: var(--fs-3); color: var(--accent-deep); }
.g-desc { color: var(--text-faint); font-size: var(--fs-1); }
.who-in { display: flex; align-items: center; gap: var(--sp-3); flex-wrap: wrap; }
.tm { flex: 1; min-width: 220px; }
.tm b { font-size: var(--fs-2); }
.tm p { color: var(--text-faint); font-size: var(--fs-1); margin: 4px 0 0; line-height: 1.55; }
.tin {
  flex: 0 1 300px; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: 9px 12px; font-size: var(--fs-2); font-family: inherit;
}
.tin:focus { border-color: var(--accent-main); outline: none; }
.tact { display: flex; justify-content: flex-end; }
.sws { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: var(--sp-3); }
.skel-sw { height: 76px; border-radius: var(--r-m); background: var(--surface-2); animation: breathe 1.4s infinite; }
.sw { display: flex; align-items: center; gap: var(--sp-3); }
.sw.on { border-color: var(--accent-line); background: var(--grad-tint); }
.sw.off { opacity: 0.78; }
.sm { flex: 1; min-width: 0; }
.sm b { font-size: var(--fs-2); }
.sm p { color: var(--text-faint); font-size: var(--fs-1); margin: 4px 0 0; line-height: 1.55; }

/* 分段打字的两个参数：紧贴在「表达节奏」那组开关下面，同一套轻玻璃卡片 */
.segbox { display: flex; flex-direction: column; gap: var(--sp-2); margin-top: var(--sp-2); border-style: dashed; }
.segrow { display: flex; gap: var(--sp-3); flex-wrap: wrap; }
.segf { display: flex; flex: 1 1 240px; flex-direction: column; gap: 6px; font-size: var(--fs-1); font-weight: 600; color: var(--text-dim); }
.segf .tin { flex: none; width: 100%; font-variant-numeric: tabular-nums; }
.perr { color: var(--bad); font-size: var(--fs-1); margin: 0; }

.tgl {
  width: 44px; height: 24px; border-radius: var(--r-p); border: 0; background: var(--line);
  position: relative; cursor: pointer; flex: none; transition: background var(--dur-2) var(--ease);
}
.tgl .knob {
  position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%;
  background: #fff; box-shadow: 0 1px 4px rgba(0, 0, 0, .18); transition: transform var(--dur-2) var(--ease);
}
.tgl.on { background: var(--grad-btn); }
.tgl.on .knob { transform: translateX(20px); }

.sact { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; }
.hint { color: var(--text-faint); font-size: var(--fs-0); }
.trio { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--sp-3); }
.trio .r { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.gate-card, .privacy-card { display: flex; flex-direction: column; gap: var(--sp-3); }
.privacy-rows { display: flex; flex-direction: column; gap: 8px; }
.privacy-row { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; padding: 8px 10px; background: var(--surface-solid); border: 1px solid var(--line-soft); border-radius: var(--r-s); }
.privacy-row b { font-size: var(--fs-1); color: var(--text); }
.privacy-row code { font-size: var(--fs-0); color: var(--text-faint); font-family: var(--font-mono); }
.privacy-row p { flex: 1 1 100%; margin: 2px 0 0; font-size: var(--fs-0); color: var(--text-faint); line-height: 1.55; }
.gc-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.gc-head h3 { font-size: var(--fs-3); margin: 0; color: var(--text); }
.gc-head p { font-size: var(--fs-1); color: var(--text-faint); margin: 4px 0 0; }
.gc-cur {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  background: var(--surface-2); border-radius: var(--r-s); padding: 10px 14px;
}
.gc-lb { font-size: var(--fs-1); font-weight: 600; color: var(--text-dim); }
.gc-val { font-family: var(--font-mono); font-size: var(--fs-2); color: var(--text); flex: 1; min-width: 140px; word-break: break-all; }
.gc-edit { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; }
.gc-in { flex: 1 1 240px; }
.ev { color: var(--text-faint); font-size: var(--fs-0); margin: var(--sp-2) 0 0; }
.je { color: var(--bad); font-size: var(--fs-1); margin: 0 0 var(--sp-2); }
.jt {
  width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: var(--sp-2) var(--sp-3); font-size: var(--fs-0);
  font-family: var(--font-mono); line-height: 1.55;
}
.jtip { font-size: var(--fs-0); color: var(--text-faint); margin: var(--sp-2) 0 0; }
</style>
