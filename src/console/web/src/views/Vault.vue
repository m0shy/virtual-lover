<script setup lang="ts">
// 资料书架 / 时光存档 / 日程提醒（子视图，可嵌入 Memory.vue 或独立挂载）
import { computed, ref, onMounted, watch } from 'vue'
import { ab, availableModel, providerList, uploadKbDocument, type AbProvider } from '../api'
import { askToken } from '../confirm'
import { toast } from '../toast'
import SectionHead from '../components/SectionHead.vue'
import Card from '../components/Card.vue'
import Btn from '../components/Btn.vue'
import Badge from '../components/Badge.vue'
import Tabs from '../components/Tabs.vue'
import Empty from '../components/Empty.vue'
import Icon from '../components/Icon.vue'
import Drawer from '../components/Drawer.vue'

const props = defineProps<{ embedded?: boolean; mode?: 'backup' | 'kb' | 'cron' }>()
const tab = ref<'backup' | 'kb' | 'cron'>(props.mode || 'backup')
watch(() => props.mode, m => { if (m) tab.value = m })

interface Backup { filename: string; size?: number; created_at?: number }
interface KB { kb_id: string; kb_name?: string; doc_count?: number }
interface Cron { job_id: string; name?: string; cron?: string }
const backups = ref<Backup[]>([])
const kbs = ref<KB[]>([])
const crons = ref<Cron[]>([])
const err = ref('')
const busy = ref(false)
const newKb = ref('')
const embedding = ref('')
const modelList = ref<AbProvider[]>([])
const embeddings = computed(() => modelList.value.filter(p => availableModel(p, 'openai_embedding')))

