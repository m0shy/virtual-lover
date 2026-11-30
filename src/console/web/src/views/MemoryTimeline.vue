<script setup lang="ts">
// 记忆时间线：只读查看长期记忆，支持搜索与翻页；写入/遗忘仍交给记忆组件自己的接口。
import { computed, onMounted, ref } from 'vue'
import { deleteMemory, fetchMemoryDaily, fetchMemoryTimeline, type MemoryTimeline } from '../api'
import { askToken } from '../confirm'
import { toast } from '../toast'
import Card from '../components/Card.vue'
import Btn from '../components/Btn.vue'
import Empty from '../components/Empty.vue'
import SectionHead from '../components/SectionHead.vue'

defineProps<{ embedded?: boolean }>()
const data = ref<MemoryTimeline | null>(null)
const daily = ref<MemoryTimeline | null>(null)
const day = ref('')
const source = computed(() => daily.value || data.value)
const err = ref('')
const q = ref('')
const offset = ref(0)
const limit = 30
const loading = ref(false)
const fmt = (t?: number | null) => {
  if (!t) return '—'
  const ms = Number(t) > 1e12 ? Number(t) : Number(t) * 1000
  return new Date(ms).toLocaleString('zh-CN', { hour12: false })
}
const load = async (reset = false) => {
  if (reset) offset.value = 0
  loading.value = true
  err.value = ''
  try { data.value = await fetchMemoryTimeline(limit, offset.value, q.value.trim()) }
  catch (e) { err.value = '记忆读不到：' + (e as Error).message }
  loading.value = false
}
const removeMemory = async (id: number) => {
  const token = await askToken('删除这条记忆？此操作不可撤销。', { danger: true, okText: '删除' })
  if (token === null) return
  try { await deleteMemory(id, token); toast.ok('这条记忆已删除'); await (daily.value ? loadDay() : load()) }
  catch (e) { toast.bad('删除失败：' + (e as Error).message) }
}
const loadDay = async () => {
  if (!day.value) { daily.value = null; return }
  loading.value = true
  err.value = ''
  try { daily.value = await fetchMemoryDaily(day.value) }
  catch (e) { err.value = '这一天的记忆读不到：' + (e as Error).message }
  loading.value = false
}
onMounted(() => load())
</script>

<template>
  <SectionHead v-if="!embedded" title="记忆时间线" sub="她记住的事，按时间安静地排在这里。" />
  <div class="mt-wrap" data-testid="memory-timeline">
    <div class="mt-bar">
      <input v-model="q" placeholder="搜一条记忆…" @keydown.enter="load(true)" />
      <Btn :loading="loading" @click="load(true)">搜索</Btn>
      <input v-model="day" type="date" aria-label="按日期看记忆" @change="loadDay" />
      <Btn v-if="daily" @click="daily = null; day = ''">返回全部</Btn>
      <span class="r-tip" v-if="source?.available">共 {{ source.total }} 条</span>
    </div>
    <div v-if="err" class="eb"><b>{{ err }}</b><Btn @click="load()">重试</Btn></div>
    <template v-else-if="source && !source.available">
      <Empty icon="rest" :text="source.reason || '还没有记忆'" sub="先在 QQ 里聊几句，长期记忆会慢慢长出来。" />
    </template>
    <template v-else-if="source && !source.items.length">
      <Empty icon="rest" text="没有找到这条记忆" sub="换个关键词试试。" />
    </template>
    <template v-else>
      <div class="mt-list">
        <Card v-for="item in source?.items || []" :key="item.id" class="mt-card">
          <div class="mt-head">
            <b>{{ item.subject || item.type || '一条记忆' }}</b>
            <span class="mt-meta">{{ fmt(item.occurred_at || item.created_at) }}<template v-if="item.importance"> · 重要度 {{ item.importance }}</template></span>
          </div>
          <p class="mt-content">{{ item.content }}</p>
          <div v-if="item.tags" class="mt-tags">{{ item.tags }}</div>
          <button class="mt-del" aria-label="删除这条记忆" @click.stop="removeMemory(item.id)">删除</button>
        </Card>
      </div>
      <div class="mt-pager">
        <Btn :disabled="offset <= 0" @click="offset = Math.max(0, offset - limit); load()">上一页</Btn>
        <span>第 {{ Math.floor(offset / limit) + 1 }} 页</span>
        <Btn :disabled="!source || offset + limit >= source.total" @click="offset += limit; load()">下一页</Btn>
      </div>
    </template>
  </div>
</template>

<style scoped>
.mt-wrap { display: flex; flex-direction: column; gap: var(--sp-3); }
.mt-bar { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; }
.mt-bar input { flex: 0 1 320px; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line); border-radius: var(--r-s); padding: 8px 14px; font: inherit; font-size: var(--fs-1); }
.mt-bar input:focus { border-color: var(--accent-main); outline: none; }
.mt-list { display: flex; flex-direction: column; gap: var(--sp-2); }
.mt-card { display: flex; flex-direction: column; gap: 6px; }
.mt-head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.mt-head b { font-size: var(--fs-2); color: var(--text); }
.mt-meta { font-size: var(--fs-0); color: var(--text-faint); }
.mt-content { margin: 0; color: var(--text-dim); font-size: var(--fs-1); line-height: 1.7; white-space: pre-wrap; }
.mt-tags { font-size: var(--fs-0); color: var(--text-faint); font-family: var(--font-mono); }
.mt-del { align-self: flex-end; border: 0; background: none; color: var(--text-faint); font-size: var(--fs-0); cursor: pointer; }
.mt-del:hover { color: var(--bad); }
.mt-pager { display: flex; align-items: center; gap: var(--sp-3); color: var(--text-faint); font-size: var(--fs-1); }
.r-tip { font-size: var(--fs-0); color: var(--text-faint); }
.eb { color: var(--bad); display: flex; gap: var(--sp-2); align-items: center; }
</style>
