<script setup lang="ts">
import SectionHead from '../components/SectionHead.vue'
import Empty from '../components/Empty.vue'

defineProps<{ embedded?: boolean }>()
</script>

<template>
  <SectionHead v-if="!embedded" title="语音系统" />
  <Empty icon="wave" text="语音已停用" sub="现有声线和权重不受影响。恢复语音前须独立核验运行环境与权重。" />
</template>
