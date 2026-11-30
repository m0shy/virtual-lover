import { test, expect, type Locator, type Page, type Route } from '@playwright/test'
import http from 'node:http'
import type { AddressInfo } from 'node:net'

// mock 套件：不依赖真实容器栈。所有后端接口都被 page.route 拦截，页面由 vite preview
// 从 dist 静态伺服：
//   npx playwright test --project=mock

const GUARD_OK = {
  state: 'ok', evidence: '守护中：仅与主号（尾号 0002）私聊', guard_ok: true, bound: true,
  bot_qq_tail: '0001', master_qq_tail: '0002', connected_tails: ['0001'], stale: false,
  written_at: 1700000000, written_at_text: '2023-11-14 22:13:20', astrbot_version: '4.29.1',
  aiocqhttp_version: '1.4.4', constraint_active: true,
}
const STATUS_OK = {
  ts: 1, qq: { state: 'online' }, astrbot: { state: 'up' }, brain: { state: 'ready' },
  voice: { state: 'unconfigured' }, dsh: { state: 'unconfigured' },
  guard: GUARD_OK, gate_enabled: true,
  wizard: { state: 'done', steps: {} }, version: '0.0.0',
}

const okJson = (route: Route, data: unknown) =>
  route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ status: 'ok', data }) })
const consoleOk = (route: Route, data: unknown) =>
  route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data }) })

const MOCK_ORIGIN = 'http://127.0.0.1:41731'
const TEST_TOKEN = 'synthetic-console-token'
const MODEL_BASE = 'https://api.openai.com/v1'
const UNROUTED = 'http://127.0.0.1:41731/api/console/**'

test.beforeEach(async ({ page, context }) => {
  await context.route('**/*', route => {
    const url = new URL(route.request().url())
    return url.origin === MOCK_ORIGIN && (url.pathname === '/' || url.pathname === '/favicon.svg'
      || url.pathname === '/manifest.webmanifest' || url.pathname.startsWith('/assets/'))
      ? route.continue() : route.abort('blockedbyclient')
  })
  await context.routeWebSocket('**/*', ws => ws.close())
  await page.route(UNROUTED, r =>
    r.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ status: 'error', message: 'not mocked' }) }))
  await page.route('http://127.0.0.1:41731/api/console/status', r => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(STATUS_OK) }))
})

async function confirmWithToken(page: Page, action: string) {
  const dialog = page.getByRole('alertdialog')
  const submit = dialog.getByRole('button', { name: action, exact: true })
  await expect(submit).toBeDisabled()
  await dialog.getByLabel('当前控制台口令').fill(TEST_TOKEN)
  await submit.click()
}

async function sendTrial(page: Page, text: string) {
  const input = page.locator('.lab-in input')
  await input.fill(text)
  await input.press('Enter')
  const confirm = page.getByRole('alertdialog')
  await expect(confirm).toContainText('交给当前模型')
  await confirm.getByRole('button', { name: '发送试聊', exact: true }).click()
  await expect(confirm).toHaveCount(0)
}

test('试聊调试台：发消息收到伴生体回复（SSE）', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route =>
    route.fulfill({
      status: 200, headers: { 'Content-Type': 'text/event-stream' },
      body: ['data: {"type":"plain","data":"水流平稳，我听见了"}', '', 'data: {"type":"end","data":""}', '', ''].join('\n'),
    }))
  await page.goto('/#/tune')
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await page.getByText('试聊调试台').first().click()
  await page.waitForTimeout(800)
  await sendTrial(page, '你在吗')
  await expect(page.locator('.lab .lb.her').last()).toContainText('水流平稳，我听见了', { timeout: 8_000 })
})

test('对话抽屉删除：确认后联动列表', async ({ page }) => {
  const conv = { cid: 'c-del', user_id: 'test-user', title: '要删的对话', platform_id: 'webchat', history: '[{"role":"user","content":"hi"},{"role":"assistant","content":"yo"}]' }
  let deletion: unknown = null
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations**', route =>
    okJson(route, { conversations: deletion ? [] : [conv], total: deletion ? 0 : 1 }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations/c-del?user_id=test-user', route => {
    if (route.request().method() !== 'DELETE') return route.fallback()
    deletion = route.request().postDataJSON()
    return okJson(route, {})
  })
  await page.goto('/#/chats')
  await expect(page.getByText('要删的对话')).toBeVisible({ timeout: 10_000 })
  await page.getByText('要删的对话').click()
  await expect(page.locator('.panel')).toBeVisible({ timeout: 5_000 })
  await page.locator('.panel .del').click()
  expect(deletion).toBeNull()
  await confirmWithToken(page, '删除')
  await expect.poll(() => deletion).toEqual({ current_token: TEST_TOKEN })
  await expect(page.getByText('要删的对话', { exact: true })).toHaveCount(0)
})

test('接入新大脑：空字段不写入，确认后按顺序创建且模型默认停用', async ({ page }) => {
  const calls: Array<{ kind: string; body: Record<string, unknown> }> = []
  await page.route('http://127.0.0.1:41731/api/console/astrbot/provider-sources', route => {
    if (route.request().method() === 'POST') calls.push({ kind: 'source', body: route.request().postDataJSON() })
    return okJson(route, { provider_sources: [] })
  })
  await page.route('http://127.0.0.1:41731/api/console/astrbot/providers', route => {
    if (route.request().method() === 'POST') calls.push({ kind: 'model', body: route.request().postDataJSON() })
    return okJson(route, { providers: [] })
  })
  await page.route('http://127.0.0.1:41731/api/console/astrbot/stats**', route => route.fulfill({ status: 200, body: '{"data":{}}' }))
  await page.goto('/#/tune')
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await page.getByText('接入新大脑').first().click()
  await page.getByRole('button', { name: '接入', exact: true }).click()
  await expect(page.locator('.toast.bad')).toContainText('填写名字')
  expect(calls).toEqual([])
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('起个名字（如 my-brain）').fill('test-brain')
  await dialog.getByLabel('API Key').fill('synthetic-model-key')
  await dialog.getByLabel('模型名').fill('synthetic-chat')
  await dialog.getByRole('button', { name: '接入', exact: true }).click()
  await expect(page.getByRole('alertdialog')).toContainText('模型默认停用')
  expect(calls).toEqual([])
  await confirmWithToken(page, '保存连接')
  await expect.poll(() => calls.map(c => c.kind)).toEqual(['source', 'model'])
  expect(calls[1].body).toMatchObject({ enable: false, provider_source_id: 'test-brain_source', current_token: TEST_TOKEN })
})

test('三形态观察窗：掉线=潜水离线灰度', async ({ page }) => {
  await page.unroute('http://127.0.0.1:41731/api/console/status')
  await page.route('http://127.0.0.1:41731/api/console/status', route =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ...STATUS_OK, qq: { state: 'offline' } }),
    }))
  await page.goto('/')
  await page.waitForTimeout(1200)
  await expect(page.locator('.ava-wrap.away')).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('潜水离线', { exact: false }).first()).toBeVisible()
})

const tool = (name: string, origin: 'builtin' | 'plugin', extra: Record<string, unknown> = {}) =>
  ({ name, origin, active: true, readonly: origin === 'builtin', ...extra })
const deadBuiltinSearch = tool('web_search_tavily', 'builtin',
  { builtin_config_statuses: [{ conf_id: 'default', enabled: false, matched_conditions: [], failed_conditions: [] }] })

test('能力卡：看时事如实反映有没有生效中的网页搜索，点进去直达技能带来', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/stats/**', route => route.fulfill({ status: 200, body: '{"data":{}}' }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r => okJson(r, [deadBuiltinSearch]))
  await page.goto('/')
  const card = page.locator('.abil', { hasText: '看时事' })
  await expect(card).toBeVisible({ timeout: 15_000 })
  await expect(card).toHaveClass(/\bwarn\b/)
  await expect(card).toContainText('未启用')
  await card.click()
  await expect(page).toHaveURL(/#\/abilities\?tab=caps&sub=plugin$/)
  await expect(page.getByRole('tab', { name: /^技能带来/ })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByText('天生本领', { exact: false }).first()).toBeVisible({ timeout: 5_000 })

  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r => okJson(r, [deadBuiltinSearch, tool('anysearch_search', 'plugin')]))
  await page.goto('/')
  await expect(card).toHaveClass(/\bok\b/, { timeout: 15_000 })
  await expect(card).toContainText('已启用')

  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r => okJson(r, [deadBuiltinSearch, tool('anysearch_search', 'plugin', { active: false })]))
  await page.goto('/')
  await expect(card).toHaveClass(/\bwarn\b/, { timeout: 15_000 })
})

test('日常习惯页没有「能看新闻时事」开关', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/config-profiles/default', route =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ data: { config: { provider_settings: {}, platform_settings: {} } } }),
    }))
  await page.goto('/#/settings')
  await expect(page.getByText('表达节奏').first()).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('能看新闻时事')).toHaveCount(0)
})

test('本领与插件：只读清单不提供技能启停', async ({ page }) => {
  const patched: string[] = []
  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools/*/enabled', route => {
    patched.push(route.request().url().split('/astrbot/')[1] + ' ' + route.request().postData())
    route.fulfill({ status: 200, body: '{"status":"ok","data":{}}' })
  })
  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r => okJson(r, [
    tool('future_task', 'builtin', { builtin_config_statuses: [{ conf_id: 'default', enabled: true }] }),
    tool('send_message_to_user', 'builtin'),
    deadBuiltinSearch,
    tool('astrbot_execute_shell', 'builtin', { builtin_config_statuses: [{ conf_id: 'default', enabled: false }] }),
    tool('memory_companion_recall', 'plugin'),
    tool('anysearch_search', 'plugin'),
    tool('dsh_research', 'plugin', { active: false }),
  ]))
  await page.goto('/#/tools')
  await expect(page.getByRole('tab', { name: '天生本领' })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('tab', { name: '技能带来' })).toBeVisible()
  await expect(page.getByText('定闹钟', { exact: true })).toBeVisible()
  await expect(page.getByText('主动发声', { exact: true })).toBeVisible()
  await expect(page.getByText('只读', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: /^(启用|停用)$/ })).toHaveCount(0)
  await page.getByRole('tab', { name: '技能带来' }).click()
  await expect(page.getByText('想起往事', { exact: true })).toBeVisible()
  await expect(page.getByText('网页搜索', { exact: true })).toBeVisible()
  await expect(page.getByText('查资料', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: /^(启用|停用)$/ })).toHaveCount(0)
  expect(patched).toEqual([])
})

test('对话预览不泄漏系统注入标记', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations?*', route =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({
        data: {
          conversations: [{
            cid: 'c1', title: 't', platform_id: 'webchat',
            history: '[{"role":"user","content":"<system_reminder>Current datetime: 2026</system_reminder>你好"}]',
          }], total: 1,
        },
      }),
    }))
  await page.goto('/#/chats')
  await page.waitForTimeout(1000)
  const body = await page.locator('body').innerText()
  expect(body).not.toContain('system_reminder')
})

test('弹层键盘可达：抽屉 Esc 关闭', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations**', route =>
    route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ data: { conversations: [{ cid: 'c1', title: '键盘可达性测试', platform_id: 'webchat', history: '[]' }], total: 1 } }),
    }))
  await page.goto('/#/chats')
  await page.getByText('键盘可达性测试').first().click()
  await expect(page.locator('.panel')).toBeVisible({ timeout: 5_000 })
  await page.keyboard.press('Escape')
  await expect(page.locator('.panel')).toHaveCount(0, { timeout: 3_000 })
})

test('性格与大脑：性格与大脑列表渲染正常，且过滤掉语音提供方', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/personas', r => okJson(r, [
    { persona_id: 'default', system_prompt: 'Synthetic persona fixture', begin_dialogs: [] },
  ]))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/providers', r => okJson(r, {
    providers: [
      { id: 'my-brain', provider: 'openai', type: 'openai_chat_completion', enable: true, model: 'example-chat', provider_source_id: 'my-brain_source', key: ['****'] },
      { id: 'my-voice', type: 'gsv_tts_selfhost', enable: true, api_base: 'http://voice.example.invalid' },
    ],
  }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/provider-sources', r => okJson(r, {
    provider_sources: [{ id: 'my-brain_source', provider: 'openai', type: 'openai_chat_completion', api_base: 'https://api.example.com/v1', key: ['****'] }],
  }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/stats**', r => r.fulfill({ status: 200, body: '{"data":{}}' }))
  await page.goto('/#/tune')
  await expect(page.getByText('出厂性格', { exact: false }).first()).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await expect(page.getByText('example-chat', { exact: false }).first()).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('密钥 已配置').first()).toBeVisible()
  await expect(page.getByText('my-voice')).toHaveCount(0)       // 语音提供方归口到「语音系统」，不混在大脑页
})

test('对话档案：点开一行看到逐条消息，Esc 关闭', async ({ page }) => {
  const conv = {
    cid: 'c1', title: '周末去哪吃', platform_id: 'webchat', created_at: 1700000000,
    history: '[{"role":"user","content":"周末去哪吃"},{"role":"assistant","content":"听说新开了家面馆，去试试？"}]',
  }
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations?*', r => okJson(r, { conversations: [conv], total: 1 }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations/c1', r => okJson(r, conv))
  await page.goto('/#/chats')
  await page.getByText('周末去哪吃').first().click()
  const drawer = page.locator('.panel')
  await expect(drawer).toBeVisible({ timeout: 5_000 })
  await expect(drawer).toContainText('面馆')
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0, { timeout: 3_000 })
})

