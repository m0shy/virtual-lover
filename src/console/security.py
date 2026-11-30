r"""控制台的安全规则与脱敏工具：纯函数 + 常量，只依赖 Python 标准库。

从 server.py 拆出。这里不能相对导入，也不能 import server：server.py 有两种加载方式——
容器里是包模块 console.server，单测里是按文件路径直接加载的单文件（__package__ 为空）。
"""
from __future__ import annotations

import posixpath
import re
from urllib.parse import unquote

# 安全世界（2026-11-03 第三轮审查 S1/S2）：壳仅回环使用——Host 白名单挡 DNS rebinding；
# 变更类 /api/console/* 再查 Origin。回环绑定本身不是辩护，rebinding 可远程触达裸奔 API。
_ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost", "[::1]"}
# 修（审查 P1-7）：Host 白名单允许 [::1] 但 Origin 白名单漏了它——经 http://[::1]:8080
# 访问时所有变更类 POST 全 403。三个 host 形态与端口 8080 组合全量放行。
_ALLOWED_ORIGINS = {"http://127.0.0.1:8080", "http://localhost:8080", "http://[::1]:8080"}


def _host_ok(host: str) -> bool:
    match = re.fullmatch(r"(127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?", host, flags=re.I)
    return bool(match and (match[2] is None or 1 <= int(match[2]) <= 65535))


HOP_HEADERS = {"content-length", "transfer-encoding", "connection", "keep-alive",
               "proxy-authenticate", "proxy-authorization", "te", "trailers",
               "upgrade", "host", "accept-encoding"}

# 响应侧必须剥掉：我们重构成响应体（注入/流转），长度与编码头一律由本层重产生。
# 2026-11-03 S2 排障实录：上游 gzip 头+已解压明文体 → 浏览器解压失败（IAB -330）。
# content-security-policy 也必须剥：修容脚本是内联注入的，上游 CSP 会把它拦掉。
STRIP_RESP_HEADERS = HOP_HEADERS | {"content-encoding",
                                    "x-frame-options", "content-security-policy"}

# 修（审查 A2）：网关脱敏——providers/provider-sources 的 JSON 响应携带明文 key，
# 实测原样送达浏览器（违反本壳「凭据永不出现在浏览器」的自有原则）。前端只消费
# key 的存在性（Tune 密钥真话表按 presence 判断），掩码不破坏任何功能。
# ⚠ 只对这两个路径做：config-profiles 等端点存在「GET→编辑→PUT 回写」环路，
# 掩码值被写回会摧毁真实密钥。
_SENSITIVE_FIELDS = {"key", "api_key", "apikey", "secret", "token", "password", "access_token", "current_token",
                     "credential", "authorization", "read_token", "write_token", "office_read_token", "ws_reverse_token"}


def _mask_keys(node) -> None:
    """递归打码敏感字段（list 逐项 / str 整体），保留字段形态供前端判存在性。"""
    if isinstance(node, dict):
        for k, v in node.items():
            lk = str(k).lower()
            if lk in _SENSITIVE_FIELDS:
                node[k] = ["****" if x else "" for x in v] if isinstance(v, list) else "****" if v else ""
            else:
                _mask_keys(v)
    elif isinstance(node, list):
        for x in node:
            _mask_keys(x)


def _normalize_proxy_path(rest: str) -> tuple[str, bool]:
    """把路由拿到的路径规范化，返回（规范化后的路径, 是否含 ..）。

    反斜杠当斜杠看（解码出来的也算：每一轮解码之后再替换一次）；百分号编码循环解码到不再变化
    （最多 5 轮），%2e%2e、%252e%252e、..%5c 这类写法才躲不过检查；解码前后只要有一段正好是 .. 就判为
    穿越。最后用 posixpath.normpath 折叠：/api/./Debug 和 /api/foo/../Debug 都变成 /api/Debug。
    只用它来做判断，转发给上游的仍然是原路径——解码后的路径里空格、%2F 这类字符的含义已经变了。"""
    slashed = rest.replace("\\", "/")
    decoded = slashed
    for _ in range(5):
        once = unquote(decoded).replace("\\", "/")
        if once == decoded:
            break
        decoded = once
    has_dotdot = ".." in slashed.split("/") or ".." in decoded.split("/")
    return posixpath.normpath("/" + decoded.lstrip("/")), has_dotdot


def _is_napcat_debug(rest: str) -> bool:
    """路径是不是 NapCat 的 /api/Debug/…：那是能执行任意 OneBot 动作的接口。
    不分大小写；/api/./Debug、/api/foo/../Debug、多次编码的 %44ebug 都算；带 .. 的一律算。"""
    norm, has_dotdot = _normalize_proxy_path(rest)
    if has_dotdot:
        return True
    parts = [p for p in norm.lower().split("/") if p]
    return len(parts) >= 2 and parts[0] == "api" and parts[1] == "debug"


