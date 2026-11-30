<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ab } from '../api'
import { toolLive, toolZh, type ToolInfo } from '../terms'
import SectionHead from '../components/SectionHead.vue'
import Tabs from '../components/Tabs.vue'
import Card from '../components/Card.vue'
import Badge from '../components/Badge.vue'
import Btn from '../components/Btn.vue'

const props = defineProps<{ embedded?: boolean; initialSub?: string }>()
const normalize = (value?: string) => value === 'plugin' || value === 'skills' ? value : 'native'
const tab = ref<string>(normalize(props.initialSub))
watch(() => props.initialSub, v => { tab.value = normalize(v) })
interface Skill { name: string; description?: string; active?: boolean }
const tools = ref<ToolInfo[]>([])
const skills = ref<Skill[]>([])
const errors = ref<string[]>([])
const loading = ref(false)
const shown = computed(() => tools.value.filter(t => (t.origin === 'builtin') === (tab.value === 'native')))
async function load() {
  loading.value = true
  const [t, s] = await Promise.allSettled([ab.get<ToolInfo[]>('tools'), ab.get<Skill[] | { skills?: Skill[] }>('skills')])
  if (t.status === 'fulfilled') tools.value = Array.isArray(t.value) ? t.value : []
  if (s.status === 'fulfilled') skills.value = Array.isArray(s.value) ? s.value : s.value?.skills || []
  errors.value = [t.status === 'rejected' ? '工具' : '', s.status === 'rejected' ? '技能' : ''].filter(Boolean)
  loading.value = false
}
onMounted(load)
</script>

<template>
  <SectionHead v-if="!embedded" title="能力清单" />
  <div class="l-band">
    <div class="bar">
      <Tabs v-model="tab" :tabs="[{ key: 'native', label: '天生本领' }, { key: 'plugin', label: '技能带来' }, { key: 'skills', label: '本领档案' }]" />
      <Badge tone="mute">只读</Badge><Btn :loading="loading" @click="load">刷新</Btn>
    </div>
    <p v-if="errors.length" role="alert">{{ errors.join('、') }}列表暂不可读。</p>
    <template v-if="tab === 'skills'">
      <Card v-for="s in skills" :key="s.name"><b>{{ s.name }}</b><p>{{ s.description }}</p></Card>
    </template>
    <template v-else>
      <Card v-for="t in shown" :key="t.name">
        <div class="bar"><b>{{ toolZh(t.name).zh }}</b><Badge :tone="toolLive(t) ? 'ok' : 'mute'">{{ toolLive(t) ? '启用' : '停用' }}</Badge></div>
        <p>{{ toolZh(t.name).desc || t.name }}</p>
      </Card>
    </template>
    <p v-if="!loading && !(tab === 'skills' ? skills.length : shown.length) && !errors.length">暂无登记</p>
  </div>
</template>

<style scoped>
.bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-2); }
p { color: var(--text-dim); overflow-wrap: anywhere; }
</style>