test('运行日志：实时流（SSE）里的日志帧被正确显示', async ({ page }) => {
  const NL = '\n'
  const frame = (n: number, level: string, data: string) =>
    `id: ${n}${NL}data: ${JSON.stringify({ type: 'log', level, time: 1700000000 + n, data })}${NL}${NL}`
  await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/history*', r => okJson(r, { logs: [] }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/live', r => r.fulfill({
    status: 200, headers: { 'Content-Type': 'text/event-stream' },
    body: frame(1, 'INFO', '来自实时流的第一条') + `event: ping${NL}data: {}${NL}${NL}` + frame(2, 'INFO', '来自实时流的第二条'),
  }))
  await page.goto('/#/logs')
  await expect(page.getByText('来自实时流的第一条')).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('来自实时流的第二条')).toBeVisible()
  await expect(page.locator('.log .line')).toHaveCount(2)
})

// ---------------------------------------------------------------- 新增：语音系统可视化配置
// ---------------------------------------------------------------- QQ 安全守卫：状态、告警、绑定、默认关着的技能
const serveStatus = async (page: Page, patch: Record<string, unknown>) => {
  await page.unroute('http://127.0.0.1:41731/api/console/status')
  await page.route('http://127.0.0.1:41731/api/console/status', r => r.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ ...STATUS_OK, ...patch }),
  }))
}
const ONLINE_WITH_UIN = { state: 'online', uin: '123456789' }
const qqUp = (page: Page) => page.route('http://127.0.0.1:41731/api/console/napcat/QQLogin/CheckLoginStatus', r =>
  r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { isLogin: true, loginPhase: 'online' } }) }))

test('首页：守卫失效排最前面，是没有按钮的红色警示条', async ({ page }) => {
  await serveStatus(page, { guard: { ...GUARD_OK, state: 'danger', guard_ok: false, evidence: '第一道 QQ 安全守卫未生效，请重新运行 安装.bat 修复' } })
  await page.goto('/')
  const bar = page.locator('.next-act')
  await expect(bar).toBeVisible({ timeout: 15_000 })
  await expect(bar).toHaveClass(/\bdanger\b/)
  await expect(bar).toHaveAttribute('role', 'alert')
  await expect(bar).toContainText('QQ 安全守卫未生效，请重新运行 安装.bat 修复')
  await expect(bar.getByRole('button')).toHaveCount(0)
})

test('首页：在线但没绑定主号——提示并一键去绑定；口令没开时给温和提醒', async ({ page }) => {
  await serveStatus(page, {
    guard: { ...GUARD_OK, state: 'unbound', bound: false, bot_qq_tail: '', master_qq_tail: '', connected_tails: [] },
    gate_enabled: false,
  })
  await page.goto('/')
  const bar = page.locator('.next-act')
  await expect(bar).toContainText('还没绑定你的主号——绑定前它不会回复任何消息', { timeout: 15_000 })
  await expect(bar).not.toHaveClass(/\bdanger\b/)
  await expect(page.getByText('控制台当前未设访问口令', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: '去绑定主号' }).click()
  await expect(page).toHaveURL(/#\/connect\?tab=qq$/)
})

test('首页：小号不匹配——照实显示原因，按钮去修正绑定', async ({ page }) => {
  await serveStatus(page, {
    guard: { ...GUARD_OK, state: 'mismatch', connected_tails: ['0009'], evidence: '小号不匹配：绑定尾号 0001，实际登录尾号 0009' },
  })
  await page.goto('/')
  const bar = page.locator('.next-act')
  await expect(bar).toContainText('小号不匹配：绑定尾号 0001，实际登录尾号 0009', { timeout: 15_000 })
  await page.getByRole('button', { name: '去修正绑定' }).click()
  await expect(page).toHaveURL(/#\/connect\?tab=qq$/)
})

test('首页：守卫正常时不弹守卫提示，也不弹口令提醒', async ({ page }) => {
  await page.goto('/')
  await page.waitForTimeout(1200)
  await expect(page.locator('.next-act')).toHaveCount(0)
  await expect(page.getByText('控制台当前未设访问口令', { exact: false })).toHaveCount(0)
})

test('联机与声音：专属绑定不回填完整号码，两个号码经确认后才保存', async ({ page }) => {
  let saved: unknown = null
  let guardNow: Record<string, unknown> = {
    ...GUARD_OK, state: 'unbound', bound: false, bot_qq_tail: '', master_qq_tail: '',
    connected_tails: [], evidence: '尚未绑定小号和主号——目前不会回复任何 QQ 消息',
  }
  await page.unroute('http://127.0.0.1:41731/api/console/status')
  await page.route('http://127.0.0.1:41731/api/console/status', r => r.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ ...STATUS_OK, qq: ONLINE_WITH_UIN, guard: guardNow }),
  }))
  await qqUp(page)
  await page.route('http://127.0.0.1:41731/api/console/guard/binding', route => {
    if (route.request().method() !== 'PUT') { route.fulfill({ status: 405 }); return }
    saved = route.request().postDataJSON()
    guardNow = { ...GUARD_OK, bot_qq_tail: '6789', master_qq_tail: '4321', connected_tails: ['6789'], evidence: '守护中：仅与主号（尾号 4321）私聊' }
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { bot_qq_tail: '6789', master_qq_tail: '4321' } }) })
  })
  await page.route('http://127.0.0.1:41731/api/console/guard', r => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(guardNow) }))
  await page.goto('/#/qq')
  const card = page.getByTestId('guard-binding')
  await expect(card).toBeVisible({ timeout: 15_000 })
  await expect(card).toContainText('专属主号绑定（安全守卫）')
  await expect(card).toContainText('尚未绑定小号和主号')
  await expect(card.getByText('未绑定', { exact: true })).toBeVisible()
  const bot = card.getByLabel('生态舱登录的 QQ 号（小号）')
  const master = card.getByLabel('你的 QQ 号（主号）')
  await expect(bot).toHaveValue('')
  await expect(master).toHaveValue('')
  await expect(card.getByRole('button', { name: '保存并立即生效' })).toBeDisabled()

  await bot.fill('123456789')
  await master.fill('12')
  await card.getByRole('button', { name: '保存并立即生效' }).click()
  await expect(page.locator('.toast.bad')).toContainText('5 到 11 位数字')
  await master.fill('123456789')
  await card.getByRole('button', { name: '保存并立即生效' }).click()
  await expect(page.locator('.toast.bad').last()).toContainText('不能是同一个 QQ 号')
  expect(saved).toBeNull()

  await master.fill('987654321')
  await card.getByRole('button', { name: '保存并立即生效' }).click()
  await expect(page.getByRole('alertdialog')).toContainText('尾号 6789')
  expect(saved).toBeNull()
  await confirmWithToken(page, '确认绑定')
  await expect.poll(() => saved).toEqual({ bot_qq: '123456789', master_qq: '987654321', current_token: TEST_TOKEN })
  await expect(page.locator('.toast.ok')).toContainText('绑定已保存，立即生效')
  await expect(bot).toHaveValue('')
  await expect(master).toHaveValue('')
  await expect(card).toContainText('守护中', { timeout: 8_000 })
  await expect(card.getByText('守护中：仅与主号（尾号 4321）私聊')).toBeVisible()
})

test('联机与声音：保存失败时把服务端的原因说出来，不假装成功', async ({ page }) => {
  await serveStatus(page, { qq: ONLINE_WITH_UIN })
  await qqUp(page)
  await page.route('http://127.0.0.1:41731/api/console/guard/binding', route => route.fulfill({
    status: 502, contentType: 'application/json',
    body: JSON.stringify({ code: -1, message: '控制台登录不上 AstrBot 面板：管家可能还没起来' }),
  }))
  await page.goto('/#/qq')
  const card = page.getByTestId('guard-binding')
  await card.getByLabel('生态舱登录的 QQ 号（小号）').fill('123456789')
  await card.getByLabel('你的 QQ 号（主号）').fill('987654321')
  await card.getByRole('button', { name: '保存并立即生效' }).click()
  await confirmWithToken(page, '确认绑定')
  await expect(page.locator('.toast.bad')).toContainText('管家可能还没起来', { timeout: 8_000 })
})

test('安家向导：在线但没绑定主号——第②步不点亮，直接摆出绑定卡片', async ({ page }) => {
  await serveStatus(page, {
    qq: ONLINE_WITH_UIN,
    guard: { ...GUARD_OK, state: 'unbound', bound: false, bot_qq_tail: '', master_qq_tail: '', connected_tails: [] },
  })
  await page.goto('/#/wizard')
  await expect(page.getByText('账号已在线，但还没绑定你的主号', { exact: false })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByTestId('guard-binding')).toBeVisible()
  await expect(page.getByTestId('guard-binding').getByLabel('生态舱登录的 QQ 号（小号）')).toHaveValue('')
  await expect(page.getByText('✓ 必要步骤已就位', { exact: false })).toHaveCount(0)
})

test('安家向导：在线但守卫失效——第②步不点亮，摆出守卫卡片并说明原因', async ({ page }) => {
  await serveStatus(page, {
    qq: ONLINE_WITH_UIN,
    guard: { ...GUARD_OK, state: 'danger', guard_ok: false, evidence: '第一道 QQ 安全守卫未生效，请重新运行 安装.bat 修复' },
  })
  await page.goto('/#/wizard')
  const qqStep = page.locator('.stq', { hasText: 'QQ 联机' })
  await expect(page.getByTestId('guard-binding')).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('.dcard .hint.strong')).toContainText('第一道 QQ 安全守卫未生效，请重新运行 安装.bat 修复')
  await expect(qqStep.getByText('已完成')).toHaveCount(0)
  await expect(qqStep.locator('.badge-n')).toHaveText('2')
  await expect(page.getByText('✓ 必要步骤已就位', { exact: false })).toHaveCount(0)
})

test('安家向导：在线且已绑定——第②步点亮', async ({ page }) => {
  await serveStatus(page, { qq: ONLINE_WITH_UIN })
  await page.goto('/#/wizard')
  await page.waitForTimeout(1200)
  await expect(page.getByText('账号已在线，但还没绑定你的主号', { exact: false })).toHaveCount(0)
  await expect(page.locator('.dcard .hint.strong')).toHaveCount(0)
  const qqStep = page.locator('.stq', { hasText: 'QQ 联机' })
  await expect(qqStep.getByText('已完成')).toBeVisible()
})

test('安家向导：大脑、QQ、性格三步做完就显示「正式安家」——语音和电脑助手可选不挡路', async ({ page }) => {
  await serveStatus(page, { qq: ONLINE_WITH_UIN, wizard: { state: 'done', steps: { brain: true, qq: true } } })
  await page.goto('/#/wizard')
  await expect(page.locator('.stq', { hasText: 'QQ 联机' }).getByText('已完成')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('正式安家', { exact: false })).toHaveCount(0)

  await serveStatus(page, { qq: ONLINE_WITH_UIN, wizard: { state: 'done', steps: { brain: true, qq: true, resident: true } } })
  await page.goto('/#/wizard')
  await expect(page.getByText('✓ 必要步骤已就位——它正式安家了。')).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('.stq', { hasText: '语音开声' }).getByText('已完成')).toHaveCount(0)
  await expect(page.locator('.stq', { hasText: '电脑助手' }).getByText('已完成')).toHaveCount(0)
  await expect(page.locator('.stq', { hasText: '性格落户' }).getByText('已完成')).toBeVisible()
})

test('本领与插件：取不到插件清单时能力清单照常显示，不报错', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/plugins', r => r.fulfill({ status: 502, body: '{"status":"error","message":"x"}' }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r => okJson(r, [
    tool('dsh_research', 'plugin', { origin_name: 'vl_dsh', active: false }),
    tool('memory_companion_recall', 'plugin'),
  ]))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/mcp/servers', r => okJson(r, []))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/skills', r => okJson(r, []))
  await page.goto('/#/tools')
  await page.getByRole('tab', { name: '技能带来' }).click()
  await expect(page.getByText('查资料', { exact: true })).toBeVisible({ timeout: 10_000 })
  await expect(page.getByTestId('default-off-skills')).toHaveCount(0)
})

// ---------------------------------------------------------------- Batch C：按需分包
const SCRIPT_CHUNKS = (page: Page) => {
  const paths: string[] = []
  page.on('request', r => { if (r.resourceType() === 'script') paths.push(new URL(r.url()).pathname) })
  return paths
}

test('首屏：只下载首页用得到的两个脚本，别的分包等切过去或点开了才取', async ({ page }) => {
  const scripts = SCRIPT_CHUNKS(page)
  await page.goto('/')
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible({ timeout: 15_000 })
  await page.waitForTimeout(300)
  // 首屏只有入口脚本和它预载的公共包（框架运行时）。语音、插件市场、性格、诊断、二维码库一个都不该出现。
  expect(scripts.length, scripts.join('\n')).toBe(2)
  expect(scripts[0]).toMatch(/\/assets\/index-[\w-]+\.js$/)
  for (const chunk of ['Voice', 'Plugins', 'Tune', 'Settings', 'Tools', 'Vault', 'Chats', 'Logs', 'Wizard', 'Diagnose', 'browser']) {
    expect(scripts.some(p => p.includes(`/assets/${chunk}-`)), `${chunk} 分包不该在首屏下载`).toBe(false)
  }
  // 诊断与日志折叠着：点开了才取它
  await page.route('http://127.0.0.1:41731/api/console/diagnose', r => okJson(r, { ts: 1, probes: {}, gate_enabled: true, logs: {} }))
  await page.locator('.diag summary').click()
  await expect(page.locator('.diag .re')).toHaveCount(1, { timeout: 10_000 })     // 诊断面板里的「重新诊断」按钮
  expect(scripts.some(p => p.includes('/assets/Diagnose-'))).toBe(true)
  // 语音退役提示仍按需加载，不应访问旧语音控制端点。
  await page.getByRole('button', { name: 'QQ & 语音' }).click()
  await page.getByRole('tab', { name: '语音状态' }).click()
  await expect(page.getByText('语音已停用')).toBeVisible({ timeout: 10_000 })
  expect(scripts.some(p => p.includes('/assets/Voice-'))).toBe(true)
})

