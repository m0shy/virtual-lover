<script setup lang="ts">
// QQ 通道（子视图，可嵌入 Connect.vue 或独立挂载）：扫码舞台、登录态、消息链路、专属主号守卫、快速登录与消息桥
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { nc, ab, fetchApi, fetchQr } from '../api'
import { askToken } from '../confirm'
import { qrDataUrl } from '../qrcode'
import { usePolling } from '../usePolling'
import { toast } from '../toast'
import SectionHead from '../components/SectionHead.vue'
import QqNative from '../components/QqNative.vue'
import Btn from '../components/Btn.vue'
import Card from '../components/Card.vue'
import Badge from '../components/Badge.vue'
import GuardBindingCard from '../components/GuardBindingCard.vue'

defineProps<{ embedded?: boolean }>()

const login = ref<{ isLogin?: boolean; loginPhase?: string } | null>(null)
const link = ref<{ status?: string; error_count?: number; last_error?: string | null } | null>(null)
const err = ref('')
const qrImg = ref('')
const qrAt = ref(0)
const quick = ref<{ bot_qq_tail: string; binding_ref: string } | null>(null)
const quickBusy = ref(false)
const msg = ref('')
let retryTimer = 0

// 登录状态、链路统计、通道清单互不依赖：同时去取，哪个先回来先显示，哪个失败都不拖累另外两个。
// 页面是出错还是正常显示只看登录状态；另两样取不到就各显示各的空。
const loadLogin = async () => {
  try {
    const j = await nc.status()
    login.value = j.data || {}; err.value = ''
  } catch (e) { err.value = 'QQ 服务不可达：' + (e as Error).message }
}
const loadChain = async () => {
  try {
    const s = await ab.get<{ platforms?: any[] }>('bots/stats')
    link.value = s.platforms?.find((p: any) => p.id === 'napcat') || null
  } catch { link.value = null }
}
const loadStatus = () => Promise.allSettled([loadLogin(), loadChain(), loadQuick()])
const refreshQr = async () => {
  qrAt.value = Date.now()
  const url = await fetchQr().catch(() => '')
  // 绘制二维码的库这时才加载：已经在线、不用扫码的用户永远不会下载它
  qrImg.value = url ? await qrDataUrl(url, 250) : ''
}
const tick = () => {
  if (online.value) return
  const age = Date.now() - qrAt.value
  if (qrImg.value ? age > 100_000 : age > 15_000) refreshQr()
}
const linkDetail = ref<{ onebot: { source: string; heart: number; reconnect: number } | null; webui: { token_set: boolean } | null } | null>(null)
const loadLink = async () => {
  try {
    const j = await (await fetchApi('/api/console/qq/linkinfo')).json()
    linkDetail.value = j?.data || null
  } catch { linkDetail.value = null }
}
const loadQuick = async () => {
  try {
    quick.value = (await nc.quick()).data
  } catch { quick.value = null }
}
const quickLogin = async () => {
  const target = quick.value
  if (!target?.bot_qq_tail || online.value || quickBusy.value) return
  const token = await askToken(`快速登录已绑定的小号（尾号 ${target.bot_qq_tail}）？`, { okText: '确认快速登录' })
  if (token === null) return
  quickBusy.value = true; msg.value = ''
  try {
    await nc.login(target.binding_ref, token)
    toast.ok('快速登录已发起'); msg.value = '快速登录已发起，等待 QQ 确认。'
  } catch (e) { toast.bad('失败：' + (e as Error).message); msg.value = '失败：' + (e as Error).message }
  quickBusy.value = false
  clearTimeout(retryTimer)
  retryTimer = window.setTimeout(loadStatus, 3000)
}
const online = computed(() => login.value?.isLogin === true)
const PHASE: Record<string, string> = { ready: '已就绪', waiting_qrcode: '等待扫码', waiting_scan: '等手机确认', logining: '登录中', offline: '离线' }

