<script setup lang="ts">
// 卡片 v7：NapCat 式通透大圆角毛玻璃白卡，去掉压抑硬灰框
withDefaults(defineProps<{ hoverable?: boolean; active?: boolean; variant?: 'white' | 'tint' | 'pink' }>(), { variant: 'white' })
</script>

<template>
  <div class="card" :class="{ hover: hoverable, active, tint: variant === 'tint' || variant === 'pink' }">
    <slot />
  </div>
</template>

<style scoped>
.card {
  background: var(--glass);
  border: 1px solid var(--glass-border);
  border-radius: var(--r-m);
  padding: 18px 22px;
  backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
  box-shadow: var(--shadow-1);
  transition: transform var(--dur-1) var(--ease), box-shadow var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
}
.card.hover { cursor: pointer; }
.card.hover:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-2);
  border-color: rgba(59, 150, 212, 0.32);
}
.card.active {
  border-color: rgba(59, 150, 212, 0.45);
  background: linear-gradient(160deg, var(--accent-soft), transparent 64%), var(--glass-strong);
}
.card.tint { background: var(--grad-tint); }
</style>
