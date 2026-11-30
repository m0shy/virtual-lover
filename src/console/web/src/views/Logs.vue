<script setup lang="ts">
// 运行日志（子视图）：SSE 实时日志流。断流时退回 3 秒一次的历史轮询，并每 15 秒自己试着把流接回来。
// 缓冲里留的是全级别日志（管家本就把全级别一起推过来）：切级别、搜关键词只是换一个角度筛着看，不用回头重取。
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { ab, fetchApi } from '../api'
import { copyText } from '../clipboard'
import { redact } from '../redact'
import { toast } from '../toast'
import SectionHead from '../components/SectionHead.vue'
import Card from '../components/Card.vue'
import Btn from '../components/Btn.vue'
import Icon from '../components/Icon.vue'

defineProps<{ embedded?: boolean }>()

interface Line { key: string; t: string; lv: string; text: string; ts: number }
const LEVELS = ['ALL', 'INFO', 'WARNING', 'ERROR', 'DEBUG'] as const
type Level = typeof LEVELS[number]
const MAX_LINES = 1500                 // 缓冲里最多留这么多行（全级别合计）
const POLL_MS = 3_000                  // 断流时跟着历史接口看的间隔
const RECONNECT_MS = 15_000            // 断流后每隔这么久自己再试一次实时流
const CONNECT_TIMEOUT_MS = 10_000      // 只给「建立连接」限时；接上之后读多久都行

const level = ref<Level>('ALL')
const keyword = ref('')
const autoScroll = ref(true)
const lines = ref<Line[]>([])
const err = ref('')
const live = ref(true)
const mode = ref<'live' | 'poll' | 'connecting' | 'off'>('off')
const box = ref<HTMLElement | null>(null)
let timer = 0
let retryTimer = 0
let abort: AbortController | null = null
let lastTs = 0                         // 见过的最新一条日志的时间：重连时请管家从这里往后补发
let floor = 0                          // 「清空视图」记下的时间线：这条线之前的日志不再回到视图里
let sticking = true                    // 用户是不是停在底部（往上翻了就不自动拽回去）
let unmounted = false
const seen = new Set<string>()

const stamp = (t?: number) => new Date((t || Date.now() / 1000) * 1000).toLocaleTimeString('zh-CN', { hour12: false })
const clean = (s: string) => s
  .replace(/\x1b\[[0-9;]*m/g, '')
  .replace(/^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?\]\s*/, '')

// 历史接口和实时流给的是同一条日志时，时间、级别、内容三者完全一样：靠这个去重，两边交替也不会出现重复行
const pushLine = (ts: number, lv: string, raw: string) => {
  if (ts && ts <= floor) return
  const key = ts + '|' + lv + '|' + raw
  if (seen.has(key)) return
  seen.add(key)
  lines.value.push({ key, t: stamp(ts), lv, text: clean(raw), ts })
  if (lines.value.length > MAX_LINES) {
    for (const dropped of lines.value.splice(0, lines.value.length - MAX_LINES)) seen.delete(dropped.key)
  }
  lastTs = Math.max(lastTs, ts || 0)
}

const loadHistory = async () => {
  try {
    const d = await ab.get<{ logs?: Array<{ level: string; time: number; data: string }> }>('logs/history')
    for (const l of d.logs || []) {
      if (l && typeof l.data === 'string') pushLine(Number(l.time) || 0, String(l.level || 'INFO').toUpperCase(), l.data)
    }
    err.value = ''
  } catch (e) { err.value = '取不到：' + (e as Error).message }
}

const stopTimers = () => {
  clearInterval(timer); timer = 0
  clearInterval(retryTimer); retryTimer = 0
}

const startPoll = () => {
  if (timer) return
  mode.value = 'poll'
  void loadHistory()
  timer = window.setInterval(() => { void loadHistory() }, POLL_MS)
  // 断流多半不是永久的（管家重启、网络抖一下）：每隔一阵自己再试一次，接上了就回到实时
  window.clearInterval(retryTimer)
  retryTimer = window.setInterval(() => { if (live.value && !unmounted) void startLive() }, RECONNECT_MS)
}

