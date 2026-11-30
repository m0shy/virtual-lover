// 产品语言层：技术名 → 自然直观的生态舱语言。
// 主界面零底层技术术语（诊断抽屉与技术细节折叠除外）。所有页面统一从这里取名。

// ---- 大脑（provider）----
export interface BrainMeta { name: string; kind: '云端大脑' | '本地大脑' | '记忆引擎' | '语音通道'; provider: string }

export function isVoiceProvider(p: { type?: string; provider_type?: string }): boolean {
  const t = `${p.type || ''} ${p.provider_type || ''}`.toLowerCase()
  return t.includes('tts') || t.includes('stt') || t.includes('speech') || t.includes('gsv_')
}

export function brainMeta(p: { id?: string; api_base?: string; model?: string; type?: string; provider_type?: string }): BrainMeta {
  const base = (p.api_base || '').toLowerCase()
  const type = (p.type || '').toLowerCase()
  if (isVoiceProvider(p)) return { name: p.id || '本地语音通道', kind: '语音通道', provider: type.includes('gsv') ? 'GPT-SoVITS 本地声线' : '语音合成' }
  if (type.includes('embedding')) return { name: '记忆引擎', kind: '记忆引擎', provider: '长期记忆检索' }
  if (base.includes('volces.com') || base.includes('ark.')) return { name: '云端大脑 · 豆包', kind: '云端大脑', provider: '火山方舟' }
  if (base.includes('deepseek')) return { name: '云端大脑 · DeepSeek', kind: '云端大脑', provider: 'DeepSeek' }
  if (base.includes(':8002') || base.includes('localhost') || base.includes('127.0.0.1') || base.includes('host.docker.internal'))
    return { name: '本地大脑 · 本机模型', kind: '本地大脑', provider: '运行在本机' }
  if (base) return { name: '云端大脑', kind: '云端大脑', provider: 'OpenAI 兼容' }
  return { name: '大脑', kind: '云端大脑', provider: '' }
}

