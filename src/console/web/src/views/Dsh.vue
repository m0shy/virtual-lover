<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { fetchOfficeStatus, runOffice, setOfficeQq, type OfficeStatus } from '../api'
import { askToken } from '../confirm'
import { toast } from '../toast'
import { refreshStatusNow } from '../statusStore'
import SectionHead from '../components/SectionHead.vue'
import Btn from '../components/Btn.vue'
import Badge from '../components/Badge.vue'
import Field from '../components/Field.vue'

defineProps<{ embedded?: boolean }>()

const ops = {
  find: '查找文件', inspect: '预览', read: '读取文字', calc: '列统计', export: '导出 CSV',
  transform: '列加乘', replace_docx: '替换文档文字', xlsx_set: '修改表格单元格',
}
type Op = keyof typeof ops
const writes: Op[] = ['export', 'transform', 'replace_docx', 'xlsx_set']
const status = ref<OfficeStatus | null>(null)
const loadError = ref('')
const busy = ref(false)
const op = ref<Op>('inspect')
const path = ref('')
const query = ref('')
const sheet = ref('')
const column = ref('')
const calcOp = ref('sum')
const columns = ref('')
const operation = ref('multiply')
const amount = ref('')
const findText = ref('')
const replaceText = ref('')
const cell = ref('')
const cellText = ref('')
const result = ref<Record<string, unknown> | null>(null)
const operationError = ref('')
const write = computed(() => writes.includes(op.value))
const ready = computed(() => status.value?.state === 'ready')

