// 全局错误边界（F2）：未捕获异常 → toast 提示（不白屏、不沉默）
import { createApp } from 'vue'
import './style.css'
import App from './App.vue'
import { toast } from './toast'

const app = createApp(App)
app.config.errorHandler = (err, _instance, info) => {
  console.error('[VL]', info, err instanceof Error ? err.name : 'Error')
  toast.bad('操作未能完成，请重试或查看诊断。')
}

// 非首页的工作区是按需加载的。控制台升级后，旧标签页里这些分包的文件名已经失效，切过去会取不到——
// Vite 在预载失败时派发这个事件，同一个页签与构建只自动刷新一次，再失败时
// 就交给页面里的「重新载入」按钮（PageLoadError），不来回刷。
window.addEventListener('vite:preloadError', () => {
  const build = document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.getAttribute('src')
  if (!build) return
  try {
    const key = `vl-chunk-reload:${build}`
    if (sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, '1')
    if (sessionStorage.getItem(key) === '1') location.reload()
  } catch { /* With no durable tab marker, leave recovery to the manual retry button. */ }
})

app.mount('#app')

// Update any old worker without installing new caches or intercepting requests.
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  navigator.serviceWorker.getRegistration('/').then(reg => {
    if (reg && reg.scope === `${location.origin}/` && (reg.active || reg.waiting || reg.installing)?.scriptURL === `${location.origin}/sw.js`) {
      return reg.update()
    }
  }).catch(() => {})
}