// ---- 工具名词典（AstrBot 内置工具 + 捆绑技能带来的工具，另有兜底规则）----
interface ToolZh { zh: string; group: string; desc?: string }
const TOOL_DICT: Record<string, ToolZh> = {
  // 联网搜索系
  anysearch_search: { zh: '网页搜索', group: '联网搜索', desc: '实时检索网页信息来回答问题' },
  anysearch_batch_search: { zh: '多路搜索', group: '联网搜索', desc: '一次并行查多个关键词' },
  anysearch_extract: { zh: '网页精读', group: '联网搜索', desc: '把网页正文完整提取出来细读' },
  // 记忆
  memory_companion_recall: { zh: '想起往事', group: '记忆', desc: '自动唤醒与当前话题相关的长期记忆' },
  memory_companion_query: { zh: '按需回想', group: '记忆', desc: '分步翻找记忆：查关联、搜原话、顺线索追踪' },
  memory_companion_discover_sources: { zh: '找旧话题', group: '记忆', desc: '从过往对话里找出可能相关的记忆来源' },
  memory_companion_sources: { zh: '翻原话', group: '记忆', desc: '记不清细节时直接回看当时的原话' },
  memory_companion_navigate: { zh: '顺藤摸瓜', group: '记忆', desc: '沿着某条记忆的线索再往深处翻一步' },
  memory_companion_events: { zh: '理时间线', group: '记忆', desc: '把零散事件去重、按日期排序并汇总计数' },
  memory_companion_remember: { zh: '记住', group: '记忆', desc: '把值得留存的事写进长期记忆' },
  memory_companion_core_memory: { zh: '核心约定', group: '记忆', desc: '维护必须长期牢记的重要约定与事实' },
  memory_companion_person_weight: { zh: '关系权重', group: '记忆', desc: '查看或调整对话对象在记忆里的权重' },
  memory_companion_note_create: { zh: '记笔记', group: '记忆', desc: '给自己记一条状态、想法或草稿便签' },
  memory_companion_note_read: { zh: '翻笔记', group: '记忆', desc: '翻看自己留下的便签与记录' },
  memory_companion_note_delete: { zh: '清笔记', group: '记忆', desc: '删掉已经过期的便签' },
  // 电脑助手（只读使用 DeepSeek Harness）
  dsh_research: { zh: '查资料', group: '电脑助手', desc: '联网查资料并整理成清晰结论' },
  // QQ 原生互动（vl_qq_native，只在主号私聊里生效）
  qq_react_emoji: { zh: '贴表情回应', group: 'QQ 互动', desc: '给主人刚发的消息贴一个 QQ 表情回应' },
  qq_send_sticker: { zh: '发表情包', group: 'QQ 互动', desc: '从本机表情包素材库挑一张发到 QQ 私聊' },
  qq_poke_master: { zh: '戳一戳', group: 'QQ 互动', desc: '在 QQ 里戳一戳主人（有冷却，不会连续戳）' },
  qq_send_like: { zh: '点赞名片', group: 'QQ 互动', desc: '给主人的 QQ 名片点赞（一次最多 10 个）' },
  qq_send_local_image: { zh: '发图片', group: 'QQ 互动', desc: '把本机相册里的图片发给主人' },
  dsh_read_file: { zh: '看文件', group: '电脑助手', desc: '只读查看指定目录里的文件并总结' },
  dsh_find_files: { zh: '找文件', group: '电脑助手', desc: '在白名单目录里按关键词或后缀查找文件路径' },
  dsh_summarize: { zh: '提炼要点', group: '电脑助手', desc: '把长文本、文件或网页提炼成要点' },
  dsh_advise: { zh: '出主意', group: '电脑助手', desc: '基于指定目录里的材料给出有据建议' },
  office_inspect: { zh: '看文档', group: '电脑助手', desc: '查看白名单目录里的文档或表格并给出摘要' },
  office_calculate: { zh: '算表格', group: '电脑助手', desc: '对表格的一列做确定性的求和、平均、最小、最大、计数' },
  office_export_csv: { zh: '导出表格', group: '电脑助手', desc: '把表格导出成新的 CSV 副本，原文件不动' },
  dsh_test: { zh: '联调测试', group: '电脑助手', desc: '控制台发起的只读联调测试' },
  web_search_serpapi: { zh: '网页搜索', group: '联网搜索' },
  web_search_tavily: { zh: '网页搜索', group: '联网搜索' },
  web_search_bocha: { zh: '网页搜索', group: '联网搜索' },
  web_search_brave: { zh: '网页搜索', group: '联网搜索' },
  web_search_firecrawl: { zh: '网页搜索', group: '联网搜索' },
  web_search_baidu: { zh: '网页搜索', group: '联网搜索' },
  web_search_exa: { zh: '网页搜索', group: '联网搜索' },
  web_search_anysearch: { zh: '网页搜索', group: '联网搜索' },
  web_search_deepseek: { zh: '网页搜索', group: '联网搜索' },
  image_search_serpapi: { zh: '图片搜索', group: '联网搜索' },
  finance_search_serpapi: { zh: '财经搜索', group: '联网搜索' },
  scholar_search_serpapi: { zh: '学术搜索', group: '联网搜索' },
  tavily_extract_web_page: { zh: '网页精读', group: '联网搜索' },
  firecrawl_extract_web_page: { zh: '网页精读', group: '联网搜索' },
  deepseek_fetch_web_page: { zh: '网页精读', group: '联网搜索' },
  exa_get_contents: { zh: '网页精读', group: '联网搜索' },
  astr_kb_search: { zh: '查资料库', group: '联网搜索', desc: '先检索读过的资料书架再回答' },
  // 文件系
  astrbot_file_read_tool: { zh: '读文件', group: '文件', desc: '打开并阅读本机文件' },
  astrbot_file_write_tool: { zh: '写文件', group: '文件' },
  astrbot_file_edit_tool: { zh: '改文件', group: '文件' },
  astrbot_grep_tool: { zh: '找内容', group: '文件', desc: '在多个文件里检索特定片段' },
  astrbot_upload_file: { zh: '收文件', group: '文件' },
  astrbot_download_file: { zh: '发文件', group: '文件' },
  // 代码与命令
  astrbot_execute_ipython: { zh: '跑代码', group: '代码', desc: '运行代码片段并生成结果' },
  astrbot_execute_python: { zh: '跑代码', group: '代码' },
  astrbot_execute_shell: { zh: '跑命令', group: '代码', desc: '执行系统命令' },
  astrbot_shell_session: { zh: '命令台', group: '代码', desc: '保持状态的连续命令行' },
  astrbot_get_execution_history: { zh: '翻执行记录', group: '代码' },
  astrbot_annotate_execution: { zh: '批注执行', group: '代码' },
  // 浏览器/电脑
  astrbot_cua_screenshot: { zh: '看屏幕', group: '电脑操作', desc: '观察当前屏幕上的画面' },
  astrbot_cua_mouse_click: { zh: '点鼠标', group: '电脑操作' },
  astrbot_cua_keyboard_type: { zh: '打字', group: '电脑操作' },
  astrbot_execute_browser: { zh: '开网页', group: '电脑操作', desc: '代为打开并浏览网页' },
  astrbot_execute_browser_batch: { zh: '批量开网页', group: '电脑操作' },
  astrbot_run_browser_skill: { zh: '网页技能', group: '电脑操作' },
  // 技能工坊（实验）
  astrbot_create_skill_payload: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_get_skill_payload: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_create_skill_candidate: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_list_skill_candidates: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_evaluate_skill_candidate: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_promote_skill_candidate: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_list_skill_releases: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_rollback_skill_release: { zh: '技能工坊', group: '技能工坊（实验）' },
  astrbot_sync_skill_release: { zh: '技能工坊', group: '技能工坊（实验）' },
  // 消息与日程
  send_message_to_user: { zh: '主动发声', group: '交流', desc: '主动经 QQ 发来一条消息' },
  get_group_message_history: { zh: '翻群聊记录', group: '交流' },
  future_task: { zh: '定闹钟', group: '交流', desc: '到点提醒自己处理一件事' },
}

export function toolZh(name: string): ToolZh {
  if (TOOL_DICT[name]) return TOOL_DICT[name]
  const raw = name.replace(/^(astrbot_|anysearch_|astr_)/, '').replace(/_/g, ' ')
  return { zh: raw || name, group: '其他' }
}

export interface ToolInfo {
  name: string; description?: string; active?: boolean; readonly?: boolean
  origin?: string; origin_name?: string
  builtin_config_statuses?: Array<{ conf_id: string; enabled: boolean }>
}

export const toolLive = (t: ToolInfo) =>
  t.active !== false && (t.builtin_config_statuses || []).every(s => s.enabled)

export const isWebSearch = (name: string) => /^(anysearch_search|web_search_[a-z]+)$/.test(name)
