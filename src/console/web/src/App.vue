<script setup lang="ts">
// 主壳层 v7（NapCat × AstrBot 轻盈风）：
// - 无硬边界的通透左侧栏 + NapCat 式浅色柔光选中项 & 小短杠胶囊 + 底部浅/深色主题切换
// - 顶部悬浮圆角毛玻璃栏（面包屑 + 迷你陪伴状态丸子，随时可见但不厚重）
// - 7 个轻松直观的工作区 + 100% 兼容所有旧 #/ 路由
// - 首屏只带首页；其余 6 个工作区第一次切过去时才取分包（见 lazy.ts）
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import Home from './views/Home.vue'
import { lazyPage } from './lazy'
import Toast from './components/Toast.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import ConversationDrawer from './components/ConversationDrawer.vue'
import CommandPalette from './components/CommandPalette.vue'
import Icon from './components/Icon.vue'
import { lockGate } from './api'
import { st, startStatusPolling, stopStatusPolling } from './statusStore'
import { expectLock } from './lockout'
import { toast } from './toast'

const Wizard = lazyPage(() => import('./views/Wizard.vue'))
const Tune = lazyPage(() => import('./views/Tune.vue'))
const Connect = lazyPage(() => import('./views/Connect.vue'))
const Abilities = lazyPage(() => import('./views/Abilities.vue'))
const Memory = lazyPage(() => import('./views/Memory.vue'))
const System = lazyPage(() => import('./views/System.vue'))

startStatusPolling()

// 窄屏（手机）下顶栏不显示，迷你伴生体状态丸子搬进页面顶上的导航条里（见模板里的 Teleport）。
// 断点和样式里的 @media (max-width: 960px) 是同一个。
const narrowQuery = window.matchMedia('(max-width: 960px)')
const narrow = ref(narrowQuery.matches)
const onNarrowChange = (e: MediaQueryListEvent) => { narrow.value = e.matches }

export type Page = 'home' | 'wizard' | 'tune' | 'connect' | 'abilities' | 'memory' | 'system'

interface RouteState {
  page: Page
  tab?: string
  sub?: string
}

const NAV: Array<{ key: Page; label: string; icon: string }> = [
  { key: 'home', label: '小窝首页', icon: 'home' },
  { key: 'wizard', label: '新手引导', icon: 'spark' },
  { key: 'tune', label: '性格 & 大脑', icon: 'cpu' },
  { key: 'connect', label: 'QQ & 语音', icon: 'wave' },
  { key: 'abilities', label: '技能 & 市场', icon: 'puzzle' },
  { key: 'memory', label: '记忆小本本', icon: 'archive' },
  { key: 'system', label: '日常 & 日志', icon: 'settings' },
]

const parseRoute = (): RouteState => {
  const raw = location.hash.replace(/^#\/?/, '')
  const [pathPart, qs] = raw.split('?')
  const slug = (pathPart || '').toLowerCase()
  const params = new URLSearchParams(qs || '')
  const tab = params.get('tab') || undefined
  const sub = params.get('sub') || undefined

  switch (slug) {
    case '':
    case 'home':
      return { page: 'home' }
    case 'wizard':
      return { page: 'wizard' }
    case 'tune':
      return { page: 'tune', tab }
    case 'connect':
      return { page: 'connect', tab: tab || 'qq' }
    case 'qq':
      return { page: 'connect', tab: 'qq' }
    case 'voice':
      return { page: 'connect', tab: 'voice' }
    case 'abilities':
      return { page: 'abilities', tab: tab || 'caps', sub }
    case 'dsh':
      return { page: 'abilities', tab: 'assistant' }
    case 'tools':
      return { page: 'abilities', tab: 'caps', sub: tab || 'native' }
    case 'plugins':
      return { page: 'abilities', tab: tab === 'market' ? 'market' : 'installed' }
    case 'memory':
      return { page: 'memory', tab: tab || 'chats' }
    case 'chats':
      return { page: 'memory', tab: 'chats' }
    case 'vault':
      return { page: 'memory', tab: tab || 'backup' }
    case 'system':
      return { page: 'system', tab: tab || 'switches' }
    case 'settings':
      return { page: 'system', tab: tab === 'system' ? 'info' : 'switches' }
    case 'logs':
      return { page: 'system', tab: 'logs' }
    default:
      return { page: 'home' }
  }
}

const route = ref<RouteState>(parseRoute())
const sideOpen = ref(true)
const paletteOpen = ref(false)
const simpleNav = ref(localStorage.getItem('vl-simple-nav') === '1')
const visibleNav = computed(() => simpleNav.value ? NAV.filter(n => n.key !== 'wizard') : NAV)
const toggleSimpleNav = () => {
  simpleNav.value = !simpleNav.value
  localStorage.setItem('vl-simple-nav', simpleNav.value ? '1' : '0')
}
const onGlobalKey = (e: KeyboardEvent) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    paletteOpen.value = !paletteOpen.value
  }
}
const dark = ref(localStorage.getItem('vl-theme') === 'dark')