const startLive = async () => {
  stopTimers()
  const ctl = new AbortController()
  abort = ctl
  mode.value = 'connecting'
  const connectTimer = window.setTimeout(() => ctl.abort(), CONNECT_TIMEOUT_MS)
  try {
    const r = await fetchApi('/api/console/astrbot/logs/live', {
      signal: ctl.signal,
      headers: lastTs > 0 ? { 'Last-Event-ID': String(lastTs) } : {},
    }, 0)
    window.clearTimeout(connectTimer)
    if (!r.ok || !r.body) throw new Error('HTTP ' + r.status)
    mode.value = 'live'
    const reader = r.body.getReader()
    const dec = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf = (buf + dec.decode(value, { stream: true })).replace(/\r/g, '')
      const frames = buf.split('\n\n')
      buf = frames.pop() || ''
      for (const frame of frames) {
        const data = frame.split('\n').find(l => l.startsWith('data:'))
        if (!data) continue                        // 心跳是注释行（: heartbeat），没有 data
        try {
          const j = JSON.parse(data.slice(5))
          if (j.type !== 'log') continue
          pushLine(Number(j.time) || 0, String(j.level || 'INFO').toUpperCase(), String(j.data ?? ''))
        } catch {}
      }
    }
  } catch { /* 断了、连不上、被取消、被用户关掉：下面统一看情况退回轮询 */ }
  window.clearTimeout(connectTimer)
  if (!unmounted && live.value && abort === ctl) startPoll()
}

const stopAll = () => {
  stopTimers()
  abort?.abort(); abort = null
}

const matchesLevel = (lv: string) =>
  level.value === 'ALL' || lv === level.value || (level.value === 'ERROR' && lv === 'CRITICAL')

const shown = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return lines.value.filter(l => matchesLevel(l.lv) && (!kw || l.text.toLowerCase().includes(kw) || l.lv.toLowerCase().includes(kw)))
})

const onScroll = () => {
  const el = box.value
  if (!el) return
  sticking = el.scrollHeight - el.scrollTop - el.clientHeight < 40
}
const toBottom = async () => {
  await nextTick()
  const el = box.value
  if (el) el.scrollTop = el.scrollHeight
}
// 新行进来时跟着到底部——除非用户关了开关，或者正往上翻着看
watch(shown, () => { if (autoScroll.value && sticking) void toBottom() })

const setLevel = (lv: Level) => { level.value = lv }          // 缓冲里全级别都在：换了视角当场生效，不重取
const setAutoScroll = (on: boolean) => {
  autoScroll.value = on
  if (on) { sticking = true; void toBottom() }
}
const clearView = () => {
  lines.value = []
  seen.clear()
  floor = lastTs                                   // 之后只收比这条线新的；重连时管家也只补发比它新的
}
const copyShown = async () => {
  const text = shown.value.map(l => `[${l.t}] ${l.lv} ${l.text}`).join('\n')
  if (!text) { toast.info('现在没有可复制的日志'); return }
  const ok = await copyText(redact(text))         // 复制出去的多半是要贴给别人看的：Key 和口令先打码
  if (ok) toast.ok(`已复制 ${shown.value.length} 行日志（Key 和口令已打码）`)
  else toast.bad('复制失败——浏览器没有允许访问剪贴板')
}
const setLive = (on: boolean) => {
  live.value = on
  if (!on) { stopAll(); mode.value = 'off' }
  else void startLive()
}
const modeWord = computed(() => mode.value === 'live' ? '实时中' : mode.value === 'poll' ? '跟进中'
  : mode.value === 'connecting' ? '连接中…' : '已暂停')

onMounted(async () => {
  await loadHistory()
  if (live.value) void startLive()
})
onUnmounted(() => { unmounted = true; stopAll() })
</script>