test('二维码：绘制库只在真要扫码时才下载，已经在线就不下载', async ({ page }) => {
  const scripts = SCRIPT_CHUNKS(page)
  await qqUp(page)                                                  // 已在线
  await page.goto('/#/qq')
  await expect(page.getByText('QQ 登录')).toBeVisible({ timeout: 15_000 })
  await page.waitForTimeout(300)
  expect(scripts.some(p => p.includes('/assets/browser-'))).toBe(false)

  const scripts2 = SCRIPT_CHUNKS(page)
  await page.unroute('http://127.0.0.1:41731/api/console/napcat/QQLogin/CheckLoginStatus')
  await page.route('http://127.0.0.1:41731/api/console/napcat/QQLogin/CheckLoginStatus', r =>
    r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { isLogin: false, loginPhase: 'waiting_qrcode' } }) }))
  await page.route('http://127.0.0.1:41731/api/console/qq/qrcode', r => okJson(r, { url: 'https://example.test/qr' }))
  await page.reload()
  await expect(page.locator('img[alt="登录二维码"]')).toHaveAttribute('src', /^data:image\/png;base64,/, { timeout: 15_000 })
  expect(scripts2.some(p => p.includes('/assets/browser-'))).toBe(true)
})

// ---------------------------------------------------------------- Batch C：上锁（401）与轮询
test('上锁：接口回 401 时说清楚并回到登录页；只自动重载一次，不来回刷', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r =>
    r.fulfill({ status: 401, contentType: 'application/json', headers: { 'X-VL-Gate': 'locked' },
      body: JSON.stringify({ status: 'error', message: '控制台已上锁' }) }))
  let loads = 0
  page.on('load', () => { loads++ })
  await page.goto('/')
  await expect(page.locator('.toast.bad')).toContainText('控制台已上锁——正在回到登录页', { timeout: 10_000 })
  await expect.poll(() => loads, { timeout: 10_000 }).toBe(2)                 // 约两秒后重新加载（回到登录页）
  // 重载之后还是 401（比如文档来自缓存）：说清楚，但不再自动重载
  await expect(page.locator('.toast.bad')).toContainText('控制台仍是上锁状态', { timeout: 10_000 })
  await page.waitForTimeout(2500)
  expect(loads).toBe(2)
})

test('普通 401 不被误认为门锁失效，也不触发重载', async ({ page }) => {
  await page.clock.install()
  await page.route(`${MOCK_ORIGIN}/api/console/astrbot/tools`, r =>
    r.fulfill({ status: 401, contentType: 'application/json', body: '{"message":"上游授权失败"}' }))
  await page.route(`${MOCK_ORIGIN}/api/console/astrbot/skills`, r => okJson(r, []))
  let loads = 0
  page.on('load', () => { loads++ })
  const reply = page.waitForResponse(r => r.url().endsWith('/astrbot/tools') && r.status() === 401)
  await page.goto('/#/tools')
  await reply
  await expect(page.getByRole('alert')).toContainText('工具列表暂不可读')
  await page.clock.runFor(3_000)
  expect(loads).toBe(1)
  await expect(page.locator('.toast.bad', { hasText: '控制台已上锁' })).toHaveCount(0)
  expect(await page.evaluate(() => sessionStorage.getItem('vl-lock-reloaded'))).toBeNull()
})

test('工作区分包持续取不到：同一页签和构建只自动重载一次，之后显示手动入口', async ({ page }) => {
  let documents = 0, failed = 0
  page.on('request', r => { if (r.isNavigationRequest()) documents++ })
  await page.route(`${MOCK_ORIGIN}/assets/Chats-*.js`, r => {
    failed++
    return r.fulfill({ status: 404, body: 'missing' })
  })
  await page.goto('/#/chats')
  await expect(page.getByRole('button', { name: '重新载入' })).toBeVisible()
  await expect.poll(() => page.evaluate(() =>
    sessionStorage.getItem(`vl-chunk-reload:${document.querySelector('script[type=module][src]')?.getAttribute('src')}`),
  )).toBe('1')
  expect(failed).toBeGreaterThanOrEqual(2) // modulepreload and import may both request the chunk
  expect(documents).toBe(2)
})

test('轮询：正常 8 秒一拍；页面隐藏时暂停，回到前台立即补一次；失败后退避到 16 秒、30 秒', async ({ page }) => {
  await page.clock.install()
  await page.unroute('http://127.0.0.1:41731/api/console/status')
  let calls = 0
  let failing = false
  await page.route('http://127.0.0.1:41731/api/console/status', r => {
    calls++
    return failing
      ? r.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"boom"}' })
      : r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(STATUS_OK) })
  })
  const settle = async (want: number) => {                  // 等这一次请求回来、下一拍的定时器排好
    await expect.poll(() => calls, { timeout: 5_000 }).toBe(want)
    await page.waitForTimeout(150)
  }
  const visibility = (hidden: boolean) => page.evaluate(h => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => h })
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (h ? 'hidden' : 'visible') })
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)

  await page.goto('/')
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible({ timeout: 15_000 })
  await settle(1)
  // 这个假时钟会跟着真实时间走，等请求返回的那零点几秒也算在里面：所以「还没到点」只敢少拨几秒，
  // 「该到点了」多拨几秒，两边各留出几秒余量
  await page.clock.fastForward(4_000)
  await page.waitForTimeout(150)
  expect(calls).toBe(1)                                     // 还没到点：不发
  await page.clock.fastForward(6_000)
  await settle(2)                                           // 8 秒到点

  await visibility(true)
  await page.clock.fastForward(60_000)
  await page.waitForTimeout(150)
  expect(calls).toBe(2)                                     // 页面看不见：一分钟内一次都不发
  await visibility(false)
  await settle(3)                                           // 一回来立刻补一次

  failing = true
  await page.clock.fastForward(5_000)
  await page.waitForTimeout(150)
  expect(calls).toBe(3)                                     // 回来后的这一拍也是 8 秒
  await page.clock.fastForward(5_000)
  await settle(4)                                           // 这一次失败
  await expect(page.locator('.stale-note')).toContainText('状态刷新失败')
  await page.clock.fastForward(12_000)
  await page.waitForTimeout(150)
  expect(calls).toBe(4)                                     // 退避：下一次在 16 秒之后
  await page.clock.fastForward(6_000)
  await settle(5)
  await page.clock.fastForward(25_000)
  await page.waitForTimeout(150)
  expect(calls).toBe(5)                                     // 再退一步：30 秒
  await page.clock.fastForward(8_000)
  await settle(6)
  failing = false
  await page.clock.fastForward(38_000)
  await settle(7)                                           // 成功一次
  await page.clock.fastForward(4_000)
  await page.waitForTimeout(150)
  expect(calls).toBe(7)
  await page.clock.fastForward(6_000)
  await settle(8)                                           // 恢复成 8 秒一拍
  await expect(page.locator('.stale-note')).toHaveCount(0)
})

test('主动刷新：带 X-VL-Fresh 请求头绕过后端短缓存，URL 不变', async ({ page }) => {
  const seen: Array<{ url: string; fresh: string | undefined }> = []
  await page.unroute('http://127.0.0.1:41731/api/console/status')
  await page.route('http://127.0.0.1:41731/api/console/status', r => {
    seen.push({ url: r.request().url(), fresh: r.request().headers()['x-vl-fresh'] })
    return r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(STATUS_OK) })
  })
  await page.route('http://127.0.0.1:41731/api/console/gate/token', r => consoleOk(r, { enabled: true }))
  await page.goto('/#/system?tab=info')
  await expect(page.getByTestId('gate-token-card')).toBeVisible({ timeout: 15_000 })
  expect(seen.length).toBeGreaterThan(0)
  expect(seen.every(s => s.fresh === undefined)).toBe(true)            // 轮询不带这个头
  await page.getByLabel('新控制台口令').fill('synthetic-rotated-token')
  await page.getByRole('button', { name: '保存新口令' }).click()         // 保存口令后会主动刷新一次
  await confirmWithToken(page, '更换口令')
  await expect.poll(() => seen.filter(s => s.fresh === '1').length).toBe(1)
  expect(seen.every(s => s.url.endsWith('/api/console/status'))).toBe(true)   // 没有改成 ?fresh=1
})

// ---------------------------------------------------------------- Batch C：弹层的滚动锁与焦点
test('弹层：打开时锁住页面滚动并把焦点移进去；嵌套的确认框关掉后焦点回到抽屉，抽屉关掉后回到原来的位置', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations**', r =>
    okJson(r, { conversations: [{ cid: 'c1', user_id: 'test-user', title: '键盘可达性测试', platform_id: 'webchat', history: '[{"role":"user","content":"你好"},{"role":"assistant","content":"嗨"}]' }], total: 1 }))
  await page.goto('/#/chats')
  const row = page.getByText('键盘可达性测试').first()
  await row.click()
  const drawer = page.locator('.panel')
  await expect(drawer).toBeVisible({ timeout: 5_000 })
  const overflow = () => page.evaluate(() => getComputedStyle(document.documentElement).overflowY)
  const focused = (locator: Locator) => locator.evaluate(el => document.activeElement === el)
  expect(await overflow()).toBe('hidden')                        // 页面不能滚
  expect(await drawer.evaluate(el => el.contains(document.activeElement))).toBe(true)   // 焦点在抽屉里

  await drawer.locator('.del').click()                           // 抽屉上再弹一个确认框（嵌套）
  const confirmBox = page.getByRole('alertdialog')
  await expect(confirmBox).toBeVisible()
  expect(await confirmBox.evaluate(el => el.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Escape')                           // Esc 只关最上层的
  await expect(confirmBox).toHaveCount(0)
  expect(await overflow()).toBe('hidden')                       // 抽屉还开着：页面仍然不能滚
  expect(await focused(drawer.locator('.del'))).toBe(true)      // 焦点交还给抽屉里刚才的位置
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  expect(await overflow()).not.toBe('hidden')                   // 最后一个弹层关了：解锁
  expect(await focused(page.locator('.row').first())).toBe(true)        // 回到打开它的那一行（卡片本身可聚焦，标题不行）
})

test('弹层：对话框里 Tab 键循环，焦点不会跑到被遮住的页面上', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/personas', r => okJson(r, []))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/providers', r => okJson(r, { providers: [] }))
  await page.goto('/#/tune?tab=brain')
  await page.getByText('接入新大脑').first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  const inside = () => dialog.evaluate(el => el.contains(document.activeElement))
  expect(await inside()).toBe(true)
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press('Tab')
    expect(await inside(), `第 ${i + 1} 次 Tab 之后焦点应该还在对话框里`).toBe(true)
  }
  await page.keyboard.press('Shift+Tab')
  expect(await inside()).toBe(true)
})

// ---------------------------------------------------------------- Batch C：对话档案搜索、扩展市场
test('对话档案：搜索不分大小写、也搜消息内容；搜不到有空态和清空按钮；搜索时不显示分页器', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/conversations?*', r => okJson(r, {
    conversations: [
      { cid: 'c1', title: 'Recipe ideas', platform_id: 'webchat', history: '[{"role":"user","content":"周末去哪吃"}]' },
      { cid: 'c2', title: '另一场', platform_id: 'aiocqhttp', user_id: '20002', history: '[{"role":"user","content":"今天天气不错"}]' },
    ],
    total: 30,
  }))
  await page.goto('/#/chats')
  await expect(page.getByText('Recipe ideas')).toBeVisible({ timeout: 10_000 })
  await expect(page.locator('.pager')).toBeVisible()            // 不搜索时有 30 场：分页器在
  const rows = page.locator('.row')
  await page.locator('.kw input').fill('recipe')                // 不分大小写
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('Recipe ideas')
  await expect(page.locator('.pager')).toHaveCount(0)           // 搜索时没有翻页这回事
  await page.locator('.kw input').fill('周末')                  // 这几个字只出现在消息内容里
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('Recipe ideas')
  await page.locator('.kw input').fill('完全不相关的词')
  await expect(rows).toHaveCount(0)
  await expect(page.getByText('没有找到这场对话')).toBeVisible()
  await expect(page.locator('.pager')).toHaveCount(0)
  await page.getByRole('button', { name: '清空搜索' }).first().click()
  await expect(page.locator('.kw input')).toHaveValue('')
  await expect(rows).toHaveCount(2)
  await expect(page.locator('.pager')).toBeVisible()
})