const PHASE_STEPS = [
  { key: 'waiting_qrcode', label: '二维码已出' },
  { key: 'waiting_scan', label: '已扫码' },
  { key: 'logining', label: '登录中' },
  { key: 'online', label: '已在线' },
]
const phaseIdx = computed(() => {
  if (online.value) return 3
  const p = login.value?.loginPhase
  if (p === 'waiting_scan') return 1
  if (p === 'logining') return 2
  return 0
})
const phaseHint = computed(() => {
  if (online.value) return '联机成功，正在安静接收消息。'
  const p = login.value?.loginPhase
  if (p === 'waiting_scan') return '扫到了，请在手机上点击「确认登录」。'
  if (p === 'logining') return '正在建立连接，几秒钟就好…'
  return '请用伴生体专用小号的手机 QQ 扫描上方二维码。'
})
onMounted(async () => {
  // 扫码、快登和接线摘要独立加载。
  void loadQuick()
  void loadLink()
  void loadChain()
  await loadLogin()
  if (!online.value) await refreshQr()
})
// 每 5 秒看一眼登录状态（顺带按需换二维码）；页面不可见时停，切回来立即补一次
usePolling(() => { void loadStatus(); tick() }, () => 5000)
onUnmounted(() => clearTimeout(retryTimer))
</script>

<template>
  <SectionHead v-if="!embedded" title="QQ 通道" sub="管理伴生体的 QQ 账号联机、消息链路与专属主号安全守卫。" />
  <div v-if="err && !login" class="eb"><b>{{ err }}</b> <Btn @click="loadStatus">重试</Btn></div>

  <div v-else class="l-band">
    <Card v-if="!online" class="qrstage" variant="tint">
      <img v-if="qrImg" :src="qrImg" alt="登录二维码" />
      <p v-else class="ev">二维码暂时取不出来——QQ 桥还没就绪，可前往「日常 & 日志」查看日志。</p>
      <div class="phases" v-if="qrImg">
        <template v-for="(s, i) in PHASE_STEPS" :key="s.key">
          <div class="ph" :class="{ done: i < phaseIdx, now: i === phaseIdx }">
            <span class="ph-dot" /><span class="ph-lb">{{ s.label }}</span>
          </div>
          <span v-if="i < PHASE_STEPS.length - 1" class="ph-line" :class="{ done: i < phaseIdx }" />
        </template>
      </div>
      <Transition name="hint" mode="out-in">
        <p class="ev phase-hint" :key="phaseHint">{{ phaseHint }}</p>
      </Transition>
      <p class="ev">约 2 分钟自动刷新；请用小号手机实况扫码，不要走相册识别。</p>
      <div class="qr-act"><Btn v-if="qrImg" variant="primary" @click="refreshQr">换一张新码</Btn></div>
    </Card>

    <div class="duo">
      <Card>
        <div class="row1"><b>QQ 登录</b>
          <Badge :tone="online ? 'ok' : 'bad'">{{ online ? '在线' : (PHASE[login?.loginPhase || ''] || '离线') }}</Badge></div>
        <p class="ev">{{ online ? 'QQ 已登录；是否允许通信以守卫状态为准。' : '仅使用伴生体小号扫码。' }}</p>
      </Card>
      <Card>
        <div class="row1"><b>消息链路</b>
          <Badge :tone="link?.status === 'running' ? 'ok' : 'bad'">{{ link?.status === 'running' ? '已连接' : '未连接' }}</Badge></div>
        <p class="ev">链路接通只代表管道在线；需小号登录且主号已绑定才会回复。累计错误 {{ link?.error_count ?? '—' }} 次<template v-if="link?.last_error"> · {{ link.last_error }}</template></p>
      </Card>
    </div>

    <GuardBindingCard />

    <QqNative />

    <Card v-if="quick?.bot_qq_tail && !online">
      <div class="row1"><b>快速登录</b><Btn :loading="quickBusy" @click="quickLogin">小号尾号 {{ quick.bot_qq_tail }}</Btn></div>
    </Card>

    <details class="linkinfo">
      <summary>连接详情（专线体检）</summary>
      <Card v-if="linkDetail?.onebot" class="li-card">
        <div class="li-row"><span>中枢反向专线</span><code>{{ linkDetail.onebot.source === 'bound' ? '绑定小号配置' : '默认配置' }} · 已核对</code></div>
        <div class="li-row"><span>心跳间隔</span><code>{{ linkDetail.onebot.heart }} ms</code></div>
        <div class="li-row"><span>断线重连间隔</span><code>{{ linkDetail.onebot.reconnect }} ms</code></div>
        <div class="li-row"><span>协议台口令</span><code>{{ linkDetail.webui?.token_set ? '已设置' : '未设置' }}</code></div>
      </Card>
      <p v-else class="li-none">暂未读到消息桥的反连配置（可能尚未配置反向连接）。</p>
    </details>

    <p v-if="msg" class="msg">{{ msg }}</p>
  </div>