CHAT_SESSION = "webchat!astrbot!console_lab"
_ID = r"[^/?#%\\\x00-\x1f\x7f]{1,160}"
_KB_ID = r"[A-Za-z0-9_-]{1,120}"
_ASTRBOT_ROUTES = {
    "GET": (
        r"stats(?:/(?:version|storage|start-time|provider-tokens))?", r"logs/(?:live|history)",
        r"bots(?:/stats)?", r"providers", r"provider-sources", r"personas", r"plugins", r"tools", r"skills",
        r"config-profiles/default", rf"conversations(?:/{_ID})?", r"backups",
        rf"knowledge-bases(?:/{_KB_ID}(?:/documents)?)?", r"cron/jobs",
    ),
    "POST": (r"chat", rf"chat/sessions/{CHAT_SESSION}/stop", r"personas", r"providers", r"provider-sources",
             rf"providers/{_ID}/test", r"knowledge-bases", r"stats/storage/cleanup"),
    "PUT": (rf"personas/{_ID}", r"config-profiles/default"),
    "PATCH": (rf"providers/{_ID}/enabled",),
    "DELETE": (rf"chat/sessions/{CHAT_SESSION}", rf"(?:personas|providers|conversations)/{_ID}",
               rf"knowledge-bases/{_KB_ID}(?:/documents/{_KB_ID})?", rf"cron/jobs/{_ID}"),
}
_ASTRBOT_ROUTES = {method: tuple(re.compile(p) for p in paths) for method, paths in _ASTRBOT_ROUTES.items()}
def allowed_astrbot_path(method: str, path: str) -> bool:
    if any(part in ("", ".", "..") for part in path.split("/")):
        return False
    return any(p.fullmatch(path) for p in _ASTRBOT_ROUTES.get("GET" if method == "HEAD" else method, ()))


def _tail_only(value) -> str:
    """只留 QQ 号的后 4 位。"""
    text = str(value if value is not None else "").strip()
    return text[-4:] if len(text) >= 4 else ""


# ---------------------------------------------------------------- 日志脱敏
# 诊断屏要展示 AstrBot 与控制台自己的日志尾巴。日志里会出现模型 Key、桥的访问口令、QQ 号，
# 出接口前统一打码。模式只编译一次：每个请求要过 60 行日志，不能每行重新编译。
# 值至少 4 个字符才打码：免得把 "token=1" 这类开关量也糊掉。
_LOG_SECRET_PATTERNS: tuple = (
    # sk- 后面跟完整 Key：留前缀，看得出这里原本是个 Key
    (re.compile(r"sk-[A-Za-z0-9]{6}[A-Za-z0-9]+"), "sk-****"),
    # 火山引擎 Ark 的 Key
    (re.compile(r"(ark-[A-Za-z0-9-]{8})[A-Za-z0-9-]+"), "****"),
    # Authorization 头落进了日志
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1****"),
    # key=value / key: value 形式的凭据字段（JSON 那种带引号的键不在这一条的范围内）
    (re.compile(r"(?i)((?:access_token|token|api_key|apikey|password|secret)\s*[=:]\s*)[^\s&\"',;]{4,}"), r"\1****"),
    (re.compile(r'''(?i)((?:"|')(?:key|api_key|apikey|access_token|current_token|read_token|write_token|token|password|secret|credential)(?:"|')\s*:\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\[[^\]\r\n]*\])'''), r'\1"****"'),
    (re.compile(r"(?i)(X-VL-(?:Current-|Office-)?Token\s*:\s*)\S+"), r"\1****"),
)


def mask_sensitive_log(line: str, qq_numbers: list[str] | tuple[str, ...] = ()) -> str:
    """给一行日志打码，返回新字符串（不改动入参）。

    模型 Key、Bearer 凭据、凭据字段、桥的口令头一律打码。qq_numbers 是本机出现过的 QQ 号：
    8 位及以上留前 6 位，5~7 位留前 2 位，其余换成 ****。
    """
    for pattern, replacement in _LOG_SECRET_PATTERNS:
        line = pattern.sub(replacement, line)
    # 长的先替换：一个号是另一个号的前缀时，短的不会先把长的截断
    for n in sorted({x for x in qq_numbers if x}, key=len, reverse=True):
        if len(n) >= 8:
            line = line.replace(n, n[:6] + "****")
        elif len(n) >= 5:
            line = line.replace(n, n[:2] + "****")
    return line
