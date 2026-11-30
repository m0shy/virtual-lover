<script setup lang="ts">
// 页头 v7：AstrBot 式清爽大标题 + 轻副标 + 右侧动作槽（去掉刻度横条）
defineProps<{ title: string; sub?: string }>()
</script>

<template>
  <div class="sh">
    <div class="t">
      <h2>{{ title }}</h2>
      <p v-if="sub">{{ sub }}</p>
    </div>
    <div class="right"><slot name="right" /></div>
  </div>
</template>

<style scoped>
.sh {
  display: flex; align-items: flex-end; justify-content: space-between;
  gap: var(--sp-3); flex-wrap: wrap; margin-bottom: var(--sp-4);
}
h2 { font-size: 24px; margin: 0; font-weight: 800; letter-spacing: -0.01em; color: var(--text); }
p { font-size: var(--fs-1); color: var(--text-dim); margin: 5px 0 0; line-height: 1.55; }
.right { display: flex; gap: var(--sp-1); align-items: center; flex-wrap: wrap; }
</style>