</template>

<style scoped>
.qrstage {
  max-width: 400px; width: 100%; margin: 0 auto; align-self: center;
  text-align: center; padding: var(--sp-5);
  border-color: var(--accent-line); border-style: dashed;
}
.qrstage img { display: block; margin: 0 auto var(--sp-3); background: #fff; padding: var(--sp-2); border-radius: var(--r-m); border: 1px solid var(--line); }
.qr-act { margin-top: var(--sp-3); }

.phases { display: flex; align-items: center; justify-content: center; gap: 6px; margin: 0 auto var(--sp-2); max-width: 420px; }
.ph { display: flex; align-items: center; gap: 5px; }
.ph-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--line); transition: all var(--dur-2) var(--ease); flex: none; }
.ph.now .ph-dot { background: var(--accent); box-shadow: 0 0 0 4px var(--accent-soft); animation: breathe 1.6s var(--ease) infinite; }
.ph.done .ph-dot { background: var(--ok); }
.ph-lb { font-size: var(--fs-0); color: var(--text-faint); white-space: nowrap; }
.ph.now .ph-lb { color: var(--accent-deep); font-weight: 700; }
.ph.done .ph-lb { color: var(--text-dim); }
.ph-line { width: 18px; height: 2px; background: var(--line); border-radius: 2px; flex: none; }
.ph-line.done { background: var(--ok); }
.phase-hint { font-weight: 600; color: var(--text); min-height: 1.4em; }
.hint-enter-active, .hint-leave-active { transition: opacity 200ms var(--ease), transform 200ms var(--ease); }
.hint-enter-from { opacity: 0; transform: translateY(4px); }
.hint-leave-to { opacity: 0; transform: translateY(-4px); }

.duo { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-3); }
@media (max-width: 720px) { .duo { grid-template-columns: 1fr; } }
.row1 { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.ev { color: var(--text-dim); font-size: var(--fs-1); margin: 8px 0 0; line-height: 1.55; }
.hint { font-size: var(--fs-0); color: var(--text-faint); }
.quick { display: flex; gap: var(--sp-2); flex-wrap: wrap; margin-top: var(--sp-3); }
.qbtn {
  background: var(--surface-solid); color: var(--text); border: 1px solid var(--line); border-radius: var(--r-s);
  padding: 8px 14px; cursor: pointer; font-size: var(--fs-2); font-family: inherit; transition: border-color var(--dur-1);
}
.qbtn:hover { border-color: var(--accent-main); color: var(--accent-deep); }
.sec-t { display: flex; align-items: center; gap: 6px; color: var(--text-dim); font-size: var(--fs-1); font-weight: 700; margin-bottom: var(--sp-2); }
.bots { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: var(--sp-2); }
.bot.off { opacity: 0.75; }
.acts { margin-top: var(--sp-2); }
.msg { color: var(--text-dim); font-size: var(--fs-1); }
.eb { color: var(--bad); display: flex; align-items: center; gap: var(--sp-2); }
.linkinfo summary { cursor: pointer; color: var(--text-faint); font-size: var(--fs-1); font-weight: 600; }
.linkinfo[open] summary { margin-bottom: var(--sp-2); }
.li-card { display: flex; flex-direction: column; gap: 6px; }
.li-row { display: flex; align-items: baseline; gap: var(--sp-3); font-size: var(--fs-1); }
.li-row span { color: var(--text-faint); width: 96px; flex: none; }
.li-row code { font-family: var(--font-mono); color: var(--text-dim); word-break: break-all; }
.li-none { color: var(--text-faint); font-size: var(--fs-1); }
</style>
