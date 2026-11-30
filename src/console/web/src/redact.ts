// 复制到剪贴板之前的脱敏。服务端出口（mask_sensitive_log）已经打过一遍码，这里是浏览器这边的第二道：
// 日志和诊断摘要常被原样贴到别处求助，别让 Key、口令跟着出去。
// 只认形态明确的凭据；别的数字、路径、地址原样保留，免得把有用的线索也抹掉。
const RULES: Array<[RegExp, string]> = [
  [/\bsk-[A-Za-z0-9]{8,}/g, 'sk-****'],
  [/\bark-[A-Za-z0-9-]{8,}/g, 'ark-****'],
  [/\bBearer\s+[A-Za-z0-9._\-]{8,}/gi, 'Bearer ****'],
  // key = value / "key": "value" 形式的凭据字段。值至少 4 个字符才算，免得把 token=0 这类开关量也糊掉
  [/((?:access_token|api_key|apikey|token|secret|password|authorization)"?\s*[:=]\s*"?)[^\s"'&,;}]{4,}/gi, '$1****'],
  // 连接地址里的令牌查询参数，例如 NapCat 反连时使用的参数。
  [/([?&]token=)[^&\s"']+/gi, '$1****'],
]
// QQ 号：只打码明确标了是 QQ 号的（「QQ 123456789」「user_id: 123456789」），8 位以上留前 6 位，其余留前 2 位
const QQ = /((?:QQ\s*号?|小号|主号|user_id|uin)\s*[:：()（]?\s*)([1-9]\d{4,10})\b/gi

export function redact(text: string): string {
  let out = text
  for (const [pattern, replacement] of RULES) out = out.replace(pattern, replacement)
  return out.replace(QQ, (_m, lead: string, num: string) => lead + num.slice(0, num.length >= 8 ? 6 : 2) + '****')
}
