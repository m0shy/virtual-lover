// 定时轮询（页面自己的数据刷新用；全局状态轮询在 statusStore.ts）。
// 页面不可见时暂停——省请求，也省后端日志；切回前台立即补一次再按原节拍续上。
import { onMounted, onUnmounted } from 'vue'

export function usePolling(task: () => unknown, everyMs: () => number) {
  let timer = 0
  const arm = () => {
    window.clearTimeout(timer)
    timer = document.hidden ? 0 : window.setTimeout(() => { void task(); arm() }, everyMs())
  }
  const onVisibility = () => { if (!document.hidden) { void task(); arm() } }
  onMounted(() => {
    document.addEventListener('visibilitychange', onVisibility)
    arm()
  })
  onUnmounted(() => {
    window.clearTimeout(timer)
    document.removeEventListener('visibilitychange', onVisibility)
  })
}