const applyTheme = (isDark: boolean) => {
  document.documentElement.classList.toggle('dark', isDark)
  localStorage.setItem('vl-theme', isDark ? 'dark' : 'light')
}
const toggleTheme = () => {
  dark.value = !dark.value
  applyTheme(dark.value)
}

const nav = (p: Page) => {
  location.hash = '/' + p
  route.value = parseRoute()
}
const goHash = (h: string) => { location.hash = h }
const onHashChange = () => { route.value = parseRoute() }

// 一键锁屏：设了访问口令（门锁开着）才有意义。服务端清掉开门 cookie，刷新后首页就是门锁页。
const locking = ref(false)
const lockNow = async () => {
  if (locking.value) return
  locking.value = true
  stopStatusPolling()
  expectLock(true)                 // 上锁之后的 401 是意料之中：别当成「被锁在外面」去报错、重载
  try { await lockGate() }
  catch (e) {
    expectLock(false)              // 没锁上：一切照常
    startStatusPolling()
    locking.value = false
    toast.bad('没能锁上：' + (e as Error).message)
    return
  }
  location.reload()
}

const menuEl = ref<HTMLElement | null>(null)
const menuMore = ref(false)      // 导航条右边还有没露出来的工作区（手机上右缘淡出一点当提示）
const syncMenuMore = () => {
  const el = menuEl.value
  menuMore.value = !!el && el.scrollWidth - el.clientWidth - el.scrollLeft > 1
}
// 手机上导航条自己横向滚动（一屏放不下 7 个工作区）：把当前那一项滚到看得见的地方——
// 从页面里的链接跳过去、或者直接用地址打开靠后的工作区时，选中的那项不会留在屏幕外
const revealActiveTab = async (behavior: ScrollBehavior = 'smooth') => {
  await nextTick()
  if (narrow.value) menuEl.value?.querySelector('.on')?.scrollIntoView({ block: 'nearest', inline: 'center', behavior })
  syncMenuMore()
}
watch([route, narrow], () => { void revealActiveTab() })
// 导航条的宽度会被别的东西改变——比如门锁开着时「锁定小窝」要等状态回来才出现，它一出现条就窄了一截。
// 宽窄一变，之前滚好的位置就不对了：按新宽度把当前项再滚进来一次。
let menuObserver: ResizeObserver | null = null

const curLabel = computed(() => NAV.find(n => n.key === route.value.page)?.label || '小窝首页')
const moodState = computed(() => {
  const s = st.value
  if (!s) return { key: 'loading', word: '连线中…' }
  if (s.qq.state === 'online' && s.brain.state === 'ready') return { key: 'online', word: '醒着呢' }
  if (s.qq.state !== 'online') return { key: 'away', word: '潜水离线' }
  return { key: 'sleepy', word: '大脑打盹' }
})

onMounted(() => {
  applyTheme(dark.value)
  window.addEventListener('hashchange', onHashChange)
  window.addEventListener('keydown', onGlobalKey)
  narrowQuery.addEventListener('change', onNarrowChange)
  void revealActiveTab('instant')
  if (typeof ResizeObserver !== 'undefined' && menuEl.value) {
    menuObserver = new ResizeObserver(() => { void revealActiveTab('instant') })
    menuObserver.observe(menuEl.value)
  }
})
onUnmounted(() => {
  window.removeEventListener('hashchange', onHashChange)
  window.removeEventListener('keydown', onGlobalKey)
  narrowQuery.removeEventListener('change', onNarrowChange)
  menuObserver?.disconnect()
})
</script>

