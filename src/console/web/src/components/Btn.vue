<script setup lang="ts">
// 按钮 v7：轻快晴蓝渐变 + 柔和浅色次按钮
withDefaults(defineProps<{ variant?: 'primary' | 'ghost' | 'danger' | 'flat'; disabled?: boolean; loading?: boolean }>(), { variant: 'ghost' })
</script>

<template>
  <button class="btn" :class="[variant]" :disabled="disabled || loading">
    <span v-if="loading" class="spin" />
    <slot />
  </button>
</template>

<style scoped>
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  border: 0; border-radius: var(--r-p);
  padding: 8px 18px; font-size: var(--fs-2); font-family: inherit; font-weight: 600;
  cursor: pointer; transition: all var(--dur-1) var(--ease); white-space: nowrap;
}
.btn:disabled { opacity: 0.45; cursor: default; }
.primary {
  background: var(--grad-btn); color: var(--ink-on-accent);
  box-shadow: 0 6px 18px -6px rgba(59, 150, 212, 0.48);
}
.primary:hover:not(:disabled) { filter: brightness(1.05); transform: translateY(-1px); }
.primary:active:not(:disabled) { transform: translateY(1px); }
.ghost { background: var(--accent-soft); color: var(--accent-deep); }
.ghost:hover:not(:disabled) { background: rgba(59, 150, 212, 0.18); }
.danger { background: var(--bad-soft); color: var(--bad); }
.danger:hover:not(:disabled) { background: rgba(224, 86, 104, 0.20); }
.flat { background: transparent; color: var(--text-faint); }
.flat:hover:not(:disabled) { color: var(--text); background: var(--surface-2); }
.spin {
  width: 13px; height: 13px; border-radius: 50%; flex: none;
  border: 2px solid currentColor; border-top-color: transparent; opacity: 0.78;
  animation: btnspin 0.7s linear infinite;
}
@keyframes btnspin { to { transform: rotate(360deg); } }
</style>