// 手机宽度：页面打开之前视口就是窄的，不是先宽后窄缩出来的
test.describe('手机宽度直接打开', () => {
  test.use({ viewport: { width: 390, height: 800 } })

  test('迷你伴生体住在导航条里，来回改宽度也不丢', async ({ page }) => {
    await page.goto('/')
    // 手机上顶栏整个不显示：丸子必须真被搬进导航条才看得见，而且全站仍然只有这一个
    const pet = page.locator('#rail-pet-slot .mini-pet')
    await expect(pet).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('.ava-wrap')).toHaveCount(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

    // 拉宽：搬回顶栏
    await page.setViewportSize({ width: 1366, height: 820 })
    await expect(page.locator('.topbar .mini-pet')).toBeVisible({ timeout: 5_000 })
    await expect(page.locator('#rail-pet-slot .mini-pet')).toHaveCount(0)
    await expect(page.locator('.ava-wrap')).toHaveCount(1)

    // 再缩窄：又回到导航条
    await page.setViewportSize({ width: 390, height: 800 })
    await expect(pet).toBeVisible({ timeout: 5_000 })
    await expect(page.locator('.topbar .mini-pet')).toHaveCount(0)
    await expect(page.locator('.ava-wrap')).toHaveCount(1)

    // 点它回首页
    await page.locator('.menu button').nth(2).click()
    await expect(page).toHaveURL(/#\/tune$/)
    await pet.click()
    await expect(page).toHaveURL(/#\/home$/)
  })

  test('直接用地址打开靠后的工作区，导航条滚到当前那一项，状态回来后也不被挤出去', async ({ page }) => {
    await page.goto('/#/system')
    const tab = page.locator('.menu button.on')
    await expect(tab).toContainText('日常 & 日志')
    // 等状态回来：向导那项的「✓」是后出现的，它换上来不能把导航条撑宽到把当前项挤出去
    await expect(page.locator('.menu .n-done')).toBeVisible()
    await page.waitForTimeout(300)
    const strip = await page.locator('.menu').boundingBox()
    const box = await tab.boundingBox()
    expect(!!strip && !!box && box.x >= strip.x - 1 && box.x + box.width <= strip.x + strip.width + 1).toBe(true)
  })
})

test('迷你伴生体：桌面宽度打开后缩到手机宽度，丸子搬进导航条', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.topbar .mini-pet')).toBeVisible({ timeout: 10_000 })
  await page.setViewportSize({ width: 390, height: 800 })
  await expect(page.locator('#rail-pet-slot .mini-pet')).toBeVisible({ timeout: 5_000 })
  await expect(page.locator('.ava-wrap')).toHaveCount(1)
})

// ---------------------------------------------------------------- Batch D：锁屏、大脑编辑、流式试聊
// page.route 的 fulfill 只能一次把响应给完，测不了「来一段贴一段」和「流一直开着」。
// 这里在本机起一个真的 SSE 源，再把页面上那个请求改道过去（对页面来说它还是同源的那条请求）。
async function serveSse(onConnect?: (res: http.ServerResponse) => void) {
  const conns = new Set<http.ServerResponse>()
  const server = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
    res.flushHeaders()                        // 分块响应的第一块数据迟迟不来时，响应头也得先到：页面的 fetch 才算连上
    conns.add(res)
    req.on('close', () => { conns.delete(res); res.end() })
    onConnect?.(res)
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  return {
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    send(frame: string) { for (const res of conns) res.write(frame) },
    close: () => new Promise<void>(resolve => { for (const res of conns) res.end(); server.close(() => resolve()) }),
  }
}
const sseData = (payload: unknown) => `data: ${JSON.stringify(payload)}\n\n`
const GATE_PAGE = '<!doctype html><html lang=zh><meta charset=utf-8><title>Hello 小窝 · 敲敲门</title><p>请输入访问口令</p></html>'

test('锁定小窝：门锁开着才出现；点了就请服务端上锁，再刷新回门锁页', async ({ page }) => {
  await serveStatus(page, { gate_enabled: false })
  await page.goto('/')
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible({ timeout: 15_000 })
  await page.waitForTimeout(300)
  await expect(page.getByRole('button', { name: '锁定小窝' })).toHaveCount(0)      // 没设口令：没什么可锁的

  await serveStatus(page, { gate_enabled: true })
  await page.goto('/')
  const lock = page.getByRole('button', { name: '锁定小窝' })
  await expect(lock).toBeVisible({ timeout: 15_000 })
  let locks = 0, gatePages = 0
  await page.route('http://127.0.0.1:41731/api/console/gate/lock', route => {
    locks++
    return route.fulfill({ status: 200, contentType: 'application/json', body: '{"code":0,"data":{"locked":true}}' })
  })
  await page.route(/^http:\/\/127\.0\.0\.1:41731\/$/, route => {
    if (!locks) return route.fallback()                 // 还没上锁：照常拿单页应用
    gatePages++                                         // 上锁之后刷新：服务端给没开门的访客的就是门锁页
    return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: GATE_PAGE })
  })
  await lock.click()
  await expect(page.getByText('请输入访问口令')).toBeVisible({ timeout: 10_000 })
  expect(locks).toBe(1)
  expect(gatePages).toBe(1)
})

test('锁定小窝：没锁上就把原因说出来，页面和状态轮询都照常继续', async ({ page }) => {
  let statusCalls = 0
  await page.route('http://127.0.0.1:41731/api/console/status', route => {
    statusCalls++
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(STATUS_OK) })
  })
  await page.route('http://127.0.0.1:41731/api/console/gate/lock', route =>
    route.fulfill({ status: 502, contentType: 'application/json', body: '{"code":-1,"message":"boom"}' }))
  await page.goto('/')
  const lock = page.getByRole('button', { name: '锁定小窝' })
  await expect(lock).toBeVisible({ timeout: 15_000 })
  await page.waitForTimeout(300)
  const before = statusCalls
  await lock.click()
  await expect(page.locator('.toast.bad')).toContainText('没能锁上：HTTP 502', { timeout: 5_000 })
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible()        // 没有被刷新走
  await expect.poll(() => statusCalls, { timeout: 5_000 }).toBeGreaterThan(before)  // 上锁前停掉的轮询已经续上
})

const brainProviders = (extra: Record<string, unknown> = {}) => [{
  id: 'my-brain', provider_source_id: 'my-brain_source', enable: true, model: 'example-chat',
  api_base: MODEL_BASE, type: 'openai_chat_completion', timeout: 120, key: ['****'], ...extra,
}]
const mockBrainLists = async (page: Page) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/personas', r => okJson(r, []))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/providers', r => okJson(r, { providers: brainProviders() }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/provider-sources', r => okJson(r, { provider_sources: [] }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/stats**', r => r.fulfill({ status: 200, body: '{"data":{}}' }))
}

test('编辑大脑：只提交真的动过的字段，Key 输入框永远是空的、请求里也不带它', async ({ page }) => {
  await mockBrainLists(page)
  const patches: unknown[] = []
  await page.route('http://127.0.0.1:41731/api/console/brain/providers/my-brain', route => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    patches.push(route.request().postDataJSON())
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      code: 0, data: { id: 'my-brain', model: 'new-chat', api_base: MODEL_BASE, timeout: 90, key_set: true, key_changed: false, changed: ['model', 'timeout'] },
    }) })
  })
  await page.goto('/#/tune')
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await expect(page.getByText('example-chat', { exact: false }).first()).toBeVisible({ timeout: 15_000 })
  await page.locator('#brain-my-brain').getByRole('button', { name: '编辑', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByLabel('模型名')).toHaveValue('example-chat')
  await expect(dialog.getByLabel('API 地址')).toHaveValue(MODEL_BASE)
  await expect(dialog.getByLabel('API 地址')).not.toBeEditable()
  await expect(dialog.getByLabel('超时（秒）')).toHaveValue('120')
  const key = dialog.getByLabel('API Key')
  await expect(key).toHaveValue('')                       // 真 Key 从不到浏览器：打开时输入框就是空的
  await expect(key).toHaveAttribute('type', 'password')
  await expect(key).toHaveAttribute('placeholder', '已配置——留空表示不修改')
  await dialog.getByLabel('模型名').fill('new-chat')
  await dialog.getByLabel('超时（秒）').fill('90')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(page.getByRole('alertdialog')).toContainText(MODEL_BASE)
  expect(patches).toEqual([])
  await confirmWithToken(page, '保存模型')
  await expect.poll(() => patches.length).toBe(1)
  expect(patches[0]).toEqual({ model: 'new-chat', timeout: 90, expected_endpoint: MODEL_BASE, current_token: TEST_TOKEN })
  await expect(page.locator('.toast.ok')).toContainText('已保存，立即生效')
  await expect(dialog).toHaveCount(0, { timeout: 5_000 })
})

test('编辑大脑：服务端说不行时，把原因显示在弹窗里，不关窗', async ({ page }) => {
  await mockBrainLists(page)
  await page.route('http://127.0.0.1:41731/api/console/brain/providers/my-brain', route => route.fulfill({
    status: 409, contentType: 'application/json',
    body: JSON.stringify({ code: -1, message: '模型服务地址已改变，请刷新后再确认' }),
  }))
  await page.goto('/#/tune')
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await page.locator('#brain-my-brain').getByRole('button', { name: '编辑', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('模型名').fill('new-chat')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await confirmWithToken(page, '保存模型')
  await expect(dialog.getByRole('alert')).toContainText('模型服务地址已改变', { timeout: 5_000 })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByLabel('模型名')).toHaveValue('new-chat')
})

const openLab = async (page: Page) => {
  await mockBrainLists(page)
  await page.goto('/#/tune')
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await page.getByText('试聊调试台').first().click()
  await expect(page.locator('.panel')).toBeVisible({ timeout: 5_000 })
}

test('试聊调试台：回复来一段贴一段；能停下（管家那边也停）；能清空记录', async ({ page }) => {
  const sse = await serveSse(res => {
    res.write(sseData({ type: 'session_id', data: null, session_id: 'webchat!astrbot!console_lab' }))
    res.write(sseData({ type: 'plain', data: '水流', streaming: true }))
    const timer = setInterval(() => res.write(sseData({ type: 'plain', data: '还在写', streaming: true })), 300)   // 一直写到页面喊停
    res.on('close', () => clearInterval(timer))
  })
  const stops: string[] = [], clears: string[] = [], chats: unknown[] = []
  try {
    await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route => {
      chats.push(route.request().postDataJSON())
      return route.continue({ url: sse.url + '/chat' })
    })
    await page.route('http://127.0.0.1:41731/api/console/astrbot/chat/sessions/*/stop', route => {
      stops.push(route.request().url())
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"ok","data":{"stopped_count":1}}' })
    })
    await page.route('http://127.0.0.1:41731/api/console/astrbot/chat/sessions/*', route => {
      if (route.request().method() !== 'DELETE') return route.fallback()
      clears.push(route.request().method())
      return okJson(route, {})
    })
    await openLab(page)
    await sendTrial(page, '你在吗')
    await expect.poll(() => chats[0]).toMatchObject({ message: '你在吗', session_id: 'webchat!astrbot!console_lab', enable_streaming: true })
    const reply = page.locator('.lab .lb.her').last()
    await expect(reply).toContainText('水流', { timeout: 10_000 })
    const seen = (await reply.innerText()).length
    await expect.poll(async () => (await reply.innerText()).length, { timeout: 10_000 }).toBeGreaterThan(seen)   // 后面的段落陆续贴上来
    await expect(page.getByRole('button', { name: '停止', exact: true })).toBeVisible()
    await expect(page.locator('.lab-in input')).toBeDisabled()
    await page.getByRole('button', { name: '停止', exact: true }).click()
    await expect(reply).toContainText('已停止', { timeout: 5_000 })
    await expect.poll(() => stops).toHaveLength(1)
    expect(stops[0]).toContain('/api/console/astrbot/chat/sessions/webchat!astrbot!console_lab/stop')
    const frozen = await reply.innerText()
    await page.waitForTimeout(900)
    expect(await reply.innerText()).toBe(frozen)                    // 停了就不再变
    await expect(page.getByRole('button', { name: '发送', exact: true })).toBeVisible()
    await expect(reply).toContainText(/\d+\.\d 秒/)
    await page.getByRole('button', { name: '清空记录' }).click()
    await expect(page.locator('.lab .lb')).toHaveCount(0)
    await expect.poll(() => clears).toEqual(['DELETE'])
  } finally {
    await sse.close()
  }
})

test('试聊调试台：生成途中切走页面，会通知管家停下，不接着白跑', async ({ page }) => {
  const sse = await serveSse(res => {
    const timer = setInterval(() => res.write(sseData({ type: 'plain', data: '还在写', streaming: true })), 300)
    res.on('close', () => clearInterval(timer))
  })
  const stops: string[] = []
  try {
    await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route => route.continue({ url: sse.url + '/chat' }))
    await page.route('http://127.0.0.1:41731/api/console/astrbot/chat/sessions/*/stop', route => {
      stops.push(route.request().method())
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{"status":"ok","data":{"stopped_count":1}}' })
    })
    await openLab(page)
    await sendTrial(page, '你在吗')
    await expect(page.locator('.lab .lb.her').last()).toContainText('还在写', { timeout: 10_000 })
    // 抽屉是模态的，遮罩挡着侧栏；用户这时离开靠的是地址栏的前进 / 后退：哈希一变，这一页就被卸载
    await page.evaluate(() => { location.hash = '#/system' })
    await expect(page.getByRole('heading', { name: '日常 & 日志' }).first()).toBeVisible()
    await expect.poll(() => stops).toEqual(['POST'])
  } finally {
    await sse.close()
  }
})

test('试聊调试台：整段一次到的回复照样显示，思考过程折叠在一旁，并显示耗时', async ({ page }) => {
  const frames = [
    { type: 'plain', data: '让我想一想他为什么这么问', chain_type: 'reasoning' },
    { type: 'plain', data: '水流平稳，', streaming: true },
    { type: 'plain', data: '我听见了', streaming: true },
    { type: 'end' },
  ].map(sseData).join(': heartbeat\n\n')
  await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route => route.fulfill({
    status: 200, headers: { 'Content-Type': 'text/event-stream' }, body: frames,
  }))
  await openLab(page)
  await sendTrial(page, '你在吗')
  const reply = page.locator('.lab .lb.her').last()
  await expect(reply).toContainText('水流平稳，我听见了', { timeout: 10_000 })
  await expect(reply).toContainText(/\d+\.\d 秒/)
  await expect(reply.locator('.think summary')).toContainText('想了想')
  await expect(reply.locator('.think-body')).toHaveText('让我想一想他为什么这么问')
  await expect(reply).not.toContainText('没收到回复')
})

test('试聊调试台：管家直接回了一句错误（或状态码不对）时原话说出来', async ({ page }) => {
  let body = { status: 200, payload: JSON.stringify({ status: 'error', message: 'Missing key: message or files' }) }
  await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route => route.fulfill({
    status: body.status, contentType: 'application/json', body: body.payload,
  }))
  await openLab(page)
  await sendTrial(page, '你在吗')
  await expect(page.locator('.lab .lb.her').last()).toContainText('大脑未响应：Missing key: message or files', { timeout: 10_000 })
  await expect(page.locator('.lab .lb.her').last()).toContainText('没收到回复')
  body = { status: 502, payload: JSON.stringify({ status: 'error', message: '上游 astrbot 不可达' }) }
  await sendTrial(page, '再试一次')
  await expect(page.locator('.lab .lb.her').last()).toContainText('大脑未响应：上游 astrbot 不可达', { timeout: 10_000 })
})