<template>
  <div class="shell">
    <!-- NapCat 式无硬边框通透左侧栏 -->
    <aside class="rail" :class="{ collapsed: !sideOpen }">
      <div class="brand" role="button" tabindex="0" aria-label="小窝总控" @click="nav('home')" @keydown.enter="nav('home')">
        <span class="bar-mark" />
        <span class="b-title">小窝总控</span>
      </div>

      <nav ref="menuEl" class="menu" :class="{ 'more-right': menuMore }" aria-label="主导航" @scroll.passive="syncMenuMore">
        <button v-for="n in visibleNav" :key="n.key"
                :class="{ on: route.page === n.key, wizard: n.key === 'wizard' }"
                @click="nav(n.key)">
          <span class="ico"><Icon :name="n.icon" :size="17" /></span>
          <span class="n-label">{{ n.label }}</span>
          <span v-if="n.key === 'wizard' && st?.wizard.state === 'done'" class="n-done" title="已完成">✓</span>
          <span v-else class="pill-dot" aria-hidden="true" />
        </button>
      </nav>

      <div class="rail-foot">
        <span id="rail-pet-slot" class="pet-slot" /><!-- 窄屏下迷你伴生体住这里 -->
        <button class="foot-btn" @click="toggleTheme">
          <Icon :name="dark ? 'spark' : 'moon'" :size="15" />
          <span>{{ dark ? '切回晴空亮色' : '切换柔和夜色' }}</span>
        </button>
        <button class="foot-btn" @click="toggleSimpleNav" :aria-pressed="simpleNav">
          <Icon name="list" :size="14" /><span>{{ simpleNav ? '显示新手引导' : '简洁导航' }}</span>
        </button>
        <button v-if="st?.gate_enabled" class="foot-btn lock" :disabled="locking" aria-label="锁定小窝" @click="lockNow">
          <Icon name="lock" :size="14" /><span>锁定小窝</span>
        </button>
      </div>
    </aside>

    <!-- 右侧主区：顶部 NapCat 悬浮胶囊顶栏 + 页面内容 -->
    <div class="main-col">
      <header class="topbar">
        <button class="tb-toggle" :aria-label="sideOpen ? '收起侧栏' : '展开侧栏'" @click="sideOpen = !sideOpen">
          <Icon name="list" :size="17" />
        </button>
        <span class="tb-title">{{ curLabel }}</span>
        <button class="tb-search" aria-label="全局搜索（Ctrl+K）" title="全局搜索（Ctrl+K）" @click="paletteOpen = true">
          <Icon name="search" :size="15" /><span>搜索</span><kbd>Ctrl K</kbd>
        </button>

        <!-- 右侧轻盈伴生体状态小丸子（不占侧栏，随页可见）。全站只有这一个：E2E 按 .ava-wrap 定位它。
             defer 不能去掉：Vue 是先把整棵树建好再插进文档的，不带 defer 的话首次渲染这一刻 #rail-pet-slot 还不在
             文档里，Teleport 找不到目标——手机上直接打开就不渲染，先宽后窄也搬不过去 -->
        <Teleport defer to="#rail-pet-slot" :disabled="!narrow">
          <button class="mini-pet" :class="moodState.key" @click="nav('home')" title="回到小窝首页">
            <span class="ava-wrap" :class="moodState.key">
              <span class="m-fish" aria-hidden="true">🐟</span>
            </span>
            <span class="m-name">小家伙</span>
            <span class="m-pill"><i /><span class="m-word">{{ moodState.word }}</span></span>
          </button>
        </Teleport>
      </header>

      <main class="stage">
        <Transition name="page" mode="out-in">
          <div :key="route.page" class="page-holder">
            <Home v-if="route.page === 'home'" />
            <Wizard v-else-if="route.page === 'wizard'" />
            <Tune v-else-if="route.page === 'tune'" :initial-tab="route.tab" />
            <Connect v-else-if="route.page === 'connect'" :initial-tab="route.tab" />
            <Abilities v-else-if="route.page === 'abilities'" :initial-tab="route.tab" :initial-sub="route.sub" />
            <Memory v-else-if="route.page === 'memory'" :initial-tab="route.tab" />
            <System v-else :initial-tab="route.tab" />
          </div>
        </Transition>
      </main>
    </div>
  </div>

  <Toast />
  <ConfirmDialog />
  <ConversationDrawer />
  <CommandPalette :open="paletteOpen" @close="paletteOpen = false" @go="goHash" />
</template>

<style scoped>
.shell { display: flex; min-height: 100vh; }

