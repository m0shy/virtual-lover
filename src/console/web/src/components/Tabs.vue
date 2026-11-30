<script setup lang="ts">
// 标签页 v7：通透云雾胶囊切换条
defineProps<{ tabs: Array<{ key: string; label: string }>; modelValue: string }>()
const emit = defineEmits<{ (e: 'update:modelValue', k: string): void }>()
</script>

<template>
  <div class="tabs" role="tablist">
    <button v-for="t in tabs" :key="t.key" :class="{ on: modelValue === t.key }"
            role="tab" :aria-selected="modelValue === t.key"
            @click="emit('update:modelValue', t.key)">{{ t.label }}</button>
  </div>
</template>

<style scoped>
.tabs {
  display: inline-flex; gap: 4px; flex-wrap: wrap;
  background: var(--surface-2); border-radius: var(--r-p); padding: 4px;
}
button {
  border: 0; background: transparent; color: var(--text-dim); font-size: var(--fs-1);
  padding: 6px 16px; border-radius: var(--r-p); cursor: pointer; font-family: inherit;
  font-weight: 500; transition: all var(--dur-1) var(--ease); white-space: nowrap;
}
button:hover { color: var(--text); }
button.on {
  background: var(--surface-solid); color: var(--accent); font-weight: 700;
  box-shadow: 0 2px 10px -2px rgba(59, 150, 212, 0.22);
}
</style>