// 三份清单互不依赖：同时取，哪一份先回来先显示。哪一份取不到，只在提示里点它自己的名字，
// 另外两页照常可用——不再因为其中一份出错就把三页一起说成「取不到」。
const sources: Array<{ name: string; run: () => Promise<void> }> = [
  { name: '时光存档', run: async () => { backups.value = (await ab.get<{ items?: Backup[] }>('backups')).items || [] } },
  { name: '资料书架', run: async () => { kbs.value = (await ab.get<{ items?: KB[] }>('knowledge-bases')).items || [] } },
  { name: '嵌入模型', run: async () => { modelList.value = providerList(await ab.get<AbProvider[] | { providers?: AbProvider[] }>('providers')) } },
  {
    name: '日程提醒', run: async () => {
      const c = await ab.get<Cron[]>('cron/jobs')
      crons.value = Array.isArray(c) ? c : (c as any).jobs || []
    },
  },
]
const load = async () => {
  const results = await Promise.allSettled(sources.map(s => s.run()))
  const failed = results.flatMap((r, i) => (r.status === 'rejected' ? [sources[i]] : []))
  const first = results.find(r => r.status === 'rejected')
  err.value = failed.length && first?.status === 'rejected'
    ? `取不到（${failed.map(s => s.name).join('、')}）：${(first.reason as Error).message}`
    : ''
}
const mkKb = async () => {
  const n = newKb.value.trim(); if (!n) return
  const target = embeddings.value.find(p => p.id === embedding.value)
  if (!target) { toast.bad('请选择已启用的嵌入模型'); return }
  const token = await askToken(`创建「${n}」，以后提交索引的资料将交给「${target.id}」：${target.api_base}。`, { okText: '创建资料库' })
  if (token === null) return
  busy.value = true
  try { await ab.send('POST', 'knowledge-bases', { name: n, embedding_provider_id: target.id, expected_endpoint: target.api_base }, token); toast.ok(`「${n}」已创建`); newKb.value = '' }
  catch (e) { toast.bad('失败：' + (e as Error).message) }
  finally { busy.value = false }
  await load()
}
const rmKb = async (k: KB) => {
  const token = await askToken(`删除资料库「${k.kb_name || k.kb_id}」？`, { danger: true, okText: '删除' })
  if (token === null) return
  try { await ab.send('DELETE', `knowledge-bases/${encodeURIComponent(k.kb_id)}`, undefined, token); toast.ok('已删除') }
  catch (e) { toast.bad('失败：' + (e as Error).message) }
  await load()
}
interface Doc { doc_id: string; doc_name?: string; chunk_count?: number; created_at?: string }
const kbOpen = ref<KB | null>(null)
const docs = ref<Doc[]>([])
const docLoading = ref(false)
const uploadingFile = ref(false)
const kbFile = ref<HTMLInputElement | null>(null)
const kbModel = ref<AbProvider | null>(null)
let detailSeq = 0
const openKb = async (k: KB) => {
  const seq = ++detailSeq
  kbOpen.value = k; docLoading.value = true; docs.value = []; kbModel.value = null
  const path = `knowledge-bases/${encodeURIComponent(k.kb_id)}`
  try {
    const [doc, detail, providers] = await Promise.allSettled([
      ab.get<{ items: Doc[] }>(path + '/documents'), ab.get<{ embedding_provider_id: string }>(path),
      ab.get<AbProvider[] | { providers?: AbProvider[] }>('providers'),
    ])
    if (seq !== detailSeq) return
    if (doc.status === 'fulfilled') docs.value = doc.value.items || []
    else toast.bad('无法读取文档列表')
    if (detail.status === 'fulfilled' && providers.status === 'fulfilled') {
      const id = detail.value.embedding_provider_id
      kbModel.value = providerList(providers.value).find(p => p.id === id && availableModel(p, 'openai_embedding')) || null
    }
  } finally { if (seq === detailSeq) docLoading.value = false }
}
const closeKb = () => { ++detailSeq; kbOpen.value = null }
const uploadFile = async (e: Event) => {
  const k = kbOpen.value
  const target = kbModel.value
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]; input.value = ''
  if (!k || !file || !target || uploadingFile.value) return
  if (!/\.(txt|csv)$/i.test(file.name) || !file.size || file.size > 8 * 1024 * 1024) { toast.bad('仅支持非空 UTF-8 TXT/CSV，最多 8 MB'); return }
  const token = await askToken(`提交「${file.name}」到「${k.kb_name || k.kb_id}」？索引时文本将发送给「${target.id}」：${target.api_base}。`, { okText: '提交索引' })
  if (token === null) return
  uploadingFile.value = true
  try {
    await uploadKbDocument(k.kb_id, file, target.id, target.api_base, token)
    toast.ok(`「${file.name}」已提交索引，尚未确认完成`)
    if (kbOpen.value?.kb_id === k.kb_id) await openKb(k)
  } catch (err2) { toast.bad('上传失败：' + (err2 as Error).message) }
  finally { uploadingFile.value = false }
}
const rmDoc = async (d: Doc) => {
  const k = kbOpen.value; if (!k) return
  const token = await askToken(`删除文档「${d.doc_name || d.doc_id.slice(0, 10)}」？`, { danger: true, okText: '删除' })
  if (token === null) return
  try {
    await ab.send('DELETE', `knowledge-bases/${encodeURIComponent(k.kb_id)}/documents/${encodeURIComponent(d.doc_id)}`, undefined, token)
    toast.ok('已删除'); if (kbOpen.value?.kb_id === k.kb_id) await openKb(k)
  } catch (e) { toast.bad('失败：' + (e as Error).message) }
}
const fmtSize = (s?: number) => s ? (s > 1048576 ? (s / 1048576).toFixed(1) + ' MB' : Math.round(s / 1024) + ' KB') : '—'
const fmt = (t?: number | string) => t ? new Date(typeof t === 'number' ? t * 1000 : t).toLocaleString('zh-CN', { hour12: false }) : '—'
// 删除日程要再确认一次：删掉就不会再按点执行，也找不回来
const rmCron = async (c: Cron) => {
  const name = c.name || c.job_id
  const token = await askToken(`删除日程「${name}」？此操作不可撤销。`, { danger: true, okText: '删除', title: '删除日程提醒' })
  if (token === null) return
  busy.value = true
  try { await ab.send('DELETE', `cron/jobs/${encodeURIComponent(c.job_id)}`, undefined, token); toast.ok(`已删除日程「${name}」`) }
  catch (e) { toast.bad('失败：' + (e as Error).message) }
  busy.value = false
  await load()
}
onMounted(load)
</script>

