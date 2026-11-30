<script setup lang="ts">
// 安家向导 v6：五步把数字伴生体养进生态缸。
// brain/qq/voice/dsh 由探针自动检测点亮；语音与电脑帮手为可选扩展，不挡「正式安家」。
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { fetchQr, markStep } from '../api'
import { qrDataUrl } from '../qrcode'
import { st, stErr, refreshStatusNow } from '../statusStore'
import SectionHead from '../components/SectionHead.vue'
import Card from '../components/Card.vue'
import Btn from '../components/Btn.vue'
import Badge from '../components/Badge.vue'
import GuardBindingCard from '../components/GuardBindingCard.vue'

type StepKey = 'brain' | 'qq' | 'voice' | 'dsh' | 'resident'
type Step = {
  key: StepKey; title: string; desc: string; action?: string; hash?: string
  auto?: 'brain' | 'qq' | 'voice' | 'dsh'; optional?: boolean
}
const STEPS: Step[] = [
  { key: 'brain', title: '接入大脑', desc: '请选择已核验的 DeepSeek、OpenAI 或火山方舟地址。启用前确认对话内容可能发送给对应服务。', action: '去接入大脑', hash: '#/tune?tab=brain', auto: 'brain' },
  { key: 'qq', title: 'QQ 联机', desc: '扫码登录伴生体专用的 QQ 小号（非官方协议有封号风险，请用小号），再绑定你的主号——绑定前它不会回应任何消息。', auto: 'qq' },
  { key: 'voice', title: '语音状态', desc: '语音运行程序和权重未验收，当前只使用文字。', action: '看语音状态', hash: '#/connect?tab=voice', auto: 'voice', optional: true },
  { key: 'dsh', title: '轻办公', desc: '办公仅处理专用目录内的文档和表格。QQ 默认不授权；另存副本只可在本机确认。', action: '进入轻办公', hash: '#/abilities?tab=assistant', auto: 'dsh', optional: true },
  { key: 'resident', title: '性格落户', desc: '为它起一个代号并写下基础性格说明书，它就算正式在生态缸里住下了。', action: '去写性格设定', hash: '#/tune?tab=persona' },
]
const NUM = ['①', '②', '③', '④', '⑤']

const err = computed(() => stErr.value ? '未能读取本机运行状态' : '')
const qrImg = ref('')
const qrAt = ref(0)
const step = ref(0)
const chosen = ref(false)
let qrTimer = 0

const qqOnline = computed(() => st.value?.qq.state === 'online')
const brainReady = computed(() => st.value?.brain.state === 'ready')
const stepDone = (k: StepKey) => Boolean(st.value?.wizard?.steps?.[k])
const guardOk = computed(() => st.value?.guard?.state === 'ok')
const qqReady = computed(() => qqOnline.value && guardOk.value)
const voiceReady = computed(() => st.value?.voice.state === 'ready')
const dshReady = computed(() => st.value?.dsh.state === 'ready')

const refreshQr = async () => {
  qrAt.value = Date.now()
  const u = await fetchQr().catch(() => '')
  // 绘制二维码的库这时才加载（见 qrcode.ts）
  if (u) qrImg.value = await qrDataUrl(u, 240)
}
const tickQr = () => {
  if (step.value !== 1 || qqOnline.value) return
  const age = Date.now() - qrAt.value
  if (qrImg.value ? age > 100_000 : age > 15_000) refreshQr()
}

const lastTry: Partial<Record<StepKey, number>> = {}
watch(st, s => {
  if (!s) return
  const want: Array<[StepKey, boolean]> = [
    ['qq', qqReady.value], ['brain', s.brain.state === 'ready'],
    ['voice', s.voice.state === 'ready'], ['dsh', s.dsh.state === 'ready'],
  ]
  for (const [k, cond] of want) {
    if (cond && !stepDone(k) && Date.now() - (lastTry[k] || 0) > 60_000) {
      lastTry[k] = Date.now()
      markStep(k, true).catch(() => {})
    }
  }
}, { immediate: true })

