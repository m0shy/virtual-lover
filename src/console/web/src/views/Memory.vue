<script setup lang="ts">
// 记忆小本本（父工作区）：对话档案 / 资料书架 / 时光存档 / 日程提醒。子视图各自是一个分包。
import { ref, watch } from 'vue'
import { lazyPage } from '../lazy'
import SectionHead from '../components/SectionHead.vue'
import Tabs from '../components/Tabs.vue'

const Chats = lazyPage(() => import('./Chats.vue'))
const Vault = lazyPage(() => import('./Vault.vue'))
const MemoryTimeline = lazyPage(() => import('./MemoryTimeline.vue'))

const props = defineProps<{ initialTab?: string }>()
type MemTab = 'chats' | 'timeline' | 'kb' | 'backup' | 'cron'
const VALID: MemTab[] = ['chats', 'timeline', 'kb', 'backup', 'cron']
const normalize = (v?: string): MemTab => VALID.includes(v as MemTab) ? (v as MemTab) : 'chats'
const tab = ref<MemTab>(normalize(props.initialTab))
watch(() => props.initialTab, v => { tab.value = normalize(v) })
</script>

<template>
  <SectionHead title="记忆小本本" sub="翻看聊过的天、往书架里塞资料、顺手存个档或者看看定时小提醒。">
    <template #right>
      <Tabs v-model="tab" :tabs="[
        { key: 'chats', label: '对话档案' },
        { key: 'timeline', label: '记忆时间线' },
        { key: 'kb', label: '资料书架' },
        { key: 'backup', label: '时光存档' },
        { key: 'cron', label: '日程提醒' },
      ]" />
    </template>
  </SectionHead>

  <Chats v-if="tab === 'chats'" embedded />
  <MemoryTimeline v-else-if="tab === 'timeline'" embedded />
  <Vault v-else embedded :mode="tab" />
</template>