// ---------------------------------------------------------------- Batch D：运行日志
// 假密钥：够长（sk- 后 8 位以上）能触发脱敏规则，又明显是个假值——形状上也不落进提交前密钥自查的范围
const FAKE_KEY = 'sk-FAKEkey1234567'
const LOG_TEST_TOKEN = 'synthetic-log-token'
const syntheticConnection = new URL('ws://127.0.0.1:3001/ws')
syntheticConnection.searchParams.set('token', LOG_TEST_TOKEN)
const blockLive = (page: Page) => page.route('http://127.0.0.1:41731/api/console/astrbot/logs/live', route => route.abort())
const logFrame = (level: string, time: number, data: string) => sseData({ type: 'log', level, time, data })

test('运行日志：默认看全部级别；各级别都留在缓冲里，切级别、搜关键词当场生效、不重新取', async ({ page }) => {
  let calls = 0
  await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/history*', route => {
    calls++
    // 之后的历史请求一律回空：要是切个级别就去重取，清单会当场变空——这条用例就是为此而写
    return okJson(route, { logs: calls > 1 ? [] : [
      { level: 'INFO', time: 1700000001, data: '启动完成' },
      { level: 'WARNING', time: 1700000002, data: '配置里没有设置超时' },
      { level: 'ERROR', time: 1700000003, data: '连不上模型服务' },
      { level: 'DEBUG', time: 1700000004, data: '握手细节' },
    ] })
  })
  await blockLive(page)
  await page.goto('/#/logs')
  await expect(page.locator('.log .line')).toHaveCount(4, { timeout: 10_000 })
  await expect(page.getByRole('button', { name: 'ALL', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('.log .foot')).toContainText('显示 4 行')

  await page.getByRole('button', { name: 'ERROR', exact: true }).click()
  await expect(page.locator('.log .line')).toHaveCount(1)
  await expect(page.locator('.log .line')).toContainText('连不上模型服务')
  await expect(page.locator('.log .foot')).toContainText('显示 1 行（缓冲里共 4 行）')
  await page.getByRole('button', { name: 'WARNING', exact: true }).click()
  await expect(page.locator('.log .line')).toContainText('配置里没有设置超时')
  await page.getByRole('button', { name: 'DEBUG', exact: true }).click()
  await expect(page.locator('.log .line')).toContainText('握手细节')
  await page.getByRole('button', { name: 'INFO', exact: true }).click()
  await expect(page.locator('.log .line')).toContainText('启动完成')

  await page.getByRole('button', { name: 'ALL', exact: true }).click()
  await page.getByLabel('日志关键词').fill('超时')
  await expect(page.locator('.log .line')).toHaveCount(1)
  await expect(page.locator('.log .line')).toContainText('配置里没有设置超时')
  await page.getByLabel('日志关键词').fill('不存在的词')
  await expect(page.locator('.log .line')).toHaveCount(0)
  await expect(page.getByText('这个条件下没有匹配的日志')).toBeVisible()
  await page.getByRole('button', { name: '清空关键词' }).click()
  await expect(page.locator('.log .line')).toHaveCount(4)
  await expect(page.locator('.log .foot')).toContainText('显示 4 行')
})

test('运行日志：清空视图后旧日志不再跟着历史接口回来；复制出去的内容里 Key 和口令已打码', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: 'http://127.0.0.1:41731' })
  let calls = 0
  await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/history*', route => {
    calls++
    return okJson(route, { logs: [
      { level: 'INFO', time: 1700000011, data: `using key ${FAKE_KEY} for the model` },
      { level: 'INFO', time: 1700000012, data: `onebot ws token=${LOG_TEST_TOKEN} set` },
    ] })
  })
  await blockLive(page)
  await page.goto('/#/logs')
  await expect(page.locator('.log .line')).toHaveCount(2, { timeout: 10_000 })
  await page.getByRole('button', { name: '复制', exact: true }).click()
  await expect(page.locator('.toast.ok')).toContainText('已复制 2 行日志')
  const clip = await page.evaluate(() => navigator.clipboard.readText())
  expect(clip.split('\n')).toHaveLength(2)
  expect(clip).toContain('sk-****')
  expect(clip).not.toContain(FAKE_KEY)
  expect(clip).toContain('token=****')
  expect(clip).not.toContain(LOG_TEST_TOKEN)
  await page.getByRole('button', { name: '清空视图' }).click()
  await expect(page.locator('.log .line')).toHaveCount(0)
  await expect(page.getByText('还没有日志')).toBeVisible()
  await expect(page.getByRole('button', { name: '复制', exact: true })).toBeDisabled()
  const seen = calls
  await expect.poll(() => calls, { timeout: 10_000 }).toBeGreaterThanOrEqual(seen + 1)   // 至少又跟着历史接口看过一轮
  await expect(page.locator('.log .line')).toHaveCount(0)                // 清掉的旧日志没有回来
})

test('运行日志：新行进来时贴着底部；用户往上翻了就不拽回去；自动滚底可以关', async ({ page }) => {
  const many = Array.from({ length: 60 }, (_, i) => ({ level: 'INFO', time: 1700000100 + i, data: '第 ' + i + ' 行' }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/history*', r => okJson(r, { logs: many }))
  const sse = await serveSse()                    // 流一直开着（不给数据也行），页面停在「实时中」
  try {
    await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/live', route => route.continue({ url: sse.url + '/live' }))
    await page.goto('/#/logs')
    await expect(page.locator('.log .line')).toHaveCount(60, { timeout: 10_000 })
    await expect(page.getByRole('button', { name: '实时中' })).toBeVisible({ timeout: 10_000 })
    const inner = page.locator('.log .inner')
    const atBottom = () => inner.evaluate(el => el.scrollHeight - el.scrollTop - el.clientHeight < 4)
    await expect.poll(atBottom).toBe(true)
    // 来一条新行：仍然贴着底部
    sse.send(logFrame('INFO', 1700000200, '后来的一条'))
    await expect(page.locator('.log .line')).toHaveCount(62 - 1)
    await expect.poll(atBottom).toBe(true)
    // 用户往上翻着看：再来的新行不把他拽回底部
    await inner.evaluate(el => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')) })
    sse.send(logFrame('INFO', 1700000201, '再后来的一条'))
    await expect(page.locator('.log .line')).toHaveCount(62)
    await page.waitForTimeout(400)
    expect(await inner.evaluate(el => el.scrollTop)).toBe(0)
    // 关掉自动滚底：之后来新行也不动
    await page.getByRole('button', { name: /自动滚底/ }).click()
    await expect(page.getByRole('button', { name: '自动滚底 · 关' })).toHaveAttribute('aria-pressed', 'false')
    sse.send(logFrame('INFO', 1700000202, '第三条'))
    await expect(page.locator('.log .line')).toHaveCount(63)
    await page.waitForTimeout(400)
    expect(await inner.evaluate(el => el.scrollTop)).toBe(0)
    // 重新打开：立刻贴到底部
    await page.getByRole('button', { name: /自动滚底/ }).click()
    await expect.poll(atBottom).toBe(true)
  } finally {
    await sse.close()
  }
})

test('运行日志：实时流断了以后先每 3 秒跟着看，并每 15 秒自己试着接回去', async ({ page }) => {
  await page.clock.install()
  const sse = await serveSse(res => {                      // 接上之后一直开着（每秒一行心跳），页面停在「实时中」
    const timer = setInterval(() => res.write(': heartbeat\n\n'), 1000)
    res.on('close', () => clearInterval(timer))
  })
  try {
    let liveCalls = 0, polls = 0, up = false
    await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/history*', route => { polls++; return okJson(route, { logs: [] }) })
    await page.route('http://127.0.0.1:41731/api/console/astrbot/logs/live', route => {
      liveCalls++
      return up ? route.continue({ url: sse.url + '/live' }) : route.abort()
    })
    await page.goto('/#/logs')
    await expect(page.getByRole('button', { name: '跟进中' })).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('.log .foot')).toContainText('每 15 秒自动试着接回去')
    expect(liveCalls).toBe(1)
    await page.clock.fastForward(4_000)                    // 还没到重试的时候：只是跟着历史接口看
    expect(liveCalls).toBe(1)
    expect(polls).toBeGreaterThanOrEqual(2)
    up = true
    await page.clock.fastForward(12_000)                   // 凑满 15 秒：该试着重连了
    await expect(page.getByRole('button', { name: '实时中' })).toBeVisible({ timeout: 5_000 })
    expect(liveCalls).toBe(2)
    await expect(page.locator('.log .foot')).not.toContainText('每 15 秒自动试着接回去')
  } finally {
    await sse.close()
  }
})

// ---------------------------------------------------------------- Batch D：诊断复制、日程删除
test('诊断：一键复制脱敏摘要——各项状态和最近日志都在，Key、口令已打码', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: 'http://127.0.0.1:41731' })
  // 诊断接口返回的就是顶层对象，不像别的接口那样包在 data 里
  await page.route('http://127.0.0.1:41731/api/console/diagnose', r => r.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({
      ts: 1700000000, gate_enabled: true,
      probes: {
        qq: { state: 'online', evidence: 'CheckLoginStatus.isLogin=true' },
        brain: { state: 'ready', evidence: '大脑 my-brain 启用，key=已配置' },
        voice: { state: 'down', evidence: '语音引擎没有启动（双击 可选功能\\启动语音.bat）' },
      },
      guard: GUARD_OK,
      logs: {
        astrbot: [`[INFO] using key ${FAKE_KEY}`, `[WARN] ${syntheticConnection.href}`],
        console: ['[INFO] 控制台已启动'],
      },
    }),
  }))
  await page.goto('/')
  await page.locator('.diag summary').click()
  await page.getByRole('button', { name: '复制脱敏诊断摘要' }).click()
  await expect(page.locator('.toast.ok')).toContainText('已复制脱敏诊断摘要', { timeout: 10_000 })
  const clip = await page.evaluate(() => navigator.clipboard.readText())
  for (const part of ['QQ 连接：在线', '大脑：正常', '语音系统：休息', 'QQ 安全守卫：正常', '守护中', '— 管家 —', 'using key', '— 控制台 —', '控制台已启动'])
    expect(clip, part).toContain(part)
  expect(clip).toContain('sk-****')
  expect(clip).not.toContain(FAKE_KEY)
  expect(clip).toContain('token=****')
  expect(clip).not.toContain(LOG_TEST_TOKEN)
})

test('日程提醒：带一句安全守卫的温和提示；删除要再确认一次，取消就不发请求', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/backups', r => okJson(r, { items: [] }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/knowledge-bases', r => okJson(r, { items: [] }))
  await page.route('http://127.0.0.1:41731/api/console/astrbot/cron/jobs', r => okJson(r, [{ job_id: 'j1', name: '早安问候', cron: '0 8 * * *' }]))
  const deletes: string[] = []
  await page.route('http://127.0.0.1:41731/api/console/astrbot/cron/jobs/j1', route => {
    deletes.push(route.request().method())
    return okJson(route, {})
  })
  await page.goto('/#/vault?tab=cron')
  await expect(page.getByText('早安问候')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('note')).toContainText('安全守卫默认会轻轻把它拦下')
  const remove = page.getByRole('button', { name: '删除', exact: true })
  await remove.click()
  await expect(page.getByText('删除日程「早安问候」？')).toBeVisible()          // 第二次确认
  await page.getByRole('button', { name: '取消', exact: true }).click()
  await expect(page.getByText('删除日程「早安问候」？')).toHaveCount(0)
  expect(deletes).toEqual([])
  await expect(page.getByText('早安问候')).toBeVisible()                        // 日程还在
  await remove.click()
  await confirmWithToken(page, '删除')
  await expect.poll(() => deletes).toEqual(['DELETE'])
  await expect(page.locator('.toast.ok')).toContainText('已删除日程「早安问候」')
})

// ---------------------------------------------------------------- Batch E：主题持久化、会话失效（免重载）、留空 Key 的编辑
test('主题：亮 / 暗切换当场生效并记在本机，刷新后保持；锁定小窝发的是不带请求体的 POST /api/console/gate/lock', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible({ timeout: 15_000 })
  const html = page.locator('html')
  const stored = () => page.evaluate(() => localStorage.getItem('vl-theme'))
  await expect(html).not.toHaveClass(/\bdark\b/)                       // 默认亮色
  await expect.poll(stored).toBe('light')                             // 打开时就把当前主题落了盘

  await page.getByRole('button', { name: '切换柔和夜色' }).click()
  await expect(html).toHaveClass(/\bdark\b/)
  await expect(page.getByRole('button', { name: '切回晴空亮色' })).toBeVisible()
  await expect.poll(stored).toBe('dark')
  // 刷新之后还是暗色：靠的是本机存的那一笔，不是页面内存里的状态
  await page.reload()
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible({ timeout: 15_000 })
  await expect(html).toHaveClass(/\bdark\b/)
  await expect(page.getByRole('button', { name: '切回晴空亮色' })).toBeVisible()

  // 切回亮色同样记住
  await page.getByRole('button', { name: '切回晴空亮色' }).click()
  await expect(html).not.toHaveClass(/\bdark\b/)
  await expect.poll(stored).toBe('light')
  await page.reload()
  await expect(page.locator('.facet', { hasText: 'QQ 连接' })).toBeVisible({ timeout: 15_000 })
  await expect(html).not.toHaveClass(/\bdark\b/)

  // 一键锁屏：方法、路径都要对，不带请求体
  const lockCalls: Array<{ method: string; path: string; body: string | null }> = []
  await page.route('http://127.0.0.1:41731/api/console/gate/lock', route => {
    lockCalls.push({ method: route.request().method(), path: new URL(route.request().url()).pathname, body: route.request().postData() })
    return route.fulfill({ status: 200, contentType: 'application/json', body: '{"code":0,"data":{"locked":true}}' })
  })
  const nextLoad = page.waitForEvent('load')
  await page.getByRole('button', { name: '锁定小窝' }).click()
  await expect.poll(() => lockCalls.length).toBe(1)
  expect(lockCalls[0]).toEqual({ method: 'POST', path: '/api/console/gate/lock', body: null })
  await nextLoad                                                       // 上锁后才加载的新文档
  expect(await stored()).toBe('light')                                  // 主题偏好不因为上锁而变
})

