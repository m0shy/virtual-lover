<script setup lang="ts">
// 全局命令面板：Ctrl+K / 点击搜索，快速跳到工作区或常用任务。
import { computed, nextTick, ref, watch } from 'vue'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: []; go: [hash: string] }>()
const q = ref('')
const input = ref<HTMLInputElement | null>(null)

const items = [
  { label: '小窝首页', hint: '总览', hash: '/home', keys: 'home 首页' },
  { label: '新手引导', hint: '五步安家', hash: '/wizard', keys: 'wizard 引导' },
  { label: '性格设定', hint: '性格 & 大脑', hash: '/tune?tab=persona', keys: 'persona 性格' },
  { label: '大脑模型', hint: '性格 & 大脑', hash: '/tune?tab=brain', keys: 'brain 模型 大脑 key' },
  { label: '用量与成本', hint: '性格 & 大脑', hash: '/tune?tab=usage', keys: 'usage token 费用 余额' },
  { label: 'QQ 通道', hint: 'QQ & 语音', hash: '/connect?tab=qq', keys: 'qq 扫码 绑定 主号' },
  { label: '语音系统', hint: 'QQ & 语音', hash: '/connect?tab=voice', keys: 'voice 语音 声线' },
  { label: '能力清单', hint: '技能 & 市场', hash: '/abilities?tab=caps', keys: 'tools 技能 能力' },
  { label: '已装插件', hint: '技能 & 市场', hash: '/abilities?tab=installed', keys: 'plugins 插件' },
  { label: '电脑助手', hint: '技能 & 市场', hash: '/abilities?tab=assistant', keys: 'dsh 电脑助手 轻办公' },
  { label: '对话档案', hint: '记忆小本本', hash: '/memory?tab=chats', keys: 'chat 对话 记录' },
  { label: '记忆时间线', hint: '记忆小本本', hash: '/memory?tab=timeline', keys: 'memory 记忆 时间线' },
  { label: '时光存档', hint: '记忆小本本', hash: '/memory?tab=backup', keys: 'backup 备份 存档' },
  { label: '运行日志', hint: '日常 & 日志', hash: '/system?tab=logs', keys: 'logs 日志 诊断' },
  { label: '系统维护', hint: '日常 & 日志', hash: '/system?tab=info', keys: 'settings 系统 维护 口令' },
]
const filtered = computed(() => {
  const text = q.value.trim().toLowerCase()
  if (!text) return items
  return items.filter(x => (x.label + ' ' + x.hint + ' ' + x.keys).toLowerCase().includes(text))
})
const go = (hash: string) => { emit('go', hash); emit('close') }
watch(() => props.open, async open => {
  if (!open) return
  q.value = ''
  await nextTick()
  input.value?.focus()
})
const onKey = (e: KeyboardEvent) => {
  if (e.key === 'Escape') emit('close')
  if (e.key === 'Enter' && filtered.value[0]) go(filtered.value[0].hash)
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="cp-mask" @click.self="emit('close')" @keydown="onKey">
      <div class="cp-box" role="dialog" aria-label="全局搜索">
        <div class="cp-head">
          <span class="cp-ico">⌕</span>
          <input ref="input" v-model="q" placeholder="搜索页面、任务、设置…" aria-label="搜索页面与任务" />
          <button class="cp-esc" @click="emit('close')">Esc</button>
        </div>
        <div class="cp-list">
          <button v-for="it in filtered" :key="it.hash" class="cp-row" @click="go(it.hash)">
            <span>{{ it.label }}</span><small>{{ it.hint }}</small><kbd>↵</kbd>
          </button>
          <p v-if="!filtered.length" class="cp-none">没有找到，换个说法试试。</p>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.cp-mask { position: fixed; inset: 0; z-index: 90; background: rgba(20, 32, 45, .24); backdrop-filter: blur(3px); display: flex; justify-content: center; padding-top: 15vh; }
.cp-box { width: min(620px, 92vw); max-height: 60vh; display: flex; flex-direction: column; background: var(--surface-solid); border: 1px solid var(--line); border-radius: 18px; box-shadow: 0 24px 80px -20px rgba(20, 50, 80, .35); overflow: hidden; }
.cp-head { display: flex; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid var(--line-soft); }
.cp-ico { color: var(--text-faint); font-size: 20px; }
.cp-head input { flex: 1; border: 0; background: none; color: var(--text); font: inherit; font-size: var(--fs-2); outline: none; }
.cp-esc { border: 0; background: var(--surface-2); color: var(--text-faint); border-radius: 6px; padding: 3px 7px; font-size: 11px; cursor: pointer; }
.cp-list { overflow-y: auto; padding: 6px; }
.cp-row { width: 100%; display: flex; align-items: center; gap: 10px; border: 0; background: none; color: var(--text); padding: 10px 12px; border-radius: 10px; font: inherit; text-align: left; cursor: pointer; }
.cp-row:hover { background: var(--accent-soft); }
.cp-row span { font-size: var(--fs-1); font-weight: 600; }
.cp-row small { color: var(--text-faint); font-size: var(--fs-0); flex: 1; }
.cp-row kbd { color: var(--text-faint); font-size: 10px; }
.cp-none { color: var(--text-faint); text-align: center; padding: 24px; font-size: var(--fs-1); }
</style>
