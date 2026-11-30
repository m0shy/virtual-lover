// 写剪贴板。优先用浏览器接口（要安全上下文，而且得是用户手势里触发）；它不可用或被拒绝时退回老办法。
// 成功返回 true——调用方据此决定提示什么，不要默默失败。

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch { /* 没权限、不是安全上下文、或者根本没有这个接口：换下面的办法 */ }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')                 // 只读：移动端别弹出键盘
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok
  } catch {
    return false
  }
}
