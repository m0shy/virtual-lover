<script setup lang="ts">
// 确认弹窗，配合 confirm.ts 的 ask()。可以叠在模态框或抽屉上面：最上层的它管焦点和 Esc，
// 关掉后焦点交还给下面那一层——见 useOverlay.ts。
import { onUnmounted, ref, watch } from 'vue'
import { confirmState, settle } from '../confirm'
import { useOverlay } from '../useOverlay'
import Btn from './Btn.vue'

const box = ref<HTMLElement | null>(null)
const token = ref('')
useOverlay(() => confirmState.open, box)

const close = (yes: boolean) => {
  settle(yes, token.value)
  token.value = ''
}
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close(false) }
watch(() => confirmState.open, o => {
  if (o) window.addEventListener('keydown', onKey)
  else window.removeEventListener('keydown', onKey)
}, { immediate: true })
onUnmounted(() => { window.removeEventListener('keydown', onKey); close(false) })
</script>

<template>
  <Teleport to="body">
    <Transition name="cf">
      <div v-if="confirmState.open" :key="confirmState.id" class="mask" @click.self="close(false)">
        <form ref="box" class="box" role="alertdialog" aria-modal="true" tabindex="-1"
             :aria-label="confirmState.opts.title || '请确认'" @submit.prevent="close(true)">
          <h3>{{ confirmState.opts.title || '请确认' }}</h3>
          <p>{{ confirmState.text }}</p>
          <label v-if="confirmState.password" class="password">当前控制台口令
            <input v-model="token" type="password" autocomplete="off" required maxlength="64" />
          </label>
          <div class="acts">
            <Btn type="button" @click="close(false)">{{ confirmState.opts.cancelText || '取消' }}</Btn>
            <Btn type="submit" :disabled="confirmState.password && !token.trim()" :variant="confirmState.opts.danger ? 'danger' : 'primary'">
              {{ confirmState.opts.okText || '确认' }}
            </Btn>
          </div>
        </form>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mask {
  position: fixed; inset: 0; background: rgba(20, 42, 58, 0.34);
  backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px);
  display: grid; place-items: center; z-index: 80;
}
.box {
  width: min(420px, 92vw); background: var(--surface-solid);
  border: 1px solid var(--line); border-radius: var(--r-l);
  box-shadow: var(--shadow-3); padding: var(--sp-4) var(--sp-5);
}
h3 { font-size: var(--fs-3); margin: 0 0 var(--sp-2); color: var(--text); }
p { font-size: var(--fs-2); color: var(--text-dim); line-height: 1.7; margin: 0; white-space: pre-line; word-break: break-word; }
.password { display: grid; gap: 6px; margin-top: var(--sp-3); font-size: var(--fs-1); }
.password input { width: 100%; min-width: 0; padding: 8px; border: 1px solid var(--line); border-radius: var(--r-s); color: var(--text); background: var(--surface-2); font: inherit; }
.acts { display: flex; justify-content: flex-end; gap: var(--sp-2); margin-top: var(--sp-4); }

.cf-enter-active, .cf-leave-active { transition: opacity 180ms var(--ease); }
.cf-enter-active .box, .cf-leave-active .box { transition: transform 180ms var(--ease); }
.cf-enter-from, .cf-leave-to { opacity: 0; }
.cf-enter-from .box { transform: scale(0.94) translateY(8px); }
.cf-leave-to .box { transform: scale(0.96) translateY(6px); }
</style>
