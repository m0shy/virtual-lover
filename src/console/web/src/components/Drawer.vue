<script setup lang="ts">
// 通用右侧抽屉：滑出面板，Esc / 点遮罩关闭。
// 打开期间锁住页面滚动、把焦点移进来、关闭后还回去，嵌套时按层处理——见 useOverlay.ts。
import { onUnmounted, ref, watch } from 'vue'
import { confirmState } from '../confirm'
import { useOverlay } from '../useOverlay'

const props = defineProps<{ open: boolean; title?: string; width?: string }>()
const emit = defineEmits<{ (e: 'close'): void }>()
const panel = ref<HTMLElement | null>(null)
useOverlay(() => props.open, panel)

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
    <Transition name="dw">
      <div v-if="open" class="mask" @click.self="emit('close')">
        <div ref="panel" class="panel" role="dialog" aria-modal="true" tabindex="-1"
             :aria-label="title || '抽屉'" :style="{ width: width || '500px' }">
          <div class="head">
            <h3>{{ title }}</h3>
            <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
          </div>
          <div class="body"><slot /></div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mask {
  position: fixed; inset: 0; background: rgba(20, 42, 58, 0.28);
  backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px);
  z-index: 70; display: flex; justify-content: flex-end;
}
.panel {
  height: 100%; max-width: 94vw; display: flex; flex-direction: column;
  background: var(--glass-strong);
  backdrop-filter: blur(22px) saturate(1.15); -webkit-backdrop-filter: blur(22px) saturate(1.15);
  border-left: 1px solid var(--line); box-shadow: var(--shadow-3);
}
.head {
  display: flex; align-items: center; justify-content: space-between;
  padding: var(--sp-3) var(--sp-4); border-bottom: 1px solid var(--line-soft); flex: none;
}
h3 { font-size: var(--fs-3); margin: 0; color: var(--text); }
.x {
  border: 0; background: none; color: var(--text-faint); font-size: var(--fs-2);
  cursor: pointer; padding: 6px 8px; border-radius: var(--r-s);
}
.x:hover { color: var(--text); background: var(--surface-2); }
.body { flex: 1; overflow-y: auto; padding: var(--sp-4); }

.dw-enter-active, .dw-leave-active { transition: opacity 200ms var(--ease); }
.dw-enter-active .panel, .dw-leave-active .panel { transition: transform 250ms var(--ease); }
.dw-enter-from, .dw-leave-to { opacity: 0; }
.dw-enter-from .panel, .dw-leave-to .panel { transform: translateX(100%); }
</style>
