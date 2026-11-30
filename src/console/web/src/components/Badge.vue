<script setup lang="ts">
// 状态徽章 v6：净白实验室语义胶囊
withDefaults(defineProps<{ tone?: 'ok' | 'warn' | 'bad' | 'mute' }>(), { tone: 'mute' })
</script>

<template>
  <span class="badge" :class="tone"><i class="bd" /><slot /></span>
</template>

<style scoped>
.badge {
  display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-0);
  padding: 3px 10px; border-radius: var(--r-p); font-weight: 600;
  border: 1px solid var(--line); color: var(--text-dim); white-space: nowrap;
}
.bd { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.ok { color: var(--ok); border-color: var(--ok-line); background: var(--ok-soft); }
.ok .bd { animation: breathe 3s var(--ease) infinite; }
.warn { color: var(--warn); border-color: var(--warn-line); background: var(--warn-soft); }
.bad { color: var(--bad); border-color: var(--bad-line); background: var(--bad-soft); }
.mute { color: var(--text-faint); background: var(--surface-2); border-color: var(--line-soft); }
</style>