<template>
  <SectionHead v-if="!embedded" title="记忆小本本" sub="快照备份、资料书架与定时日程。">
    <template #right>
      <Tabs v-model="tab" :tabs="[{ key: 'backup', label: '时光存档' }, { key: 'kb', label: '资料书架' }, { key: 'cron', label: '日程提醒' }]" />
    </template>
  </SectionHead>

  <div class="l-table">
    <div v-if="err" class="eb"><b>{{ err }}</b> <Btn @click="load">重试</Btn></div>

    <template v-if="tab === 'backup'">
      <div class="bar"><Badge tone="mute">旧存档只读</Badge><p class="kb-tip">备份与恢复使用本机维护脚本。</p></div>
      <div v-if="!backups.length" class="grow vcenter">
        <Empty icon="rest" text="未读取到 AstrBot 存档" />
      </div>
      <div v-else class="rows grow">
        <Card v-for="b in backups" :key="b.filename" class="row">
          <div class="m"><div class="h"><b class="mono">{{ b.filename }}</b><span class="meta">{{ fmtSize(b.size) }} · {{ fmt(b.created_at) }}</span></div></div>
        </Card>
      </div>
    </template>

    <template v-else-if="tab === 'kb'">
      <div class="bar">
        <input v-model="newKb" maxlength="100" placeholder="新资料书架名称…" @keydown.enter="mkKb" />
        <select v-model="embedding" class="kb-in" aria-label="嵌入模型"><option value="">选择嵌入模型</option><option v-for="p in embeddings" :key="p.id" :value="p.id">{{ p.id }}</option></select>
        <Btn variant="primary" :loading="busy" :disabled="!newKb.trim() || !embedding" @click="mkKb"><Icon name="plus" :size="14" />创建</Btn>
      </div>
      <div v-if="!kbs.length" class="grow vcenter">
        <Empty icon="skill" text="书架还是空的" />
      </div>
      <div v-else class="rows grow">
        <Card v-for="k in kbs" :key="k.kb_id" class="row" hoverable role="button" tabindex="0"
              @click="openKb(k)" @keydown.enter="openKb(k)" @keydown.space.prevent="openKb(k)">
          <div class="m">
            <div class="h"><b>{{ k.kb_name || k.kb_id }}</b><Badge tone="mute">{{ k.doc_count ?? 0 }} 份文档</Badge></div>
          </div>
          <div class="acts">
            <Btn @click.stop="openKb(k)">文档</Btn>
            <Btn variant="danger" @click.stop="rmKb(k)">删除</Btn>
          </div>
        </Card>
      </div>
    </template>

    <template v-else>
      <!-- 定时日程靠「主动发消息」起作用，而它默认被安全守卫拦着：先说清楚，免得用户以为日程设了没反应 -->
      <p class="gentle" role="note">
        <Icon name="shield" :size="15" />
        <span>小提醒：到点主动开口属于「主动发消息」，安全守卫默认会轻轻把它拦下——日程到点不会自己给 QQ 发消息，只在你先开口时回复。确实想让伴生体按点来找你，到「日常 &amp; 日志 → 感知与主动性」里打开「允许主动发消息与定时提醒」就行（开了也只会发给你一个人）。</span>
      </p>
      <div v-if="!crons.length" class="grow vcenter">
        <Empty icon="rest" text="还没有定时日程" sub="设好时间节奏后，伴生体会按点执行提醒或例行整理。" />
      </div>
      <div v-else class="rows grow">
        <Card v-for="c in crons" :key="c.job_id" class="row">
          <div class="m">
            <div class="h"><b>{{ c.name || c.job_id }}</b><span class="meta mono">{{ c.cron }}</span></div>
          </div>
          <div class="acts">
            <Btn variant="danger" :loading="busy" @click="rmCron(c)">删除</Btn>
          </div>
        </Card>
      </div>
    </template>
  </div>

  <Drawer :open="!!kbOpen" :title="`资料库「${kbOpen?.kb_name || ''}」的文档`" width="560px" @close="closeKb">
    <div class="kb-head">
      <input ref="kbFile" type="file" accept=".txt,.csv" hidden @change="uploadFile" />
      <Btn :loading="uploadingFile" :disabled="!kbModel" @click="kbFile?.click()">选择文本文件</Btn>
    </div>
    <p class="kb-tip">{{ kbModel ? `UTF-8 TXT/CSV，最多 8 MB · ${kbModel.id}` : '未核验到此资料库的嵌入提供方，不能提交索引。' }}</p>
    <div v-if="docLoading" class="kb-load">文档列表加载中…</div>
    <div v-else-if="docs.length" class="kb-docs">
      <Card v-for="d in docs" :key="d.doc_id" class="kb-doc">
        <div class="m">
          <b>{{ d.doc_name || d.doc_id.slice(0, 12) }}</b>
          <span class="meta">{{ d.chunk_count ?? '—' }} 块 · {{ fmt(d.created_at) }}</span>
        </div>
        <Btn variant="danger" @click="rmDoc(d)">删除</Btn>
      </Card>
    </div>
    <div v-else class="kb-none">未读取到文档。</div>
  </Drawer>
