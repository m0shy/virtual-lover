<script setup lang="ts">
// 小窝首页 v7（融合 AstrBot 亲切问候 + NapCat 轻盈名片/大数字磁贴/一言卡）：
// 零压迫感、一眼舒爽，同时保留全部真实探针状态与安全守卫优先提醒。
import { ref, computed, defineAsyncComponent, onMounted } from 'vue'
import { ab, type Status, type Chip } from '../api'
import { st, stErr } from '../statusStore'
import { useCountUp } from '../useCountUp'
import { usePolling } from '../usePolling'
import HerSay from '../components/HerSay.vue'
import Card from '../components/Card.vue'
import Badge from '../components/Badge.vue'
import Btn from '../components/Btn.vue'
import Icon from '../components/Icon.vue'
import ConversationPreview from '../components/ConversationPreview.vue'
import MoodCard from '../components/MoodCard.vue'
import { isWebSearch, toolLive, type ToolInfo } from '../terms'

// 诊断与日志折叠在首页最底下，多数时候不会点开：它那段代码等点开了再取，不占首屏
const Diagnose = defineAsyncComponent(() => import('./Diagnose.vue'))

const err = computed(() => (st.value ? '' : stErr.value))
const stale = computed(() => !!st.value && !!stErr.value)
const usage = ref<{ messages?: number; plugins?: number; uptime?: string; convs?: number } | null>(null)
const diagOpen = ref(false)
const compact = ref(localStorage.getItem('vl-home-compact') === '1')
const toggleCompact = () => {
  compact.value = !compact.value
  localStorage.setItem('vl-home-compact', compact.value ? '1' : '0')
}

const nMsgs = useCountUp(() => usage.value?.messages)
const nPlugins = useCountUp(() => usage.value?.plugins)
const nConvs = useCountUp(() => usage.value?.convs)

const greeting = () => {
  const h = new Date().getHours()
  if (h < 5) return '夜深了，小家伙还在亮着'
  if (h < 11) return '早上好，来看看小家伙'
  if (h < 14) return '中午好，来瞧一眼小窝'
  if (h < 18) return '下午好，小窝一切平稳'
  return '晚上好，来看看小家伙'
}

const nextAction = computed(() => {
  const s = st.value
  if (!s) return null
  const g = s.guard
  if (g?.state === 'danger') return { text: 'QQ 安全守卫未生效，请重新运行 安装.bat 修复', btn: '', hash: '', danger: true }
  if (s.qq.state === 'online' && g?.state === 'unbound')
    return { text: '还没绑定你的主号——绑定前它不会回复任何消息', btn: '去绑定主号', hash: '/connect?tab=qq', danger: false }
  if (g?.state === 'mismatch') return { text: g.evidence, btn: '去修正绑定', hash: '/connect?tab=qq', danger: false }
  if (s.qq.state !== 'online') return { text: 'QQ 还没联机——扫个码把它叫上来吧', btn: '去扫码联机', hash: '/connect?tab=qq', danger: false }
  if (s.brain.state !== 'ready') return { text: '大脑还在打盹，接上模型就能开始聊天啦', btn: '去接大脑', hash: '/tune?tab=brain', danger: false }
  if (s.wizard.state !== 'done') return { text: '新手引导还有几步没点亮', btn: '继续引导', hash: '/wizard', danger: false }
  return null
})

const searchOn = ref<boolean | null>(null)
const loadSearch = async () => {
  try {
    const tools = await ab.get<ToolInfo[]>('tools')
    searchOn.value = tools.some(t => isWebSearch(t.name) && toolLive(t))
  } catch { searchOn.value = null }
}

const uinTail = computed(() => {
  const tail = st.value?.guard?.bot_qq_tail
  return tail ? `绑定小号尾号 ${tail}` : '尚未绑定小号'
})
const petStatus = computed(() => {
  const s = st.value
  if (!s) return { key: 'loading', badge: '连线中', tone: 'mute' as const, say: '正在探探小窝里的动静…' }
  if (s.qq.state === 'online' && s.guard?.state === 'ok' && s.brain.state === 'ready')
    return { key: 'online', badge: '清醒在线', tone: 'ok' as const, say: '水波很安静，随时可以发消息找我聊两句。' }
  if (s.qq.state !== 'online')
    return { key: 'away', badge: '潜水离线', tone: 'mute' as const, say: '我先潜到水下歇会儿，扫码就能叫我浮上来。' }
  return s.guard?.state !== 'ok'
    ? { key: 'sleepy', badge: 'QQ 尚未就绪', tone: 'warn' as const, say: '等守卫确认小号与主号绑定后，才能在 QQ 里回复。' }
    : { key: 'sleepy', badge: '大脑打盹', tone: 'warn' as const, say: '我醒着呢，就是还没接上思考模型。' }
})

