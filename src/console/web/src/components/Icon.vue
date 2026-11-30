<script setup lang="ts">
// 图标系统：统一 24×24 精密线性描边图标
withDefaults(defineProps<{ name: string; size?: number }>(), { size: 18 })
const P: Record<string, string> = {
  home: 'M3 11 12 3l9 8M6 10v10h12V10',
  spark: 'M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 21c0-4 3.6-6 8-6s8 2 8 6',
  chat: 'M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5Z',
  puzzle: 'M4 4h6v3a2 2 0 1 0 4 0V4h6v6h-3a2 2 0 1 0 0 4h3v6h-6v-3a2 2 0 1 0-4 0v3H4v-6h3a2 2 0 1 0 0-4H4V4Z',
  list: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
  plug: 'M9 3v6M15 3v6M6 9h12v3a6 6 0 0 1-12 0V9ZM12 18v3',
  box: 'M3 8l9-5 9 5v8l-9 5-9-5V8ZM3 8l9 5 9-5M12 13v8',
  plus: 'M12 5v14M5 12h14',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6',
  refresh: 'M20 12a8 8 0 1 1-2.3-5.7M20 3v5h-5',
  check: 'M4 12l5 5L20 6',
  x: 'M6 6l12 12M18 6L6 18',
  alert: 'M12 3 2 20h20L12 3ZM12 10v4M12 17h.01',
  moon: 'M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10Z',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1',
  search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14ZM20 20l-4-4',
  download: 'M12 3v12M7 10l5 5 5-5M4 21h16',
  key: 'M14 7a4 4 0 1 1-5.6 5.6L3 18v3h3l1-1v-2h2l1-1 1.4 1.4L14 7Z',
  send: 'M22 2 11 13M22 2l-7 20-4-9-9-4 20-7Z',
  cpu: 'M6 6h12v12H6V6ZM9 1v5M15 1v5M9 18v5M15 18v5M1 9h5M1 15h5M18 9h5M18 15h5',
  activity: 'M2 12h4l3-8 4 16 3-8h6',
  qr: 'M4 4h6v6H4V4ZM14 4h6v6h-6V4ZM4 14h6v6H4v-6ZM14 14h3v3h-3v-3ZM20 14v.01M17 20h3M14 20h.01M20 17v3',
  archive: 'M3 4h18v4H3V4ZM5 8v12h14V8M9 12h6',
  wave: 'M4 12v0M8 8v8M12 4v16M16 8v8M20 11v2',
  mic: 'M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3ZM19 11a7 7 0 0 1-14 0M12 18v3M8 21h8',
  shield: 'M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3Z',
  sliders: 'M4 6h16M4 12h16M4 18h16M9 4v4M15 10v4M11 16v4',
  terminal: 'M4 6l6 6-6 6M12 18h8',
  book: 'M4 5a2 2 0 0 1 2-2h13v18H6a2 2 0 0 1-2-2V5ZM4 19a2 2 0 0 1 2-2h13',
  monitor: 'M3 5h18v11H3V5ZM8 20h8M12 16v4',
  lock: 'M7 11V7a5 5 0 0 1 10 0v4M5 11h14v10H5V11ZM12 15v2',
  copy: 'M9 9h11v11H9V9ZM5 15H4V4h11v1',
  stop: 'M7 7h10v10H7V7Z',
  play: 'M7 4l13 8-13 8V4Z',
  eraser: 'M4 15 14 5l5 5-9 9H8l-4-4ZM9 20h11',
  pause: 'M8 5v14M16 5v14',
}
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor"
       stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path :d="P[name] || P.spark" />
  </svg>
</template>
