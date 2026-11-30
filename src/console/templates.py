"""Local console HTML templates."""

_GATE_HTML = """<!doctype html><html lang=zh><meta charset=utf-8>
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hello 小窝 · 敲敲门</title>
<style nonce="<!--NONCE-->">
body{background:radial-gradient(820px 600px at 14% 10%,rgba(148,214,255,.42),transparent 62%),radial-gradient(780px 580px at 88% 88%,rgba(198,192,255,.40),transparent 60%),#f9fbff;color:#1e293b;font-family:"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;display:grid;place-items:center;height:100vh;margin:0}
.card{background:rgba(255,255,255,.86);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);border:1px solid rgba(255,255,255,.95);border-radius:24px;padding:42px 38px 36px;width:min(410px,90vw);text-align:center;box-shadow:0 16px 48px -16px rgba(68,116,172,.18)}
.brand{display:inline-flex;align-items:center;gap:14px;margin-bottom:26px}
.logo{width:54px;height:54px;border-radius:16px;background:linear-gradient(145deg,#e4f4ff,#eef0ff);display:grid;place-items:center;box-shadow:0 6px 18px -6px rgba(59,150,212,.28)}
h1{font-size:28px;margin:0;font-weight:800;letter-spacing:-.02em;color:#1e293b}
h1 span{background:linear-gradient(120deg,#3b96d4 0%,#6a8cf0 55%,#9b82f3 100%);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.field{background:#f1f5f9;border-radius:14px;padding:10px 16px;text-align:left;transition:box-shadow .18s,background .18s}
.field:focus-within{background:#fff;box-shadow:0 0 0 2px rgba(59,150,212,.38)}
.field label{display:block;font-size:11px;color:#64748b;margin-bottom:2px;font-weight:600}
input{width:100%;box-sizing:border-box;border:0;background:transparent;color:#1e293b;font-size:15px;outline:none;padding:2px 0}
.tip{color:#64748b;font-size:12px;margin:14px 0 22px;line-height:1.6}
.init-box{margin:14px 0 18px;padding:12px 14px;border-radius:14px;background:linear-gradient(135deg,rgba(82,172,236,.10),rgba(130,138,242,.10));border:1px solid rgba(59,150,212,.22);text-align:left}
.init-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.init-tag{font-size:11px;font-weight:700;color:#2b7db8;background:rgba(59,150,212,.14);padding:2px 8px;border-radius:999px;flex:none}
.init-top code{font-family:ui-monospace,Consolas,monospace;font-size:13px;font-weight:700;color:#1e293b;word-break:break-all;flex:1;min-width:100px;user-select:all}
.fill-btn{width:auto;padding:5px 11px;border:0;border-radius:999px;background:#fff;color:#2b7db8;font-size:12px;font-weight:700;cursor:pointer;box-shadow:0 2px 8px -2px rgba(59,150,212,.25);flex:none;transition:transform .14s,background .14s}
.fill-btn:hover{background:#eff7ff;filter:none;transform:translateY(-1px)}
.init-sub{margin-top:8px;font-size:11.5px;color:#64748b;line-height:1.55}
button.go-btn{width:100%;padding:13px;border:0;border-radius:999px;background:linear-gradient(135deg,#52acec,#3b96d4 56%,#6c8bf0);color:#fff;font-size:15px;font-weight:700;cursor:pointer;box-shadow:0 10px 24px -8px rgba(59,150,212,.52);transition:transform .14s,filter .14s}
button.go-btn:hover{filter:brightness(1.04);transform:translateY(-1px)}
button.go-btn:active{transform:translateY(1px)}
.err{color:#e15568;font-size:12px;margin-top:12px;min-height:1em}
</style></head><body><div class=card>
<div class=brand>
  <div class=logo><svg width="34" height="34" viewBox="0 0 48 48" fill="none"><ellipse cx="22" cy="24" rx="13" ry="10" fill="url(#fg)"/><path d="M33 24 L43 16 Q41 24 43 32 Z" fill="#6a8cf0"/><circle cx="16" cy="22" r="2.3" fill="#fff"/><circle cx="15.5" cy="21.6" r="1.1" fill="#1e293b"/><circle cx="10" cy="14" r="2.2" fill="#93d5ff" opacity=".8"/><circle cx="15" cy="9" r="1.4" fill="#b8b8ff" opacity=".8"/><defs><linearGradient id="fg" x1="9" y1="14" x2="35" y2="34" gradientUnits="userSpaceOnUse"><stop stop-color="#60c3f7"/><stop offset="1" stop-color="#6a8cf0"/></linearGradient></defs></svg></div>
  <h1>Hello <span>小窝</span></h1>
</div>
<form id=gate autocomplete=off>
<div class=field><label for=k>访问口令</label><input id=k type=password required maxlength=64 placeholder="输入访问口令" autofocus></div>
<!--GATE_HINT-->
<button class="go-btn" type=submit>解锁</button><div class=err id=e role=alert></div></form>
<script nonce="<!--NONCE-->">
const form = document.getElementById('gate'), input = document.getElementById('k'), error = document.getElementById('e');
const button = form.querySelector('button');
form.addEventListener('submit', async event => {
  event.preventDefault(); if (button.disabled) return;
  button.disabled = true;
  const body = JSON.stringify({token: input.value}); input.value = '';
  try {
    const r = await fetch('/api/console/gate', {method:'POST', headers:{'Content-Type':'application/json'}, body, redirect:'error', signal:AbortSignal.timeout(10000)});
    if (r.ok) {
      try { sessionStorage.removeItem('vl-lock-reloaded'); } catch {}
      location.reload(); return;
    }
    const j = await r.json().catch(() => ({})); error.textContent = j.message || '口令未通过验证';
  } catch { error.textContent = '暂时无法验证口令'; }
  button.disabled = false; input.focus();
});
</script>
</div></body></html>"""


def render_gate_html(configured: bool, nonce: str) -> str:
    hint = ('<p class="tip">在本机 PowerShell 中运行 scripts/console-token.ps1 查看口令。</p>' if configured
            else '<p class="tip">控制台配置缺失或无效。请按运维文档在本机恢复口令，网页不能初始化口令。</p>')
    return _GATE_HTML.replace("<!--GATE_HINT-->", hint).replace("<!--NONCE-->", nonce)


# 前端构建产物（web/dist）缺失时的占位页。
_PLACEHOLDER = """<!doctype html><html lang=zh><meta charset=utf-8>
<title>小窝总控 · 控制台</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<body style="background:#f3f7f9;color:#1c2d38;font-family:system-ui;padding:48px">
<h1>控制台前端缺失</h1>
<p>后端已在运行：<a style="color:#3b96d4" href=/api/console/status>/api/console/status</a></p>
<p>但没有找到前端构建产物（web/dist）——发行包不完整，请重新解压，或重新运行 安装.bat。</p>"""
