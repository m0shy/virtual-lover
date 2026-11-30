// 全局状态单例（v9 框架统一）：此前 Home/Presence/性格与大脑各自 8 秒轮询同一接口、互相不同步——
// 现在全站只轮询一次，所有屏同一秒看到同一份状态。startStatusPolling() 在 App 挂载时调一次。
//
// 轮询不是固定节拍的 setInterval：
//   - 请求互斥：上一拍还没回来就不发下一拍（后端慢时不再越叠越多）；
//   - 失败退避：连续失败后间隔 8 秒 → 16 秒 → 30 秒（封顶），成功一次就恢复；
//   - 页签隐藏时暂停，切回前台立即刷一次再续；
//   - 主动刷新（refreshStatusNow）带 X-VL-Fresh 请求头，绕过后端 2 秒的短缓存。
import { ref } from 'vue'
import { fetchStatus, type Status } from './api'
import { isLockedOut } from './lockout'

export const st = ref<Status | null>(null)
export const stErr = ref('')
const BACKOFF_MS = [8_000, 16_000, 30_000]

let intervalMs = 8000
let timer = 0
let started = false
let inFlight = false
let failures = 0                  // 连续失败的次数
let freshQueued = false           // 有一拍在路上时又来了主动刷新：等它回来紧接着补一次

function schedule() {
  window.clearTimeout(timer)
  timer = 0
  if (!started || document.hidden) return
  timer = window.setTimeout(() => { void tick() }, failures ? BACKOFF_MS[Math.min(failures, BACKOFF_MS.length - 1)] : intervalMs)
}

async function tick(fresh = false): Promise<void> {
  if (inFlight) { freshQueued ||= fresh; return }
  if (isLockedOut()) return       // 被锁在外面了：lockOut 已经在处理，不再空转
  inFlight = true
  try {
    st.value = await fetchStatus(fresh)
    stErr.value = ''
    failures = 0
  } catch {
    stErr.value = '状态服务不可达'       // st 留着上一次的值：界面照常显示，只是标一句「刷新失败」
    failures++
  } finally {
    inFlight = false
  }
  if (freshQueued) { freshQueued = false; return tick(true) }
  schedule()
}

export function startStatusPolling(everyMs = 8000) {
  if (started) return
  started = true
  intervalMs = everyMs
  document.addEventListener('visibilitychange', onVisibility)
  void tick()
}
function onVisibility() {
  if (!started) return
  if (document.hidden) {
    window.clearTimeout(timer); timer = 0
  } else {
    void tick()                     // 回到前台：不等下一个节拍
  }
}

export function stopStatusPolling() {
  window.clearTimeout(timer); timer = 0
  document.removeEventListener('visibilitychange', onVisibility)
  started = false
}

// 手动「重试」「保存后立即刷新」的出口：绕过后端短缓存立刻拉一次
export async function refreshStatusNow() {
  await tick(true)
}
