<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ab, type AbPlugin } from '../api'
import SectionHead from '../components/SectionHead.vue'
import Card from '../components/Card.vue'
import Badge from '../components/Badge.vue'
import Btn from '../components/Btn.vue'

defineProps<{ embedded?: boolean }>()
const list = ref<AbPlugin[]>([])
const err = ref('')
const loading = ref(false)
const q = ref('')
const shown = computed(() => list.value.filter(p => [p.name, p.display_name, p.desc].some(s => s?.toLowerCase().includes(q.value.trim().toLowerCase()))))
async function load() {
  loading.value = true
  try { const d = await ab.get<AbPlugin[] | { plugins?: AbPlugin[] }>('plugins'); list.value = Array.isArray(d) ? d : d?.plugins || []; err.value = '' }
  catch (e) { err.value = (e as Error).message }
  finally { loading.value = false }
}
onMounted(load)
</script>

<template>
  <SectionHead v-if="!embedded" title="已装插件" />
  <div class="l-band">
    <div class="bar"><input v-model="q" aria-label="筛选已装插件" placeholder="筛选插件" /><Badge tone="mute">只读</Badge><Btn :loading="loading" @click="load">刷新</Btn></div>
    <p v-if="err" role="alert">插件列表读取失败：{{ err }}</p>
    <p v-else-if="!shown.length && !loading">暂无匹配插件</p>
    <Card v-for="p in shown" :key="p.name">
      <div class="bar"><b>{{ p.display_name || p.name }}</b><code>{{ p.version || '' }}</code><Badge :tone="p.activated ? 'ok' : 'mute'">{{ p.activated ? '启用' : '停用' }}</Badge></div>
      <p>{{ p.desc || p.name }}</p>
    </Card>
  </div>
</template>

<style scoped>
.bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-2); }
input { background: var(--surface-solid); color: var(--text); border: 1px solid var(--line); border-radius: var(--r-s); padding: 8px; }
p { color: var(--text-dim); overflow-wrap: anywhere; }
</style>