async function load() {
  try { status.value = await fetchOfficeStatus(); loadError.value = '' }
  catch (e) { status.value = null; loadError.value = (e as Error).message }
}
async function authorize(enable: boolean) {
  if (busy.value) return
  const token = await askToken(enable
    ? '允许绑定的 QQ 好友私聊查找、读取、计算专用目录内的文件？摘录可能进入当前对话模型服务；QQ 不会获得写入权限。'
    : '停用 QQ 的办公读取权限？这不会撤回已发送的内容。',
  { danger: enable, okText: enable ? '授权只读' : '确认撤销' })
  if (token === null) return
  busy.value = true
  try { toast.ok((await setOfficeQq(enable, token)).detail) }
  catch (e) { toast.bad((e as Error).message) }
  finally { await load(); refreshStatusNow(); busy.value = false }
}
async function run() {
  if (!ready.value || busy.value) return
  const chosen = op.value
  const relative = path.value.trim()
  const payload: Record<string, unknown> = { op: chosen }
  operationError.value = ''; result.value = null
  if (chosen === 'find') payload.query = query.value.trim()
  else if (relative) payload.path = relative
  else { operationError.value = '请填写文件的相对路径'; return }
  if (chosen === 'calc' || chosen === 'transform') {
    if (!column.value.trim()) { operationError.value = '请填写列名或列号'; return }
    payload.column = column.value.trim()
  }
  if (chosen === 'calc') payload.calc_op = calcOp.value
  if (chosen === 'export' && columns.value.trim()) payload.columns = columns.value.trim()
  if (['calc', 'export', 'xlsx_set'].includes(chosen) && sheet.value.trim()) payload.sheet = sheet.value.trim()
  if (chosen === 'transform') {
    const n = Number(amount.value)
    if (!amount.value.trim() || !Number.isFinite(n) || Math.abs(n) > 1e12) { operationError.value = '请填写有效数值'; return }
    Object.assign(payload, { operation: operation.value, amount: n })
  }
  if (chosen === 'replace_docx') {
    if (!findText.value) { operationError.value = '查找内容不能为空'; return }
    Object.assign(payload, { find: findText.value, replace: replaceText.value })
  }
  if (chosen === 'xlsx_set') {
    const address = cell.value.trim().toUpperCase()
    if (!/^[A-Z]{1,3}[1-9][0-9]{0,6}$/.test(address)) { operationError.value = '请填写单元格地址，例如 B2'; return }
    payload.edits = { [address]: cellText.value }
  }
  const token = writes.includes(chosen) ? await askToken(`对「${relative}」执行「${ops[chosen]}」并另存新副本？原件不会覆盖。`, { okText: '另存副本' }) : undefined
  if (token === null) return
  busy.value = true
  try { result.value = await runOffice(payload, token) }
  catch (e) { operationError.value = (e as Error).message }
  finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <SectionHead v-if="!embedded" title="轻办公" />
  <div class="l-band" data-testid="office-workspace">
    <section aria-label="办公状态">
      <div class="office-row">
        <Badge :tone="ready ? 'ok' : 'warn'">{{ ready ? '专用目录就绪' : '尚未就绪' }}</Badge>
        <code>data/office</code>
        <Btn :disabled="busy" @click="load">刷新状态</Btn>
      </div>
      <p class="hint" role="status">{{ loadError || status?.evidence || '读取办公状态…' }}</p>
      <div class="office-row">
        <b>QQ 办公权限</b>
        <Badge :tone="status?.qq_enabled ? 'warn' : 'mute'">{{ status?.qq_enabled ? '只读' : '未授权' }}</Badge>
        <Btn v-if="status?.qq_enabled" :disabled="busy" @click="authorize(false)">撤销授权</Btn>
        <Btn v-else :disabled="busy || !ready" @click="authorize(true)">授权 QQ 只读</Btn>
      </div>
    </section>
    <form class="office-form" @submit.prevent="run">
      <div class="office-fields">
        <label>操作<select v-model="op" :disabled="busy"><option v-for="(text, key) in ops" :key="key" :value="key">{{ text }}</option></select></label>
        <Field v-if="op === 'find'" label="文件名关键词" v-model="query" :disabled="busy" />
        <Field v-else label="文件相对路径" v-model="path" placeholder="例如：账目/本月.csv" :disabled="busy" />
        <Field v-if="['calc', 'export', 'xlsx_set'].includes(op)" label="工作表（可选）" v-model="sheet" :disabled="busy" />
        <Field v-if="op === 'calc' || op === 'transform'" label="列名或列号" v-model="column" :disabled="busy" />
        <label v-if="op === 'calc'">统计<select v-model="calcOp" :disabled="busy"><option value="sum">求和</option><option value="avg">平均</option><option value="min">最小</option><option value="max">最大</option><option value="count">计数</option></select></label>
        <Field v-if="op === 'export'" label="列名（可选，用逗号分隔）" v-model="columns" :disabled="busy" />
        <template v-if="op === 'transform'">
          <label>运算<select v-model="operation" :disabled="busy"><option value="multiply">乘</option><option value="add">加</option></select></label>
          <Field label="数值" v-model="amount" :disabled="busy" />
        </template>
        <template v-if="op === 'replace_docx'"><Field label="查找文字" v-model="findText" :disabled="busy" /><Field label="替换为" v-model="replaceText" :disabled="busy" /></template>
        <template v-if="op === 'xlsx_set'"><Field label="单元格" v-model="cell" :disabled="busy" /><Field label="新内容（纯文本）" v-model="cellText" :disabled="busy" /></template>
      </div>
      <Btn type="submit" variant="primary" :loading="busy" :disabled="!ready">{{ write ? '另存副本' : '运行' }}</Btn>
    </form>
    <p v-if="operationError" class="error" role="alert">{{ operationError }}</p>
    <section v-if="result" aria-label="办公结果" data-testid="office-result">
      <p v-if="typeof result.path === 'string'">已另存到 <code>data/office/{{ result.path }}</code></p>
      <p v-if="typeof result.summary === 'string'">{{ result.summary }}</p>
      <p v-if="typeof result.value === 'string'">{{ result.column }}：{{ result.value }}（{{ result.count ?? '—' }} 项）</p>
      <pre>{{ result.text || JSON.stringify(result, null, 2) }}</pre>
    </section>
  </div>
</template>

<style scoped>
.office-row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-2); }
.office-form { padding-top: var(--sp-3); border-top: 1px solid var(--line); }
.office-fields { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(200px,100%),1fr)); gap: var(--sp-3); margin-bottom: var(--sp-3); }
.office-fields > label { color: var(--text-dim); font-size: var(--fs-1); }
select { display: block; width: 100%; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line); border-radius: var(--r-s); padding: 9px; margin-top: 6px; }
.hint { color: var(--text-dim); font-size: var(--fs-1); }
.error { color: var(--bad); }
pre { max-height: 360px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: var(--sp-2); background: var(--surface-2); }
</style>
