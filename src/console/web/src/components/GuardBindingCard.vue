<script setup lang="ts">
// 「专属主号绑定（安全守卫）」卡片——「QQ & 语音 → QQ 通道」和「新手引导」共用。
import { computed, ref } from 'vue'
import { fetchGuard, saveGuardBinding, type BindingResult, type GuardStatus } from '../api'
import { st, refreshStatusNow } from '../statusStore'
import { toast } from '../toast'
import { askToken } from '../confirm'
import Card from './Card.vue'
import Badge from './Badge.vue'
import Btn from './Btn.vue'
import Field from './Field.vue'

const local = ref<{ at: number; guard: GuardStatus } | null>(null)
const guard = computed(() => {
  const l = local.value
  return l && Date.now() - l.at < 9_000 ? l.guard : st.value?.guard
})
const botQq = ref('')
const masterQq = ref('')
const saving = ref(false)
const QQ = /^[0-9]{5,11}$/

const LOOK: Record<string, { word: string; tone: 'ok' | 'warn' | 'bad' | 'mute' }> = {
  ok: { word: '守护中', tone: 'ok' },
  unbound: { word: '未绑定', tone: 'warn' },
  mismatch: { word: '小号不匹配', tone: 'warn' },
  danger: { word: '守卫失效', tone: 'bad' },
  warn: { word: '状态过期', tone: 'warn' },
  unknown: { word: '未知', tone: 'mute' },
}
const look = computed(() => LOOK[guard.value?.state || 'unknown'] || LOOK.unknown)

// 绑定成功后服务端会顺手同步两处；哪一处没成都不影响绑定本身，但要说清楚是哪一处、上哪儿手动补
const FIX: Record<string, string> = {
  admins: '请在隔离副本里核验管理员同步',
  master_aware: '请在隔离副本里核验认主配置',
}
const NAME: Record<string, string> = { admins: '管理员名单', master_aware: '认主插件' }
const syncNote = (synced?: BindingResult['synced']): { tone: 'ok' | 'bad'; text: string } => {
  if (!synced) return { tone: 'ok', text: '绑定已保存，立即生效' }
  const items = Object.entries(synced).map(([key, r]) => ({ name: NAME[key] || key, fix: FIX[key] || '', ...r }))
  const failed = items.filter(i => i.state === 'failed')
  if (failed.length) {
    return { tone: 'bad', text: '绑定已保存，立即生效；但' + failed.map(i => `${i.name}没同步成功（${i.detail}）——${i.fix}`).join('；') }
  }
  const done = items.filter(i => i.state === 'done' || i.state === 'already').map(i => i.name)
  return { tone: 'ok', text: done.length ? `绑定已保存，立即生效（${done.join('、')}已同步）` : '绑定已保存，立即生效' }
}

const submit = async () => {
  const bot = botQq.value.trim()
  const master = masterQq.value.trim()
  if (!QQ.test(bot) || !QQ.test(master)) { toast.bad('两个 QQ 号都要填 5 到 11 位数字'); return }
  if (bot === master) { toast.bad('小号和主号不能是同一个 QQ 号'); return }
  const token = await askToken(`仅允许小号（尾号 ${bot.slice(-4)}）和主号（尾号 ${master.slice(-4)}）的好友私聊。保存此绑定？`, { okText: '确认绑定' })
  if (token === null) return
  saving.value = true
  try {
    const d = await saveGuardBinding(bot, master, token)
    botQq.value = ''; masterQq.value = ''
    const fresh = await fetchGuard().catch(() => null)
    if (fresh?.state) local.value = { at: Date.now(), guard: fresh }
    refreshStatusNow()
    const note = syncNote(d.synced)
    toast[note.tone](note.text)
  } catch (e) { toast.bad('保存失败：' + (e as Error).message) }
  saving.value = false
}
</script>

<template>
  <Card class="guard-card" :class="look.tone" data-testid="guard-binding">
    <div class="row1">
      <b>专属主号绑定（安全守卫）</b>
      <Badge :tone="look.tone">{{ look.word }}</Badge>
    </div>
    <p class="ev">{{ guard?.evidence || '正在读取守卫状态…' }}</p>
    <div class="form">
      <Field label="生态舱登录的 QQ 号（小号）" v-model="botQq" placeholder="例如 123456789" />
      <Field label="你的 QQ 号（主号）" v-model="masterQq" placeholder="只回复这个号发来的私聊" />
    </div>
    <p class="hint">仅回应主号私聊，其余陌生私聊与群消息会自动拦截在缸外。保存后会把主号一并同步进管理员名单和认主插件。</p>
    <div class="acts">
      <Btn variant="primary" :loading="saving" :disabled="!botQq || !masterQq" @click="submit">保存并立即生效</Btn>
    </div>
  </Card>
</template>

<style scoped>
.guard-card.bad { border-color: var(--bad-line); background: linear-gradient(165deg, var(--bad-soft), var(--glass)); }
.guard-card.warn { border-color: var(--warn-line); }
.row1 { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.row1 b { font-size: var(--fs-3); color: var(--text); }
.ev { color: var(--text-dim); font-size: var(--fs-1); margin: var(--sp-2) 0 0; line-height: 1.55; }
.form { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--sp-3); margin-top: var(--sp-3); }
.hint { color: var(--text-faint); font-size: var(--fs-0); margin: var(--sp-2) 0 0; line-height: 1.6; }
.acts { display: flex; gap: var(--sp-2); margin-top: var(--sp-3); }
</style>
