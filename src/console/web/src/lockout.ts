// 控制台上锁（接口回 401）时的统一处理。
//
// 门锁 cookie 失效有好几种原因：口令在别处被改了、会话过期、控制台重启。这时页面还开着，
// 但每个接口都会回 401。与其让每一处各自报一句「HTTP 401」，不如说清楚发生了什么，再回到登录页重新输入口令。
import { toast } from './toast'

// The gate page clears this only after a successful unlock.
const RELOADED = 'vl-lock-reloaded'
let locked = false

export const isLockedOut = () => locked

/** 用户自己点了「锁定小窝」：接下来的 401 都在意料之中，lockOut 不再把它当成故障去报错、重载。 */
export function expectLock(on: boolean): void { locked = on }

function markRetry(): boolean {
  try {
    if (sessionStorage.getItem(RELOADED)) return false
    sessionStorage.setItem(RELOADED, '1')
    return sessionStorage.getItem(RELOADED) === '1'
  } catch { return false }
}

export function lockOut(): void {
  if (locked) return                  // 同时有好几个请求回 401：只处理一次
  locked = true
  if (!markRetry()) {
    toast.bad('控制台仍是上锁状态——请刷新页面，重新输入访问口令')
    return
  }
  toast.bad('控制台已上锁——正在回到登录页，请重新输入访问口令')
  window.setTimeout(() => location.reload(), 2000)
}
