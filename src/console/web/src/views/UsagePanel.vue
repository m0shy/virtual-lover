<script setup lang="ts">
// 用量与成本：读 AstrBot 的 provider-token 统计，单价由用户自己填，展示的是估算而不是账单。
import { computed, onMounted, ref } from 'vue'
import { fetchUsage, saveUsagePrices, type UsageData, type UsagePrices } from '../api'
import { toast } from '../toast'
import Card from '../components/Card.vue'
import Btn from '../components/Btn.vue'
import Badge from '../components/Badge.vue'
import Field from '../components/Field.vue'

defineProps<{ embedded?: boolean }>()

const data = ref<UsageData | null>(null)
const err = ref('')
const days = ref(7)
const loading = ref(false)
const saving = ref(false)
const prices = ref<UsagePrices>({ currency: 'CNY', models: {}, daily_budget: 0, monthly_budget: 0 })
const newModel = ref('')
const newPrice = ref('')

const load = async () => {
  loading.value = true
  err.value = ''
  try {
    const d = await fetchUsage(days.value)
    data.value = d
    prices.value = JSON.parse(JSON.stringify(d.prices))
  } catch (e) {
    err.value = '用量取不到：' + (e as Error).message
  }
  loading.value = false
}
const fmt = (n?: number | null) => (n === null || n === undefined ? '—' : n.toLocaleString('zh-CN'))
const money = (n?: number | null) => (n === null || n === undefined ? '—' : `${prices.value.currency} ${n.toFixed(2)}`)
const trendMax = computed(() => Math.max(1, ...(data.value?.trend || []).map(x => Number(x[1]) || 0)))
const trendBars = computed(() => (data.value?.trend || []).slice(-24).map(([ts, value]) => ({
  label: new Date(Number(ts)).toLocaleTimeString('zh-CN', { hour: '2-digit' }),
  value: Number(value) || 0,
  height: Math.max(2, Math.round((Number(value) || 0) / trendMax.value * 64)),
})))
const todayBudgetPct = computed(() => {
  const budget = Number(prices.value.daily_budget || 0)
  if (!budget || !data.value?.today.cost) return 0
  return Math.min(100, Math.round(data.value.today.cost / budget * 100))
})
const monthlyBudgetPct = computed(() => {
  const budget = Number(prices.value.monthly_budget || 0)
  if (!budget || !data.value?.range.cost) return 0
  return Math.min(100, Math.round(data.value.range.cost / budget * 100))
})
const setPrice = (model: string, value: string) => {
  const n = Number(value)
  if (!Number.isFinite(n) || n < 0) return
  prices.value.models[model] = { per_million: n }
}
const addModel = () => {
  const name = newModel.value.trim()
  const n = Number(newPrice.value)
  if (!name) { toast.bad('先填模型名'); return }
  if (!Number.isFinite(n) || n < 0) { toast.bad('单价要填不小于 0 的数字'); return }
  prices.value.models[name] = { per_million: n }
  newModel.value = ''
  newPrice.value = ''
}
const save = async () => {
  saving.value = true
  try {
    const saved = await saveUsagePrices(prices.value)
    prices.value = saved
    toast.ok('用量价格已保存')
    await load()
  } catch (e) { toast.bad('保存失败：' + (e as Error).message) }
  saving.value = false
}
onMounted(load)
</script>