</template>

<style scoped>
.bar { display: flex; gap: var(--sp-1); flex-wrap: wrap; }
.vcenter { display: flex; flex-direction: column; justify-content: center; }
.kdesc { color: var(--text-faint); font-size: var(--fs-0); margin: 4px 0 0; }
.kb-head { display: flex; gap: var(--sp-1); }
.kb-in {
  flex: 1; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: 9px 12px; font-size: var(--fs-1); font-family: var(--font-mono);
}
.kb-in:focus { border-color: var(--accent-main); outline: none; }
.kb-tip { color: var(--text-faint); font-size: var(--fs-0); margin: var(--sp-2) 0 var(--sp-3); }
.kb-load, .kb-none { color: var(--text-faint); font-size: var(--fs-1); text-align: center; padding: var(--sp-4); }
.kb-docs { display: flex; flex-direction: column; gap: var(--sp-2); }
.kb-doc { display: flex; align-items: center; gap: var(--sp-2); }
.kb-doc .m { flex: 1; min-width: 0; }
.kb-doc b { font-size: var(--fs-1); display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kb-doc .meta { font-size: var(--fs-0); color: var(--text-faint); }
.bar input {
  flex: 0 1 320px; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: 8px 14px; font-size: var(--fs-1); font-family: inherit;
}
.bar input:focus { border-color: var(--accent-main); outline: none; }
.rows { display: flex; flex-direction: column; gap: var(--sp-2); }
.row { display: flex; align-items: center; gap: var(--sp-3); }
.m { flex: 1; min-width: 0; }
.h { display: flex; align-items: baseline; gap: var(--sp-2); flex-wrap: wrap; }
.h b { font-size: var(--fs-2); }
.meta { font-size: var(--fs-0); color: var(--text-faint); }
.mono { font-family: var(--font-mono); }
.acts { display: flex; gap: var(--sp-1); }
.gentle {
  display: flex; align-items: flex-start; gap: 8px; margin: 0 0 var(--sp-2);
  padding: 10px 14px; border-radius: var(--r-s); font-size: var(--fs-1); line-height: 1.65;
  color: var(--accent-deep); background: var(--accent-soft); border: 1px solid var(--accent-line);
}
.gentle :deep(svg) { flex: none; margin-top: 3px; }
.eb { color: var(--bad); display: flex; align-items: center; gap: var(--sp-2); }
</style>
