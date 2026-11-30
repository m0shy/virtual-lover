// 弹层（对话框 / 抽屉）共用的两件无障碍事务。
//
//   1. 打开期间锁住页面滚动，关掉最后一个弹层才解锁。抽屉上再弹确认框算嵌套：按引用计数，
//      确认框关掉时抽屉还开着，页面仍然不能滚。
//   2. 打开时把键盘焦点移进弹层，关闭后还给它原来的位置。嵌套时由最上层的弹层接管：它关掉后，
//      焦点交还给下一层里刚才的地方；下一层也关掉，才回到当初打开它的那个按钮上。
//
// 另外最上层的弹层里 Tab 键循环，焦点不会跑到被遮住的页面上。
import { nextTick, onMounted, onUnmounted, watch, type Ref } from 'vue'

interface Layer { root: () => HTMLElement | null; back: HTMLElement | null }

const stack: Layer[] = []
let locks = 0
const saved = { overflow: '', padding: '' }

const FOCUSABLE = [
  'a[href]', 'button:not([disabled])', 'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])', 'textarea:not([disabled])', '[tabindex]:not([tabindex="-1"])',
].join(',')

function lockScroll() {
  if (locks++ > 0) return
  const html = document.documentElement
  // 滚动条占的宽度：锁住后它消失，页面内容会横向跳一下，补回去
  const bar = window.innerWidth - html.clientWidth
  saved.overflow = html.style.overflow
  saved.padding = document.body.style.paddingRight
  html.style.overflow = 'hidden'
  if (bar > 0) {
    document.body.style.paddingRight = `${bar}px`
    html.style.setProperty('--vl-scrollbar', `${bar}px`)
  }
}

function unlockScroll() {
  if (--locks > 0) return
  const html = document.documentElement
  html.style.overflow = saved.overflow
  document.body.style.paddingRight = saved.padding
  html.style.removeProperty('--vl-scrollbar')
}

const focusWithoutScrolling = (el: HTMLElement | null) => el?.focus({ preventScroll: true })

function onTab(e: KeyboardEvent) {
  // 只管 Tab（含 Shift+Tab）。别的按键一律放行：这个监听是挂在整份文档上的，不先认一下按键，
  // 焦点落在末尾控件上时回车、空格、打字都会被当成「要绕回开头」而吞掉——按钮按不动，焦点还跳走。
  if (e.key !== 'Tab') return
  const root = stack[stack.length - 1]?.root() ?? null
  if (!root) return
  const items = [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(el => el.getClientRects().length > 0)
  if (!items.length) { e.preventDefault(); return }
  const first = items[0], last = items[items.length - 1]
  const active = document.activeElement
  if (e.shiftKey && (active === first || !root.contains(active))) { e.preventDefault(); focusWithoutScrolling(last) }
  else if (!e.shiftKey && (active === last || !root.contains(active))) { e.preventDefault(); focusWithoutScrolling(first) }
}

function syncTabListener() {
  if (stack.length) document.addEventListener('keydown', onTab)
  else document.removeEventListener('keydown', onTab)
}

/**
 * open：弹层现在是否开着（每次渲染后会被读取）。root：弹层最外层元素的模板 ref——它要有 tabindex="-1"，
 * 焦点先落在它身上，按 Tab 才进到里面的控件。
 */
export function useOverlay(open: () => boolean, root: Ref<HTMLElement | null>) {
  let mine: Layer | null = null

  // 弹层的内容是 v-if 出来的：等下一帧渲染完，最外层元素才存在
  const enter = async () => {
    await nextTick()
    const el = root.value
    if (!el || mine || !open()) return
    mine = { root: () => root.value, back: document.activeElement as HTMLElement | null }
    stack.push(mine)
    lockScroll()
    focusWithoutScrolling(el)
    syncTabListener()
  }
  const leave = () => {
    const layer = mine
    if (!layer) return
    mine = null
    stack.splice(stack.indexOf(layer), 1)
    unlockScroll()
    const below = stack[stack.length - 1]?.root() ?? null
    if (below) {
      // 下一层还开着：焦点交还给它里面刚才的位置；那个位置已经没了（比如列表刷新过），就落在它的弹层上
      focusWithoutScrolling(layer.back && below.contains(layer.back) ? layer.back : below)
    } else if (layer.back?.isConnected) {
      focusWithoutScrolling(layer.back)
    }
    syncTabListener()
  }

  watch(open, o => { if (o) void enter(); else leave() })
  onMounted(() => { if (open()) void enter() })
  onUnmounted(leave)
}
