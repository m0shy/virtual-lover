<script setup lang="ts">
// QQ & 语音（父工作区）：整合「QQ 通道」与「语音系统」两个外界感官接口。
// 两个子视图各自是一个分包，切到哪个标签才取哪个。
import { ref, watch } from 'vue'
import { lazyPage } from '../lazy'
import SectionHead from '../components/SectionHead.vue'
import Tabs from '../components/Tabs.vue'

const QQ = lazyPage(() => import('./QQ.vue'))
const Voice = lazyPage(() => import('./Voice.vue'))

const props = defineProps<{ initialTab?: string }>()
const tab = ref(props.initialTab === 'voice' ? 'voice' : 'qq')
watch(() => props.initialTab, v => {
  if (v === 'voice' || v === 'qq') tab.value = v
})
</script>

<template>
  <SectionHead title="QQ & 语音" sub="QQ 只允许绑定小号与主号的好友私聊。语音暂未开放。">
    <template #right>
      <Tabs v-model="tab" :tabs="[{ key: 'qq', label: 'QQ 通道' }, { key: 'voice', label: '语音状态' }]" />
    </template>
  </SectionHead>

  <QQ v-if="tab === 'qq'" embedded />
  <Voice v-else embedded />
</template>
