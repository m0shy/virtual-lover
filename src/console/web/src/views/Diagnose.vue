<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { fetchDiagnose, type Diagnose } from '../api'
import { copyText } from '../clipboard'
import { redact } from '../redact'
import { toast } from '../toast'
import Badge from '../components/Badge.vue'
import Btn from '../components/Btn.vue'
import Icon from '../components/Icon.vue'
const d = ref<Diagnose | null>(null)
const err = ref('')
const copying = ref(false)
const load = async () => {
  try { d.value = await fetchDiagnose(); err.value = '' }
  catch { err.value = '诊断服务不可达' }
}
onMounted(load)
const COLOR: Record<string, string> = {
  up: 'ok', online: 'ok', ready: 'ok', ok: 'ok',
  down: 'bad', offline: 'bad', unknown: 'warn', unconfigured: 'warn',
  not_built: 'mute', danger: 'bad', unbound: 'warn', mismatch: 'warn', warn: 'warn', stale: 'warn',
}
const NAME: Record<string, string> = {
  qq: 'QQ 连接', astrbot: '管家服务', brain: '大脑', voice: '语音系统',
  dsh: '电脑助手', guard: 'QQ 安全守卫', port_8080: '控制台', docker_heart: 'QQ 桥（NapCat）',
}
const ZH: Record<string, string> = {
  online: '在线', ready: '正常', up: '正常', ok: '正常', down: '休息', offline: '离线',
  unknown: '未知', unconfigured: '未配置', not_built: '未接入', danger: '已失效',
  unbound: '未绑定', mismatch: '小号不匹配', warn: '状态过期',
}
const LOG_NAME: Record<string, string> = { astrbot: '管家', console: '控制台' }

// 诊断摘要 = 检查时间 + 各项状态各一句 + 守卫一句话 + 最近日志。服务端出口已经给凭据和 QQ 号打过码，
// 这里复制前再过一遍浏览器这边的脱敏（redact.ts）：摘要多半是要贴到别处求助的。
const summary = computed(() => {
  if (!d.value) return ''
  const out = [
    `小窝总控 · 诊断摘要`,
    `检查于 ${Number.isFinite(d.value.ts) ? new Date(d.value.ts * 1000).toLocaleString('zh-CN', { hour12: false }) : '时间未知'}`
      + ` · 门锁${d.value.gate_enabled ? '已开启' : '未开启'}`,
    '',
    '【各项状态】',
  ]
  for (const [k, p] of Object.entries(d.value.probes || {}))
    out.push(`${NAME[k] || k}：${ZH[p.state] || p.state}（${p.evidence}）`)
  const g = d.value.guard
  if (g) out.push(`${NAME.guard}：${ZH[g.state] || g.state}（${g.evidence}）`)
  out.push('', '【最近日志】')
  for (const [name, lines] of Object.entries(d.value.logs || {})) {
    out.push(`— ${LOG_NAME[name] || name} —`, ...(lines || []))
  }
  return out.join('\n')
})
const copySummary = async () => {
  if (!summary.value || copying.value) return
  copying.value = true
  const ok = await copyText(redact(summary.value))
  copying.value = false
  if (ok) toast.ok('已复制脱敏诊断摘要')
  else toast.bad('复制失败——浏览器没有允许访问剪贴板')
}
</script>

<template>
  <div v-if="err" class="eb"><b>诊断取不到</b> <button @click="load">重试</button></div>
  <template v-else-if="d">
    <p class="ts">检查于 {{ new Date(d.ts * 1000).toLocaleTimeString('zh-CN') }}（点「重新诊断」刷新）</p>
    <div class="grid">
      <div v-for="(p, k) in d.probes" :key="k" class="pr">
        <div class="r"><b>{{ NAME[k] || k }}</b><Badge :tone="(COLOR[p.state] || 'warn') as any">{{ ZH[p.state] || p.state }}</Badge></div>
        <p class="ev">{{ p.evidence }}</p>
      </div>
    </div>
    <details v-for="(lines, name) in d.logs" :key="name" class="log">
      <summary>{{ LOG_NAME[name] || name }} 最近日志</summary>
      <pre>{{ lines.join('\n') }}</pre>
    </details>
    <div class="acts">
      <button class="re" @click="load">重新诊断</button>
      <Btn :loading="copying" @click="copySummary"><Icon name="copy" :size="13" />复制脱敏诊断摘要</Btn>
    </div>
    <p class="tip">摘要里 Key、口令和 QQ 号都已打码，可以放心贴给别人看。</p>
  </template>
</template>

<style scoped>
.ts { color: var(--text-faint); font-size: var(--fs-0); margin: 0 0 var(--sp-2); }
.acts { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; }
.tip { color: var(--text-faint); font-size: var(--fs-0); margin: var(--sp-2) 0 0; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: var(--sp-2); }
.pr { background: var(--surface-solid); border: 1px solid var(--line); border-radius: var(--r-s); padding: var(--sp-2) var(--sp-3); }
.r { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); }
.r b { font-size: var(--fs-1); }
.ev { color: var(--text-faint); font-size: var(--fs-0); margin: 6px 0 0; font-family: var(--font-mono); word-break: break-all; }
.log { margin-top: var(--sp-2); }
.log summary { cursor: pointer; color: var(--text-faint); font-size: var(--fs-1); }
.log pre {
  background: var(--bg-deep); border: 1px solid var(--line); border-radius: var(--r-s);
  padding: var(--sp-2) var(--sp-3); font-size: var(--fs-0); overflow-x: auto;
  max-height: 220px; color: var(--text-dim); font-family: var(--font-mono);
}
.re {
  margin-top: var(--sp-3); background: var(--surface-solid); color: var(--text-dim); border: 1px solid var(--line);
  border-radius: var(--r-p); padding: 6px 16px; cursor: pointer; font-size: var(--fs-1); font-family: inherit;
}
.re:hover { color: var(--accent-deep); border-color: var(--accent-main); }
.acts .re { margin-top: 0; }
.eb { color: var(--bad); font-size: var(--fs-1); }
</style>
