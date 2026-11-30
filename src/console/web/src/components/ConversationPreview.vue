<script setup lang="ts">
// 最近交流切片 v6：真实会话列表——点击直接滑出对话详情抽屉
import { ref, onMounted } from 'vue'
import { ab } from '../api'
import { openConversation, type ConversationFull } from '../conversation'
import Card from './Card.vue'

const topics = ref<ConversationFull[]>([])
const err = ref(false)

const rel = (ts?: number) => {
  if (!ts) return ''
  const m = Math.floor((Date.now() / 1000 - ts) / 60)
  if (m < 1) return '刚刚'
  if (m < 60) return `${m} 分钟前`
  if (m < 60 * 24) return `${Math.floor(m / 60)} 小时前`
  if (m < 60 * 24 * 30) return `${Math.floor(m / 60 / 24)} 天前`
  return new Date(ts * 1000).toLocaleDateString('zh-CN')
}
const friendlyWho = (p?: string) => {
  if (!p) return 'QQ'
  if (p === 'webchat') return '试聊台'
  return p
}

const load = async () => {
  try {
    const d = await ab.get<{ conversations?: ConversationFull[] }>('conversations?page=1&page_size=4')
    topics.value = (d.conversations || []).filter(c => c.title).slice(0, 4)
    err.value = false
  } catch { err.value = true }
}
onMounted(load)
</script>

<template>
  <Card class="conv-card">
    <div class="sec">最近聊过的话题</div>
    <div v-if="!err && topics.length" class="list stagger">
      <div v-for="t in topics" :key="t.cid" class="topic" role="button" tabindex="0"
           @click="openConversation(t)" @keydown.enter="openConversation(t)">
        <span class="t-dot" />
        <span class="t-title">{{ t.title }}</span>
        <span class="t-meta">{{ friendlyWho(t.platform_id) }} · {{ rel(t.updated_at || t.created_at) }}</span>
        <span class="t-go">›</span>
      </div>
    </div>
    <div v-else-if="err" class="empty"><p>暂未读到对话片段<br>服务就绪后会同步到这里</p></div>
    <div v-else class="empty"><p>安顿好并开始交流之后，<br>最近的对话线索会轻轻浮现在这里。</p></div>
  </Card>
</template>

<style scoped>
.conv-card { display: flex; flex-direction: column; }
.sec {
  font-size: var(--fs-0); font-weight: 700; color: var(--accent-deep);
  letter-spacing: 0.12em; margin-bottom: var(--sp-2);
}
.list { display: flex; flex-direction: column; }
.topic {
  display: flex; align-items: center; gap: 10px;
  padding: 10px var(--sp-2); border-radius: var(--r-s);
  transition: background var(--dur-1) var(--ease);
}
.topic:hover { background: var(--surface-2); cursor: pointer; }
.topic:hover .t-go { opacity: 1; transform: translateX(0); }
.topic + .topic { border-top: 1px solid var(--line-soft); }
.t-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent-main); flex: none; }
.t-go {
  margin-left: var(--sp-1); color: var(--accent); font-size: var(--fs-3); opacity: 0;
  transform: translateX(-4px); transition: all var(--dur-1) var(--ease); flex: none;
}
.t-title {
  font-size: var(--fs-2); font-weight: 600; color: var(--text);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0;
}
.t-meta {
  margin-left: auto; font-size: var(--fs-0); color: var(--text-faint);
  white-space: nowrap; flex: none;
}
.empty {
  text-align: center; padding: var(--sp-5) var(--sp-3); color: var(--text-faint);
  font-size: var(--fs-1); line-height: 1.8;
}
</style>