const abilities = computed(() => {
  const s = st.value
  if (!s) return []
  const chatOk = s.qq.state === 'online' && s.guard?.state === 'ok' && s.brain.state === 'ready'
  return [
    {
      k: 'chat', icon: 'chat', name: '日常对话', state: chatOk ? 'ok' : 'warn',
      word: chatOk ? '能' : (s.guard?.state !== 'ok' ? '请检查守卫' : s.qq.state !== 'online' ? '未上线' : '接上大脑就能'),
      to: chatOk ? '' : (s.qq.state !== 'online' || s.guard?.state !== 'ok' ? '/connect?tab=qq' : '/tune?tab=brain'),
    },
    {
      k: 'search', icon: 'search', name: '看时事',
      state: searchOn.value === true ? 'ok' : (searchOn.value === false ? 'warn' : 'unknown'),
      word: searchOn.value === true ? '已启用' : searchOn.value === false ? '未启用' : '—',
      to: '/abilities?tab=caps&sub=plugin',
    },
    {
      k: 'voice', icon: 'mic', name: '语音发声',
      state: 'mute', word: '暂未开放',
      to: '/connect?tab=voice',
    },
    {
      k: 'dsh', icon: 'monitor', name: '轻办公',
      state: s.dsh.state === 'ready' ? 'ok' : (s.dsh.state === 'unconfigured' ? 'mute' : 'warn'),
      word: s.dsh.state === 'ready' ? '本地可用' : '未就绪',
      to: '/abilities?tab=assistant',
    },
  ]
})

const loadUsage = async () => {
  // 三个接口互不依赖：并行取，哪个慢、哪个失败都不拖累另外两个
  const [stats, started, convs] = await Promise.allSettled([
    ab.get<{ message_count?: number; plugin_count?: number }>('stats'),
    ab.get<number | { start_time?: number }>('stats/start-time'),
    ab.get<{ total?: number }>('conversations?page=1&page_size=1'),
  ])
  if (stats.status === 'rejected') { usage.value = null; return }    // 主数据都没有：四个数字一起显示「—」
  let uptime = ''
  if (started.status === 'fulfilled') {
    const ts0 = typeof started.value === 'number' ? started.value : (started.value?.start_time ?? 0)
    if (ts0 > 0) {
      const hh = Math.max(0, Math.floor((Date.now() / 1000 - ts0) / 3600))
      uptime = hh >= 24 ? `${Math.floor(hh / 24)} 天` : (hh < 1 ? '刚醒来' : `${hh} 小时`)
    }
  }
  usage.value = {
    messages: stats.value.message_count ?? 0, plugins: stats.value.plugin_count ?? 0, uptime,
    convs: convs.status === 'fulfilled' ? convs.value.total : undefined,
  }
}
onMounted(() => { void loadSearch(); void loadUsage() })
// 每 30 秒刷新一次数字；页面不可见时停，切回来立即补一次
usePolling(() => loadUsage(), () => 30_000)

const WORD: Record<string, string> = {
  online: '在线', ready: '正常', up: '正常', done: '已完成', offline: '离线',
  down: '休息', unknown: '未知', unconfigured: '未配置', todo: '待完成', not_built: '未接入', degraded: '受限制',
}
const TONE: Record<string, string> = {
  online: 'ok', ready: 'ok', up: 'ok', done: 'ok', offline: 'bad', down: 'warn',
  unknown: 'warn', unconfigured: 'warn', todo: 'warn', not_built: 'mute', degraded: 'warn',
}
const FRIENDLY: Record<string, Record<string, string>> = {
  qq: { online: '消息通道在线中', offline: '等待扫码联机' },
  brain: { ready: '思考模型正常', down: '模型休息中', unconfigured: '点此接一个大脑' },
  astrbot: { up: '中枢在运行', down: '管家停了' },
  voice: { unconfigured: '未核验，暂不启用' },
  dsh: { ready: '本地专用目录就绪', down: '办公桥未通过校验', degraded: '配置无效', unconfigured: '未配置' },
  wizard: { todo: '还有几步待完成', done: '基础都配好啦' },
}
const FACET_LABEL: Record<string, string> = {
  qq: 'QQ 连接', brain: '大脑', astrbot: '管家服务',
  voice: '语音状态', dsh: '轻办公', wizard: '新手引导',
}
const FACET_DEST: Record<string, string> = {
  qq: '/connect?tab=qq', brain: '/tune?tab=brain', astrbot: '/system?tab=logs',
  voice: '/connect?tab=voice', dsh: '/abilities?tab=assistant', wizard: '/wizard',
}