onMounted(() => {
  const i = STEPS.findIndex(s2 => !isDone(s2))
  step.value = i < 0 ? 0 : i
  if (!qqOnline.value) refreshQr()
  qrTimer = window.setInterval(tickQr, 10_000)
})
onUnmounted(() => clearInterval(qrTimer))

const pickStep = () => {
  if (!st.value || chosen.value) return
  const i = STEPS.findIndex(s2 => !isDone(s2))
  if (i >= 0) step.value = i
}
watch(st, pickStep)

const stateOf = (s: Step): 'done' | 'todo' => {
  if (s.auto === 'qq') return qqReady.value ? 'done' : 'todo'
  if (s.auto === 'brain') return brainReady.value ? 'done' : 'todo'
  if (s.auto === 'voice') return voiceReady.value ? 'done' : 'todo'
  if (s.auto === 'dsh') return dshReady.value ? 'done' : 'todo'
  return stepDone(s.key) ? 'done' : 'todo'
}
const isDone = (s: Step) => stateOf(s) === 'done'
const allDone = computed(() => STEPS.filter(s => !s.optional).every(isDone))
const toggle = async (k: StepKey) => await markStep(k, !stepDone(k)).catch(() => undefined)
const goHash = (h?: string) => { if (h) location.hash = h.replace('#', '') }

const guardHint = computed(() => {
  const g = st.value?.guard
  if (g?.state === 'unbound' || g?.state === 'mismatch')
    return '账号已在线，但还没绑定你的主号——绑定前它不会回复任何消息，可以直接在下面填好：'
  return `${g?.evidence || 'QQ 安全守卫尚未就绪'}。修好之前这一步不会点亮；主号可以先在下方绑定：`
})
</script>

<template>
  <div v-if="err && !st" class="ebcard"><b>状态取不到</b><p>{{ err }}</p><Btn variant="primary" @click="refreshStatusNow">重试</Btn></div>
  <template v-else>
    <SectionHead title="新手引导" sub="几步就能把小家伙养起来；能自动检测的步骤会自动打勾，可选功能不挡完成。" />
    <div class="wrap">
      <Card class="stepper">
        <button v-for="(s, i) in STEPS" :key="s.key" class="stq" :class="{ cur: step === i }" @click="step = i; chosen = true">
          <span class="badge-n" :class="stateOf(s)">
            <template v-if="stateOf(s) === 'done'">✓</template>
            <template v-else>{{ i + 1 }}</template>
          </span>
          <span class="stq-body">
            <b>{{ s.title }}</b>
            <Badge v-if="stateOf(s) === 'done'" tone="ok">已完成</Badge>
            <Badge v-else-if="step === i" tone="warn">进行中</Badge>
            <Badge v-else-if="s.optional" tone="mute">可选</Badge>
          </span>
        </button>
      </Card>

      <div class="detail grow">
        <Card v-if="!allDone" class="dcard">
          <h3><span class="grad-text">{{ NUM[step] }} {{ STEPS[step].title }}</span></h3>
          <p class="d">{{ STEPS[step].desc }}</p>

          <template v-if="STEPS[step].key === 'qq' && !qqOnline">
            <div class="qr">
              <img v-if="qrImg" :src="qrImg" alt="登录二维码" />
              <p v-else class="d">取码失败：QQ 协议端尚未就绪，可前往「日常 & 日志」查看运行日志。</p>
            </div>
            <p class="hint">约 2 分钟自动刷新；请用小号手机实况扫码，不要从相册识别。</p>
            <div class="acts"><Btn v-if="qrImg" variant="primary" @click="refreshQr">换一张新码</Btn></div>
          </template>

          <template v-else-if="STEPS[step].key === 'qq' && qqOnline">
            <p v-if="!guardOk" class="hint strong">{{ guardHint }}</p>
            <GuardBindingCard />
          </template>

          <template v-else-if="STEPS[step].action">
            <div class="acts">
              <Btn variant="primary" @click="goHash(STEPS[step].hash)">{{ STEPS[step].action }}</Btn>
              <template v-if="!STEPS[step].auto">
                <Btn v-if="!stepDone(STEPS[step].key)" @click="toggle(STEPS[step].key)">标记为已完成</Btn>
                <Btn v-else @click="toggle(STEPS[step].key)">标记为未完成</Btn>
              </template>
            </div>
          </template>
        </Card>

        <Card v-if="allDone" class="donebox">
          <p class="ok">✓ 必要步骤已就位——它正式安家了。</p>
          <p class="next" v-if="!qqOnline">下一步：前往「QQ & 语音」扫码接通 QQ 通道。</p>
          <p class="next" v-else-if="!brainReady">下一步：前往「性格 & 大脑」接入一个思考模型。</p>
          <p class="next" v-else>下一步：回到「小窝首页」观察状态，或直接去 QQ 给它发第一条消息。</p>
          <div class="acts">
            <Btn variant="primary" @click="goHash(qqOnline ? (brainReady ? '#/home' : '#/tune?tab=brain') : '#/connect?tab=qq')">现在就去</Btn>
            <Btn @click="goHash('#/abilities?tab=assistant')">进入轻办公</Btn>
          </div>
        </Card>
      </div>
    </div>
  </template>
