<script setup lang="ts">
// 模态框：居中浮层，Esc / 点遮罩关闭（上面还有确认弹窗时自动让位）。
// 打开期间锁住页面滚动、把焦点移进来、关闭后还回去，嵌套时按层处理——见 useOverlay.ts。
import { onUnmounted, ref, watch } from 'vue'
import { confirmState } from '../confirm'
import { useOverlay } from '../useOverlay'

const props = defineProps<{ open: boolean; title?: string }>()
const emit = defineEmits<{ (e: 'close'): void }>()
const box = ref<HTMLElement | null>(null)
useOverlay(() => props.open, box)

const onKey = (e: KeyboardEvent) => {
  if (e.key !== 'Escape') return
  if (confirmState.open) return
  emit('close')
}
watch(() => props.open, o => {
  if (o) window.addEventListener('keydown', onKey)
  else window.removeEventListener('keydown', onKey)
}, { immediate: true })
onUnmounted(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <Transition name="md">
      <div v-if="open" class="mask" @click.self="emit('close')">
        <div ref="box" class="box" role="dialog" aria-modal="true" tabindex="-1" :aria-label="title || '对话框'">
          <div class="head">
            <h3>{{ title }}</h3>
            <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
          </div>
          <div class="body"><slot /></div>
          <div class="foot"><slot name="foot" /></div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mask {
  position: fixed; inset: 0; background: rgba(20, 42, 58, 0.32);
  backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px);
  display: grid; place-items: center; z-index: 50;
}
.box {
  width: min(600px, 92vw); max-height: 84vh; overflow: auto;
  background: var(--surface-solid); border: 1px solid var(--line);
  border-radius: var(--r-l); box-shadow: var(--shadow-3);
}
.head {
  display: flex; align-items: center; justify-content: space-between;
  padding: var(--sp-3) var(--sp-4); border-bottom: 1px solid var(--line-soft);
}
h3 { margin: 0; font-size: var(--fs-4); color: var(--text); }
.x {
  border: 0; background: none; color: var(--text-faint); font-size: var(--fs-2);
  cursor: pointer; padding: 6px 8px; border-radius: var(--r-s);
}
.x:hover { color: var(--text); background: var(--surface-2); }
.body { padding: var(--sp-4); }
.foot { padding: 0 var(--sp-4) var(--sp-4); display: flex; gap: var(--sp-2); justify-content: flex-end; }

.md-enter-active, .md-leave-active { transition: opacity 180ms var(--ease); }
.md-enter-active .box, .md-leave-active .box { transition: transform 180ms var(--ease); }
.md-enter-from, .md-leave-to { opacity: 0; }
.md-enter-from .box, .md-leave-to .box { transform: scale(0.96) translateY(8px); }
</style>
