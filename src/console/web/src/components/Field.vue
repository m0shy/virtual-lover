<script setup lang="ts">
// 表单原子 v7：NapCat 风格软灰底圆角输入框，聚焦浮出纯白高亮环
withDefaults(defineProps<{ label?: string; type?: string; placeholder?: string; disabled?: boolean }>(),
             { type: 'text' })
const model = defineModel<string | number>({ default: '' })
</script>

<template>
  <label class="field">
    <span v-if="label" class="lb">{{ label }}</span>
    <textarea v-if="type === 'textarea'" v-model="model" :placeholder :disabled rows="6" />
    <input v-else v-model="model" :type :placeholder :disabled />
  </label>
</template>

<style scoped>
.field { display: block; }
.lb { display: block; font-size: var(--fs-1); font-weight: 600; color: var(--text-dim); margin-bottom: 6px; }
input, textarea {
  display: block; width: 100%; background: var(--surface-2); color: var(--text);
  border: 1px solid transparent; border-radius: var(--r-s); padding: 10px 14px;
  font-size: var(--fs-2); font-family: inherit; line-height: 1.6;
  transition: background var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease);
}
input:focus, textarea:focus {
  background: var(--surface-solid);
  border-color: rgba(59, 150, 212, 0.45);
  box-shadow: 0 0 0 3px var(--accent-soft);
  outline: none;
}
input:disabled, textarea:disabled { opacity: 0.55; }
textarea { resize: vertical; }
</style>
