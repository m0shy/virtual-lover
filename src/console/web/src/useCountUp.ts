// 数字滚动（C3）：数值变化时 requestAnimationFrame 计数动画
import { ref, watch, onUnmounted } from 'vue'

export function useCountUp(target: () => number | undefined, duration = 600) {
  const shown = ref<number>(target() ?? 0)
  let raf = 0
  const animate = (from: number, to: number) => {
    cancelAnimationFrame(raf)
    const t0 = performance.now()
    const step = (t: number) => {
      const p = Math.min(1, (t - t0) / duration)
      const eased = 1 - Math.pow(1 - p, 3)
      shown.value = Math.round(from + (to - from) * eased)
      if (p < 1) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
  }
  watch(target, (to, from) => {
    if (typeof to !== 'number') { shown.value = 0; return }
    animate(typeof from === 'number' ? from : 0, to)
  }, { immediate: false })
  onUnmounted(() => cancelAnimationFrame(raf))
  return shown
}
