<template>
  <div class="page-loading" role="status" aria-live="polite">正在载入…</div>
</template>

<style scoped>
.page-loading {
  min-height: calc(100vh - 140px); display: grid; place-items: center;
  color: var(--text-faint); font-size: var(--fs-2); animation: breathe 1.4s infinite;
}
</style>