<template>
  <SectionHead v-if="!embedded" title="运行日志" sub="中枢运行记录——实时推送，按级别或关键词筛着看。" />

  <div class="bar">
    <div class="tools">
      <Btn v-for="lv in LEVELS" :key="lv" :variant="level === lv ? 'primary' : 'flat'" :aria-pressed="level === lv"
           @click="setLevel(lv)">{{ lv }}</Btn>
      <div class="kw">
        <Icon name="search" :size="14" />
        <input v-model="keyword" placeholder="筛选关键词…" aria-label="日志关键词" />
        <button v-if="keyword" class="kw-x" aria-label="清空关键词" @click="keyword = ''">✕</button>
      </div>
    </div>
    <div class="tools">
      <Btn :variant="autoScroll ? 'ghost' : 'flat'" :aria-pressed="autoScroll" @click="setAutoScroll(!autoScroll)">
        自动滚底 · {{ autoScroll ? '开' : '关' }}
      </Btn>
      <Btn :disabled="!lines.length" @click="clearView"><Icon name="eraser" :size="13" />清空视图</Btn>
      <Btn :disabled="!shown.length" @click="copyShown"><Icon name="copy" :size="13" />复制</Btn>
      <Btn :variant="live ? 'primary' : 'ghost'" @click="setLive(!live)">{{ modeWord }}</Btn>
    </div>
  </div>

  <div class="l-table">
    <div v-if="err && !lines.length" class="eb"><b>{{ err }}</b> <Btn @click="loadHistory">重试</Btn></div>
    <Card v-else class="log grow">
      <div ref="box" class="inner" @scroll.passive="onScroll">
        <div v-for="l in shown" :key="l.key" class="line" :class="l.lv.toLowerCase()">
          <span class="lt">{{ l.t }}</span><span class="ll" :class="l.lv.toLowerCase()">{{ l.lv }}</span><span class="lx">{{ l.text }}</span>
        </div>
        <p v-if="!shown.length" class="none">
          {{ lines.length ? '这个条件下没有匹配的日志——换个级别或关键词试试' : '还没有日志——管家运行起来之后，这里会跟着长出来' }}
        </p>
      </div>
      <div class="foot">
        <span>显示 {{ shown.length }} 行<template v-if="shown.length !== lines.length">（缓冲里共 {{ lines.length }} 行）</template></span>
        <span v-if="mode === 'poll'" class="mode" role="status">实时通道断了：先每 3 秒跟着看，每 15 秒自动试着接回去</span>
      </div>
    </Card>
  </div>
</template>

<style scoped>
.bar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); margin-bottom: var(--sp-3); flex-wrap: wrap; }
.tools { display: flex; gap: 4px; flex-wrap: wrap; align-items: center; }
.kw {
  display: flex; align-items: center; gap: 8px; margin-left: 6px; min-width: 200px;
  background: var(--surface-solid); border: 1px solid var(--line); border-radius: var(--r-p);
  padding: 6px 12px; color: var(--text-faint);
}
.kw input { border: 0; background: none; color: var(--text); font-size: var(--fs-1); outline: none; width: 100%; font-family: inherit; }
.kw-x {
  border: 0; background: none; color: var(--text-faint); cursor: pointer; padding: 0 2px;
  font-size: var(--fs-0); border-radius: var(--r-s);
}
.kw-x:hover { color: var(--text); }
.log { background: var(--surface-solid); border: 1px solid var(--line); }
.inner { max-height: 68vh; overflow: auto; }
.line { display: flex; gap: var(--sp-2); font-family: var(--font-mono); font-size: var(--fs-0); line-height: 1.8; }
.lt { color: var(--text-faint); flex: none; }
.ll { flex: none; width: 62px; font-weight: 700; }
.ll.info { color: var(--ok); }
.ll.success { color: var(--ok); }
.ll.warning { color: var(--warn); }
.ll.error, .ll.critical { color: var(--bad); }
.ll.debug { color: var(--text-faint); }
.lx { color: var(--text-dim); word-break: break-all; white-space: pre-wrap; }
.none { color: var(--text-faint); font-size: var(--fs-1); margin: 0; padding: var(--sp-4) 0; text-align: center; }
.foot {
  display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap;
  padding: 8px 14px; border-top: 1px solid var(--line-soft); color: var(--text-faint); font-size: var(--fs-0);
}
.mode { color: var(--warn); }
.eb { color: var(--bad); display: flex; align-items: center; gap: var(--sp-2); }
</style>
