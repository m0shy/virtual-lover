<script setup lang="ts">
// 对话详情抽屉 v6：逐条渲染完整对话气泡；删除走确认弹窗+toast
import { computed } from 'vue'
import { ab } from '../api'
import { conversationPath, convState, closeConversation, markRemoved, parseHistory } from '../conversation'
import { askToken } from '../confirm'
import { toast } from '../toast'
import Drawer from './Drawer.vue'
import Btn from './Btn.vue'
import Badge from './Badge.vue'

const conv = computed(() => convState.conv)
const msgs = computed(() => (conv.value ? parseHistory(conv.value.history) : []))
const who = computed(() => {
  const c = conv.value
  if (!c) return 'QQ'
  if (c.platform_id === 'webchat') return '试聊台'
  return 'QQ'
})
const fmt = (t?: number) => t ? new Date(t * 1000).toLocaleString('zh-CN', { hour12: false }) : ''

const del = async () => {
  const c = conv.value
  if (!c?.user_id) return
  const token = await askToken(`删除这场对话「${c.title || c.cid.slice(0, 8)}」？逐条记录将一并删除。`, { danger: true, okText: '删除' })
  if (token === null) return
  try {
    await ab.send('DELETE', conversationPath(c), undefined, token)
    toast.ok('已删除')
    markRemoved(c.cid)
    closeConversation()
  } catch (e) { toast.bad('删除失败：' + (e as Error).message) }
}
</script>

<template>
  <Drawer :open="convState.open" :title="conv?.title || '对话详情'" width="560px" @close="closeConversation()">
    <template v-if="conv">
      <div class="meta">
        <Badge tone="mute">{{ who }}</Badge>
        <span class="m">{{ conv.user_id || '—' }}</span>
        <span class="m">· {{ fmt(conv.created_at) }}</span>
        <Btn variant="danger" class="del" :disabled="!conv.user_id" @click="del">删除</Btn>
      </div>

      <div v-if="msgs.length" class="msgs">
        <div v-for="(m, i) in msgs" :key="i" class="msg" :class="m.role">
          <div class="bub"><span class="who">{{ m.role === 'user' ? '来信' : '伴生体' }}</span>{{ m.text }}</div>
        </div>
      </div>
      <div v-else class="none">这场对话没有可展示的文字内容。</div>
    </template>
  </Drawer>
</template>

<style scoped>
.meta {
  display: flex; align-items: center; gap: var(--sp-2); margin-bottom: var(--sp-3);
  padding-bottom: var(--sp-3); border-bottom: 1px solid var(--line-soft);
}
.m { font-size: var(--fs-1); color: var(--text-faint); }
.del { margin-left: auto; }

.msgs { display: flex; flex-direction: column; gap: var(--sp-2); }
.msg { display: flex; }
.msg.user { justify-content: flex-end; }
.bub {
  max-width: 82%; padding: 10px 14px; border-radius: 14px;
  font-size: var(--fs-2); line-height: 1.7; white-space: pre-wrap; word-break: break-word;
}
.msg.assistant .bub {
  font-family: var(--font-voice);
  background: var(--grad-tint);
  border: 1px solid var(--bubble-line); color: var(--text);
  border-bottom-left-radius: 5px;
}
.msg.user .bub {
  background: var(--surface-solid); border: 1px solid var(--line);
  color: var(--text-dim); border-bottom-right-radius: 5px;
}
.who {
  display: block; font-size: 11px; color: var(--text-faint);
  margin-bottom: 2px; font-family: inherit;
}
.none { text-align: center; color: var(--text-faint); font-size: var(--fs-1); padding: var(--sp-5) 0; }
</style>