const chips = (s: Status): Array<[string, Chip]> => [
  ['qq', s.qq], ['brain', s.brain], ['astrbot', s.astrbot],
  ['voice', s.voice], ['dsh', s.dsh], ['wizard', { state: s.wizard.state, evidence: '' }],
]
const go = (k: string) => { location.hash = FACET_DEST[k] || '/home' }
const goHash = (h: string) => { location.hash = h }
</script>

<template>
  <div v-if="!st && !err" class="skel"><div v-for="i in 6" :key="i" class="sk" /></div>
  <Card v-else-if="err" class="errbox"><b>状态取不到</b><p>{{ err }}</p></Card>

  <div v-else class="l-band">
    <!-- AstrBot 式亲切轻松问候 -->
    <div class="greet">
      <h1>{{ greeting() }} <span class="wave-hi" aria-hidden="true">👋</span></h1>
      <p>在本机管理模型、查看对话和轻办公状态。</p>
      <button class="compact-toggle" @click="toggleCompact">{{ compact ? '显示更多状态' : '精简视图' }}</button>
    </div>

    <Card v-if="stale" class="stale-note"><b>状态刷新失败</b><span>当前展示的是最后一次拿到的状态（{{ stErr }}）</span></Card>

    <Card v-if="nextAction" class="next-act" :class="{ danger: nextAction.danger }" role="alert">
      <span class="na-text">{{ nextAction.text }}</span>
      <Btn v-if="nextAction.btn" variant="primary" @click="goHash(nextAction.hash)">{{ nextAction.btn }}</Btn>
    </Card>

    <!-- NapCat 式经典首屏：左侧小家伙名片 + 右侧 4 格居中大数字 -->
    <div class="hero-grid">
      <Card class="pet-card">
        <div class="pet-row">
          <div class="pet-ava" :class="petStatus.key">
            <svg viewBox="0 0 64 64" class="fish-art" aria-hidden="true">
              <defs>
                <linearGradient id="hfg" x1="12" y1="18" x2="48" y2="46" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#60c3f7" /><stop offset="1" stop-color="#7c8ef5" />
                </linearGradient>
              </defs>
              <rect width="64" height="64" rx="32" fill="#ebf6ff" />
              <ellipse cx="29" cy="34" rx="15" ry="11" fill="url(#hfg)" />
              <path d="M42 34 L53 25 Q50.5 34 53 43 Z" fill="#7c8ef5" />
              <circle cx="22.5" cy="31.5" r="2.7" fill="#fff" />
              <circle cx="21.8" cy="31" r="1.3" fill="#1e293b" />
              <circle cx="15" cy="20" r="2.5" fill="#93d5ff" />
              <circle cx="21" cy="14" r="1.6" fill="#c7d2fe" />
            </svg>
            <i class="p-dot" :class="petStatus.key" />
          </div>
          <div class="pet-info">
            <div class="pet-top">
              <b>电子小家伙</b>
              <Badge :tone="petStatus.tone">{{ petStatus.badge }}</Badge>
            </div>
            <span class="pet-sub">{{ uinTail }}</span>
          </div>
        </div>
        <div class="pet-say voice-say">
          <HerSay :key="petStatus.say" :text="petStatus.say" />
        </div>
        <!-- 淡雅小鱼剪影水印（NapCat 卡片角标味） -->
        <svg class="wm" viewBox="0 0 80 56" aria-hidden="true">
          <ellipse cx="34" cy="30" rx="22" ry="15" fill="currentColor" />
          <path d="M52 30 L72 16 Q68 30 72 44 Z" fill="currentColor" />
        </svg>
      </Card>

      <!-- NapCat 标志性大数字磁贴 -->
      <div class="nums stagger">
        <Card class="num-tile"><b>{{ usage ? nMsgs : '—' }}</b><span>聊过的话</span></Card>
        <Card class="num-tile"><b>{{ usage?.uptime || '—' }}</b><span>醒着多久</span></Card>
        <Card class="num-tile"><b>{{ usage ? nPlugins : '—' }}</b><span>已装技能</span></Card>
        <Card class="num-tile"><b>{{ usage ? nConvs : '—' }}</b><span>对话本子</span></Card>
      </div>
    </div>

    <!-- 它现在会什么 -->
    <div>
      <div class="sec-t">现在会做什么</div>
      <div class="abils stagger">
        <Card v-for="a in abilities" :key="a.k" class="abil" :class="a.state"
              :hoverable="!!a.to" role="button" tabindex="0"
              @click="a.to && goHash(a.to)" @keydown.enter="a.to && goHash(a.to)"
              @keydown.space.prevent="a.to && goHash(a.to)">
          <span class="a-ic"><Icon :name="a.icon" :size="18" /></span>
          <div class="a-m"><b>{{ a.name }}</b><span class="a-w">{{ a.word }}</span></div>
          <span class="a-dot" />
        </Card>
      </div>
    </div>

    <!-- 小窝各处状态 -->
    <div v-if="!compact">
      <div class="sec-t">小窝各处状态</div>
      <div class="facets stagger">
        <Card v-for="([k, c]) in chips(st!)" :key="k" hoverable
              class="facet" role="button" tabindex="0"
              @click="go(k)" @keydown.enter="go(k)" @keydown.space.prevent="go(k)">
          <div class="r">
            <b>{{ FACET_LABEL[k] }}</b>
            <Badge :tone="(TONE[c.state] || 'warn') as any">{{ WORD[c.state] || c.state }}</Badge>
          </div>
          <p class="ev">{{ (FRIENDLY[k] && FRIENDLY[k][c.state]) || '点开看看' }}</p>
        </Card>
      </div>
    </div>

    <!-- NapCat 式双卡底栏：最近聊过的话题 + 今天的一句话 -->
    <div v-if="!compact" class="bottom-duo">
      <ConversationPreview />
      <MoodCard />
    </div>

    <details class="diag" @toggle="diagOpen = ($event.target as HTMLDetailsElement).open">
      <summary>诊断与日志</summary>
      <Diagnose v-if="diagOpen" />
    </details>

    <Card v-if="st?.gate_enabled === false" class="gate-note">
      <span>控制台当前未设访问口令，可前往「日常 &amp; 日志 → 系统维护」一键设置，或在 <code>data/config/console.json</code> 中配置 <code>access_token</code>。</span>
      <Btn @click="goHash('/system?tab=info')">去设置口令</Btn>
    </Card>
  </div>
