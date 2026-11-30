// 二维码绘制库（约 25KB）只在真要扫码时才加载：QQ 已在线的用户永远用不到它。
type QrLib = typeof import('qrcode')
let loading: Promise<QrLib> | null = null

/** 把文本画成二维码，返回可直接放进 <img src> 的 data URL；画不出来返回空串。 */
export async function qrDataUrl(text: string, width: number): Promise<string> {
  loading ??= import('qrcode')
  try {
    const mod = await loading
    // 这个包是 CommonJS 的：打包后 default 和具名导出都有，类型声明里只有具名的那一套，两边都认
    const QRCode: Pick<QrLib, 'toDataURL'> = (mod as { default?: QrLib }).default ?? mod
    return await QRCode.toDataURL(text, { width, margin: 1 })
  } catch {
    loading = null                  // 下次要用时重新取（比如分包刚失效、页面刷新过之后）
    return ''
  }
}
