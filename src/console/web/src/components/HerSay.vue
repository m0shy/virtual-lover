<script setup lang="ts">
// 她的话（v9）：打字机+楷体——界面里凡她说的话都用这个组件，字是一个一个"说"出来的。
// prefers-reduced-motion 时直接整句显示。内容变化自动重打。
// 修（审查 P2-19）：中途卸载清理定时器——原先会跑到打完为止（泄漏窗口最长=文本长度×28ms）。
import { ref, watch, onMounted, onUnmounted } from 'vue'

const props = defineProps<{ text: string; speed?: number }>()
const shown = ref('')
let timer = 0

const type = (full: string) => {
  clearInterval(timer)
  shown.value = ''
  if (!full) return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { shown.value = full; return }
  let i = 0
  timer = window.setInterval(() => {
    i++
    shown.value = full.slice(0, i)
    if (i >= full.length) clearInterval(timer)
  }, props.speed ?? 28)
}
watch(() => props.text, t => type(t), { immediate: false })
onMounted(() => type(props.text))
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <span class="her-say">{{ shown }}<span class="caret" v-if="shown.length < text.length" /></span>
</template>

<style scoped>
.her-say { font-family: var(--font-her); }
.caret { display: inline-block; width: 2px; height: 1em; background: var(--accent);
  margin-left: 1px; vertical-align: -0.12em; animation: breathe 0.8s steps(2) infinite; }
</style>
