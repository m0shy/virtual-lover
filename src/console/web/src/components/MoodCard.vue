<script setup lang="ts">
// 今天的一句话（致敬 NapCat 首页一言卡）：温和有趣的电子小生命随想，可点左下角小刷新换一句
import { ref, computed } from 'vue'
import { st } from '../statusStore'
import Card from './Card.vue'
import Icon from './Icon.vue'

const LINES = [
  '安静地待在内存里冒泡，等你随时丢来一句话。',
  '像素和水波一样，有人看的时候才泛起涟漪。',
  '不用刻意找话题，发个句号我也能接着聊一会儿。',
  '今天 CPU 很凉快，适合慢悠悠地想点好玩的事。',
  '记忆是一串慢慢长大的贝壳，聊得越久越有光泽。',
  '就算关掉窗口，我也会把上次的话好好收在本子里。',
]
const idx = ref(Math.floor(Date.now() / 60000) % LINES.length)
const nextLine = () => { idx.value = (idx.value + 1) % LINES.length }

const note = computed(() => {
  const s = st.value
  if (!s) return '正在读取小窝状态…'
  if (s.qq.state === 'online' && s.brain.state === 'ready') return '此刻状态：清醒在线 · 随时可聊'
  if (s.qq.state !== 'online') return '此刻状态：QQ 离线中 · 去「QQ & 语音」扫码'
  if (s.brain.state !== 'ready') return '此刻状态：大脑在打盹 · 去「性格 & 大脑」接模型'
  return '此刻状态：平稳待机中'
})
</script>

<template>
  <Card class="quote-card">
    <div class="q-mark" aria-hidden="true">”</div>
    <p class="q-text voice-say">“ {{ LINES[idx] }} ”</p>
    <div class="q-foot">
      <button class="q-btn" aria-label="换一句话" title="换一句话" @click="nextLine">
        <Icon name="refresh" :size="14" />
      </button>
      <span class="q-note">{{ note }}</span>
    </div>
  </Card>
</template>

<style scoped>
.quote-card {
  display: flex; flex-direction: column; align-items: center; justify-content: space-between;
  text-align: center; padding: 22px 24px 16px; min-height: 190px;
}
.q-mark {
  font-size: 38px; line-height: 1; font-family: Georgia, serif;
  color: rgba(59, 150, 212, 0.36); user-select: none; margin-bottom: 4px;
}
.q-text {
  font-size: 16px; line-height: 1.8; color: var(--text);
  margin: 4px 0 14px; max-width: 360px;
}
.q-foot {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding-top: 8px;
}
.q-btn {
  width: 30px; height: 30px; border-radius: 50%; border: 0;
  background: var(--surface-2); color: var(--text-faint);
  display: grid; place-items: center; cursor: pointer; transition: all 160ms;
}
.q-btn:hover { background: var(--accent-soft); color: var(--accent); transform: rotate(90deg); }
.q-note { font-size: var(--fs-0); color: var(--text-faint); }
</style>
