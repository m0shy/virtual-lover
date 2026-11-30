<script setup lang="ts">
// Toast 容器：挂 App 根，右下角浮动；入场右滑入、退场右滑出（B1）
import { toast } from '../toast'
</script>

<template>
  <Teleport to="body">
    <div class="toasts" aria-live="polite" aria-atomic="false">
      <TransitionGroup name="toast">
        <div v-for="t in toast.state.items" :key="t.id" class="toast" :class="t.kind" role="status">
          <span class="dot" /><span>{{ t.text }}</span>
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>

<style scoped>
.toasts { position: fixed; right: calc(var(--sp-4) + var(--vl-scrollbar, 0px)); bottom: var(--sp-4); z-index: 90;
  display: flex; flex-direction: column; gap: var(--sp-1); pointer-events: none; }
.toast { display: flex; align-items: center; gap: var(--sp-2);
  background: var(--glass-strong); border: 1px solid var(--glass-border);
  backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
  border-radius: var(--r-p); padding: 10px var(--sp-3);
  font-size: var(--fs-1); font-weight: 600; color: var(--text);
  box-shadow: var(--shadow-2); }
.dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.ok .dot { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); }
.bad .dot { background: var(--bad); box-shadow: 0 0 0 3px var(--bad-soft); }
.info .dot { background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }

.toast-enter-active, .toast-leave-active { transition: all 240ms var(--ease); }
.toast-enter-from { opacity: 0; transform: translateX(24px); }
.toast-leave-to { opacity: 0; transform: translateX(24px); }
</style>
