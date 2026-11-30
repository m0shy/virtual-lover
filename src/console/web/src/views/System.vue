<script setup lang="ts">
// 日常 & 日志（父工作区）：日常习惯 / 运行日志 / 系统维护。子视图各自是一个分包，切到哪个标签才取哪个。
import { ref, watch } from 'vue'
import { lazyPage } from '../lazy'
import SectionHead from '../components/SectionHead.vue'
import Tabs from '../components/Tabs.vue'

const Settings = lazyPage(() => import('./Settings.vue'))
const Logs = lazyPage(() => import('./Logs.vue'))

const props = defineProps<{ initialTab?: string }>()
type SysTab = 'switches' | 'logs' | 'info'
const normalize = (v?: string): SysTab => (v === 'logs' || v === 'info' ? v : 'switches')
const tab = ref<SysTab>(normalize(props.initialTab))
watch(() => props.initialTab, v => { tab.value = normalize(v) })
</script>

<template>
  <SectionHead title="日常 & 日志" sub="调调说话小习惯、盯一眼实时日志，或者清一下临时缓存。">
    <template #right>
      <Tabs v-model="tab" :tabs="[
        { key: 'switches', label: '日常习惯' },
        { key: 'logs', label: '运行日志' },
        { key: 'info', label: '系统维护' },
      ]" />
    </template>
  </SectionHead>

  <Logs v-if="tab === 'logs'" embedded />
  <Settings v-else embedded :mode="tab === 'info' ? 'system' : 'switches'" />
</template>