</template>

<style scoped>
.compact-toggle { margin-top: 10px; border: 1px solid var(--line); background: var(--surface-solid); color: var(--text-dim); border-radius: 999px; padding: 5px 12px; font: inherit; font-size: var(--fs-0); cursor: pointer; }
.compact-toggle:hover { color: var(--accent); border-color: var(--accent-line); }
.greet h1 { font-size: 26px; font-weight: 800; color: var(--text); letter-spacing: -0.01em; margin: 0; }
.greet p { font-size: var(--fs-1); color: var(--text-dim); margin: 6px 0 0; }
.wave-hi { display: inline-block; animation: floaty 2.8s var(--ease) infinite; }

.next-act {
  display: flex; align-items: center; justify-content: space-between; gap: var(--sp-3);
  background: var(--grad-tint);
}
.na-text { font-size: var(--fs-2); color: var(--text); font-weight: 600; }
.next-act.danger { background: linear-gradient(120deg, var(--bad-soft), var(--glass)); }
.next-act.danger .na-text { color: var(--bad); }

/* NapCat 经典名片 + 4 格居中大数字 */
.hero-grid { display: grid; grid-template-columns: 1.15fr 1.85fr; gap: 16px; }
@media (max-width: 920px) { .hero-grid { grid-template-columns: 1fr; } }