</template>

<style scoped>
.wrap { display: grid; grid-template-columns: 290px minmax(0, 1fr); gap: var(--sp-4); }
@media (max-width: 900px) { .wrap { grid-template-columns: 1fr; } }

.stepper { display: flex; flex-direction: column; gap: 4px; padding: var(--sp-2); align-self: start; }
.stq {
  display: flex; align-items: center; gap: 12px; background: none; border: 1px solid transparent;
  padding: 10px 12px; border-radius: var(--r-s); cursor: pointer; text-align: left;
  font-family: inherit; transition: all var(--dur-1) var(--ease);
}
.stq:hover { background: var(--surface-2); }
.stq.cur { background: var(--surface-solid); border-color: var(--accent-line); box-shadow: var(--shadow-1); }
.badge-n {
  width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center;
  font-weight: 800; font-size: var(--fs-1); flex: none;
  background: var(--surface-2); color: var(--text-faint); border: 1.5px solid var(--line);
}
.badge-n.done { background: var(--ok); border-color: var(--ok); color: #fff; box-shadow: 0 0 0 4px var(--ok-soft); }
.stq.cur .badge-n.todo { border-color: var(--accent-main); color: var(--accent-deep); background: var(--surface-solid); }
.stq-body { display: flex; align-items: center; gap: var(--sp-2); flex: 1; min-width: 0; }
.stq-body b { font-size: var(--fs-2); color: var(--text); }

.dcard { padding: var(--sp-4) var(--sp-5); }
.dcard h3 { font-size: var(--fs-4); margin-bottom: var(--sp-2); }
.d { color: var(--text-dim); font-size: var(--fs-2); margin: 0 0 var(--sp-3); line-height: 1.75; }
.hint { color: var(--text-faint); font-size: var(--fs-1); margin: var(--sp-2) 0; line-height: 1.6; }
.hint.strong { color: var(--warn); font-weight: 600; font-size: var(--fs-2); }
.qr {
  max-width: 290px; margin: 0 auto var(--sp-2); text-align: center;
  border: 1.5px dashed var(--accent-main); border-radius: var(--r-l); padding: var(--sp-3);
  background: var(--grad-tint);
}
.qr img { display: block; margin: 0 auto; background: #fff; padding: var(--sp-2); border-radius: var(--r-m); }
.acts { display: flex; gap: var(--sp-2); margin-top: var(--sp-3); flex-wrap: wrap; }

.donebox {
  border-color: var(--ok-line); padding: var(--sp-4) var(--sp-5);
  background: linear-gradient(165deg, var(--ok-soft), var(--glass));
}
.ok { color: var(--ok); font-weight: 700; margin: 0; font-size: var(--fs-3); }
.next { color: var(--text-dim); font-size: var(--fs-2); margin: var(--sp-2) 0 0; }
.ebcard {
  background: var(--glass); border: 1px solid var(--glass-border); border-radius: var(--r-m);
  padding: var(--sp-4); box-shadow: var(--shadow-1);
}
.ebcard b { color: var(--bad); }
.ebcard p { color: var(--text-dim); margin: 6px 0 var(--sp-3); }
</style>
