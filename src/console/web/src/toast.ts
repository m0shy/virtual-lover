// 全局 Toast：任何组件 `toast.ok('已保存')` ——右下角滑入滑出（B1）
import { reactive } from 'vue'

export interface ToastItem { id: number; kind: 'ok' | 'bad' | 'info'; text: string }

const state = reactive<{ items: ToastItem[] }>({ items: [] })
let seq = 0

function push(kind: ToastItem['kind'], text: string) {
  const id = ++seq
  state.items.push({ id, kind, text })
  setTimeout(() => {
    const i = state.items.findIndex(t => t.id === id)
    if (i >= 0) state.items.splice(i, 1)
  }, 2600)
}

export const toast = {
  ok: (text: string) => push('ok', text),
  bad: (text: string) => push('bad', text),
  info: (text: string) => push('info', text),
  state,
}
