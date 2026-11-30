<script setup lang="ts">
// 按需加载的页面取不到时显示（见 lazy.ts）。最常见的原因：控制台升级后这个页面还开着旧版本，
// 旧分包的文件名已经不存在了——刷新一下就好。main.ts 里的预载失败处理通常已经自动刷新过一次，
// 走到这里说明自动刷新没解决，所以给人一个明确的出口。
defineProps<{ error?: Error }>()
const reload = () => location.reload()
</script>

<template>
  <div class="page-error" role="alert">
    <b>这一页没能载入</b>
    <p>多半是控制台刚升级过，这个页面还开着旧版本。刷新一下就能继续；已经填了但没保存的内容不会保留。</p>
    <button class="reload" @click="reload">重新载入</button>
  </div>
</template>

<style scoped>
.page-error {
  min-height: calc(100vh - 140px); display: flex; flex-direction: column; align-items: center;
  justify-content: center; gap: var(--sp-2); text-align: center; padding: var(--sp-5);
}
b { font-size: var(--fs-4); color: var(--text); }
p { font-size: var(--fs-2); color: var(--text-dim); line-height: 1.7; max-width: 440px; margin: 0; }
.reload {
  margin-top: var(--sp-2); border: 0; border-radius: var(--r-p); padding: 9px 22px; cursor: pointer;
  background: var(--grad-btn); color: var(--ink-on-accent); font-family: inherit;
  font-size: var(--fs-2); font-weight: 700;
}
</style>