test('会话失效：保存不了页签标记时只提示一次，不冒险重载', async ({ page }) => {
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem
    Storage.prototype.setItem = function (key, value) {
      if (key === 'vl-lock-reloaded') throw new DOMException('storage blocked', 'SecurityError')
      original.call(this, key, value)
    }
  })
  let sessionDead = false                                               // 门锁 cookie 从哪一刻起失效
  const refused = (r: Route) => r.fulfill({
    status: 401, contentType: 'application/json', headers: { 'X-VL-Gate': 'locked' },
    body: JSON.stringify({ code: -1, message: '控制台已上锁——请先在首页输入口令' }),
  })
  const gate = (pattern: string) => page.route(pattern, r => (sessionDead ? refused(r) : r.fallback()))
  let toolsCalls = 0
  await page.route('http://127.0.0.1:41731/api/console/astrbot/tools', r => { toolsCalls++; return sessionDead ? refused(r) : r.fallback() })
  await gate('http://127.0.0.1:41731/api/console/astrbot/backups')
  await gate('http://127.0.0.1:41731/api/console/astrbot/knowledge-bases')
  await gate('http://127.0.0.1:41731/api/console/astrbot/cron/jobs')
  await gate('http://127.0.0.1:41731/api/console/astrbot/config-profiles/default')             // 「日常 & 日志」一上来就取的那份
  const refusals: string[] = []
  page.on('response', r => { if (r.status() === 401) refusals.push(new URL(r.url()).pathname) })
  let loads = 0
  page.on('load', () => { loads++ })
  await page.goto('/#/tools')
  await expect.poll(() => toolsCalls).toBeGreaterThan(0)                 // 这一页自己的接口取过了：这时一切照常
  await page.locator('.menu button').nth(5).click()                      // 先正常走进「记忆小本本」
  await expect(page.getByRole('tab', { name: '时光存档' })).toBeVisible({ timeout: 10_000 })
  await expect(page.locator('.toast.bad')).toHaveCount(0)
  expect(refusals).toEqual([])

  sessionDead = true                                                    // 比如口令在别处被改了，或者会话已过期
  await page.getByRole('tab', { name: '时光存档' }).click()              // 这一页要同时取三份清单
  const notice = page.locator('.toast.bad')
  await expect(notice).toContainText('控制台仍是上锁状态——请刷新页面，重新输入访问口令', { timeout: 10_000 })
  await expect.poll(() => refusals.length).toBeGreaterThanOrEqual(3)      // 三个非门锁接口都回了 401
  await expect(notice).toHaveCount(1)                                   // 只提示一次
  await page.waitForTimeout(2600)                                       // 真实路径里两秒后就会刷新
  expect(loads).toBe(1)
  await expect(notice).toHaveCount(0)                                   // 页内报错可能仍在，但 toast 已退场
  await page.locator('.menu button').nth(6).click()                     // 之后再来的 401 不再反复弹
  await expect.poll(() => refusals.length).toBeGreaterThanOrEqual(4)
  await page.waitForTimeout(600)
  expect(loads).toBe(1)
  await expect(notice).toHaveCount(0)
})

test('编辑大脑：拒绝在线改地址，取消确认不发送新密钥', async ({ page }) => {
  await mockBrainLists(page)
  const patches: Array<{ method: string; body: unknown }> = []
  await page.route('http://127.0.0.1:41731/api/console/brain/providers/my-brain', route => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    patches.push({ method: route.request().method(), body: route.request().postDataJSON() })
    return route.fulfill({ status: 500 })
  })
  await page.goto('/#/tune')
  await page.getByRole('tab', { name: '大脑模型', exact: true }).click()
  await page.locator('#brain-my-brain').getByRole('button', { name: '编辑', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByLabel('API 地址')).not.toBeEditable()
  await expect(dialog.getByLabel('API 地址')).toHaveValue(MODEL_BASE)
  await expect(dialog.getByLabel('API Key')).toHaveValue('')
  await dialog.getByLabel('API Key').fill('synthetic-replacement-key')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: '取消' }).click()
  await expect(page.getByRole('alertdialog')).toHaveCount(0)
  expect(patches).toEqual([])
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(page.locator('#brain-my-brain')).toContainText('密钥 已配置')
})

// ---------------------------------------------------------------- Batch F：审计修复的回归用例
// 与 useOverlay.ts 里同款的「可获得焦点」选择器
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

test('弹层：焦点陷阱只管 Tab——末尾按钮按回车 / 空格照常触发、不跳焦；首控件 Shift+回车同理；Tab 循环不变', async ({ page }) => {
  await mockBrainLists(page)
  await page.goto('/#/tune?tab=brain')
  const openNewBrain = async () => {
    await page.getByText('接入新大脑').first().click()
    await expect(page.getByRole('dialog')).toBeVisible()
    return page.getByRole('dialog')
  }
  // 焦点在最后一个控件（「取消」）上按回车：按钮自己响应，弹窗关掉
  let dialog = await openNewBrain()
  const last = dialog.locator(FOCUSABLE).last()
  const first = dialog.locator(FOCUSABLE).first()
  await expect(last).toHaveText('取消')
  await expect(first).toHaveAttribute('aria-label', '关闭')
  await last.focus()
  await page.keyboard.press('Enter')
  await expect(dialog).toHaveCount(0, { timeout: 5_000 })

  // 空格同样：既不吞掉，也不把焦点挪到右上角的 ✕ 上
  dialog = await openNewBrain()
  await last.focus()
  await page.keyboard.down('Space')
  expect(await last.evaluate(el => document.activeElement === el)).toBe(true)        // 按下去的那一刻焦点还在原地
  await page.keyboard.up('Space')
  await expect(dialog).toHaveCount(0, { timeout: 5_000 })

  // 焦点在第一个控件（✕）上按 Shift+回车：同样照常触发
  dialog = await openNewBrain()
  await first.focus()
  await page.keyboard.press('Shift+Enter')
  await expect(dialog).toHaveCount(0, { timeout: 5_000 })

  // Tab / Shift+Tab 的循环不变：末尾按 Tab 回到开头，开头按 Shift+Tab 到末尾，中间怎么按都出不去
  dialog = await openNewBrain()
  await last.focus()
  await page.keyboard.press('Tab')
  expect(await first.evaluate(el => document.activeElement === el)).toBe(true)
  await page.keyboard.press('Shift+Tab')
  expect(await last.evaluate(el => document.activeElement === el)).toBe(true)
  await page.keyboard.press('Shift+Tab')
  expect(await dialog.evaluate(el => el.contains(document.activeElement))).toBe(true)
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press('Tab')
    expect(await dialog.evaluate(el => el.contains(document.activeElement)), `第 ${i + 1} 次 Tab 之后`).toBe(true)
  }
  // 在输入框里打字也不受影响（输入框同样可能是末尾控件）
  await dialog.getByLabel('起个名字（如 my-brain）').fill('my-brain')
  await expect(dialog.getByLabel('起个名字（如 my-brain）')).toHaveValue('my-brain')
  await expect(dialog.getByLabel('起个名字（如 my-brain）')).toBeFocused()
})

// 试聊流里的帧，照 AstrBot 4.29 网页通道的实际形态写：工具调用和结果是 Json 组件，同样被标成 plain 推过来
const toolCall = (name: string, args: Record<string, unknown>) => sseData({
  type: 'plain', streaming: false, chain_type: 'tool_call',
  data: JSON.stringify({ id: 'call_1', name, args, ts: 1795835423.76 }),
})
const toolResult = (result: string) => sseData({
  type: 'plain', streaming: false, chain_type: 'tool_call_result',
  data: JSON.stringify({ id: 'call_1', ts: 1795835424.01, result }),
})
const text = (data: string, streaming: true | boolean = true) => sseData({ type: 'plain', streaming, chain_type: null, data })

test('试聊调试台：工具调用与结果的帧不进正文，正文前后两段拼成完整回复；思考过程单独放', async ({ page }) => {
  await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route => route.fulfill({
    status: 200, headers: { 'Content-Type': 'text/event-stream' },
    body: [
      sseData({ type: 'session_id', data: null, session_id: 'webchat!astrbot!console_lab' }),
      sseData({ type: 'plain', streaming: true, chain_type: 'reasoning', data: '主人问天气，我得先查一下。' }),
      text('我查一下今天的天气。'),
      toolCall('web_search', { query: '今天 天气' }),
      toolResult('晴，最高 12 度，西北风 3 级。'),
      text('今天'), text('晴，'), text('最高 12 度。'),
      sseData({ type: 'message_saved', data: { id: 'm1', created_at: '2026-11-28T04:00:00Z' } }),
      sseData({ type: 'complete', streaming: true, chain_type: null, data: '我查一下今天的天气。今天晴，最高 12 度。' }),
      sseData({ type: 'end' }),
    ].join(': heartbeat\n\n'),
  }))
  await openLab(page)
  await sendTrial(page, '今天天气怎么样')
  const reply = page.locator('.lab .lb.her').last()
  await expect(reply.locator('.txt')).toHaveText('我查一下今天的天气。今天晴，最高 12 度。', { timeout: 10_000 })
  const bubble = await reply.innerText()
  for (const leak of ['web_search', 'call_1', '"args"', '"result"', 'query', '{', '}']) {
    expect(bubble, `正文里不该出现：${leak}`).not.toContain(leak)
  }
  await expect(reply.locator('.think summary')).toContainText('想了想')
  await expect(reply.locator('.think-body')).toHaveText('主人问天气，我得先查一下。')
  await expect(reply.locator('.stamp.tool')).toHaveText('中途调用了工具 1 次')
  await expect(reply.locator('.stamp').last()).toHaveText(/^\d+\.\d 秒$/)       // 耗时照常显示
  await expect(reply).not.toContainText('没收到回复')
})

test('试聊调试台：非流式整段帧替换正在累积的这一段（空串不覆盖），流式增量往后接', async ({ page }) => {
  const scripts: string[] = []
  await page.route('http://127.0.0.1:41731/api/console/astrbot/chat', route => route.fulfill({
    status: 200, headers: { 'Content-Type': 'text/event-stream' }, body: scripts[0],
  }))
  const ask = async (what: string, expected: string) => {
    scripts[0] = [sseData({ type: 'session_id', data: null }), ...scripts.slice(1), sseData({ type: 'end' })].join('\n')
    await sendTrial(page, what)
    await expect(page.locator('.lab .lb.her').last().locator('.stamp:not(.tool)')).toHaveText(/^\d+\.\d 秒$/, { timeout: 10_000 })
    await expect(page.locator('.lab .lb.her').last().locator('.txt')).toHaveText(expected)
  }
  await openLab(page)

  // 1) 两个整段帧先后到、没有 streaming 字段：和上游保存消息时一样，后一段替换前一段
  scripts.length = 0
  scripts.push('body', text('版本一', false), sseData({ type: 'plain', chain_type: null, data: '版本二' }), '')
  await ask('第一问', '版本二')

  // 2) 流式增量之后来了一帧完整的整段：替换正在累积的这一段，不会前后重复
  scripts.length = 0
  scripts.push('body', text('水流'), text('平稳，'), text('水流平稳，我听见了。', false), '')
  await ask('第二问', '水流平稳，我听见了。')

  // 3) 空的整段帧不算数：已经流出来的正文不会被抹掉
  scripts.length = 0
  scripts.push('body', text('已经流出来的字'), text('', false), sseData({ type: 'plain', chain_type: null, data: '' }), '')
  await ask('第三问', '已经流出来的字')

  // 4) 只调用了工具、一个字没回：如实说，不留一个「思考中…」
  scripts.length = 0
  scripts.push('body', toolCall('recall', { q: '上次' }), toolResult('（没有相关记忆）'), '')
  await ask('第四问', '（调用了工具，但没有返回文字）')
})

test('大脑页：「试聊调试台」入口卡片不再和抽屉内容容器共用 .lab，高度与「接入新大脑」一致；抽屉布局不受影响', async ({ page }) => {
  await mockBrainLists(page)
  await page.goto('/#/tune?tab=brain')
  const entry = page.locator('.ghostcard', { hasText: '试聊调试台' })
  const add = page.locator('.ghostcard', { hasText: '接入新大脑' })
  await expect(entry).toBeVisible({ timeout: 10_000 })
  await expect(entry).not.toHaveClass(/\blab\b/)                      // 入口卡片身上不能有抽屉容器的那个类
  const [a, e] = [await add.boundingBox(), await entry.boundingBox()]
  expect(!!a && !!e && Math.abs(a.height - e.height) <= 2, `接入新大脑 ${a?.height}px，试聊调试台 ${e?.height}px`).toBe(true)

  await entry.click()                                                  // 抽屉里：内容容器还叫 .lab，照样占满面板
  const body = page.locator('.panel .lab')
  await expect(body).toBeVisible()
  const [panel, inner] = [await page.locator('.panel').boundingBox(), await body.boundingBox()]
  expect(!!panel && !!inner && inner.height > 300, `面板 ${panel?.height}px，内容 ${inner?.height}px`).toBe(true)
  await expect(page.locator('.lab-in input')).toBeVisible()
})