<template>
  <div class="usage-panel" data-testid="usage-panel">
    <div v-if="err && !data" class="eb"><b>{{ err }}</b><Btn @click="load">重试</Btn></div>
    <template v-else>
      <div class="usage-bar">
        <div class="seg">
          <button v-for="d in [1, 7]" :key="d" :class="{ on: days === d }" @click="days = d; load()">{{ d === 1 ? '今天' : '近 7 天' }}</button>
        </div>
        <span class="r-tip">{{ loading ? '读取中…' : '数据来自 AstrBot 的模型调用统计' }}</span>
      </div>

      <div class="kpis">
        <Card class="kpi"><b>{{ fmt(data?.today.tokens) }}</b><span>今日 tokens</span></Card>
        <Card class="kpi"><b>{{ fmt(data?.today.calls) }}</b><span>今日调用</span></Card>
        <Card class="kpi"><b>{{ fmt(data?.range.tokens) }}</b><span>区间 tokens</span></Card>
        <Card class="kpi"><b>{{ money(data?.today.cost) }}</b><span>今日估算</span></Card>
      </div>

      <Card class="block">
        <div class="b-head"><h3>最近 24 个小时</h3><Badge tone="mute">估算</Badge></div>
        <div v-if="trendBars.length" class="spark">
          <div v-for="(bar, i) in trendBars" :key="i" class="spark-col" :title="bar.label + ' · ' + bar.value">
            <i :style="{ height: bar.height + 'px' }" />
            <span>{{ bar.label }}</span>
          </div>
        </div>
        <p v-else class="r-tip">这段时间还没有模型调用。</p>
        <p class="note">{{ data?.note }}</p>
      </Card>

      <Card class="block">
        <div class="b-head"><h3>预算</h3><span class="r-tip">设为 0 表示不提醒</span></div>
        <div class="budgets">
          <label class="ctl-col"><span class="lb">每日预算（{{ prices.currency }}）</span>
            <input v-model.number="prices.daily_budget" type="number" min="0" step="0.01" class="num" />
            <span class="r-tip" v-if="prices.daily_budget">今日已用 {{ todayBudgetPct }}%</span>
          </label>
          <label class="ctl-col"><span class="lb">月度预算（{{ prices.currency }}）</span>
            <input v-model.number="prices.monthly_budget" type="number" min="0" step="0.01" class="num" />
            <span class="r-tip" v-if="prices.monthly_budget">区间已用 {{ monthlyBudgetPct }}%</span>
          </label>
        </div>
        <div class="progress" v-if="prices.daily_budget"><i :style="{ width: todayBudgetPct + '%' }" /></div>
      </Card>

      <Card class="block">
        <div class="b-head"><h3>模型单价</h3><span class="r-tip">按每百万 tokens 的混合均价填写；输入/输出价格不同时取一个估算值</span></div>
        <div class="price-rows">
          <div v-for="m in data?.today_by_model || []" :key="m.provider_model" class="price-row">
            <span class="pm">{{ m.provider_model || '（未命名模型）' }}</span>
            <span class="pt">{{ fmt(m.tokens) }} tokens</span>
            <input :value="prices.models[m.provider_model]?.per_million ?? ''" type="number" min="0" step="0.01"
                   placeholder="单价" class="num sm" @change="setPrice(m.provider_model, ($event.target as HTMLInputElement).value)" />
          </div>
        </div>
        <div class="add-row">
          <Field label="补充模型" v-model="newModel" placeholder="模型名" />
          <Field label="每百万 tokens 单价" v-model="newPrice" placeholder="例如 2" />
          <Btn @click="addModel">加入</Btn>
        </div>
        <div class="acts"><Btn variant="primary" :loading="saving" @click="save">保存价格与预算</Btn></div>
        <p v-if="data?.unpriced_models?.length" class="r-tip">这些模型还没有单价：{{ data.unpriced_models.join('、') }}</p>
      </Card>
    </template>
  </div>
</template>

<style scoped>
.usage-panel { display: flex; flex-direction: column; gap: var(--sp-3); }
.usage-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.seg { display: flex; background: var(--surface-2); border-radius: 999px; padding: 3px; }
.seg button { border: 0; background: none; color: var(--text-faint); border-radius: 999px; padding: 6px 14px; font: inherit; cursor: pointer; }
.seg button.on { background: var(--surface-solid); color: var(--accent); font-weight: 700; box-shadow: var(--shadow-1); }
.kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
@media (max-width: 760px) { .kpis { grid-template-columns: repeat(2, 1fr); } }
.kpi { text-align: center; padding: 16px 10px; }
.kpi b { display: block; font-size: 24px; color: var(--text); font-variant-numeric: tabular-nums; }
.kpi span { font-size: var(--fs-0); color: var(--text-faint); }
.block { display: flex; flex-direction: column; gap: var(--sp-2); }
.b-head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.b-head h3 { margin: 0; font-size: var(--fs-2); color: var(--text); }
.spark { display: flex; align-items: flex-end; gap: 3px; height: 92px; overflow-x: auto; padding-top: 8px; }
.spark-col { min-width: 14px; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 4px; flex: 1; }
.spark-col i { display: block; width: 100%; max-width: 18px; background: var(--grad-accent); border-radius: 3px 3px 0 0; min-height: 2px; }
.spark-col span { font-size: 9px; color: var(--text-faint); white-space: nowrap; }
.note { margin: 0; font-size: var(--fs-0); color: var(--text-faint); line-height: 1.6; }
.budgets { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-3); }
@media (max-width: 760px) { .budgets { grid-template-columns: 1fr; } }
.ctl-col { display: flex; flex-direction: column; gap: 6px; }
.lb { font-size: var(--fs-1); font-weight: 600; color: var(--text-dim); }
.num { width: 100%; background: var(--surface-2); color: var(--text); border: 1px solid transparent; border-radius: var(--r-s); padding: 9px 12px; font-size: var(--fs-1); font-family: inherit; box-sizing: border-box; }
.num:focus { background: var(--surface-solid); border-color: var(--accent-line); outline: none; }
.num.sm { width: 110px; flex: none; }
.progress { height: 8px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.progress i { display: block; height: 100%; background: var(--grad-accent); }
.price-rows { display: flex; flex-direction: column; gap: 6px; }
.price-row { display: flex; align-items: center; gap: var(--sp-2); padding: 6px 8px; background: var(--surface-solid); border-radius: var(--r-s); }
.pm { flex: 1; min-width: 0; font-size: var(--fs-1); color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pt { font-size: var(--fs-0); color: var(--text-faint); flex: none; }
.add-row { display: grid; grid-template-columns: 1fr 1fr auto; gap: var(--sp-2); align-items: end; }
@media (max-width: 760px) { .add-row { grid-template-columns: 1fr; } }
.acts { display: flex; gap: var(--sp-2); }
.r-tip { margin: 0; font-size: var(--fs-0); color: var(--text-faint); line-height: 1.6; }
.eb { color: var(--bad); display: flex; align-items: center; gap: var(--sp-2); }
</style>
