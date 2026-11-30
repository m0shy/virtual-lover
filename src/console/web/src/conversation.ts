// 对话详情 store（A1/A2）：全局唯一抽屉——Chats 行、Home 话题点击都能打开
import { reactive } from 'vue'
import { ab } from './api'

export interface ChatMsg { role: 'user' | 'assistant' | string; text: string }
export interface ConversationFull {
  cid: string; title?: string; platform_id?: string; user_id?: string
  created_at?: number; updated_at?: number; token_usage?: number
  history: string
}

export const convState = reactive<{ open: boolean; conv: ConversationFull | null; removedCid: string }>({
  open: false, conv: null, removedCid: '',
})

export function conversationPath(c: ConversationFull): string {
  return `conversations/${encodeURIComponent(c.cid)}?user_id=${encodeURIComponent(c.user_id || '')}`
}

export async function openConversation(c: ConversationFull) {
  convState.conv = c
  convState.open = true
  const initial = convState.conv
  if (c.history || !c.user_id) return
  try {
    const result = await ab.get<ConversationFull | { conversation: ConversationFull }>(conversationPath(c))
    if (convState.open && convState.conv === initial) convState.conv = { ...c, ...('conversation' in result ? result.conversation : result) }
  } catch { /* A failed detail fetch leaves the list preview intact. */ }
}
export function closeConversation() {
  convState.open = false
}
export function markRemoved(cid: string) {
  convState.removedCid = cid
}

// history 字段是 JSON 字符串：[{role, content: [{type:'text', text}, ...]} | {id:_checkpoint}]
// 解析为可渲染消息（拼接分段文本；跳过 checkpoint 元数据）
export function parseHistory(raw: string): ChatMsg[] {
  try {
    const arr = JSON.parse(raw)
    if (!Array.isArray(arr)) return []
    const out: ChatMsg[] = []
    for (const m of arr) {
      if (!m || typeof m !== 'object') continue
      if (m.role === '_checkpoint' || !m.role) continue
      let text = ''
      const c = m.content
      if (typeof c === 'string') text = c
      else if (Array.isArray(c)) {
        text = c.filter((s: any) => s && s.type === 'text' && typeof s.text === 'string')
          .map((s: any) => s.text).join('')
      }
      text = text.trim()
      // 系统注入标记不进用户可见层（<system_reminder>…</system_reminder>）
      text = text.replace(/<system_reminder>[\s\S]*?<\/system_reminder>/g, '').trim()
      if (text) out.push({ role: m.role, text })
    }
    return out
  } catch {
    return []
  }
}