// ---------------------------------------------------------------- Batch G：主号绑定全栈联动、日常习惯页重构
const BINDING_SYNCED: Record<string, { state: string; detail: string }> = {
  admins: { state: 'done', detail: '已把主号加进管理员名单' },
  master_aware: { state: 'done', detail: '已把主号加进认主插件的名单' },
}
async function unboundQQPage(page: Page) {
  let guardNow: Record<string, unknown> = {
    ...GUARD_OK, state: 'unbound', bound: false, bot_qq_tail: '', master_qq_tail: '',
    connected_tails: [], evidence: '尚未绑定小号和主号——目前不会回复任何 QQ 消息',
  }
  await page.unroute('http://127.0.0.1:41731/api/console/status')
  await page.route('http://127.0.0.1:41731/api/console/status', r => r.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ ...STATUS_OK, qq: ONLINE_WITH_UIN, guard: guardNow }),
  }))
  await qqUp(page)
  await page.route('http://127.0.0.1:41731/api/console/guard', r => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(guardNow) }))
  return async (synced: unknown) => {
    await page.route('http://127.0.0.1:41731/api/console/guard/binding', route => {
      guardNow = { ...GUARD_OK, bot_qq_tail: '6789', master_qq_tail: '4321', connected_tails: ['6789'], evidence: '守护中：仅与主号（尾号 4321）私聊' }
      return consoleOk(route, { bot_qq_tail: '6789', master_qq_tail: '4321', synced })
    })
  }
}

test('绑定主号：两处都同步成功时，提示里把同步结果一并带上', async ({ page }) => {
  const answer = await unboundQQPage(page)
  await answer(BINDING_SYNCED)
  await page.goto('/#/qq')
  const card = page.getByTestId('guard-binding')
  await card.getByLabel('生态舱登录的 QQ 号（小号）').fill('123456789')
  await card.getByLabel('你的 QQ 号（主号）').fill('987654321')
  await expect(card).toContainText('保存后会把主号一并同步进管理员名单和认主插件')
  await card.getByRole('button', { name: '保存并立即生效' }).click()
  await confirmWithToken(page, '确认绑定')
  await expect(page.locator('.toast.ok')).toContainText('绑定已保存，立即生效（管理员名单、认主插件已同步）')
  await expect(card).toContainText('守护中', { timeout: 8_000 })
})

test('绑定主号：有一处没同步成功时说清楚是哪一处、为什么、上哪儿手动补；绑定本身照常生效', async ({ page }) => {
  const answer = await unboundQQPage(page)
  await answer({
    admins: { state: 'failed', detail: 'AstrBot 返回 500：boom' },
    master_aware: { state: 'not_installed', detail: '没装认主插件，不用同步' },
  })
  await page.goto('/#/qq')
  const card = page.getByTestId('guard-binding')
  await card.getByLabel('生态舱登录的 QQ 号（小号）').fill('123456789')
  await card.getByLabel('你的 QQ 号（主号）').fill('987654321')
  await card.getByRole('button', { name: '保存并立即生效' }).click()
  await confirmWithToken(page, '确认绑定')
  await expect(page.locator('.toast.bad')).toContainText('绑定已保存，立即生效；但管理员名单没同步成功（AstrBot 返回 500：boom）')
  await expect(page.locator('.toast.bad')).toContainText('请在隔离副本里核验管理员同步')
  await expect(page.locator('.toast.bad')).not.toContainText('认主插件没同步成功')       // 没装不算失败
  await expect(card).toContainText('守护中', { timeout: 8_000 })
})

// 中枢默认配置的样子：群聊相关的键还在里面，但页面上不再给它们开关
const BASE_CFG = {
  admins_id: ['30003'],
  wake_prefix: ['/'],
  platform_settings: {
    segmented_reply: { enable: true, only_llm_result: true, interval_method: 'random', interval: '1.5,3.5', words_count_threshold: 150 },
    reply_with_quote: false, reply_with_mention: true,
  },
  provider_settings: { datetime_system_prompt: true, display_reasoning_text: false },
  provider_ltm_settings: { group_message_history_enable: false, group_icl_enable: false },
}
interface SettingsPuts { path: 'profile' | 'proactive'; body: any }
async function mockSettings(page: Page, opts: { proactive?: boolean | 'down' | (() => boolean); puts?: SettingsPuts[] } = {}) {
  const cfg = structuredClone(BASE_CFG)
  const puts = opts.puts ?? []
  await page.route('http://127.0.0.1:41731/api/console/astrbot/config-profiles/default', route => {
    if (route.request().method() === 'PUT') {
      const patch = route.request().postDataJSON()
      puts.push({ path: 'profile', body: patch })
      const { segmented_reply, ...platform_settings } = patch.platform_settings || {}
      Object.assign(cfg.platform_settings, platform_settings)
      Object.assign(cfg.platform_settings.segmented_reply, segmented_reply)
      Object.assign(cfg.provider_settings, patch.provider_settings)
      return okJson(route, {})
    }
    return okJson(route, { config: cfg, metadata: {} })
  })
  const proactive = opts.proactive ?? false
  await page.route('http://127.0.0.1:41731/api/console/guard/proactive', route => {
    if (route.request().method() === 'PUT') {
      puts.push({ path: 'proactive', body: route.request().postDataJSON() })
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { allow_proactive_tools: route.request().postDataJSON().allow } }) })
    }
    if (proactive === 'down') return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ code: -1, message: 'AstrBot 不可达：ConnectError' }) })
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { allow_proactive_tools: typeof proactive === 'function' ? proactive() : proactive } }) })
  })
}

test('日常习惯：只显示单主号私聊选项，不可编辑管理员', async ({ page }) => {
  await mockSettings(page)
  await page.goto('/#/settings')
  await expect(page.getByText('表达节奏').first()).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('感知与主动性').first()).toBeVisible()
  for (const gone of ['回复带 @', '记录群聊历史', '感知群内近况', '群内唤醒暗号', '管理员设置', '你的 QQ 号（管理员）']) {
    await expect(page.getByText(gone, { exact: false })).toHaveCount(0)
  }
  const switches = page.getByRole('switch')
  await expect(switches).toHaveCount(5)
  for (const label of ['像真人分段打字', '回复带引用', '展示模型思考过程', '感知当下时间', '允许主动发消息与定时提醒']) {
    await expect(page.getByRole('switch', { name: label })).toBeVisible()
  }
  await expect(page.getByRole('switch', { name: '像真人分段打字' })).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByRole('switch', { name: '回复带引用' })).toHaveAttribute('aria-checked', 'false')        // 读的是真实配置
  await expect(page.getByRole('switch', { name: '展示模型思考过程' })).toHaveAttribute('aria-checked', 'false')
})

test('日常习惯：分段打字开着时露出两个参数，改了随开关一起保存；写错的值当场拦下', async ({ page }) => {
  const puts: SettingsPuts[] = []
  await mockSettings(page, { puts })
  await page.goto('/#/settings')
  const box = page.getByTestId('segmented-params')
  await expect(box).toBeVisible({ timeout: 15_000 })
  await expect(box.getByLabel('分段字数阈值')).toHaveValue('150')
  await expect(box.getByLabel('分段间隔范围')).toHaveValue('1.5,3.5')
  const save = page.getByRole('button', { name: /保存 \d+ 项修改|无未保存修改/ })
  await expect(save).toHaveText('无未保存修改')

  await box.getByLabel('分段字数阈值').fill('80')
  await box.getByLabel('分段间隔范围').fill('4,2')                 // 最小比最大还大
  await expect(box.getByRole('alert')).toContainText('「最小,最大」')
  await expect(save).toBeDisabled()
  await box.getByLabel('分段间隔范围').fill('2, 4')
  await expect(box.getByRole('alert')).toHaveCount(0)
  await expect(save).toHaveText('保存 2 项修改')
  await save.click()
  expect(puts).toEqual([])
  await confirmWithToken(page, '保存修改')
  await expect.poll(() => puts.length).toBe(1)
  expect(puts[0].body).toEqual({ platform_settings: { segmented_reply: { words_count_threshold: 80, interval: '2, 4' } }, current_token: TEST_TOKEN })
  await expect(page.locator('.toast.ok')).toContainText('已保存')
  await expect(save).toHaveText('无未保存修改')

  // 关掉分段打字：参数收起来，已经填好的值留在配置里不动
  await page.locator('.sw', { hasText: '像真人分段打字' }).getByRole('switch').click()
  await expect(box).toHaveCount(0)
  await expect(save).toHaveText('保存 1 项修改')
  await save.click()
  await confirmWithToken(page, '保存修改')
  await expect.poll(() => puts.length).toBe(2)
  expect(puts[1].body).toEqual({ platform_settings: { segmented_reply: { enable: false } }, current_token: TEST_TOKEN })
})

test('日常习惯：分段参数的阈值不接受 0、小数或空', async ({ page }) => {
  const puts: SettingsPuts[] = []
  await mockSettings(page, { puts })
  await page.goto('/#/settings')
  const box = page.getByTestId('segmented-params')
  await expect(box).toBeVisible({ timeout: 15_000 })
  const save = page.getByRole('button', { name: /保存 \d+ 项修改|无未保存修改/ })
  for (const bad of ['0', '2.5', '']) {
    await box.getByLabel('分段字数阈值').fill(bad)
    await expect(box.getByRole('alert')).toContainText('须为 1–5000 的整数')
    await expect(save).toBeDisabled()
  }
  expect(puts).toEqual([])
})

test('日常习惯：「允许主动发消息与定时提醒」直接读写安全守卫的开关，说明写清楚；只改它时不碰中枢配置', async ({ page }) => {
  const puts: SettingsPuts[] = []
  let allow = false
  await mockSettings(page, { proactive: () => allow, puts })
  await page.goto('/#/settings')
  const sw = page.getByTestId('guard-proactive')
  const toggle = sw.getByRole('switch')
  await expect(toggle).toHaveAttribute('aria-checked', 'false', { timeout: 15_000 })
  await expect(sw).toContainText('关着：它只在你先开口时回复')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await expect(sw).toContainText('只可能发给你这个主号')
  await expect(sw).toContainText('别的号码和群聊一律拦下')
  await page.getByRole('button', { name: '保存 1 项修改' }).click()
  await confirmWithToken(page, '保存修改')
  await expect.poll(() => puts).toEqual([{ path: 'proactive', body: { allow: true, current_token: TEST_TOKEN } }])
  await expect(page.locator('.toast.ok')).toContainText('已允许主动发消息与定时提醒：底层守卫照旧在，只会发给你这个主号')
  allow = true
  await expect(page.getByRole('button', { name: '无未保存修改' })).toBeVisible()

  // 关回去：提示换成关着的那句
  await toggle.click()
  await expect(sw).toContainText('关着：它只在你先开口时回复')
  await page.getByRole('button', { name: '保存 1 项修改' }).click()
  await confirmWithToken(page, '保存修改')
  await expect.poll(() => puts.length).toBe(2)
  expect(puts[1]).toEqual({ path: 'proactive', body: { allow: false, current_token: TEST_TOKEN } })
  await expect(page.locator('.toast.ok').last()).toContainText('已关上主动发消息与定时提醒')
})

test('日常习惯：主动发消息开关和其他开关一起保存时各写各的；守卫那边写失败时留着重试', async ({ page }) => {
  const puts: SettingsPuts[] = []
  let failGuard = true
  await mockSettings(page, { puts })
  await page.unroute('http://127.0.0.1:41731/api/console/guard/proactive')            // 这一条用例要自己控制守卫那边写失败
  await page.route('http://127.0.0.1:41731/api/console/guard/proactive', route => {
    if (route.request().method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { allow_proactive_tools: false } }) })
    puts.push({ path: 'proactive', body: route.request().postDataJSON() })
    return failGuard
      ? route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify({ code: -1, message: 'AstrBot 没有保存成功（500）：boom' }) })
      : route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { allow_proactive_tools: true } }) })
  })
  await page.goto('/#/settings')
  await page.locator('.sw', { hasText: '回复带引用' }).getByRole('switch').click()
  await page.getByTestId('guard-proactive').getByRole('switch').click()
  await page.getByRole('button', { name: '保存 2 项修改' }).click()
  await confirmWithToken(page, '保存修改')
  await expect.poll(() => puts.map(p => p.path)).toEqual(['profile', 'proactive'])          // 中枢配置先写，守卫开关后写
  expect(puts[0].body.platform_settings.reply_with_quote).toBe(true)
  await expect(page.locator('.toast.ok')).toContainText('日常习惯已保存')
  await expect(page.locator('.toast.bad')).toContainText('主动发消息开关保存失败：AstrBot 没有保存成功（500）：boom')
  await expect(page.getByRole('button', { name: '保存 1 项修改' })).toBeVisible()          // 没存下的那一项还留着
  failGuard = false
  await page.getByRole('button', { name: '保存 1 项修改' }).click()
  await confirmWithToken(page, '保存修改')
  await expect.poll(() => puts.length).toBe(3)
  expect(puts[2]).toEqual({ path: 'proactive', body: { allow: true, current_token: TEST_TOKEN } })
  await expect(page.getByRole('button', { name: '无未保存修改' })).toBeVisible()
})

test('日常习惯：读不到守卫开关时不猜默认值——开关灰着，旁边说明原因', async ({ page }) => {
  await mockSettings(page, { proactive: 'down' })
  await page.goto('/#/settings')
  const sw = page.getByTestId('guard-proactive')
  await expect(sw).toBeVisible({ timeout: 15_000 })
  await expect(sw.getByRole('switch')).toBeDisabled()
  await expect(sw.getByRole('switch')).toHaveAttribute('aria-checked', 'false')
  await expect(sw).toContainText('读不到安全守卫的这个开关：AstrBot 不可达')
})