.pet-card { position: relative; overflow: hidden; display: flex; flex-direction: column; justify-content: space-between; gap: 14px; }
.pet-row { display: flex; align-items: center; gap: 14px; position: relative; z-index: 1; }
.pet-ava { position: relative; width: 62px; height: 62px; flex: none; transition: filter 400ms; }
.pet-ava.away { filter: grayscale(0.82) opacity(0.8); }
.pet-ava.sleepy { filter: saturate(0.6); }
.pet-ava img, .fish-art { width: 100%; height: 100%; border-radius: 50%; object-fit: cover; display: block; box-shadow: 0 6px 16px -6px rgba(59, 150, 212, 0.32); }
.p-dot {
  position: absolute; right: 2px; bottom: 2px; width: 14px; height: 14px; border-radius: 50%;
  border: 2.5px solid var(--surface-solid); background: var(--text-faint);
}
.p-dot.online { background: var(--ok); }
.p-dot.sleepy { background: var(--warn); }
.pet-info { flex: 1; min-width: 0; }
.pet-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.pet-top b { font-size: 18px; color: var(--text); }
.pet-sub { display: block; font-size: var(--fs-0); color: var(--text-faint); margin-top: 3px; font-family: var(--font-mono); }
.pet-say { font-size: var(--fs-2); color: var(--text-dim); line-height: 1.65; position: relative; z-index: 1; min-height: 1.6em; }
.wm {
  position: absolute; right: -8px; bottom: -10px; width: 92px; height: 64px;
  color: rgba(59, 150, 212, 0.08); pointer-events: none;
}

.nums { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
@media (max-width: 720px) { .nums { grid-template-columns: repeat(2, 1fr); } }
.num-tile {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; padding: 20px 12px; gap: 6px;
}
.num-tile b {
  font-size: 30px; font-weight: 800; color: var(--text);
  font-variant-numeric: tabular-nums; line-height: 1.15;
}
.num-tile span { font-size: var(--fs-0); color: var(--text-faint); font-weight: 500; }

.sec-t { font-size: var(--fs-1); font-weight: 700; color: var(--text-dim); margin-bottom: 10px; }
.abils { display: grid; grid-template-columns: repeat(auto-fill, minmax(215px, 1fr)); gap: 12px; }
.abil { display: flex; align-items: center; gap: 12px; padding: 14px 18px; }
.a-ic {
  width: 38px; height: 38px; border-radius: 12px; flex: none;
  background: var(--accent-soft); color: var(--accent); display: grid; place-items: center;
}
.a-m { flex: 1; min-width: 0; }
.a-m b { font-size: var(--fs-2); display: block; color: var(--text); }
.a-w { font-size: var(--fs-1); color: var(--text-faint); }
.abil.ok .a-w { color: var(--ok); font-weight: 600; }
.abil.warn .a-w { color: var(--warn); font-weight: 600; }
.a-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.abil.ok .a-dot { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
.abil.warn .a-dot { background: var(--warn); box-shadow: 0 0 0 3px var(--warn-soft); animation: breathe 2.4s infinite; }
.abil.mute .a-dot { background: var(--line); }

.facets { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 12px; }
.facet .r { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.facet .ev { color: var(--text-faint); font-size: var(--fs-1); margin: 8px 0 0; }

.bottom-duo { display: grid; grid-template-columns: 1.35fr 1fr; gap: 16px; }
@media (max-width: 900px) { .bottom-duo { grid-template-columns: 1fr; } }

.diag summary { cursor: pointer; color: var(--text-faint); font-size: var(--fs-1); font-weight: 600; }
.diag[open] summary { margin-bottom: var(--sp-2); }

.gate-note { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; padding: var(--sp-2) var(--sp-3); }
.gate-note span { color: var(--text-faint); font-size: var(--fs-0); line-height: 1.6; }
.gate-note code { font-family: var(--font-mono); color: var(--text-dim); }

.stale-note { display: flex; align-items: baseline; gap: var(--sp-2); padding: var(--sp-2) var(--sp-3); background: var(--warn-soft); }
.stale-note b { color: var(--warn); font-size: var(--fs-1); flex: none; }
.stale-note span { color: var(--text-dim); font-size: var(--fs-0); }

.skel { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: var(--sp-3); }
.sk { height: 90px; border-radius: var(--r-m); background: var(--surface-2); animation: breathe 1.4s infinite; }
.errbox b { color: var(--bad); }
.errbox p { color: var(--text-dim); }
</style>
