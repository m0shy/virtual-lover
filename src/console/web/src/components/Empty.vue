<script setup lang="ts">
// 空态 v7：晴空蓝 × 淡星紫轻盈插画
withDefaults(defineProps<{ icon?: string; text: string; sub?: string }>(), { icon: 'spark' })
</script>

<template>
  <div class="empty">
    <svg v-if="icon === 'chat'" class="art" viewBox="0 0 96 72" aria-hidden="true">
      <rect x="10" y="14" width="52" height="34" rx="14" fill="#e6f4ff" />
      <path d="M22 46 L22 58 L35 46 Z" fill="#e6f4ff" />
      <circle cx="28" cy="31" r="3" fill="#3b96d4" />
      <circle cx="38" cy="31" r="3" fill="#70b7eb" />
      <circle cx="48" cy="31" r="3" fill="#b4dbf8" />
      <rect x="56" y="28" width="30" height="22" rx="10" fill="#eef0ff" />
      <path d="M74 49 L74 59 L64 49 Z" fill="#eef0ff" />
      <circle cx="65" cy="39" r="2.3" fill="#818cf8" />
      <circle cx="72" cy="39" r="2.3" fill="#a5b4fc" />
      <circle cx="79" cy="39" r="2.3" fill="#c7d2fe" />
    </svg>
    <svg v-else-if="icon === 'rest'" class="art" viewBox="0 0 96 72" aria-hidden="true">
      <ellipse cx="44" cy="38" rx="17" ry="12" fill="#dbeeff" />
      <path d="M59 38 L72 28 Q69 38 72 48 Z" fill="#c7d8ff" />
      <circle cx="37" cy="35" r="2.5" fill="#3b96d4" />
      <circle cx="24" cy="22" r="2.6" fill="#93d5ff" />
      <circle cx="31" cy="14" r="1.7" fill="#b8b8ff" />
    </svg>
    <svg v-else-if="icon === 'skill'" class="art" viewBox="0 0 96 72" aria-hidden="true">
      <rect x="14" y="12" width="26" height="20" rx="8" fill="#e6f4ff" />
      <rect x="14" y="38" width="26" height="20" rx="8" fill="#eef0ff" />
      <circle cx="64" cy="36" r="17" fill="#eff7ff" />
      <circle cx="64" cy="36" r="8" fill="#cde8ff" />
      <circle cx="64" cy="36" r="3.5" fill="#3b96d4" />
    </svg>
    <span v-else class="ic">✦</span>
    <p class="t">{{ text }}</p>
    <p v-if="sub" class="s">{{ sub }}</p>
    <div class="act"><slot /></div>
  </div>
</template>

<style scoped>
.empty {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: var(--sp-1); padding: var(--sp-6) var(--sp-4); text-align: center;
  animation: rise var(--dur-2) var(--ease);
}
.art { width: 96px; height: 72px; margin-bottom: var(--sp-1); }
.ic {
  width: 52px; height: 52px; border-radius: 50%; background: var(--accent-soft);
  display: grid; place-items: center; color: var(--accent); margin-bottom: var(--sp-1); font-size: 22px;
}
.t { margin: 0; font-size: var(--fs-3); color: var(--text); font-weight: 700; }
.s { margin: 0; font-size: var(--fs-1); color: var(--text-faint); line-height: 1.7; white-space: pre-line; }
.act { margin-top: var(--sp-2); }
</style>
