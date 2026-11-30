// 全局确认弹窗（B2）：替换原生 confirm —— `const yes = await ask('删除这个对话？', { danger: true })`
import { reactive } from 'vue'

export interface ConfirmOptions { title?: string; danger?: boolean; okText?: string; cancelText?: string }
interface ConfirmState {
  open: boolean; text: string; opts: ConfirmOptions; password: boolean; id: number
  resolve: ((v: { token: string } | null) => void) | null
}

export const confirmState = reactive<ConfirmState>({
  open: false, text: '', opts: {}, password: false, id: 0, resolve: null,
})

function prompt(text: string, opts: ConfirmOptions, password: boolean): Promise<{ token: string } | null> {
  return new Promise(resolve => {
    if (confirmState.open) { resolve(null); return }
    confirmState.text = text
    confirmState.opts = opts
    confirmState.password = password
    confirmState.id++
    confirmState.open = true
    confirmState.resolve = resolve
  })
}

export async function ask(text: string, opts: ConfirmOptions = {}): Promise<boolean> {
  return !!await prompt(text, opts, false)
}

export async function askToken(text: string, opts: ConfirmOptions = {}): Promise<string | null> {
  return (await prompt(text, opts, true))?.token ?? null
}

export function settle(yes: boolean, token = '') {
  if (yes && confirmState.password && !token.trim()) return
  confirmState.resolve?.(yes ? { token: token.trim() } : null)
  confirmState.open = false
  confirmState.resolve = null
}