// ---------------------------------------------------------------- Batch H：QQ 互动与素材
// 一张真实的最小 PNG（和单测里的同一份）：文件名→字节的映射，供 setInputFiles 用
const PNG_B64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAyKtBxgAAAABJRU5ErkJggg=='

async function mockQqNative(page: Page) {
  let stickers: Array<Record<string, unknown>> = [{ name: 'happy.png', size: 1234, mtime: 1700000000, emotion: '开心', added_at: 1700000000 }]
  let images: Array<Record<string, unknown>> = []
  const cfg: Record<string, any> = {
    provider_settings: { default_image_caption_provider_id: '' },
  }
  const mediaPuts: Array<{ kind: string; name: string; emotion: string | null }> = []
  const cfgPuts: Array<Record<string, any>> = []
  const deletes: unknown[] = []
  await page.route('http://127.0.0.1:41731/api/console/media/stickers', route => {
    if (route.request().method() !== 'GET') return route.fallback()
    return consoleOk(route, { items: stickers })
  })
  await page.route('http://127.0.0.1:41731/api/console/media/images', route => consoleOk(route, { items: images }))
  await page.route(/^http:\/\/127\.0\.0\.1:41731\/api\/console\/media\/(stickers|images)\/[^/?]+\/emotion$/, route => {
    const kind = route.request().url().includes('/stickers/') ? 'stickers' : 'images'
    const name = decodeURIComponent(/\/media\/(stickers|images)\/([^/]+)\/emotion$/.exec(route.request().url())![2])
    const emotion = route.request().postDataJSON().emotion
    const list = kind === 'stickers' ? stickers : images
    const item = list.find(x => x.name === name)
    if (item) item.emotion = emotion
    mediaPuts.push({ kind, name, emotion })
    return consoleOk(route, { name, emotion })
  })
  await page.route(/^http:\/\/127\.0\.0\.1:41731\/api\/console\/media\/(stickers|images)\/[^/?]+(?:\?.*)?$/, route => {
    const url = new URL(route.request().url())
    const kind = url.pathname.includes('/stickers/') ? 'stickers' : 'images'
    const name = decodeURIComponent(url.pathname.split('/').pop()!)
    if (route.request().method() === 'PUT') {
      const emotion = url.searchParams.get('emotion') || ''
      ;(kind === 'stickers' ? stickers : images).unshift({ name, size: 1024, mtime: 1700000001, emotion, added_at: null })
      mediaPuts.push({ kind, name, emotion: emotion || null })
      return consoleOk(route, { name, emotion })
    }
    if (route.request().method() === 'DELETE') {
      deletes.push(route.request().postDataJSON())
      const list = kind === 'stickers' ? stickers : images
      const idx = list.findIndex(x => x.name === name)
      if (idx < 0) return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ code: -1, message: '没有这张素材' }) })
      list.splice(idx, 1)
      return consoleOk(route, { deleted: name })
    }
    return route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from(PNG_B64, 'base64') })
  })
  await page.route('http://127.0.0.1:41731/api/console/astrbot/config-profiles/default', route => {
    if (route.request().method() === 'PUT') {
      cfgPuts.push({ config: route.request().postDataJSON() })
      return okJson(route, {})
    }
    return okJson(route, { config: cfg })
  })
  await page.route('http://127.0.0.1:41731/api/console/astrbot/providers', r => okJson(r, { providers: [
    { id: 'vision-brain', enable: true, model: 'vlm-x', type: 'openai_chat_completion', api_base: MODEL_BASE },
    { id: 'voice-x', enable: true, type: 'gsv_tts_selfhost' },
  ] }))
  return { lists: () => ({ stickers, images }), mediaPuts, cfgPuts, deletes }
}

test('QQ 互动与素材：就绪卡、表情包上传打标签、改标签与删除都要确认；相册分开管理', async ({ page }) => {
  const m = await mockQqNative(page)
  await qqUp(page)                                   // 不 mock 登录态的话，QQ 页会停在「服务不可达」
  await page.goto('/#/qq')
  const block = page.getByTestId('qq-native')
  await expect(block).toBeVisible({ timeout: 15_000 })
  await expect(block).toContainText('QQ 互动与素材')
  await expect(page.getByText('QQ 空间受控通道', { exact: false })).toHaveCount(0)
  await expect(block).toContainText('表情包素材 1 张')
  await expect(block).toContainText('相册图片 0 张')
  const img = block.locator('.grid img').first()
  await expect(img).toHaveAttribute('src', /\/api\/console\/media\/stickers\/happy\.png$/)

  // 上传：文件名进 URL，情绪标签跟着 query 走
  const fileChooser = page.waitForEvent('filechooser')
  await block.locator('label.up').first().click()
  await (await fileChooser).setFiles([{ name: 'smug.png', mimeType: 'image/png', buffer: Buffer.from(PNG_B64, 'base64') }])
  await expect.poll(() => m.mediaPuts).toEqual([{ kind: 'stickers', name: 'smug.png', emotion: null }])
  await expect(block).toContainText('表情包素材 2 张')

  // 改标签：显式点「存标签」才发请求
  const cell = block.locator('.cell').filter({ has: page.locator('img[alt="smug.png"]') })
  await cell.locator('.tag-in').fill('得意')
  await cell.getByRole('button', { name: '存标签' }).click()
  await expect.poll(() => m.mediaPuts.length).toBe(2)
  expect(m.mediaPuts[1]).toEqual({ kind: 'stickers', name: 'smug.png', emotion: '得意' })

  // 删除要走确认弹窗
  await cell.getByRole('button', { name: '删', exact: true }).click()
  await expect(page.getByText('删除素材「smug.png」？')).toBeVisible()
  await page.getByRole('button', { name: '取消', exact: true }).click()
  expect(m.lists().stickers.length).toBe(2)
  expect(m.deletes).toEqual([])
  await cell.getByRole('button', { name: '删', exact: true }).click()
  await confirmWithToken(page, '删除')
  await expect.poll(() => m.lists().stickers.length).toBe(1)
  expect(m.deletes).toEqual([{ current_token: TEST_TOKEN }])
})

test('识图快捷配置：从已接的大脑里选一个，保存写进 provider_settings；语音类不进候选', async ({ page }) => {
  const m = await mockQqNative(page)
  await qqUp(page)                                   // 不 mock 登录态的话，QQ 页会停在「服务不可达」
  await page.goto('/#/qq')
  const sel = page.getByLabel('识图提供方')
  await expect(sel).toBeVisible({ timeout: 15_000 })
  await expect(sel).toContainText('vision-brain')
  await expect(sel).not.toContainText('voice-x')                        // 语音类提供方不是识图
  await sel.selectOption('vision-brain')
  await page.getByRole('button', { name: '保存', exact: true }).last().click()
  await expect(page.getByRole('alertdialog')).toContainText(MODEL_BASE)
  expect(m.cfgPuts).toEqual([])
  await confirmWithToken(page, '保存识图设置')
  await expect.poll(() => m.cfgPuts.filter(x => x.config).length).toBe(1)
  expect(m.cfgPuts[0].config).toEqual({ provider_settings: { default_image_caption_provider_id: 'vision-brain' },
    expected_models: { 'vision-brain': MODEL_BASE }, current_token: TEST_TOKEN })
})

test('旧市场链接和网页备份只允许查看', async ({ page }) => {
  await page.route(`${MOCK_ORIGIN}/api/console/astrbot/plugins`, r => okJson(r, [{ name: 'vl_guard', display_name: 'QQ 守卫', version: '1', activated: true }]))
  await page.route(`${MOCK_ORIGIN}/api/console/astrbot/backups`, r => okJson(r, { items: [{ filename: 'test-snapshot.zip' }] }))
  await page.goto('/#/plugins?tab=market')
  await expect(page.getByText('QQ 守卫', { exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: '已装插件' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('button', { name: /安装|卸载|启用|停用/ })).toHaveCount(0)
  await page.goto('/#/vault')
  await expect(page.getByText('test-snapshot.zip')).toBeVisible()
  await expect(page.getByText('旧存档只读')).toBeVisible()
  await expect(page.getByRole('button', { name: /恢复|上传备份/ })).toHaveCount(0)
})

test('资料索引：确认实际接收方，取消不上传，确认后只显示已提交', async ({ page }) => {
  const gateway = `${MOCK_ORIGIN}/api/console/astrbot`
  await page.route(`${gateway}/knowledge-bases`, r => okJson(r, { items: [{ kb_id: 'book', kb_name: '合成资料库' }] }))
  await page.route(`${gateway}/knowledge-bases/book`, r => okJson(r, { embedding_provider_id: 'embedding' }))
  await page.route(`${gateway}/knowledge-bases/book/documents`, r => okJson(r, { items: [{ doc_id: 'doc', doc_name: '已有.txt' }] }))
  await page.route(`${gateway}/providers`, r => okJson(r, { providers: [{ id: 'embedding', enable: true, type: 'openai_embedding', api_base: MODEL_BASE }] }))
  const uploads: Array<{ body: string | null; headers: Record<string, string> }> = []
  await page.route(`${MOCK_ORIGIN}/api/console/kb/book/documents/notes.txt`, r => {
    uploads.push({ body: r.request().postData(), headers: r.request().headers() })
    return consoleOk(r, {})
  })
  await page.goto('/#/vault?tab=kb')
  await page.getByRole('button', { name: '文档', exact: true }).click()
  await expect(page.getByText('已有.txt', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '选择文本文件' })).toBeEnabled()
  const file = page.getByRole('dialog').locator('input[type=file]')
  const sample = { name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('synthetic notes') }
  await file.setInputFiles(sample)
  const verify = page.getByRole('alertdialog')
  await expect(verify).toContainText(MODEL_BASE)
  await verify.getByRole('button', { name: '取消' }).click()
  await expect(verify).toHaveCount(0)
  expect(uploads).toEqual([])
  await file.setInputFiles(sample)
  await confirmWithToken(page, '提交索引')
  await expect(page.locator('.toast.ok')).toContainText('已提交索引，尚未确认完成')
  expect(uploads).toHaveLength(1)
  expect(uploads[0]).toMatchObject({ body: 'synthetic notes', headers: { 'x-vl-current-token': TEST_TOKEN,
    'x-vl-embedding-provider': 'embedding', 'x-vl-embedding-endpoint': MODEL_BASE } })
})

test('轻办公：控制台可读取，QQ 默认未授权；授权撤销和另存都要求重输口令', async ({ page }) => {
  let qq = false
  const config: unknown[] = []
  const ops: unknown[] = []
  await page.route(`${MOCK_ORIGIN}/api/console/dsh/status`, r => consoleOk(r, { configured: true, state: 'ready', qq_enabled: qq, evidence: '合成办公目录就绪' }))
  await page.route(`${MOCK_ORIGIN}/api/console/dsh/config`, r => {
    const body = r.request().postDataJSON()
    config.push(body)
    qq = body.qq_enabled
    return consoleOk(r, { qq_enabled: qq, detail: qq ? '已授权只读' : '已撤销' })
  })
  await page.route(`${MOCK_ORIGIN}/api/console/dsh/office`, r => {
    const body = r.request().postDataJSON()
    ops.push(body)
    return consoleOk(r, { result: body.op === 'inspect' ? { summary: '合成文档' } : { path: '_virtual_lover_out/copy.csv' } })
  })
  await page.goto('/#/dsh')
  const work = page.getByTestId('office-workspace')
  await expect(work).toContainText('未授权')
  await work.getByLabel('文件相对路径').fill('test.csv')
  await work.getByRole('button', { name: '运行' }).click()
  await expect(page.getByTestId('office-result')).toContainText('合成文档')
  expect(ops).toEqual([{ op: 'inspect', path: 'test.csv' }])
  await work.getByRole('button', { name: '授权 QQ 只读' }).click()
  await expect(page.getByRole('alertdialog')).toContainText('QQ 不会获得写入权限')
  expect(config).toEqual([])
  await confirmWithToken(page, '授权只读')
  await work.getByRole('button', { name: '撤销授权' }).click()
  await confirmWithToken(page, '确认撤销')
  await expect(work).toContainText('未授权')
  expect(config).toEqual([{ qq_enabled: true, current_token: TEST_TOKEN }, { qq_enabled: false, current_token: TEST_TOKEN }])
  await work.getByLabel('操作').selectOption('export')
  await work.getByRole('button', { name: '另存副本' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: '取消' }).click()
  expect(ops).toHaveLength(1)
  await work.getByRole('button', { name: '另存副本' }).click()
  await confirmWithToken(page, '另存副本')
  await expect(page.getByTestId('office-result')).toContainText('data/office/_virtual_lover_out/copy.csv')
  expect(ops[1]).toEqual({ op: 'export', path: 'test.csv', current_token: TEST_TOKEN })
})

test('门锁轮换：读取只返回配置状态，不能清空或不经确认换锁', async ({ page }) => {
  const sent: unknown[] = []
  await page.route(`${MOCK_ORIGIN}/api/console/gate/token`, r => {
    if (r.request().method() === 'PUT') sent.push(r.request().postDataJSON())
    return consoleOk(r, { enabled: true })
  })
  await page.goto('/#/settings?tab=system')
  const save = page.getByRole('button', { name: '保存新口令' })
  await expect(save).toBeDisabled()
  const field = page.locator('input[type=password]').first()
  await expect(field).toHaveValue('')
  const next = 'synthetic-rotated-token'
  await field.fill(next)
  await save.click()
  expect(sent).toEqual([])
  await confirmWithToken(page, '更换口令')
  await expect(page.locator('.toast.ok')).toContainText('其他会话需重新解锁')
  expect(sent).toEqual([{ token: next, current_token: TEST_TOKEN }])
  await expect(field).toHaveValue('')
})