/* NapCat 式通透侧栏：无硬竖线，直接融进画布 */
.rail {
  width: 242px; flex: none; display: flex; flex-direction: column;
  padding: 22px 16px 18px;
  position: sticky; top: 0; height: 100vh; overflow-y: auto;
  transition: width 240ms var(--ease), padding 240ms var(--ease), opacity 200ms var(--ease);
  scrollbar-width: none;
}
.rail::-webkit-scrollbar { display: none; }
.rail.collapsed { width: 0; padding-left: 0; padding-right: 0; opacity: 0; overflow: hidden; pointer-events: none; }

.brand {
  display: flex; align-items: center; gap: 11px; padding: 8px 12px 24px;
  cursor: pointer; user-select: none;
}
.bar-mark {
  width: 4px; height: 20px; border-radius: 999px;
  background: var(--grad-accent); box-shadow: 0 2px 8px rgba(59, 150, 212, 0.35);
}
.b-title { font-size: 20px; font-weight: 800; letter-spacing: 0.02em; color: var(--text); }

.menu { display: flex; flex-direction: column; gap: 6px; flex: 1; }
.menu button {
  width: 100%; display: flex; align-items: center; gap: 11px;
  background: transparent; color: var(--text-dim); border: 0; text-align: left;
  padding: 11px 14px; border-radius: 14px; cursor: pointer;
  font-family: inherit; transition: all 200ms var(--ease);
}
.menu button .ico { color: var(--text-faint); display: grid; place-items: center; flex: none; transition: color 180ms; }
.menu button .n-label { font-size: var(--fs-2); font-weight: 500; }
.menu button .pill-dot {
  margin-left: auto; width: 12px; height: 6px; border-radius: 999px;
  background: rgba(130, 178, 224, 0.34); transition: all 220ms var(--ease);
}
.menu button .n-done {
  margin-left: auto; width: 18px; height: 18px; border-radius: 50%;
  background: var(--ok-soft); color: var(--ok); font-size: 11px; font-weight: 800;
  display: grid; place-items: center;
}
.menu button:hover {
  background: rgba(255, 255, 255, 0.52);
  color: var(--text);
  transform: translateX(3px);
}
html.dark .menu button:hover { background: rgba(255, 255, 255, 0.06); }
.menu button.on {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
  transform: translateX(4px);
}
.menu button.on .ico { color: var(--accent); }
.menu button.on .n-label { font-weight: 700; }
.menu button.on .pill-dot { background: var(--accent); width: 16px; box-shadow: 0 0 10px rgba(59, 150, 212, 0.45); }

.rail-foot { padding-top: 14px; display: flex; flex-direction: column; gap: 8px; }
.pet-slot:empty { display: none; }     /* 桌面端伴生体住在顶栏里，这里是空的：不占间距 */
.foot-btn {
  width: 100%; display: flex; align-items: center; justify-content: center; gap: 8px;
  border: 0; border-radius: 999px; padding: 10px 14px; cursor: pointer;
  background: var(--accent-soft); color: var(--accent);
  font-family: inherit; font-size: var(--fs-1); font-weight: 600;
  transition: all 180ms var(--ease);
}
.foot-btn:hover { background: rgba(59, 150, 212, 0.18); transform: translateY(-1px); }
.foot-btn.lock { background: var(--surface-2); color: var(--text-dim); }
.foot-btn.lock:hover { background: var(--accent-soft); color: var(--accent-deep); }
.foot-btn.lock:disabled { opacity: 0.6; cursor: default; transform: none; }

/* 右侧主区 + NapCat 式悬浮圆角毛玻璃顶栏 */
.main-col { flex: 1; min-width: 0; display: flex; flex-direction: column; padding: 12px 24px 0 8px; }
.topbar {
  position: sticky; top: 10px; z-index: 25;
  height: 48px; display: flex; align-items: center; gap: 10px;
  padding: 0 10px 0 8px; border-radius: 999px;
  background: var(--glass); border: 1px solid var(--glass-border);
  backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
  box-shadow: var(--shadow-1);
}
.tb-toggle {
  width: 34px; height: 34px; border-radius: 50%; border: 0; background: transparent;
  color: var(--text-dim); display: grid; place-items: center; cursor: pointer;
  transition: background 150ms;
}
.tb-toggle:hover { background: var(--accent-soft); color: var(--accent); }
.tb-title { font-size: 16px; font-weight: 700; color: var(--text); }
.tb-search { margin-left: 4px; display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--line); background: var(--surface-solid); color: var(--text-faint); border-radius: 999px; padding: 5px 9px; font: inherit; font-size: 11px; cursor: pointer; }
.tb-search:hover { color: var(--accent); border-color: var(--accent-line); }
.tb-search kbd { font-size: 9px; color: var(--text-faint); background: var(--surface-2); border-radius: 4px; padding: 1px 4px; }

