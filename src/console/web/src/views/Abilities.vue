<script setup lang="ts">
// 技能 & 市场（父工作区）：能力清单 / 已装插件 / 扩展市场 / 电脑助手。子视图各自是一个分包，切到哪个标签才取哪个。
import { ref, watch } from 'vue'
import { lazyPage } from '../lazy'
import SectionHead from '../components/SectionHead.vue'
import Tabs from '../components/Tabs.vue'

const Tools = lazyPage(() => import('./Tools.vue'))
const Plugins = lazyPage(() => import('./Plugins.vue'))
const Dsh = lazyPage(() => import('./Dsh.vue'))

const props = defineProps<{ initialTab?: string; initialSub?: string }>()
const normalize = (v?: string): string =>
  (v === 'market' ? 'installed' : v === 'installed' || v === 'assistant' ? v : 'caps')
const tab = ref<string>(normalize(props.initialTab))
watch(() => props.initialTab, v => { tab.value = normalize(v) })
</script>

<template>
  <SectionHead title="技能 & 轻办公">
    <template #right>
      <Tabs v-model="tab" :tabs="[
        { key: 'caps', label: '能力清单' },
        { key: 'installed', label: '已装插件' },
        { key: 'assistant', label: '轻办公' },
      ]" />
    </template>
  </SectionHead>

  <Tools v-if="tab === 'caps'" embedded :initial-sub="initialSub" />
  <Plugins v-else-if="tab === 'installed'" embedded />
  <Dsh v-else embedded />
</template>
