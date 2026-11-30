<script setup lang="ts">
// 对话档案：历史会话检索、逐条查看与删除。
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { ab } from '../api'
import { conversationPath, openConversation, convState, parseHistory, type ConversationFull } from '../conversation'
import { askToken } from '../confirm'
import { toast } from '../toast'
import SectionHead from '../components/SectionHead.vue'
import Card from '../components/Card.vue'
import Btn from '../components/Btn.vue'
import Empty from '../components/Empty.vue'
import Icon from '../components/Icon.vue'

defineProps<{ embedded?: boolean }>()

type Row = ConversationFull & { _prev: string }
const list = ref<Row[]>([])
const err = ref('')
const kw = ref('')
const page = ref(1)
const total = ref(0)
let seq = 0

const previewOf = (c: ConversationFull) => {
  const msgs = parseHistory(c.history || '[]')
  const first = msgs.find(m => m.role === 'user') || msgs[0]
  return first ? first.text.slice(0, 40) : ''
}
const load = async () => {
  const my = ++seq
  try {
    const searching = !!kw.value.trim()
    const d = await ab.get<{ conversations?: ConversationFull[]; total?: number }>(`conversations?page=${page.value}&page_size=${searching ? 200 : 20}`)
    if (my !== seq) return
    const cs = d.conversations || []
    cs.sort((a, b) => Number(!!b.title) - Number(!!a.title))
    list.value = cs.map(c => ({ ...c, _prev: previewOf(c) }))
    total.value = d.total || cs.length; err.value = ''
  } catch (e) { if (my === seq) err.value = '取不到：' + (e as Error).message }
}
const zhWho = (c: ConversationFull) => {
  if (c.platform_id === 'webchat') return '试聊台'
  if (c.platform_id === 'aiocqhttp' || !c.platform_id) return 'QQ'
  return c.platform_id
}
const zhUser = (c: ConversationFull) => c.platform_id === 'webchat' ? '网页沙盒对话' : (c.user_id || '—')
// 搜索不分大小写；除了标题和对象，也搜消息预览——人记得的常常是「当时聊了什么」，而不是标题。
const searching = computed(() => !!kw.value.trim())
const filtered = computed(() => {
  const q = kw.value.trim().toLowerCase()
  if (!q) return list.value
  return list.value.filter(c =>
    (c.title || '').toLowerCase().includes(q)
    || (c.user_id || '').toLowerCase().includes(q)
    || c._prev.toLowerCase().includes(q))
})
const del = async (c: ConversationFull) => {
  if (!c.user_id) return
  const token = await askToken(`删除「${c.title || c.cid.slice(0, 8)}」？逐条记录将一并删除。`, { danger: true, okText: '删除' })
  if (token === null) return
  try { await ab.send('DELETE', conversationPath(c), undefined, token); toast.ok('已删除') }
  catch (e) { toast.bad('删除失败：' + (e as Error).message) }
  await load()
}
const fmt = (t?: number) => t ? new Date(t * 1000).toLocaleString('zh-CN', { hour12: false }) : '—'

let kwTimer = 0
watch(kw, () => {
  clearTimeout(kwTimer)
  kwTimer = window.setTimeout(() => { page.value = 1; load() }, 300)
})
onUnmounted(() => clearTimeout(kwTimer))
onMounted(load)
watch(() => convState.removedCid, cid => { if (cid) load() })
</script>

<template>
  <SectionHead v-if="!embedded" title="对话档案" sub="每一次交流都会收在这里——点开任意一行查看逐条记录。" />

  <div class="bar">
    <div class="kw">
      <Icon name="search" :size="14" />
      <input v-model="kw" placeholder="按标题 / 对象 / 聊过的内容筛选…" />
      <button v-if="kw" class="kw-x" aria-label="清空搜索" title="清空搜索" @click="kw = ''">✕</button>
    </div>
  </div>

  <div class="l-table">
    <div v-if="err && !list.length" class="eb"><b>{{ err }}</b> <Btn @click="load">重试</Btn></div>
    <Empty v-else-if="!list.length" icon="chat" text="“这里还空着呢”" sub="等我们在 QQ 或试聊台聊过之后，每一场对话都会安静地沉淀在这里。" />
    <div v-else-if="searching && !filtered.length" class="grow vcenter">
      <Empty icon="chat" text="没有找到这场对话" sub="换个说法再搜，或者清空搜索看看全部记录。">
        <Btn @click="kw = ''">清空搜索</Btn>
      </Empty>
    </div>
    <div v-else class="rows grow stagger">
      <Card v-for="c in filtered" :key="c.cid" class="row" hoverable role="button" tabindex="0"
            @click="openConversation(c)" @keydown.enter="openConversation(c)"
            @keydown.space.prevent="openConversation(c)">
        <div class="m">
          <div class="h"><b>{{ c.title || '（未命名对话）' }}</b><span class="meta">{{ zhWho(c) }} · {{ fmt(c.created_at) }}</span></div>
          <p class="uid">{{ zhUser(c) }}<template v-if="c._prev"> · “{{ c._prev }}{{ (c._prev.length >= 40 ? '…' : '') }}”</template></p>
        </div>
        <Btn variant="danger" :disabled="!c.user_id" @click.stop="del(c)">删除</Btn>
      </Card>
    </div>
    <!-- 搜索时取回的是「前 200 场里匹配的」，没有翻页这回事：分页器只在不搜索时出现 -->
    <div v-if="total > 20 && !searching" class="pager">
      <Btn :disabled="page <= 1" @click="page--; load()">上一页</Btn>
      <span>第 {{ page }} 页</span>
      <Btn :disabled="page * 20 >= total" @click="page++; load()">下一页</Btn>
    </div>
  </div>
</template>

<style scoped>
.bar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); margin-bottom: var(--sp-3); flex-wrap: wrap; }
.kw {
  display: flex; align-items: center; gap: 8px; background: var(--surface-solid);
  border: 1px solid var(--line); border-radius: var(--r-p); padding: 7px 14px; color: var(--text-faint);
}
.kw input { border: 0; background: none; color: var(--text); font-size: var(--fs-1); outline: none; width: 220px; font-family: inherit; }
.kw-x {
  border: 0; background: none; color: var(--text-faint); cursor: pointer; font-size: var(--fs-1);
  padding: 2px 4px; border-radius: 50%; line-height: 1; flex: none;
}
.kw-x:hover { color: var(--text); background: var(--surface-2); }
.vcenter { display: flex; flex-direction: column; }
.rows { display: flex; flex-direction: column; gap: var(--sp-2); }
.row { display: flex; align-items: center; gap: var(--sp-3); cursor: pointer; }
.m { flex: 1; min-width: 0; }
.h { display: flex; align-items: baseline; gap: var(--sp-2); flex-wrap: wrap; }
.h b { font-size: var(--fs-2); color: var(--text); }
.meta { font-size: var(--fs-0); color: var(--text-faint); }
.uid { font-size: var(--fs-0); color: var(--text-faint); margin: 4px 0 0; font-family: var(--font-mono); }
.pager { display: flex; align-items: center; gap: var(--sp-3); }
.pager span { color: var(--text-faint); font-size: var(--fs-1); }
.eb { color: var(--bad); display: flex; align-items: center; gap: var(--sp-2); }
</style>