.mini-pet {
  margin-left: auto; display: inline-flex; align-items: center; gap: 8px;
  border: 0; background: var(--surface-2); border-radius: 999px;
  padding: 4px 12px 4px 5px; cursor: pointer; font-family: inherit;
  transition: all 180ms var(--ease);
}
.mini-pet:hover { background: var(--accent-soft); }
.ava-wrap { width: 28px; height: 28px; border-radius: 50%; overflow: hidden; display: grid; place-items: center; background: var(--surface-solid); flex: none; transition: filter 400ms; }
.ava-wrap.away { filter: grayscale(0.85) opacity(0.78); }
.ava-wrap.sleepy { filter: saturate(0.55); }
.m-ava { width: 100%; height: 100%; object-fit: cover; display: block; }
.m-fish { font-size: 15px; line-height: 1; }
.m-name { font-size: var(--fs-1); font-weight: 700; color: var(--text); }
.m-pill { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: var(--text-faint); font-weight: 600; }
.m-pill i { width: 7px; height: 7px; border-radius: 50%; background: var(--text-faint); }
.mini-pet.online .m-pill { color: var(--ok); }
.mini-pet.online .m-pill i { background: var(--ok); animation: breathe 2.6s infinite; }
.mini-pet.sleepy .m-pill { color: var(--warn); }
.mini-pet.sleepy .m-pill i { background: var(--warn); }

.stage { flex: 1; padding: 24px 8px 48px; }
.page-holder { max-width: 1120px; margin: 0 auto; min-height: calc(100vh - 140px); }

@media (max-width: 960px) {
  .shell { flex-direction: column; }
  .rail, .rail.collapsed {
    width: 100%; height: auto; position: static; flex-direction: row; align-items: center; gap: 6px;
    padding: 10px 12px; opacity: 1; pointer-events: auto;
  }
  .brand { padding: 0 2px 0 6px; flex: none; }
  /* 导航在手机上自己横向滚动，铺满剩下的宽度；伴生体状态丸子和主题按钮钉在右端，不被滚走 */
  .menu {
    flex-direction: row; flex: 1 1 auto; min-width: 0; gap: 4px;
    overflow-x: auto; scrollbar-width: none;
  }
  .menu::-webkit-scrollbar { display: none; }
  /* 右边还有没露出来的工作区时，右缘淡出一点：不然一屏只看得到两项，像只有这两个 */
  .menu.more-right {
    -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 22px), transparent);
    mask-image: linear-gradient(to right, #000 calc(100% - 22px), transparent);
  }
  .menu button { width: auto; white-space: nowrap; padding: 7px 10px; gap: 9px; transform: none !important; }
  .menu button .pill-dot { display: none; }
  /* 只有向导那一项例外：没完成时的占位点也占 18px，状态回来后「✓」换上来宽度不变，导航条不会横跳一下 */
  .menu button.wizard .pill-dot, .menu button.wizard.on .pill-dot {
    display: block; width: 18px; height: 18px; margin-left: 0; background: transparent; box-shadow: none;
  }
  .rail-foot { flex-direction: row; align-items: center; gap: 6px; padding: 0 0 0 2px; flex: none; }
  .foot-btn { width: auto; padding: 8px 10px; }
  .foot-btn span { display: none; }
  /* 迷你伴生体这时住在导航条里：名字放不下，只留头像和状态词（离线变灰、打盹褪色） */
  .pet-slot { display: flex; align-items: center; }
  .rail-foot .mini-pet { padding: 3px 8px 3px 4px; gap: 5px; }
  .rail-foot .mini-pet .m-name { display: none; }
  .rail-foot .ava-wrap { width: 24px; height: 24px; }
  .main-col { padding: 8px 12px 0; }
  .topbar { display: none; }
  .stage { padding: 12px 0 36px; }
}

/* 手机（平板以上标题和状态词都放得下）：标题让出宽度——点色条和点「小窝首页」是同一件事 */
@media (max-width: 560px) {
  .b-title { display: none; }
  .rail-foot .mini-pet .m-word { display: none; }
}

.page-enter-active, .page-leave-active { transition: opacity 160ms var(--ease), transform 160ms var(--ease); }
.page-enter-from { opacity: 0; transform: translateY(8px); }
.page-leave-to { opacity: 0; transform: translateY(-4px); }
</style>
