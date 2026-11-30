r"""统一控制台后端（FastAPI）。

职责：
  1. 托管前端：web/dist（Vue 构建产物）占根路径；
  2. 状态真话：/api/console/status 与 /api/console/diagnose —— 每一项状态只来自正向探针，
     探不到就说探不到；
  3. 网关：/api/console/astrbot/*、/api/console/napcat/* —— 服务端持有上游凭据自动登录并续期，
     浏览器永远接触不到面板密码与模型 Key；
  4. 提供本地登录和轻办公接口；不代理上游管理页面或 WebSocket。

运行形态是容器（Dockerfile + docker-compose.yml），宿主端口只发布在回环。可写挂载限于
控制台状态、设置、日志、素材与试聊临时目录；轻办公另存由独立服务执行。

安全规则与脱敏在同目录的 security.py，登录模板在 templates.py。
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
import weakref
from contextlib import asynccontextmanager
from functools import wraps
from pathlib import Path
from typing import Any, AsyncIterator, Optional
from urllib.parse import quote, urlencode, urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse

# The image copies the same policy used by the tools and AstrBot images.
if __package__ == "console":
    from .model_policy import model_base
    from .model_policy import model_options_allowed as _model_options_allowed
else:
    from scripts.model_policy import model_base
    from scripts.model_policy import model_options_allowed as _model_options_allowed

# 同目录的 security / templates：容器里本文件是包模块 console.server，走相对导入；单测和开发时
# 直跑是按文件路径加载的单文件（__package__ 为空），相对导入会失败，这时把所在目录加进
# sys.path 再按顶层模块导入。两种方式加载到的是同一份代码。
# _ALLOWED_HOSTNAMES、_SENSITIVE_FIELDS、_GATE_HTML 本文件自己不用，但拆分前它们都是 server 的
# 属性，照旧从这里导出（F401 即为此豁免）。
try:
    from . import office_api
    from .extras import build_router as _build_extra_router  # noqa: F401
    from .guard_probe import probe_guard as _probe_guard  # noqa: F401
    from .jobs import JobRegistry, JobStoreError
    from .security import (  # noqa: F401
        _ALLOWED_HOSTNAMES,
        _SENSITIVE_FIELDS,
        CHAT_SESSION,
        _host_ok,
        _mask_keys,
        _normalize_proxy_path,
        _tail_only,
        allowed_astrbot_path,
        mask_sensitive_log,
    )
    from .templates import (  # noqa: F401
        _GATE_HTML,
        _PLACEHOLDER,
        render_gate_html,
    )
except ImportError:
    _dir = str(Path(__file__).resolve().parent)
    if _dir not in sys.path:
        sys.path.insert(0, _dir)
    import office_api
    from extras import build_router as _build_extra_router  # type: ignore[no-redef]  # noqa: F401
    from guard_probe import probe_guard as _probe_guard  # type: ignore[no-redef]  # noqa: F401
    from jobs import JobRegistry, JobStoreError  # type: ignore[no-redef]
    from security import (  # type: ignore[no-redef]  # noqa: F401
        _ALLOWED_HOSTNAMES,
        _SENSITIVE_FIELDS,
        CHAT_SESSION,
        _host_ok,
        _mask_keys,
        _normalize_proxy_path,
        _tail_only,
        allowed_astrbot_path,
        mask_sensitive_log,
    )
    from templates import (  # type: ignore[no-redef]  # noqa: F401
        _GATE_HTML,
        _PLACEHOLDER,
        render_gate_html,
    )

# ---------------------------------------------------------------- 路径与常量
ROOT = Path(__file__).resolve().parents[2]          # 仓库根（容器内为 /srv）
CONSOLE_DIR = Path(__file__).resolve().parent
DIST = CONSOLE_DIR / "web" / "dist"
_version_file = CONSOLE_DIR / "VERSION"
VERSION = _version_file.read_text(encoding="utf-8").strip() if _version_file.is_file() else "dev"

DATA = ROOT / "data"                                 # 用户数据根（不入库）
JOBS = JobRegistry(DATA / "console" / "jobs.json")     # 长任务登记表
STATE_FILE = DATA / "console" / "state.json"             # 向导进度：本服务唯一会写的文件
CONSOLE_CONFIG = DATA / "config" / "console.json"    # 控制台自身配置：面板凭据 / 访问口令
ASTRBOT_CONFIG = DATA / "astrbot" / "cmd_config.json"
NAPCAT_CONFIG = DATA / "napcat_config"
LOGS = DATA / "logs"

# 反代用的上游根地址：容器内经环境变量走服务名，宿主机直跑时默认回环端口。
# 值为 (上游根 URL, 是否对 HTML 注入修容脚本)。
UPSTREAMS = {
    "astrbot": (os.environ.get("VL_ASTRBOT_ADDR", "http://127.0.0.1:6185"), True),
    "napcat": (os.environ.get("VL_NAPCAT_ADDR", "http://127.0.0.1:61990"), False),
}
# Both Office clients use the same fixed container endpoint, never an operator-supplied URL.
OFFICE_URL = "http://office:6197"
CONSOLE_PORT = int(os.environ.get("VL_CONSOLE_PORT", "8080"))
if not 1 <= CONSOLE_PORT <= 65535:
    raise ValueError("Invalid VL_CONSOLE_PORT")
_ALLOWED_ORIGINS = {f"http://{host}:{CONSOLE_PORT}" for host in _ALLOWED_HOSTNAMES}


def _addr_of(prefix: str) -> tuple:
    """上游地址拆 (host, port)：宿主机默认 127.0.0.1，容器内经环境变量走服务名。

    容器化（2026-11-04 用户令「挂 Docker 容器内」）：VL_*_ADDR 形如 http://astrbot:6185。
    """
    base = UPSTREAMS[prefix][0]
    rest = base.split("://", 1)[1]
    host, _, port = rest.partition(":")
    return host, int(port or 80)

WIZARD_STEPS = {"brain", "qq", "voice", "dsh", "resident"}
_RETIRED_ROOTS = {"astrbot", "napcat", "webui", "files"}
_SPA_ROOTS = {"", "home", "wizard", "tune", "qq", "voice", "dsh", "vault", "tools", "plugins", "settings",
              "diagnose", "logs", "memory", "chats", "abilities", "system", "connect", "usage"}


def _spa_path(path: str) -> bool:
    return path.strip("/").lower() in _SPA_ROOTS


def _retired_path(path: str) -> bool:
    parts = path.strip("/").lower().split("/")
    return (parts[0] in _RETIRED_ROOTS or (parts[0] == "api" and (len(parts) < 2 or parts[1] != "console"))
            or parts[:3] == ["api", "console", "voice"]
            or parts[:4] == ["api", "console", "guard", "qzone"])


def probe_voice() -> dict:
    return {"state": "unconfigured", "evidence": "本机语音与在线换权重暂未开放：需要先核验运行程序和权重。"}

# ---------------------------------------------------------------- 控制台日志防膨胀
# 控制台自己的输出由入口命令用 >> 重定向到 data/logs/console.log，没有轮转就会一直长。
# 超过 CONSOLE_LOG_MAX_BYTES 就轮转：旧的这一份拷成 console.log.1（只留这一份），再把 console.log
# 原地清空。清空而不是改名：改名之后进程手里的文件描述符还指着旧文件（已经叫 .1 了），新日志照样
# 写进去；>> 是追加模式，原地清空后新日志会从文件头接着写。
CONSOLE_LOG_MAX_BYTES = 5 * 1024 * 1024
_CONSOLE_LOG_CHECK_SECONDS = 600


def rotate_console_log(path: Path | None = None, limit: int = CONSOLE_LOG_MAX_BYTES) -> bool:
    """控制台日志超过 limit 字节就轮转。真的轮转了返回 True。出错不抛，日志轮转不该拖垮控制台。"""
    path = LOGS / "console.log" if path is None else Path(path)
    try:
        if not path.is_file() or path.stat().st_size <= limit:
            return False
        shutil.copyfile(path, path.with_name(path.name + ".1"))
        os.truncate(path, 0)
    except OSError:
        return False
    return True


async def _console_log_rotation_loop() -> None:
    while True:
        await asyncio.sleep(_CONSOLE_LOG_CHECK_SECONDS)
        rotate_console_log()


CHAT_TEMP_MAX_AGE = 24 * 3600


def cleanup_chat_temp(path: Path | None = None) -> int:
    """清掉试聊台超过 24 小时的图片；返回删除数量。只动 chat_ 前缀的临时文件。"""
    root = CHAT_UPLOAD_DIR if path is None else Path(path)
    try:
        _plain_dir(root)
        if path is None:
            _plain_dir(root.parent)
    except OSError:
        return 0
    removed = 0
    now = time.time()
    try:
        for p in root.glob("chat_*"):
            try:
                if re.fullmatch(r"chat_[a-f0-9]{32}\.(?:png|jpg|jpeg|gif|webp)", p.name) and now - _plain_file(p).st_mtime > CHAT_TEMP_MAX_AGE:
                    p.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    except OSError:
        pass
    return removed


async def _chat_temp_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(3600)
        await asyncio.to_thread(cleanup_chat_temp)


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(15.0, connect=3.0))


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """启动时查一次日志大小，之后定期查；退出时收尾。

    两个 httpx 客户端跟着应用一起启停：上次运行留下的（已关闭的）客户端重新建，退出时把还开着
    的关掉。不关的话，连接池里的连接要等到 GC 才释放。测试替身（不是 httpx.AsyncClient 的对象）
    原样保留，不碰。
    """
    global client, stream_client
    if isinstance(client, httpx.AsyncClient) and client.is_closed:
        client = _new_client()
    if isinstance(stream_client, httpx.AsyncClient) and stream_client.is_closed:
        stream_client = _new_stream_client()
    try:
        await asyncio.to_thread(JOBS.recover)
    except JobStoreError:
        print("[console] Task registry unavailable; dependent writes are disabled. Preserve and inspect jobs.json.", flush=True)
    rotate_console_log()
    await asyncio.to_thread(cleanup_chat_temp)
    task = asyncio.get_running_loop().create_task(_console_log_rotation_loop(), name="console_log_rotation")
    chat_task = asyncio.get_running_loop().create_task(_chat_temp_cleanup_loop(), name="chat_temp_cleanup")
    try:
        yield
    finally:
        for job in (task, chat_task):
            job.cancel()
            try:
                await job
            except asyncio.CancelledError:
                pass
        for c in (client, stream_client):
            if isinstance(c, httpx.AsyncClient) and not c.is_closed:
                await c.aclose()


app = FastAPI(title="小窝总控 · 控制台", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


@app.exception_handler(JobStoreError)
async def _job_store_error(_request: Request, _exc: JobStoreError) -> JSONResponse:
    return JSONResponse({"code": -1, "message": "无法保存任务状态；保留 jobs.json，重试前请核对上游状态"}, status_code=503)


client = _new_client()
# SSE allows slow model startup but keeps bounded idle time.
STREAM_TIMEOUT = httpx.Timeout(connect=3.0, read=120.0, write=30.0, pool=15.0)


def _new_stream_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, timeout=STREAM_TIMEOUT)


stream_client = _new_stream_client()


# ---------------------------------------------------------------- 访问口令
# 配置缺失时锁定；进程重启、口令变更会使旧会话失效。
# 有了口令，同一台机器上别的程序、别的容器就不能再借控制台的名义去调 NapCat 和 AstrBot 的接口：
# Host 和 Origin 白名单只挡得住浏览器，挡不住自己拼请求的代码。
_GATE_COOKIE = "vl_gate"
_SESSION_KEY = secrets.token_bytes(32)
_GATE_SESSION_SECONDS = 12 * 3600
# 门锁防爆破：连续输错这么多次就锁这么久（只记在内存里，控制台重启即清零）
_GATE_MAX_FAILS = 5
_GATE_LOCK_SECONDS = 60.0
_gate_fails: dict = {"count": 0, "locked_until": 0.0}
_monotonic = time.monotonic


def _console_config() -> dict:
    """读 data/config/console.json；文件缺失或损坏时返回空字典（各项按未配置处理）。"""
    try:
        _plain_dir(CONSOLE_CONFIG.parent)
        _plain_file(CONSOLE_CONFIG)
        with CONSOLE_CONFIG.open("rb") as f:
            raw = f.read(65537)
        if len(raw) > 65536:
            return {}
        d = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _gate_digest() -> str:
    cfg = _console_config()
    if cfg.get("access_token_is_initial", False) is not False:
        return ""
    token = cfg.get("access_token")
    return _token_digest(token) if isinstance(token, str) and re.fullmatch(r"[!-~]{16,64}", token) else ""


def _token_digest(token: Any) -> str:
    if not isinstance(token, str) or not 1 <= len(token.strip()) <= 128:
        return ""
    return hashlib.sha256(token.strip().encode("utf-8", errors="surrogatepass")).hexdigest()


def _session_signature(digest: str, expires: str, nonce: str) -> str:
    return hmac.new(_SESSION_KEY, f"{digest}:{expires}:{nonce}".encode(), "sha256").hexdigest()


def _new_gate_cookie(digest: str) -> str:
    expires = str(int(time.time()) + _GATE_SESSION_SECONDS)
    nonce = secrets.token_hex(12)
    return f"{expires}.{nonce}.{_session_signature(digest, expires, nonce)}"


def _valid_gate_cookie(value: str, digest: str) -> bool:
    if not digest or not re.fullmatch(r"[0-9]{1,12}\.[a-f0-9]{24}\.[a-f0-9]{64}", value):
        return False
    expires, nonce, signature = value.split(".")
    return int(expires) > time.time() and hmac.compare_digest(signature, _session_signature(digest, expires, nonce))


def _gate_locked() -> bool:
    """门锁是否因为连续输错而锁着。"""
    return _monotonic() < _gate_fails["locked_until"]


def _gate_ok(request: Request) -> bool:
    return _valid_gate_cookie(request.cookies.get(_GATE_COOKIE, ""), _gate_digest())


@app.middleware("http")
async def tag_request(request: Request, call_next):
    """给每个请求一个短 ID，并在控制台日志里记一行不含查询串的访问摘要。"""
    rid = secrets.token_hex(4)
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-VL-Request-ID"] = rid
    if request.url.path.startswith("/api/"):
        route = getattr(request.scope.get("route"), "path", "[unknown API]")
        print(f"[console] {rid} {request.method} {route} -> {response.status_code} "
              f"{int((time.perf_counter() - started) * 1000)}ms", flush=True)
    return response


@app.middleware("http")
async def guard_host(request: Request, call_next):
    """S2：Host 白名单（DNS rebinding 防线）；变更类 /api/console/* 端点再校验 Origin。"""
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or not _host_ok(hosts[0]):
        return JSONResponse({"code": -1, "message": "拒绝：Host 不在本机白名单"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origins = request.headers.getlist("origin")
        if len(origins) > 1 or (origins and (origins[0] not in _ALLOWED_ORIGINS or origins[0] != "http://" + hosts[0].lower())):
            return JSONResponse({"code": -1, "message": "拒绝：Origin 不在白名单"}, status_code=403)
        if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            return JSONResponse({"code": -1, "message": "拒绝：跨站请求"}, status_code=403)
    path = request.url.path
    if _retired_path(path):
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    public = ((request.method, path) in {("POST", "/api/console/gate"), ("GET", "/api/console/healthz")}
              or (request.method == "GET" and path == "/sw.js"))  # fixed retirement worker, no user data
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
               "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}
    if not public and not _gate_ok(request):
        if request.method in ("GET", "HEAD") and (path == "/" or (
                _spa_path(path) and "text/html" in request.headers.get("accept", ""))):
            nonce = secrets.token_urlsafe(24)
            csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
                   "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            return HTMLResponse(render_gate_html(bool(_gate_digest()), nonce),
                                headers={**headers, "Content-Security-Policy": csp})
        return JSONResponse({"code": -1, "message": "控制台已上锁"}, status_code=401,
                            headers={**headers, "X-VL-Gate": "locked"})
    response = await call_next(request)
    response.headers.update(headers)
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Content-Security-Policy"] = ("default-src 'self'; object-src 'none'; base-uri 'none'; "
                                                       "frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
                                                       "style-src 'self' 'unsafe-inline'")
    return response


# ---------------------------------------------------------------- 小工具
def _loopback_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return s.connect_ex(("127.0.0.1", port)) != 0


def _read_state() -> dict:
    try:
        body = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return body if isinstance(body, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


# 向导进度与访问口令都是「读出来、改一两个键、整份写回」：两个请求同时写，后写的会把先写的覆盖掉。
# 整段读-改-写都持有这把锁（写在 asyncio.to_thread 里跑，所以是线程锁）。
_FILE_WRITE_LOCK = threading.Lock()


def _serialized(name: str):
    def decorate(fn):
        @wraps(fn)
        async def run(*args, **kwargs):
            async with _loop_lock(name):
                return await fn(*args, **kwargs)
        return run
    return decorate


def _atomic_write_json(path: Path, data: dict) -> None:
    """把 data 写成 JSON 并原子替换 path：断电只会留下旧文件或新文件，不会有半截。

    临时文件名每次都不一样（mkstemp），不会有两个线程抢同一个 .tmp。出错时把临时文件清掉再抛。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        # mkstemp 建的文件只有属主可读写；替换后要保持 path 原来的权限位，别把文件悄悄收紧
        try:
            st = _plain_file(path)
        except FileNotFoundError:
            os.chmod(tmp_path, 0o600)
        else:
            os.chmod(tmp_path, stat.S_IMODE(st.st_mode))
        # Windows 上，目标文件恰好被别的线程打开着时（比如状态轮询正在读向导进度）替换会报「拒绝访问」。
        # 这种占用只持续一瞬间，稍等重试几次就行；一直不行就如实抛出。
        for attempt in range(6):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.01 * (attempt + 1))
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _plain_file(path: Path) -> os.stat_result:
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
            or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError("Unsafe file type")
    return st


def _plain_dir(path: Path, *, missing=False) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        if missing:
            return
        raise
    if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError("Unsafe directory type")


def _tcp_up(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.2)
        return s.connect_ex((host, port)) == 0


async def _tcp_up_async(port: int, host: str = "127.0.0.1") -> bool:
    """异步路由里的端口探活：放进线程，最长 1.2 秒的连接超时不占着事件循环。

    每次都经模块里的 _tcp_up 这个名字去调，单测替换 server._tcp_up 之后这里照样生效。
    """
    return await asyncio.to_thread(_tcp_up, port, host)


# 每个事件循环一把具名锁。不能在模块顶层直接建 asyncio.Lock()：模块导入时还没有事件循环，
# 而老版本 Python 会把锁绑死在第一次用到它的那个循环上，换一个循环再用就报错。按循环存放，
# 循环没了锁跟着回收。
_LOOP_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _loop_lock(name: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    bucket = _LOOP_LOCKS.setdefault(loop, {})
    lock = bucket.get(name)
    if lock is None:
        lock = asyncio.Lock()
        bucket[name] = lock
    return lock


def _dist_file(rest: str) -> Optional[Path]:
    """S1：回源静态文件钉死在 dist 内——路径段含 .. 一律拒绝，resolve 后再验前缀。

    修前：``DIST / rest.lstrip('/')`` 无归一化，``/..%2f..%2f..%2f..%2fREADME.md``
    实测可读仓库任意文件（第三轮审查 S1 实弹取证）。
    """
    if not rest or ".." in rest.replace("\\", "/").split("/"):
        return None
    try:
        p = (DIST / rest.lstrip("/")).resolve()
    except (ValueError, OSError):
        return None
    if p.is_file() and p.is_relative_to(DIST.resolve()):
        return p
    return None


async def _probe(coro, timeout: float = 4.0, label: str = "探针") -> dict:
    """A3/R23：探针并行且限时——单个探针超时/异常不拖垮整个状态表。"""
    try:
        return await asyncio.wait_for(coro, timeout)
    except Exception:
        return {"state": "unknown", "evidence": f"{label}超时或失败"}


# 诊断日志里的 QQ 号打码（S4 修，对齐「docs 内 QQ 脱敏」红线的 API 侧延伸）。
# 号码来自两处：NapCat 的账号配置文件名（onebot11_<QQ>.json），和守卫绑定的小号、主号
# （data/astrbot/config/vl_guard_config.json）。结果缓存 60 秒。
# 修前：只在「还没扫过」时扫一次，扫到空列表也算扫过了。可 NapCat 要等登录之后才写出账号配置，
# 控制台启动得早就永远扫不到号，日志里的 QQ 号从此不打码。现在空结果 60 秒后也会重扫；
# 数据根变了（测试切换临时目录）立即重扫。
_QQ_CACHE: dict = {"nums": [], "ts": 0.0, "root": ""}
_QQ_CACHE_SECONDS = 60


def _collect_qq_numbers() -> list:
    nums = set()
    try:
        for f in NAPCAT_CONFIG.glob("onebot11_*.json"):
            n = f.stem.replace("onebot11_", "")
            if QQ_DIGITS.fullmatch(n):
                nums.add(n)
    except Exception:
        pass
    try:
        cfg = json.loads((DATA / "astrbot" / "config" / "vl_guard_config.json").read_text(encoding="utf-8-sig"))
        if isinstance(cfg, dict):
            for key in ("bot_qq", "master_qq"):
                n = str(cfg.get(key) or "").strip()
                if QQ_DIGITS.fullmatch(n):
                    nums.add(n)
    except (OSError, ValueError):
        pass
    # 长的排前面：一个号是另一个号的前缀时，先替换长的，短的才不会把长的截断（等长的按字典序，结果稳定）
    return sorted(nums, key=lambda n: (len(n), n), reverse=True)


def _qq_numbers() -> list:
    root = str(DATA)
    now = time.time()
    if _QQ_CACHE["root"] == root and now - _QQ_CACHE["ts"] < _QQ_CACHE_SECONDS:
        return _QQ_CACHE["nums"]
    nums = _collect_qq_numbers()
    _QQ_CACHE.update(nums=nums, ts=now, root=root)
    return nums


def _mask_qq(line: str) -> str:
    """只打码 QQ 号。日志出口统一走 mask_sensitive_log(ln, _qq_numbers())，它连凭据一起打码。"""
    for n in _qq_numbers():
        if n in line:
            line = line.replace(n, (n[:6] if len(n) >= 8 else n[:2]) + "****")
    return line


# ---------------------------------------------------------------- NapCat 鉴权（S5：sha256(token+".napcat") 换 JWT，2026-11-03 实测）
def _napcat_token() -> str:
    try:
        return json.loads((NAPCAT_CONFIG / "webui.json").read_text(encoding="utf-8"))["token"]
    except Exception:
        return ""


def _dashboard_creds() -> dict:
    """网关登录 AstrBot 管理接口用的面板账号（data/config/console.json，由安装器生成）。"""
    c = _console_config()
    return {"u": str(c.get("astrbot_username") or ""), "p": str(c.get("astrbot_password") or "")}


_NAPCAT_JWT: dict = {"jwt": "", "ts": 0.0}


def _napcat_jwt_fresh() -> Optional[str]:
    """NapCat 凭据缓存里那份还没过期就返回它，否则返回 None。"""
    if _NAPCAT_JWT["jwt"] and time.time() - _NAPCAT_JWT["ts"] < 2700:
        return _NAPCAT_JWT["jwt"]
    return None


async def napcat_jwt(force: bool = False) -> Optional[str]:
    # 修（审查 B7）：缓存 3000s 贴着官方 1h 有效期的边——收缩到 2700s（45min），
    # 留 15min 余量给「强刷重试」兜底之外的正常过期窗口。
    # 凭据过期那一刻同时到达的请求只让一个去换：先无锁看一眼缓存，没命中再排队进锁；
    # 进锁之后再看一眼，排在前面的已经换好了就直接用它换来的，不再各发一次登录。
    if not force:
        cached = _napcat_jwt_fresh()
        if cached:
            return cached
    async with _loop_lock("napcat_jwt"):
        if not force:
            cached = _napcat_jwt_fresh()
            if cached:
                return cached
        tok = _napcat_token()
        if not tok:
            return None
        h = hashlib.sha256((tok + ".napcat").encode()).hexdigest()
        try:
            r = await client.post(UPSTREAMS["napcat"][0] + "/api/auth/login",
                                  json={"hash": h, "totpCode": ""})
            data = (r.json().get("data") or {})
            jwt = data.get("Credential") if isinstance(data, dict) else None
            if jwt:
                _NAPCAT_JWT.update(jwt=jwt, ts=time.time())
                return jwt
        except Exception:
            pass
        return None


async def napcat_api(path: str, payload: dict | None = None) -> Optional[dict]:
    jwt = await napcat_jwt()
    if not jwt:
        return None
    try:
        for retry in (False, True):
            async with client.stream("POST", UPSTREAMS["napcat"][0] + path, json=payload or {}, follow_redirects=False,
                                     headers={"Authorization": f"Bearer {jwt}", "Accept-Encoding": "identity"}) as r:
                if r.status_code == 200:
                    j = json.loads(await _upstream_bytes(r, 256 * 1024))
                    if not isinstance(j, dict):
                        return None
                    if not (j.get("code") == -1 and j.get("message") == "Unauthorized"):
                        return j
                elif r.status_code not in (401, 403):
                    return None
            if retry or not (jwt := await napcat_jwt(force=True)):
                break
        return None
    except (httpx.HTTPError, ValueError, RecursionError):
        return None



# ---------------------------------------------------------------- 状态真话表（方案 §3 屏1）
def _qq_login_data(reply) -> dict | None:
    data = reply.get("data") if isinstance(reply, dict) and reply.get("code") == 0 else None
    if not isinstance(data, dict) or type(data.get("isLogin")) is not bool:
        return None
    phase = data.get("loginPhase")
    allowed = ("ready", "waiting_qrcode", "waiting_scan", "logining", "offline")
    return {"isLogin": data["isLogin"], "loginPhase": phase if phase in allowed else "offline"}


async def probe_qq() -> dict:
    """绿灯=CheckLoginStatus.isLogin==true。任何探不到=未知/离线，绝不绿灯。"""
    nhost, nport = _addr_of("napcat")
    if not await _tcp_up_async(nport, nhost):
        return {"state": "offline", "evidence": "NapCat 端口无监听", "hint": "docker"}
    d = _qq_login_data(await napcat_api("/api/QQLogin/CheckLoginStatus"))
    if d is None:
        return {"state": "unknown", "evidence": "webui 鉴权/查询失败", "hint": "diagnose"}
    if d["isLogin"]:
        return {"state": "online", "evidence": "QQ 已登录；授权状态见 QQ 守卫"}
    return {"state": "offline", "evidence": f"loginPhase={d['loginPhase']}", "hint": "wizard:2"}


# AstrBot 的 cmd_config.json 每轮状态轮询都要被大脑、语音两个探针各读一遍（诊断屏再来一遍）。
# 按文件的 (路径, 修改时间, 大小) 缓存解析结果：文件没变就不再读盘、不再解析。
# 调用方只读，不要改动返回的字典（两个探针共用同一份）。
_ASTRBOT_CFG_CACHE = {"key": None, "data": None}


def _read_astrbot_config() -> Optional[dict]:
    """读 data/astrbot/cmd_config.json。文件不存在或内容损坏返回 None。"""
    try:
        st = ASTRBOT_CONFIG.stat()
    except OSError:
        return None
    key = (str(ASTRBOT_CONFIG), st.st_mtime_ns, st.st_size)
    if _ASTRBOT_CFG_CACHE["key"] == key:
        return _ASTRBOT_CFG_CACHE["data"]
    try:
        cfg = json.loads(ASTRBOT_CONFIG.read_text(encoding="utf-8-sig"))
        if not isinstance(cfg, dict):
            raise ValueError("cmd_config 不是一个 JSON 对象")
    except (OSError, ValueError):
        cfg = None
    _ASTRBOT_CFG_CACHE.update(key=key, data=cfg)
    return cfg


def probe_brain() -> dict:
    """读 cmd_config 判定启用大脑；本地大脑再探健康；未配置≠故障。

    不再硬编码 provider id：任何启用中的对话型 provider 都认（用户可自建大脑）。
    key 校验只在 provider_source 可匹配时进行；本地地址（8002 等）探端口健康。
    """
    cfg = _read_astrbot_config()
    if cfg is None:
        return {"state": "unknown", "evidence": "cmd_config 读失败"}
    try:
        provs = cfg.get("provider", [])
        sources = {s.get("id"): s for s in cfg.get("provider_sources", [])}
    except Exception:
        return {"state": "unknown", "evidence": "cmd_config 读失败"}
    for p in provs:
        if not p.get("enable"):
            continue
        src = sources.get(p.get("provider_source_id") or "")
        ptype = (src or {}).get("type") or p.get("type") or ""
        if "embedding" in str(ptype):
            continue                              # 记忆引擎不算对话大脑
        base = (src or {}).get("api_base") or ""
        # 修（审查 P0-1）：旧代码 partition(":") + int(port_s) 遇到带路径的 api_base
        # （如 http://127.0.0.1:8002/v1）会 int("8002/v1") 崩溃，
        # 大脑芯片永远 unknown。改用 urlsplit 规范解析（hostname 已小写/去括号）。
        try:
            u = urlsplit(base)
            host = u.hostname or ""
            port = u.port or (443 if u.scheme == "https" else 80 if u.scheme == "http" else 0)
        except ValueError:
            host, port = "", 0
        is_local = host in ("127.0.0.1", "localhost", "host.docker.internal")
        if is_local and port:
            if _tcp_up(port, host):
                return {"state": "ready", "evidence": f"大脑 {p.get('id')} 启用且 {host}:{port} 健康",
                        "model": p.get("model", "")}
            return {"state": "down", "evidence": f"大脑 {p.get('id')} 启用但 {host}:{port} 无监听", "hint": "manual"}
        keys = (src or {}).get("key")
        ok_key = bool(isinstance(keys, list) and any(str(k).strip() for k in keys)) if src else bool(base)
        return {"state": "ready" if ok_key else "unconfigured",
                "evidence": f"大脑 {p.get('id')} 启用，key={'已配置' if ok_key else '空'}",
                "model": p.get("model", "")}
    return {"state": "unconfigured", "evidence": "无启用的对话模型"}


def probe_astrbot() -> dict:
    ahost, aport = _addr_of("astrbot")
    if _tcp_up(aport, ahost):
        return {"state": "up", "evidence": f"{ahost}:{aport} 探活"}
    return {"state": "down", "evidence": f"{ahost}:{aport} 无监听", "hint": "docker"}


# ---------------------------------------------------------------- QQ 安全守卫的状态与绑定
# vl_guard 插件（管家那边）每 60 秒把守卫和绑定的现状写到 /AstrBot/data/vl_guard_status.json，
# 这里经只读挂载读它（data/astrbot → /srv/data/astrbot）。文件里只有 QQ 号的后 4 位，这里透出时再截一次。
GUARD_STATUS_FILE = DATA / "astrbot" / "vl_guard_status.json"
GUARD_STATUS_MAX_AGE = 180            # 秒。插件每分钟写一次；超过三分钟没更新就当它不在了
QQ_DIGITS = re.compile(r"[0-9]{5,11}")
GUARD_PLUGIN = "vl_guard"


def probe_guard() -> dict:
    return _probe_guard(sys.modules[__name__])


@app.get("/api/console/guard")
async def console_guard() -> dict:
    return probe_guard()


MASTER_AWARE_PLUGIN = "astrbot_plugin_master_aware"      # 捆绑的认主插件：让模型认得谁是主号


def _scrub(text: str, secrets: list[str]) -> str:
    """要回给浏览器或写进日志的上游文字：先按凭据的形态打码，再按原文抹掉这里见过的完整号码和密钥。"""
    return _without_keys(mask_sensitive_log(text), secrets)


async def _read_plugin_config(tok: str, plugin: str) -> tuple[str, httpx.Response, Optional[dict], Optional[dict]]:
    """读一个插件的整份配置。AstrBot 这个接口把配置定义也一并带回来，顺手返回。

    返回 (最新凭据, 响应, 配置, 配置定义)。插件没装或没加载时 AstrBot 照样回 200，只是 config 为 null：
    这时配置是 None，调用方据此决定是跳过还是报错。
    """
    quoted = quote(plugin, safe="")
    tok, r = await _astrbot_admin_call(tok, "GET", f"/api/v1/plugins/{quoted}/config", timeout=10.0)
    data = _upstream_json(r).get("data")
    config = data.get("config") if isinstance(data, dict) else None
    meta = data.get("metadata") if isinstance(data, dict) else None
    entry = meta.get(plugin) if isinstance(meta, dict) else None
    schema = entry.get("items") if isinstance(entry, dict) else None
    return tok, r, config if isinstance(config, dict) else None, schema if isinstance(schema, dict) else None


async def _write_plugin_config(tok: str, plugin: str, config: dict) -> tuple[str, httpx.Response]:
    """整份写回一个插件的配置（先读出来、只改要改的键、再整份写回，别的键才不会被冲掉）。"""
    return await _astrbot_admin_call(tok, "PUT", f"/api/v1/plugins/{quote(plugin, safe='')}/config",
                                     json=config, timeout=30.0)


def _write_ok(r: httpx.Response) -> bool:
    return r.status_code == 200 and _upstream_json(r).get("status") == "ok"


def _master_qq_items(value) -> list[str]:
    """认主插件的 master_qq 两种形态都认：列表，或用逗号（中英文都行）、换行分隔的字符串。统一拆成一个个号码。"""
    if isinstance(value, str):
        value = re.split(r"[,，\n]", value)
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x).strip()]


def merge_master_qq(current, schema: Optional[dict], master_qq: str) -> tuple[Any, bool]:
    """把主号并进认主插件的 master_qq，返回 (新值, 要不要写回去)。

    形态跟着插件原来的走：列表还是列表，字符串还是字符串（逗号分隔）。还没有值的时候看它自己的配置定义：
    type 是 string / text 就按字符串，其余按列表——捆绑的这一版就是列表。
    """
    if master_qq in _master_qq_items(current):
        return current, False
    if isinstance(current, str):
        joined = re.sub(r"[\n，]", ",", current.strip()).strip(",")
        return (f"{joined},{master_qq}" if joined else master_qq), True
    declared = (schema or {}).get("master_qq") if isinstance(schema, dict) else None
    if current is None and isinstance(declared, dict) and declared.get("type") in ("string", "text"):
        return master_qq, True
    return [*(list(current) if isinstance(current, list) else []), master_qq], True


async def _sync_admin_list(tok: str, master_qq: str, secrets: list[str]) -> tuple[str, dict]:
    """把主号并进 AstrBot 的管理员名单，原有的管理员都保留。本来就在名单里就什么都不写：
    每保存一次配置，AstrBot 都要把整条流水线重新加载一遍。"""
    try:
        tok, r = await _astrbot_admin_call(tok, "GET", "/api/v1/config-profiles/default", timeout=10.0)
        data = _upstream_json(r).get("data") if r.status_code == 200 else None
        config = data.get("config") if isinstance(data, dict) else None
        if not isinstance(config, dict):
            return tok, {"state": "failed", "detail": f"读不到中枢配置（AstrBot 返回 {r.status_code}）"}
        admins = config.get("admins_id")
        # 正常是个列表。万一是别的形态也不丢用户填过的东西：单个字符串包成一个条目，其余形态（缺失、null）当空名单
        if isinstance(admins, list):
            kept = list(admins)
        elif isinstance(admins, str) and admins.strip():
            kept = [admins]
        else:
            kept = []
        if master_qq in {str(x).strip() for x in kept}:
            return tok, {"state": "already", "detail": "主号本来就在管理员名单里"}
        tok, r = await _astrbot_admin_call(tok, "PUT", "/api/v1/config-profiles/default",
                                           json={**config, "admins_id": [*kept, master_qq]}, timeout=30.0)
        if not _write_ok(r):
            said = str(_upstream_json(r).get("message") or "")
            return tok, {"state": "failed", "detail": _scrub(f"AstrBot 返回 {r.status_code}：{said}", secrets)[:160]}
        return tok, {"state": "done", "detail": "已把主号加进管理员名单，原有的管理员都保留"}
    except Exception as exc:                      # 同步是尽力而为：什么错都不能让已经生效的绑定变成失败
        return tok, {"state": "failed", "detail": f"没能同步（{type(exc).__name__}）"}


async def _sync_master_aware(tok: str, master_qq: str, secrets: list[str]) -> tuple[str, dict]:
    """把主号并进认主插件的 master_qq。没装这个插件就跳过。"""
    try:
        tok, r, config, schema = await _read_plugin_config(tok, MASTER_AWARE_PLUGIN)
        if r.status_code != 200:
            return tok, {"state": "failed", "detail": f"读不到认主插件的配置（AstrBot 返回 {r.status_code}）"}
        if config is None:
            return tok, {"state": "not_installed", "detail": "没装认主插件，不用同步"}
        merged, changed = merge_master_qq(config.get("master_qq"), schema, master_qq)
        if not changed:
            return tok, {"state": "already", "detail": "主号本来就在认主插件的名单里"}
        tok, r = await _write_plugin_config(tok, MASTER_AWARE_PLUGIN, {**config, "master_qq": merged})
        if not _write_ok(r):
            said = str(_upstream_json(r).get("message") or "")
            return tok, {"state": "failed", "detail": _scrub(f"AstrBot 返回 {r.status_code}：{said}", secrets)[:160]}
        return tok, {"state": "done", "detail": "已把主号加进认主插件的名单，原有的人都保留"}
    except Exception as exc:
        return tok, {"state": "failed", "detail": f"没能同步（{type(exc).__name__}）"}


_NO_PANEL_CREDS = {"code": -1, "message": "控制台登录不上 AstrBot 面板：管家可能还没起来，或者 data/config/console.json "
                                          "里的面板账号密码不对（可重新运行 安装.bat）"}


@app.put("/api/console/guard/binding")
@_serialized("astrbot_config_write")
async def console_guard_binding(req: Request) -> JSONResponse:
    """一键绑定小号和主号。只改这两项：先读出 vl_guard 插件的整份配置，改完再整份写回去，
    默认值的版本号、主动工具开关这些别的字段原样保留（整份覆盖会把它们冲掉）。

    守卫这边绑定成功之后，再尽力而为地同步两处。哪一步没成都不回滚绑定，只在返回的 data.synced 里如实报告：
      - AstrBot 的管理员名单 admins_id：把主号并进去，原有的管理员都保留；
      - 捆绑的认主插件 astrbot_plugin_master_aware 的 master_qq：没装就跳过。
    """
    body, bad = await _json_object(req)
    if bad is not None:
        return bad
    bot_qq, master_qq = body.get("bot_qq"), body.get("master_qq")
    if not all(isinstance(x, str) and QQ_DIGITS.fullmatch(x) for x in (bot_qq, master_qq)):
        return JSONResponse({"code": -1, "message": "QQ 号不对：小号和主号都要填 5 到 11 位数字"}, status_code=400)
    if bot_qq == master_qq:
        return JSONResponse({"code": -1, "message": "小号和主号不能是同一个 QQ 号"}, status_code=400)
    if not _check_current_token(body.get("current_token")):
        return _reauth_required()
    tok = await astrbot_jwt()
    if not tok:
        return JSONResponse(_NO_PANEL_CREDS, status_code=502)
    secrets = [bot_qq, master_qq]             # 完整的 QQ 号不进响应、不进日志，只留后 4 位
    try:
        tok, r, config, _ = await _read_plugin_config(tok, GUARD_PLUGIN)
        if config is None:
            where = f"AstrBot 返回 {r.status_code}" if r.status_code != 200 else "AstrBot 里没有这个插件"
            return JSONResponse({"code": -1, "message": f"读不到 {GUARD_PLUGIN} 插件的配置（{where}）"},
                                status_code=502)
        tok, r = await _write_plugin_config(tok, GUARD_PLUGIN, {**config, "bot_qq": bot_qq, "master_qq": master_qq})
        reply = _upstream_json(r)
        if not _write_ok(r):
            return JSONResponse({"code": -1, "message": f"AstrBot 没有保存成功（{r.status_code}）："
                                                        f"{_scrub(str(reply.get('message') or ''), secrets)[:120]}"},
                                status_code=502)
    except (httpx.HTTPError, ValueError) as exc:
        return JSONResponse({"code": -1, "message": f"AstrBot 不可达：{type(exc).__name__}"}, status_code=502)
    # 守卫已经绑定成功了。下面两步各自兜住所有异常：它们成不成，都不改变「绑定已生效」这个事实
    synced: dict = {}
    tok, synced["admins"] = await _sync_admin_list(tok, master_qq, secrets)
    tok, synced["master_aware"] = await _sync_master_aware(tok, master_qq, secrets)
    for name, result in synced.items():
        if result["state"] == "failed":
            print(f"[console] 主号（尾号 {master_qq[-4:]}）已绑定，但有一处没同步成功：{name}——{result['detail']}",
                  flush=True)
    _STATUS_CACHE.clear()                    # 绑定刚改过：状态表不要再用缓存的旧守卫信息
    return JSONResponse({"code": 0, "data": {"bot_qq_tail": bot_qq[-4:], "master_qq_tail": master_qq[-4:],
                                             "synced": synced}})


def _guard_proactive_of(config: dict) -> bool:
    return config.get("allow_proactive_tools") is True


@app.get("/api/console/guard/proactive")
async def get_guard_proactive() -> JSONResponse:
    """安全守卫现在允不允许「主动发消息与定时提醒」。只回一个开关值——守卫配置里的完整 QQ 号不出服务端。"""
    tok = await astrbot_jwt()
    if not tok:
        return JSONResponse(_NO_PANEL_CREDS, status_code=502)
    try:
        _, r, config, _ = await _read_plugin_config(tok, GUARD_PLUGIN)
        if config is None:
            where = f"AstrBot 返回 {r.status_code}" if r.status_code != 200 else "AstrBot 里没有这个插件"
            return JSONResponse({"code": -1, "message": f"读不到 {GUARD_PLUGIN} 插件的配置（{where}）"}, status_code=502)
    except (httpx.HTTPError, ValueError) as exc:
        return JSONResponse({"code": -1, "message": f"AstrBot 不可达：{type(exc).__name__}"}, status_code=502)
    return JSONResponse({"code": 0, "data": {"allow_proactive_tools": _guard_proactive_of(config)}})


@app.put("/api/console/guard/proactive")
@_serialized("astrbot_config_write")
async def set_guard_proactive(req: Request) -> JSONResponse:
    """打开或关上安全守卫的「允许主动发消息与定时提醒」。只改这一项，守卫配置里的其他字段原样写回去。
    请求体 {"allow": true/false}。开了之后底层守卫照旧在：只可能发给绑定的主号。"""
    body, bad = await _json_object(req)
    if bad is not None:
        return bad
    allow = body.get("allow")
    if not isinstance(allow, bool):
        return JSONResponse({"code": -1, "message": "allow 必须是 true 或 false"}, status_code=400)
    if not _check_current_token(body.get("current_token")):
        return _reauth_required()
    tok = await astrbot_jwt()
    if not tok:
        return JSONResponse(_NO_PANEL_CREDS, status_code=502)
    try:
        tok, r, config, _ = await _read_plugin_config(tok, GUARD_PLUGIN)
        if config is None:
            where = f"AstrBot 返回 {r.status_code}" if r.status_code != 200 else "AstrBot 里没有这个插件"
            return JSONResponse({"code": -1, "message": f"读不到 {GUARD_PLUGIN} 插件的配置（{where}）"}, status_code=502)
        if _guard_proactive_of(config) is not allow:
            tok, r = await _write_plugin_config(tok, GUARD_PLUGIN, {**config, "allow_proactive_tools": allow})
            if not _write_ok(r):
                said = _scrub(str(_upstream_json(r).get("message") or ""),
                              [str(config.get("bot_qq") or ""), str(config.get("master_qq") or "")])
                return JSONResponse({"code": -1, "message": f"AstrBot 没有保存成功（{r.status_code}）：{said[:120]}"},
                                    status_code=502)
            # 只有真的改了才记一笔：值没变的请求不写也不记，免得日志里凭空多出一次「已打开」
            print(f"[console] 安全守卫的「允许主动发消息与定时提醒」已{'打开' if allow else '关上'}", flush=True)
    except (httpx.HTTPError, ValueError) as exc:
        return JSONResponse({"code": -1, "message": f"AstrBot 不可达：{type(exc).__name__}"}, status_code=502)
    _STATUS_CACHE.clear()
    return JSONResponse({"code": 0, "data": {"allow_proactive_tools": allow}})


# ---------------------------------------------------------------- 素材库（表情包与相册图片）
# 与 vl_qq_native 插件同一对目录：容器里在 /AstrBot/data/media/{stickers,images}，
# 宿主机上是 data/astrbot/media/{stickers,images}（经 compose 的 data/astrbot → /AstrBot/data 挂载）。
MEDIA_SUBDIRS = {"stickers": "stickers", "images": "images"}
MEDIA_MAX_BYTES = 8 * 1024 * 1024
MEDIA_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MEDIA_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".gif": "image/gif", ".webp": "image/webp"}
META_MAX_BYTES = 256 * 1024


def _media_dir(kind: str) -> Path:
    """Reject links rather than resolving them; both writers and readers use this root."""
    if kind not in MEDIA_SUBDIRS:
        raise ValueError("未知的素材类别")
    root = DATA / "astrbot" / "media"
    d = root / MEDIA_SUBDIRS[kind]
    try:
        _plain_dir(DATA)
        for p in (root.parent, root, d):
            _plain_dir(p, missing=True)
    except OSError:
        raise ValueError("拒绝不安全的素材目录") from None
    return d


def _media_meta_path(d: Path) -> Path:
    return d / "meta.json"


def _read_media_meta(d: Path) -> dict:
    try:
        meta = json.loads(_read_local_file(_media_meta_path(d), META_MAX_BYTES).decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except FileNotFoundError:
        return {}
    if not isinstance(meta, dict):
        raise ValueError("素材清单不是合法对象")
    return meta


def _write_media_meta(d: Path, meta: dict) -> None:
    """meta.json 原子写回（和向导进度同一套），失败如实抛出。"""
    if len(json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8")) >= META_MAX_BYTES:
        raise ValueError("素材清单太大")
    _atomic_write_json(_media_meta_path(d), meta)


def _read_local_file(path: Path, limit: int) -> bytes:
    st = _plain_file(path)
    if st.st_size > limit:
        raise ValueError("本机文件超过大小限制")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as f:
        actual = os.fstat(f.fileno())
        if not stat.S_ISREG(actual.st_mode) or actual.st_nlink != 1 or not os.path.samestat(st, actual):
            raise OSError("File replaced or not a normal single-link file")
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("本机文件超过大小限制")
    return raw


def _media_name_ok(name: str) -> bool:
    return (bool(MEDIA_NAME.fullmatch(name)) and Path(name).suffix.lower() in MEDIA_EXTS
            and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".", 1)[0], re.I))


def _check_media_bytes(name: str, data: bytes) -> tuple[str, Optional[JSONResponse]]:
    """上传内容的全部校验：名字、扩展名、文件头魔数、大小。返回 (规范名, 可以直接回的 400 或 None)。"""
    if not _media_name_ok(name):
        return "", JSONResponse({"code": -1, "message": "文件名只许用字母、数字、点、横线和下划线，不带路径，最长 64 个字符"},
                                status_code=400)
    if len(data) == 0:
        return "", JSONResponse({"code": -1, "message": "文件是空的"}, status_code=400)
    if len(data) > MEDIA_MAX_BYTES:
        return "", JSONResponse({"code": -1, "message": f"图片太大：上限 8 MB，收到 {len(data) // 1048576 + 1} MB"},
                                status_code=400)
    # 文件头魔数：防止把随便什么文件改个名字传上来。检查到前 16 字节足够覆盖四种格式
    if not _image_magic_ok(data, Path(name).suffix.lower()):
        return "", JSONResponse({"code": -1, "message": "文件内容不是支持的图片格式（扩展名和实际内容对不上）"},
                                status_code=400)
    return name, None


@app.get("/api/console/media/{kind}")
async def media_list(kind: str) -> JSONResponse:
    """素材清单：文件、大小、情绪标签（meta.json 里）。目录还不存在时返回空清单（第一次上传才建目录）。"""
    try:
        d = _media_dir(kind)
    except ValueError as exc:
        return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
    def collect():
        meta = _read_media_meta(d)
        items = []
        for p in d.iterdir() if d.is_dir() else ():
            if not _media_name_ok(p.name):
                continue
            try:
                st = _plain_file(p)
            except OSError:
                continue
            info = meta.get(p.name) if isinstance(meta.get(p.name), dict) else {}
            items.append({"name": p.name, "size": st.st_size, "mtime": int(st.st_mtime),
                          "emotion": str(info.get("emotion") or "")[:12], "added_at": info.get("added_at")})
        return items

    try:
        items = await asyncio.to_thread(collect)
    except (OSError, ValueError, RecursionError):
        return JSONResponse({"code": -1, "message": "无法安全读取素材清单"}, status_code=409)
    items.sort(key=lambda x: (-(x["mtime"] or 0)))
    return JSONResponse({"code": 0, "data": {"items": items, "meta_max_bytes": META_MAX_BYTES}})


@app.put("/api/console/media/{kind}/{name}")
@_serialized("media_write")
async def media_upload(kind: str, name: str, req: Request) -> JSONResponse:
    """上传一张素材图（正文就是图片字节，不带 multipart——省掉一个依赖），query 里可带 emotion 标签。

    名字、扩展名、魔数、大小全在这里校验；目录穿越从名字规则这一层就不可能。
    """
    try:
        d = _media_dir(kind)
    except ValueError as exc:
        return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
    try:
        data = await _bounded_body(req, MEDIA_MAX_BYTES)
    except ValueError:
        return JSONResponse({"code": -1, "message": "图片太大：上限 8 MB"}, status_code=413)
    norm, bad = _check_media_bytes(name, data)
    if bad is not None:
        return bad
    emotion = str(req.query_params.get("emotion") or "").strip()
    if len(emotion) > 12 or any(ord(ch) < 32 for ch in emotion):
        return JSONResponse({"code": -1, "message": "情绪标签最多 12 个字，且不能有控制字符"}, status_code=400)

    def _save() -> None:
        _media_dir(kind)
        d.mkdir(parents=True, exist_ok=True)
        target = d / norm
        if any(p.name.casefold() == norm.casefold() for p in d.iterdir()):
            raise FileExistsError
        meta = _read_media_meta(d)
        meta[norm] = {"emotion": emotion, "added_at": int(time.time())}
        out = target.open("xb")
        try:
            with out:
                out.write(data)
            _write_media_meta(d, meta)
        except BaseException:
            target.unlink(missing_ok=True)
            raise

    try:
        await asyncio.to_thread(_save)
    except FileExistsError:
        return JSONResponse({"code": -1, "message": "已有同名素材；不会覆盖原文件"}, status_code=409)
    except (OSError, ValueError, RecursionError):
        return JSONResponse({"code": -1, "message": "无法安全保存素材"}, status_code=409)
    return JSONResponse({"code": 0, "data": {"name": norm, "emotion": emotion}})


@app.get("/api/console/media/{kind}/{name}")
async def media_preview(kind: str, name: str):
    """预览 / 下载一张素材图。名字经过同一套校验，钉死在素材目录内。"""
    try:
        d = _media_dir(kind)
    except ValueError as exc:
        return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
    if not _media_name_ok(name):
        return JSONResponse({"code": -1, "message": "文件名不合法"}, status_code=400)
    try:
        data = await asyncio.to_thread(_read_local_file, d / name, MEDIA_MAX_BYTES)
    except (OSError, ValueError):
        return JSONResponse({"code": -1, "message": "没有这张素材"}, status_code=404)
    suffix = Path(name).suffix.lower()
    if not _image_magic_ok(data, suffix):
        return Response(status_code=415)
    return Response(data, media_type=MEDIA_EXTS[suffix])


@app.delete("/api/console/media/{kind}/{name}")
@_serialized("media_write")
async def media_delete(kind: str, name: str, req: Request) -> JSONResponse:
    """删除一张素材图（连同 meta.json 里的情绪标签）。"""
    try:
        d = _media_dir(kind)
    except ValueError as exc:
        return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
    body, bad = await _json_object(req, limit=2048)
    if bad is not None:
        return bad
    if set(body) != {"current_token"} or not _check_current_token(body.get("current_token")):
        return _reauth_required()
    if not _media_name_ok(name):
        return JSONResponse({"code": -1, "message": "文件名不合法"}, status_code=400)

    def _del() -> bool:
        target = d / name
        try:
            _plain_file(target)
        except FileNotFoundError:
            return False
        meta = _read_media_meta(d)
        saved = target.with_name(f".vl-deleting-{secrets.token_hex(16)}")
        target.rename(saved)
        try:
            if name in meta:
                meta.pop(name)
                _write_media_meta(d, meta)
        except BaseException:
            saved.rename(target)
            raise
        saved.unlink()
        return True

    try:
        gone = await asyncio.to_thread(_del)
    except (OSError, ValueError, RecursionError):
        return JSONResponse({"code": -1, "message": "无法安全删除素材；请检查素材目录状态"}, status_code=409)
    if not gone:
        return JSONResponse({"code": -1, "message": "没有这张素材"}, status_code=404)
    return JSONResponse({"code": 0, "data": {"deleted": name}})


@app.put("/api/console/media/{kind}/{name}/emotion")
@_serialized("media_write")
async def media_set_emotion(kind: str, name: str, req: Request) -> JSONResponse:
    """给素材打 / 改情绪标签。"""
    body, bad = await _json_object(req)
    if bad is not None:
        return bad
    emotion = str(body.get("emotion") or "").strip()
    if len(emotion) > 12 or any(ord(ch) < 32 for ch in emotion):
        return JSONResponse({"code": -1, "message": "情绪标签最多 12 个字，且不能有控制字符"}, status_code=400)
    if not _media_name_ok(name):
        return JSONResponse({"code": -1, "message": "文件名不合法"}, status_code=400)

    def _set() -> bool:
        d = _media_dir(kind)
        try:
            _plain_file(d / name)
        except FileNotFoundError:
            return False
        meta = _read_media_meta(d)
        info = meta.get(name) if isinstance(meta.get(name), dict) else {}
        meta[name] = {"emotion": emotion, "added_at": info.get("added_at") or int(time.time())}
        _write_media_meta(d, meta)
        return True

    try:
        done = await asyncio.to_thread(_set)
    except (OSError, ValueError, RecursionError):
        return JSONResponse({"code": -1, "message": "无法安全保存标签"}, status_code=409)
    if not done:
        return JSONResponse({"code": -1, "message": "没有这张素材"}, status_code=404)
    return JSONResponse({"code": 0, "data": {"name": name, "emotion": emotion}})


@app.post("/api/console/gate")
async def console_gate(req: Request) -> JSONResponse:
    """开门：签发有服务器到期时间的会话；不返回口令或其摘要。"""
    if _gate_locked():
        return JSONResponse({"code": -1, "message": "尝试次数过多，请 60 秒后再试"}, status_code=429)
    body, bad = await _json_object(req, limit=2048)
    if bad is not None:
        return bad
    if _gate_locked():
        return JSONResponse({"code": -1, "message": "尝试次数过多，请 60 秒后再试"}, status_code=429)
    want = _token_digest(body.get("token"))
    d = _gate_digest()
    if not d or not hmac.compare_digest(want, d):
        if d:                                       # 没设口令时不算输错
            _gate_fails["count"] += 1
            if _gate_fails["count"] >= _GATE_MAX_FAILS:
                _gate_fails.update(count=0, locked_until=_monotonic() + _GATE_LOCK_SECONDS)
        return JSONResponse({"code": -1, "message": "口令不对"}, status_code=401)
    _gate_fails.update(count=0, locked_until=0.0)   # 输对了，计数清零
    resp = JSONResponse({"code": 0, "data": {"ok": True}})
    _set_gate_cookie(resp, d)
    return resp


def _set_gate_cookie(response: Response, digest: str) -> None:
    response.set_cookie(_GATE_COOKIE, _new_gate_cookie(digest), max_age=_GATE_SESSION_SECONDS,
                        httponly=True, samesite="strict", path="/")


def _check_current_token(raw: Any) -> bool:
    if _gate_locked():
        return False
    saved = _gate_digest()
    if saved and hmac.compare_digest(_token_digest(raw), saved):
        _gate_fails.update(count=0, locked_until=0.0)
        return True
    _gate_fails["count"] += 1
    if _gate_fails["count"] >= _GATE_MAX_FAILS:
        _gate_fails.update(count=0, locked_until=_monotonic() + _GATE_LOCK_SECONDS)
    return False


def _reauth_required() -> JSONResponse:
    return JSONResponse({"code": -1, "message": "当前口令不正确、缺失或暂时锁定"}, status_code=403)


@app.get("/api/console/gate/token")
async def get_gate_token() -> JSONResponse:
    """只返回口令配置状态。"""
    return JSONResponse({"code": 0, "data": {"enabled": bool(_gate_digest())}})


@app.put("/api/console/gate/token")
@_serialized("gate_write")
async def set_gate_token(req: Request) -> JSONResponse:
    """只有知道当前口令的已解锁会话可以换锁；不能关闭锁。"""
    body, bad = await _json_object(req, limit=2048)
    if bad is not None:
        return bad
    raw = body.get("token")
    if raw is None:
        return JSONResponse({"code": -1, "message": "缺少 token 字段"}, status_code=400)
    if not isinstance(raw, str):
        return JSONResponse({"code": -1, "message": "口令必须是字符串"}, status_code=400)
    tok = raw.strip()
    if not re.fullmatch(r"[!-~]{16,64}", tok):
        return JSONResponse({"code": -1, "message": "新口令须为 16 至 64 位可打印 ASCII 字符，不含空格"}, status_code=400)
    if not _check_current_token(body.get("current_token")):
        return JSONResponse({"code": -1, "message": "当前口令不正确或暂时锁定"}, status_code=403)

    def _save() -> None:
        # 读-改-写整段持锁：和「标记向导步骤」同时发生时，谁也不会把对方刚写的内容覆盖掉
        with _FILE_WRITE_LOCK:
            cfg = _console_config()
            cfg["access_token"] = tok
            cfg["access_token_is_initial"] = False
            _atomic_write_json(CONSOLE_CONFIG, cfg)

    try:
        await asyncio.to_thread(_save)
    except OSError:
        return JSONResponse({"code": -1, "message": "写入口令失败；原有配置未替换"}, status_code=500)
    _gate_fails.update(count=0, locked_until=0.0)
    _STATUS_CACHE.clear()
    resp = JSONResponse({"code": 0, "data": {"enabled": True}})
    _set_gate_cookie(resp, _token_digest(tok))
    return resp


@app.post("/api/console/gate/lock")
async def lock_gate() -> JSONResponse:
    """主动上锁：清掉浏览器里的开门 cookie，下次打开回到门锁页。用别人的电脑看完之后点一下。"""
    global _SESSION_KEY
    _SESSION_KEY = secrets.token_bytes(32)
    resp = JSONResponse({"code": 0, "data": {"locked": True}})
    resp.delete_cookie(_GATE_COOKIE, path="/")
    return resp


# /api/console/status 的结果缓存。键里的文件签名一变（口令开关、守卫状态、向导进度改了）就作废，
# 否则 2 秒内复用：几个标签页同时轮询时只探一轮。
_STATUS_CACHE: dict = {"key": None, "ts": 0.0, "data": None}
_STATUS_TTL_SECONDS = 2.0


def _file_sig(p: Path) -> Optional[tuple]:
    """文件的 (修改时间纳秒, 大小)：变了就当内容变了。文件不存在返回 None。"""
    try:
        st = p.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _status_prelude() -> tuple:
    """算缓存键并读向导进度。都是文件操作，放线程里跑。"""
    key = (str(DATA), UPSTREAMS["astrbot"][0], UPSTREAMS["napcat"][0],
           _file_sig(CONSOLE_CONFIG), _file_sig(GUARD_STATUS_FILE), _file_sig(ASTRBOT_CONFIG), _file_sig(STATE_FILE),
           _file_sig(office_api.config_path(sys.modules[__name__])))
    return key, _read_state()


@app.get("/api/console/status")
async def console_status(request: Request, fresh: int = 0) -> dict:
    """状态真话表。规则：绿灯只来自上表列举的正向证据；探针并行且限时（A3/R23）。

    结果缓存 2 秒；?fresh=1 或请求头 X-VL-Fresh: 1 绕过缓存（缓存键见 _STATUS_CACHE 的说明）。
    请求头是给单页应用的主动刷新用的：它改 URL 会撞上按路径匹配的测试路由，用请求头没有这个问题。
    """
    if request.headers.get("x-vl-fresh") == "1":
        fresh = 1
    key, st = await asyncio.to_thread(_status_prelude)
    cached = _STATUS_CACHE.get("data")
    if (not fresh and cached is not None and _STATUS_CACHE.get("key") == key
            and time.time() - _STATUS_CACHE.get("ts", 0.0) < _STATUS_TTL_SECONDS):
        return copy.deepcopy(cached)
    qq, brain, astr, voice, dsh, guard = await asyncio.gather(
        _probe(probe_qq(), 4.0, "QQ 探针"),
        _probe(asyncio.to_thread(probe_brain), 3.0, "大脑探针"),
        _probe(asyncio.to_thread(probe_astrbot), 3.0, "AstrBot 探针"),
        _probe(asyncio.to_thread(probe_voice), 3.0, "语音探针"),
        _probe(office_api.probe(sys.modules[__name__]), 3.5, "轻办公探针"),
        asyncio.to_thread(probe_guard),
    )
    result = {
        "ts": time.time(),
        "qq": qq,
        "astrbot": astr,
        "brain": brain,
        "voice": voice,
        "dsh": dsh,
        "guard": guard,
        "gate_enabled": bool(_gate_digest()),
        "wizard": {"state": "done" if st.get("wizard_done") else "todo",
                   "steps": st.get("wizard_steps", {})},
        "version": VERSION,
    }
    _STATUS_CACHE.update(key=key, ts=time.time(), data=result)
    return copy.deepcopy(result)


@app.get("/api/console/upstream")
async def console_upstream() -> dict:
    """本地登记的组件版本与已知上游版本；不自动下载、不执行升级。"""
    try:
        data = json.loads((CONSOLE_DIR / "upstream-versions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"_说明": "版本登记文件不在镜像里"}
    return {"current": VERSION, "registry": data}


CHAT_UPLOAD_DIR = DATA / "astrbot" / "temp"
CHAT_UPLOAD_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


def _image_magic_ok(data: bytes, suffix: str) -> bool:
    if suffix == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


@app.put("/api/console/chat/upload/{name}")
async def chat_upload(name: str, req: Request) -> JSONResponse:
    """把浏览器里的图片放进 AstrBot 共享的 temp 目录，供试聊台消息引用；只接受常见图片。"""
    base = Path(name).name
    suffix = Path(base).suffix.lower()
    if not base or base != name or "\\" in base or _has_control(base) or suffix not in CHAT_UPLOAD_EXTS or len(base) > 120:
        return JSONResponse({"code": -1, "message": "只支持 png/jpg/jpeg/gif/webp 图片"}, status_code=400)
    try:
        data = await _bounded_body(req, 10 * 1024 * 1024)
    except ValueError:
        return JSONResponse({"code": -1, "message": "图片超过 10 MB"}, status_code=413)
    if not data or len(data) > 10 * 1024 * 1024:
        return JSONResponse({"code": -1, "message": "图片为空或超过 10 MB"}, status_code=400)
    if not _image_magic_ok(data, suffix):
        return JSONResponse({"code": -1, "message": "文件内容不是有效的图片"}, status_code=400)
    try:
        _plain_dir(CHAT_UPLOAD_DIR.parent)
        CHAT_UPLOAD_DIR.mkdir(exist_ok=True)
        _plain_dir(CHAT_UPLOAD_DIR)
        stored = f"chat_{secrets.token_hex(16)}{suffix}"
        with (CHAT_UPLOAD_DIR / stored).open("xb") as out:
            out.write(data)
    except OSError:
        return JSONResponse({"code": -1, "message": "无法安全保存图片"}, status_code=500)
    return JSONResponse({"code": 0, "data": {"path": f"/AstrBot/data/temp/{stored}", "name": base}})


@app.get("/api/console/healthz")
async def console_healthz() -> dict:
    """探活：进程在、能应答就回 ok。不带任何凭据、QQ 号或内部细节；上着锁也能访问（见 guard_host）。"""
    return {"ok": True, "version": VERSION, "build_id": os.environ.get("VL_BUILD_ID", "development")}


# ---------------------------------------------------------------- 向导与 QQ 助手端点（屏2）
@app.get("/api/console/qq/qrcode")
async def qq_qrcode() -> JSONResponse:
    """内嵌扫码取码（S4 已实证；码约 2 分钟轮换，前端拿到即渲染）。"""
    j = await napcat_api("/api/QQLogin/GetQQLoginQrcode")
    if not j or j.get("code") != 0:
        return JSONResponse({"code": -1, "message": "取码失败（鉴权或服务不可用）"}, status_code=200)
    return JSONResponse({"code": 0, "data": {"url": (j.get("data") or {}).get("qrcode", "")}})


@app.post("/api/console/wizard/step")
async def wizard_step(req: Request) -> JSONResponse:
    body, bad = await _json_object(req, limit=2048)
    if bad is not None:
        return bad
    step, done = body.get("step"), body.get("done")
    if not isinstance(step, str) or type(done) is not bool:
        return JSONResponse({"code": -1, "message": "步骤参数无效"}, status_code=400)
    if step not in WIZARD_STEPS:            # A4：步骤名白名单，不再任意写键
        return JSONResponse({"code": -1, "message": f"未知步骤：{step}"}, status_code=400)
    # （P1/P3 落地后 voice/dsh 均放开标记；未建成的拒标条款已随 not_built 占位一并退役。）
    def _save() -> dict:
        # 读-改-写整段持锁，最后原子替换：断电只会留下旧文件或新文件，不会有半截 JSON
        with _FILE_WRITE_LOCK:
            st = _read_state()
            steps = st.get("wizard_steps") if isinstance(st.get("wizard_steps"), dict) else {}
            steps[step] = done
            st.update(wizard_steps=steps,
                      # 未建成的步骤（voice/dsh 无 UI 入口可标记）视为不挡路——修「向导永不可完成」
                      wizard_done=all(steps.get(k) for k in WIZARD_STEPS if k in ("brain", "qq", "resident")))
            _atomic_write_json(STATE_FILE, st)
            return st

    st = await asyncio.to_thread(_save)
    _STATUS_CACHE.clear()                    # 向导进度是状态表的一部分，缓存里的旧了
    return JSONResponse({"code": 0, "data": st})


@app.post("/api/console/brain/models")
async def brain_models(req: Request) -> JSONResponse:
    """Fetch from a known public model endpoint after confirming the destination."""
    body, bad = await _json_object(req, limit=4096)
    if bad is not None:
        return bad
    base, key = body.get("base"), body.get("key")
    if (not isinstance(base, str) or not _provider_base_allowed(base) or not isinstance(key, str)
            or not 1 <= len(key) <= BRAIN_KEY_MAX or not key.isascii() or _has_control(key)):
        return JSONResponse({"code": -1, "message": "模型地址或 API Key 不受支持"}, status_code=400)
    if not _check_current_token(body.get("current_token")):
        return _reauth_required()
    try:
        async with client.stream("GET", base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"},
                                 timeout=8, follow_redirects=False) as r:
            if r.status_code != 200:
                return JSONResponse({"code": -1, "message": f"模型服务未接受请求（HTTP {r.status_code}）"}, status_code=502)
            data = json.loads(await _upstream_bytes(r, 2 * 1024 * 1024)).get("data") or []
        names = [m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)
                 and 0 < len(m["id"]) <= BRAIN_MODEL_MAX and not _has_control(m["id"])]
        return JSONResponse({"models": names[:200]})
    except (httpx.HTTPError, AttributeError, ValueError, TypeError, RecursionError):
        return JSONResponse({"code": -1, "message": "未能读取模型列表"}, status_code=502)


# ---------------------------------------------------------------- 用量 / 记忆时间线 / 联网范围
# 具体路由在 extras.py；这里只保留测试和运行时共享的路径常量。
USAGE_CONFIG = DATA / "config" / "usage_prices.json"
USAGE_DEFAULT = {"currency": "CNY", "models": {}, "daily_budget": 0, "monthly_budget": 0}
USAGE_MAX_MODELS = 100
MEMORY_DB = DATA / "astrbot" / "plugin_data" / "astrbot_plugin_memory_companion" / "memory_companion.db"
MEMORY_TIMELINE_MAX = 100


# ---------------------------------------------------------------- 大脑：在线编辑
# 一个大脑 = AstrBot 里的一个模型条目（provider）；地址、Key、超时住在它挂靠的连接配置（provider_source）里。
# 浏览器经网关看到的清单里 Key 一律是 "****"（见 _gateway 的脱敏），所以编辑不能让浏览器把整份配置回传——
# 那样真 Key 会被掩码盖掉。这里由服务端直接读真配置，只改用户动过的字段，再写回去；响应里不带 Key。
BRAIN_EDITABLE = ("model", "api_base", "timeout", "key")
BRAIN_PROVIDER_ID = re.compile(r"^[\w.\- ]{1,64}$")
BRAIN_MODEL_MAX = 200
BRAIN_API_BASE_MAX = 500
BRAIN_KEY_MAX = 512
BRAIN_TIMEOUT_MIN, BRAIN_TIMEOUT_MAX = 5, 600          # 秒。AstrBot 自己的默认值是 120
_MASK_ONLY = re.compile(r"^\*+$")                      # 整串星号：清单里脱敏之后的样子，等于「没改」


def _has_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 0x7f for ch in text)


def _provider_base_allowed(value) -> bool:
    """New browser-managed connections only; not a network firewall for AstrBot."""
    return model_base(value) is not None


def check_brain_edit(body: dict) -> tuple[dict, str]:
    """校验大脑编辑请求，返回 (要改的字段, 错误原因)；不合法时要改的字段为空。

    只认 model / api_base / timeout / key 四个字段，没给的（或给了 null）不改。key 留空、全是星号或没给
    都表示不换 Key——这时返回的字段里没有 key，原密钥一个字节都不会被动。
    """
    unknown = [k for k in body if k not in BRAIN_EDITABLE]
    if unknown:
        return {}, "有不认识的字段：" + "、".join(repr(k)[:40] for k in sorted(map(str, unknown))[:5])
    changes: dict = {}
    model = body.get("model")
    if model is not None:
        if not isinstance(model, str) or not model.strip():
            return {}, "模型名不能为空"
        model = model.strip()
        if len(model) > BRAIN_MODEL_MAX or _has_control(model):
            return {}, f"模型名最多 {BRAIN_MODEL_MAX} 个字符，且不能换行"
        changes["model"] = model
    base = body.get("api_base")
    if base is not None:
        if not isinstance(base, str) or not base.strip():
            return {}, "API 地址不能为空"
        base = base.strip()
        try:
            u = urlsplit(base)
            u.port                                              # 写了端口却不是数字时这里抛 ValueError
            bad_url = (u.scheme not in ("http", "https") or not u.hostname or u.username is not None
                       or u.password is not None or bool(u.query) or bool(u.fragment))
        except ValueError:
            bad_url = True
        if bad_url or not _provider_base_allowed(base):
            return {}, "只接受 OpenAI、DeepSeek 或火山方舟的 HTTPS API 地址"
        if len(base) > BRAIN_API_BASE_MAX or any(ch.isspace() for ch in base) or _has_control(base):
            return {}, f"API 地址最多 {BRAIN_API_BASE_MAX} 个字符，且不能有空格"
        changes["api_base"] = base
    timeout = body.get("timeout")
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            return {}, "超时必须是一个数字（秒）"
        try:
            seconds = float(timeout)
        except OverflowError:
            return {}, "超时必须是一个数字（秒）"
        if not math.isfinite(seconds) or not BRAIN_TIMEOUT_MIN <= seconds <= BRAIN_TIMEOUT_MAX:
            return {}, f"超时需要在 {BRAIN_TIMEOUT_MIN} 到 {BRAIN_TIMEOUT_MAX} 秒之间"
        changes["timeout"] = int(seconds) if seconds.is_integer() else round(seconds, 1)
    key = body.get("key")
    if key is not None:
        if not isinstance(key, str):
            return {}, "Key 必须是字符串"
        key = key.strip()
        if key and not _MASK_ONLY.fullmatch(key):               # 留空或全是星号：不换
            if len(key) > BRAIN_KEY_MAX or not key.isascii() or any(ch.isspace() for ch in key) or _has_control(key):
                return {}, f"Key 最多 {BRAIN_KEY_MAX} 个字符，且不能有空格或换行"
            changes["key"] = key
    if not changes:
        return {}, "没有要修改的内容"
    return changes, ""


def _key_like_before(old, new: str):
    """新 Key 按原来的形态写回：AstrBot 现在存的是列表（Key 池），老配置里可能是字符串。"""
    if isinstance(old, list) or old is None:
        return [new]
    return new


def merge_brain_edit(provider: dict, source: Optional[dict], changes: dict) -> tuple[dict, Optional[dict]]:
    """把要改的字段写进大脑配置的副本，返回 (新的模型条目, 新的连接配置或 None)。入参不被改动。

    model 在模型条目上。连接信息（api_base / timeout / key）住在挂靠的连接配置里；模型条目自己带了同名字段时
    （AstrBot 合并后以模型条目为准）就改它自己那一份，否则改连接配置——总之改的是真正生效的那一份。
    没挂靠连接配置的老式写法直接写在模型条目上。
    """
    provider_new = copy.deepcopy(provider)
    source_new = copy.deepcopy(source) if source is not None else None
    if "model" in changes:
        provider_new["model"] = changes["model"]
    for field in ("api_base", "timeout", "key"):
        if field not in changes:
            continue
        value = changes[field]
        old = provider.get(field) if (source_new is None or field in provider_new) else source.get(field)
        value = _key_like_before(old, value) if field == "key" else value
        if source_new is None or field in provider_new:
            provider_new[field] = value
        else:
            source_new[field] = value
    return provider_new, source_new


def _brain_key_set(provider: dict, source: Optional[dict]) -> bool:
    """合并后到底有没有 Key。只回答有或没有，不返回 Key 本身。"""
    keys = {**(source or {}), **provider}.get("key")
    if isinstance(keys, list):
        return any(isinstance(k, str) and bool(k.strip()) for k in keys)
    return isinstance(keys, str) and bool(keys.strip())


async def _astrbot_admin_call(tok: str, method: str, path: str, **kwargs) -> tuple[str, httpx.Response]:
    """带凭据请求一次 AstrBot 管理接口。凭据过期（401）就强换一次重来，返回 (最新的凭据, 响应)。

    连接层瞬时错误重试一次（只重试幂等 GET；写操作不自动重放，避免重复创建）。
    """
    base = UPSTREAMS["astrbot"][0]
    async def send(token: str):
        async with client.stream(method, base + path, headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
                                 follow_redirects=False, **kwargs) as r:
            return httpx.Response(r.status_code, headers=r.headers, content=await _upstream_bytes(r, 8 * 1024 * 1024))

    try:
        r = await send(tok)
    except httpx.TransportError:
        if method.upper() != "GET":
            raise
        await asyncio.sleep(0.15)
        r = await send(tok)
    if r.status_code == 401:
        new_tok = await astrbot_jwt(force=True)
        if new_tok:
            tok = new_tok
            r = await send(new_tok)
    return tok, r


def _upstream_json(r: httpx.Response) -> dict:
    """AstrBot 回应的 JSON 对象；不是 JSON 或不是对象时返回空字典。"""
    try:
        body = r.json()
    except (ValueError, RecursionError):
        return {}
    return body if isinstance(body, dict) else {}


def _keys_in(*configs) -> list[str]:
    """这几份配置里出现过的 Key（去重、长的在前）。只用来从要回给浏览器的文字里把它们抹掉。"""
    found = set()
    for cfg in configs:
        if not isinstance(cfg, dict):
            continue
        keys = cfg.get("key")
        for k in (keys if isinstance(keys, list) else [keys]):
            if isinstance(k, str) and k.strip():
                found.add(k.strip())
    return sorted(found, key=len, reverse=True)


def _without_keys(text: str, keys: list[str]) -> str:
    """mask_sensitive_log 只认几种固定的 Key 形态；这里再按原文把已知的 Key 逐个抹掉（长的先抹）。"""
    for k in keys:
        text = text.replace(k, "****")
    return text


@app.patch("/api/console/brain/providers/{provider_id}")
@_serialized("astrbot_config_write")
async def brain_provider_edit(provider_id: str, req: Request) -> JSONResponse:
    """在线编辑模型名、超时、Key，仅允许在同一已确认服务地址内维护。

    请求体 {"model": ..., "api_base": ..., "timeout": ..., "key": ...}，给了哪个改哪个。
    key 留空、没给或等于清单里脱敏后的 "****" 时原样保留真实密钥。响应里只有「有没有 Key」，没有 Key 本身。
    门锁与 Origin 校验在 guard_host 里对所有 /api/console/* 一视同仁。
    """
    pid = provider_id
    if not _provider_id(pid):
        return JSONResponse({"code": -1, "message": "大脑代号里不能有斜杠、问号这类特殊字符"}, status_code=400)
    body, bad = await _json_object(req)
    if bad is not None:
        return bad
    current_token = body.pop("current_token", None)
    expected_endpoint = body.pop("expected_endpoint", None)
    changes, error = check_brain_edit(body)
    if error:
        return JSONResponse({"code": -1, "message": error}, status_code=400)
    if not _check_current_token(current_token):
        return _reauth_required()
    tok = await astrbot_jwt()
    if not tok:
        return JSONResponse({"code": -1, "message": "控制台登录不上 AstrBot 面板：管家可能还没起来，或者 data/config/console.json "
                                                     "里的面板账号密码不对（可重新运行 安装.bat）"}, status_code=502)
    quoted = quote(pid, safe="")
    try:
        tok, r = await _astrbot_admin_call(tok, "GET", f"/api/v1/providers/{quoted}", timeout=10.0)
        provider = _upstream_json(r).get("data") if r.status_code == 200 else None
        provider = provider.get("provider") if isinstance(provider, dict) else None
        if r.status_code != 200:
            if r.status_code == 400:                           # AstrBot 对「不存在」回的就是 400
                return JSONResponse({"code": -1, "message": f"找不到大脑「{pid}」——它可能已经被删掉了"}, status_code=404)
            return JSONResponse({"code": -1, "message": f"读不到这个大脑的配置（AstrBot 返回 {r.status_code}）"}, status_code=502)
        if not isinstance(provider, dict):
            return JSONResponse({"code": -1, "message": "AstrBot 返回的大脑配置不是预期的样子"}, status_code=502)
        source: Optional[dict] = None
        source_id = str(provider.get("provider_source_id") or "").strip()
        if source_id:
            if not _provider_id(source_id):
                return JSONResponse({"code": -1, "message": "连接标识不在在线维护白名单"}, status_code=403)
            tok, r = await _astrbot_admin_call(tok, "GET", f"/api/v1/provider-sources/{quote(source_id, safe='')}",
                                               timeout=10.0)
            data = _upstream_json(r).get("data") if r.status_code == 200 else None
            source = data.get("provider_source") if isinstance(data, dict) else None
            if not isinstance(source, dict):
                return JSONResponse({"code": -1, "message": "无法核对该模型的连接配置"}, status_code=502)
        old_effective = {**(source or {}), **provider}
        old_base = model_base(old_effective.get("api_base"))
        if old_base is None or old_base != model_base(expected_endpoint):
            return JSONResponse({"code": -1, "message": "模型连接未核验或已改变，请刷新"}, status_code=409)
        if "api_base" in changes and model_base(changes["api_base"]) != old_base:
            return JSONResponse({"code": -1, "message": "不能更换已有连接的服务商，请新建连接并为它填写专用 Key"}, status_code=409)
        provider_new, source_new = merge_brain_edit(provider, source, changes)
        effective = {**(source_new or {}), **provider_new}
        if (not _model_options_allowed(effective) or (source_new is not None and source_new != source
                                                       and not _model_options_allowed(source_new))):
            return JSONResponse({"code": -1, "message": "现有提供方不在在线维护白名单；请离线核验"}, status_code=403)
        # 上游的报错文字可能原样回显 Key：回给浏览器之前，先按正则打码，再按原文抹掉这里见过的每一个 Key（新老都算）
        secrets = _keys_in(provider, source) + ([changes["key"]] if "key" in changes else [])

        def upstream_message(r: httpx.Response) -> str:
            return _without_keys(mask_sensitive_log(str(_upstream_json(r).get("message") or "")), secrets)[:160]

        # 先写连接配置、再写模型条目。AstrBot 每写一次都会立刻按当时的配置把受影响的大脑重新初始化一遍：
        # 反过来的话，启用中的大脑会先拿旧的地址、旧的 Key 初始化一次，再按新的重来一次——白连一回，
        # 旧 Key 要是已经作废，还会在日志里留下一次失败的请求。
        connection_saved = False
        if source_new is not None and source_new != source:
            if model_base(source.get("api_base")) != old_base:
                return JSONResponse({"code": -1, "message": "合并前后的连接不一致，请离线核验"}, status_code=409)
            tok, r = await _astrbot_admin_call(tok, "PUT", f"/api/v1/provider-sources/{quote(source_id, safe='')}",
                                               json={"config": source_new}, timeout=30.0)
            if not _write_ok(r):
                return JSONResponse({"code": -1, "message": f"连接配置没有保存成功（{r.status_code}）：{upstream_message(r)}"},
                                    status_code=502)                      # 这一步没过：什么都没改
            connection_saved = True
        if provider_new != provider:
            # 写回时 enable 缺了就按「停用」补上：AstrBot 的请求模型会给没带 enable 的配置默认启用，
            # 那会把一个原本停着的大脑悄悄开起来。
            provider_new.setdefault("enable", False)
            tok, r = await _astrbot_admin_call(tok, "PUT", f"/api/v1/providers/{quoted}",
                                               json={"config": provider_new}, timeout=30.0)
            if not _write_ok(r):
                # 连接配置上一步已经写进去了：说清楚现在是什么状态，别让人以为整件事都没发生
                head = "连接配置已更新，但模型设置没有保存成功" if connection_saved else "模型设置没有保存成功"
                return JSONResponse({"code": -1, "message": f"{head}（{r.status_code}）：{upstream_message(r)}"},
                                    status_code=502)
    except (httpx.HTTPError, ValueError) as exc:
        return JSONResponse({"code": -1, "message": f"AstrBot 不可达：{type(exc).__name__}"}, status_code=502)
    merged = {**(source_new or {}), **provider_new}
    print(f"[console] 已更新大脑 {pid}：" + "、".join(changes), flush=True)      # 只记改了哪些字段，不记内容
    _STATUS_CACHE.clear()                        # 大脑探针读的就是这份配置：状态表不要再用缓存的旧话
    return JSONResponse({"code": 0, "data": {
        "id": pid, "model": str(merged.get("model") or ""), "api_base": str(merged.get("api_base") or ""),
        "timeout": merged.get("timeout"),
        # 连接配置没读到（只改了模型名）时说不清有没有 Key：如实回 null，不猜
        "key_set": _brain_key_set(provider_new, source_new) if (source_new is not None or not source_id) else None,
        "key_changed": "key" in changes, "changed": sorted(changes),
    }})


def _read_qq_linkinfo() -> dict:
    """NapCat 反连配置只读摘要（文件来自容器只读挂载）。"""
    info: dict = {"onebot": None, "webui": None}
    try:
        _plain_dir(NAPCAT_CONFIG)
        bot = _read_guard_binding().get("bot_qq")
        selected = NAPCAT_CONFIG / f"onebot11_{bot}.json" if bot else None
        bound = selected is not None and os.path.lexists(selected)
        cfg = json.loads(_read_local_file(selected if bound else NAPCAT_CONFIG / "onebot11.json", 64 * 1024),
                         object_pairs_hook=_unique_object)
        network = cfg.get("network")
        routes = network.get("websocketClients") if isinstance(network, dict) else None
        token = _console_config().get("onebot_token")
        if isinstance(routes, list) and len(routes) == 1 and isinstance(routes[0], dict):
            route = routes[0]
            supplied = route.get("token")
            if (route.get("enable") is True and route.get("url") == "ws://astrbot:6199/ws"
                    and isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token)
                    and isinstance(supplied, str) and supplied.isascii() and hmac.compare_digest(token, supplied)):
                info["onebot"] = {"source": "bound" if bound else "default"}
                for key, output in [("heartInterval", "heart"), ("reconnectInterval", "reconnect")]:
                    value = route.get(key)
                    info["onebot"][output] = value if type(value) is int and 0 <= value <= 300000 else None
    except (OSError, AttributeError, ValueError, RecursionError):
        pass
    info["webui"] = {"token_set": bool(_napcat_token())}
    return info


@app.get("/api/console/qq/linkinfo")
async def qq_linkinfo() -> dict:
    """QQ 屏「连接详情」：NapCat 反连配置只读摘要。读盘放线程里，不占事件循环。"""
    return {"code": 0, "data": await asyncio.to_thread(_read_qq_linkinfo)}


def _read_console_log_tail(path: Path | None = None) -> list:
    """控制台自己日志的最后 30 行（原样，未脱敏；脱敏见 mask_sensitive_log）。"""
    path = LOGS / "console.log" if path is None else Path(path)
    return path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]


async def _masked_logs(lines: list) -> list:
    """给一批日志行打码。QQ 号清单可能要读盘（有 60 秒缓存），放线程里取。"""
    nums = await asyncio.to_thread(_qq_numbers)
    return [mask_sensitive_log(ln, nums) for ln in lines]


async def _astrbot_log_tail() -> list:
    """经网关取 AstrBot 实时日志尾巴（容器日志不在挂载目录里，只能走接口）；不可用时如实说明。"""
    tok = await astrbot_jwt()
    if tok:
        try:
            r = await client.get(UPSTREAMS["astrbot"][0] + "/api/v1/logs/history",
                                 params={"limit": 30},
                                 headers={"Authorization": f"Bearer {tok}"}, timeout=6.0)
            items = ((r.json().get("data") or {}).get("logs")) or []
            out = [f"[{it.get('level', '')}] {it.get('data', '')}" for it in items if isinstance(it, dict)]
            if out:
                return await _masked_logs(out)
        except Exception:
            pass
    return ["（AstrBot 日志暂不可读：管理服务未就绪，或面板凭据不可用。"
            "也可在命令行执行 docker logs vl-astrbot 查看）"]


@app.get("/api/console/diagnose")
async def console_diagnose() -> dict:
    """诊断屏数据源：全探针（并行限时）+ 关键日志尾巴（凭据与 QQ 号打码，见 mask_sensitive_log）。"""
    logs = {"astrbot": await _astrbot_log_tail()}
    try:
        tail = await asyncio.to_thread(_read_console_log_tail)       # 整份日志可能有 5MB，读盘放线程
        logs["console"] = await _masked_logs(tail)
    except Exception:
        logs["console"] = ["（日志不存在或不可读）"]
    nhost, nport = _addr_of("napcat")
    qq, brain, astr, voice, dsh, port_8080, docker_heart = await asyncio.gather(
        _probe(probe_qq(), 4.0, "QQ 探针"),
        _probe(asyncio.to_thread(probe_brain), 3.0, "大脑探针"),
        _probe(asyncio.to_thread(probe_astrbot), 3.0, "AstrBot 探针"),
        _probe(asyncio.to_thread(probe_voice), 3.0, "语音探针"),
        _probe(office_api.probe(sys.modules[__name__]), 3.5, "轻办公探针"),
        _tcp_up_async(8080),
        _tcp_up_async(nport, nhost),
    )
    guard = await asyncio.to_thread(probe_guard)
    return {
        "ts": time.time(),
        "guard": guard,                           # 与 /api/console/status 同一形状；probes 里也放一份，诊断屏按探针逐项显示
        "gate_enabled": bool(_gate_digest()),
        "probes": {"qq": qq, "astrbot": astr, "brain": brain,
                   "voice": voice,
                   "dsh": dsh,
                   "guard": guard,
                   "port_8080": {"state": "up" if port_8080 else "down", "evidence": "本服务自身"},
                   "docker_heart": {"state": "up" if docker_heart else "down",
                                    "evidence": "vl-heart 容器服务地址"}},
        "logs": logs,
    }



# ---------------------------------------------------------------- 网关
# 服务端持凭据自动登录上游并续期 JWT；前端只跟 /api/console/astrbot/* 与
# /api/console/napcat/* 说话，永不接触上游密码。AstrBot 端点以 /api/v1/openapi.json 为准。
_AB_JWT: dict = {"token": "", "ts": 0.0}


_AB_SETUP_CLAIMED = False


async def _claim_dashboard_setup(tok: str) -> None:
    """全新安装后，AstrBot 面板处于「必须先完成初始设置」状态：只要有人打开一次自带面板，
    就会被要求设一个新密码，控制台保存的密码随即失效，所有经网关的页面一起失联。

    这里在首次登录后，直接用控制台保存的账号密码把这项设置完成掉，让面板密码与控制台
    保存的保持一致。每个进程只尝试一次；失败只记日志，不影响登录本身。
    """
    global _AB_SETUP_CLAIMED
    if _AB_SETUP_CLAIMED:
        return
    _AB_SETUP_CLAIMED = True
    base, auth = UPSTREAMS["astrbot"][0], {"Authorization": f"Bearer {tok}"}
    try:
        r = await client.get(base + "/api/v1/auth/setup-status", headers=auth, timeout=6.0)
        if not ((r.json().get("data") or {}).get("setup_required")):
            return
        c = _dashboard_creds()
        r = await client.post(base + "/api/v1/auth/setup", headers=auth, timeout=8.0,
                              json={"username": c["u"], "password": c["p"], "confirm_password": c["p"]})
        if r.status_code == 200 and r.json().get("status") == "ok":
            print("[console] 已用生成的密码完成 AstrBot 面板的初始设置", flush=True)
        else:
            print(f"[console] AstrBot 面板的初始设置没有完成（HTTP {r.status_code}）："
                  f"打开自带面板时它可能仍会要求设置新密码，那会让控制台失去访问权限", flush=True)
    except Exception as exc:
        print(f"[console] 检查 AstrBot 面板初始设置失败：{exc}", flush=True)


def _astrbot_jwt_fresh() -> Optional[str]:
    """AstrBot 凭据缓存里那份还没过期就返回它，否则返回 None。"""
    if _AB_JWT["token"] and time.time() - _AB_JWT["ts"] < 3000:
        return _AB_JWT["token"]
    return None


async def astrbot_jwt(force: bool = False) -> Optional[str]:
    # 与 napcat_jwt 同样的两段式：先无锁看一眼缓存，没命中再进锁；进锁后再看一眼。
    # 凭据过期那一刻同时到达的一批请求只发一次登录，不会每个请求各自去登录一遍。
    if not force:
        cached = _astrbot_jwt_fresh()
        if cached:
            return cached
    async with _loop_lock("astrbot_jwt"):
        if not force:
            cached = _astrbot_jwt_fresh()
            if cached:
                return cached
        c = _dashboard_creds()
        if not c.get("u"):
            return None
        try:
            r = await client.post(UPSTREAMS["astrbot"][0] + "/api/auth/login",
                                  json={"username": c["u"], "password": c["p"]})
            tok = ((r.json().get("data") or {}).get("token"))
            if tok:
                _AB_JWT.update(token=tok, ts=time.time())
                await _claim_dashboard_setup(tok)
                return tok
        except Exception:
            pass
        return None


async def _gateway(request: Request, prefix: str, base_path: str, auth: str, tail: str,
                   body: bytes | None, query: dict | None = None) -> Response:
    """Only called after the route and payload have been validated."""
    up_path = base_path + "/" + quote(tail, safe="/!")
    if query:
        up_path += "?" + urlencode(query)
    url = UPSTREAMS[prefix][0] + up_path
    get_token = astrbot_jwt if auth == "astrbot" else napcat_jwt
    stream_ok = tail in {"chat", "logs/live"}
    # Never relay upstream cookies, redirects, or arbitrary response types.
    for retry in (False, True):
        tok = await get_token(force=retry)
        if not tok:
            break
        headers = {"Authorization": f"Bearer {tok}", "Accept-Encoding": "identity",
                   "Accept": "application/json, text/event-stream" if stream_ok else "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if tail == "logs/live" and re.fullmatch(r"[0-9]{1,20}", request.headers.get("last-event-id", "")):
            headers["Last-Event-ID"] = request.headers["last-event-id"]
        transport = stream_client if stream_ok else client
        r = None
        handed_off = False
        try:
            r = await transport.send(transport.build_request(request.method, url, content=body, headers=headers),
                                     stream=True, follow_redirects=False)
            if r.status_code == 401 or (auth == "napcat" and r.status_code == 403):
                continue
            if r.status_code == 204:
                return Response(status_code=204)
            if not 200 <= r.status_code < 300:
                return JSONResponse({"status": "error", "message": f"{prefix} 未完成请求（HTTP {r.status_code}）"},
                                    status_code=502)
            if request.method == "HEAD":
                return Response(status_code=200)
            ctype = r.headers.get("content-type", "").split(";", 1)[0].lower().strip()
            if stream_ok and ctype == "text/event-stream":
                handed_off = True
                return StreamingResponse(_bounded_events(r, request, redact=tail == "logs/live"), media_type=ctype)
            if ctype == "application/json":
                data = json.loads(await _upstream_bytes(r, 8 * 1024 * 1024))
                _mask_keys(data)
                if not isinstance(data, dict) or data.get("status") != "ok":
                    return JSONResponse({"status": "error", "message": f"{prefix} 未接受此项操作"}, status_code=502)
                if request.method == "POST" and re.fullmatch(r"providers/[^/]+/test", tail):
                    result = data.get("data")
                    if not isinstance(result, dict) or result.get("status") != "available":
                        return JSONResponse({"status": "error", "message": "模型未通过连接测试"}, status_code=502)
                    return JSONResponse({"status": "ok", "data": {"status": "available"}})
                if request.method != "GET" and tail != "chat":
                    return JSONResponse({"status": "ok", "data": {}})
                if tail in {"provider-sources", "providers", "config-profiles/default", "bots", "bots/stats"} or tail.startswith("knowledge-bases"):
                    data = _gateway_public_view(tail, data)
                if tail == "logs/history" and isinstance(data, dict) and isinstance(data.get("data"), dict):
                    for item in data["data"].get("logs", []):
                        if isinstance(item, dict) and isinstance(item.get("data"), str):
                            item["data"] = mask_sensitive_log(item["data"], _qq_numbers())
                return JSONResponse(data)
            break
        except (httpx.HTTPError, ValueError, RecursionError, TypeError):
            break
        finally:
            if r is not None and not handed_off:
                await r.aclose()
    return JSONResponse({"status": "error", "message": f"{prefix} 不可用、鉴权失败或响应不受支持"}, status_code=502)


async def _upstream_bytes(response: httpx.Response, limit: int) -> bytes:
    data = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=8192):
        if len(data) + len(chunk) > limit:
            raise ValueError("Upstream response exceeds limit")
        data.extend(chunk)
    return bytes(data)


async def _bounded_events(response: httpx.Response, request: Request, *, redact: bool) -> AsyncIterator[bytes]:
    total = 0
    pending = b""
    try:
        async with asyncio.timeout(300):
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > 8 * 1024 * 1024 or not _gate_ok(request):
                    return
                if not redact:
                    yield chunk
                    continue
                lines = (pending + chunk).split(b"\n")
                pending = lines.pop()
                if len(pending) > 65536 or any(len(line) > 65536 for line in lines):
                    return
                for line in lines:
                    yield mask_sensitive_log(line.decode("utf-8", errors="replace"), _qq_numbers()).encode("utf-8") + b"\n"
    except (TimeoutError, httpx.HTTPError):
        return
    finally:
        await response.aclose()


_PROFILE_FIELDS = {
    "platform_settings": {"segmented_reply": {"enable", "words_count_threshold", "interval"}, "reply_with_quote": None},
    "provider_settings": {"display_reasoning_text": None, "datetime_system_prompt": None,
                          "default_image_caption_provider_id": None},
    "agent_runner": {"config": {"model": {"fallback_provider_ids": None}}},
}


def _select_fields(node, schema) -> dict:
    if not isinstance(node, dict):
        return {}
    return {key: _select_fields(node[key], schema[key]) if isinstance(schema, dict) and schema[key] is not None else node[key]
            for key in schema if key in node}


def _gateway_public_view(path: str, data):
    if not isinstance(data, dict):
        return data
    value = data.get("data")
    status = {k: data[k] for k in ("status", "code") if k in data}
    if path == "config-profiles/default":
        return status | {"data": {"config": _select_fields(value.get("config", {}) if isinstance(value, dict) else {}, _PROFILE_FIELDS)}}
    if path.startswith("knowledge-bases"):
        fields = {"kb_id", "kb_name", "doc_count", "embedding_provider_id"}
        if path.endswith("/documents"):
            fields = {"doc_id", "doc_name", "chunk_count", "created_at"}
        if path == "knowledge-bases" or path.endswith("/documents"):
            items = value.get("items") if isinstance(value, dict) else None
            return status | {"data": {"items": [_select_fields(item, fields) for item in items if isinstance(item, dict)]
                                        if isinstance(items, list) else []}}
        return status | {"data": _select_fields(value, fields)}
    wrapped = {"providers": "providers", "provider-sources": "provider_sources", "bots": "bots", "bots/stats": "platforms"}[path]
    fields = {
        "providers": {"id", "model", "type", "provider_type", "enable", "provider_source_id", "api_base", "timeout", "key"},
        "provider-sources": {"id", "type", "provider_type", "key", "api_base"},
        "bots": {"id", "type", "enable"}, "bots/stats": {"id", "type", "status", "connected", "count"},
    }[path]
    def item_view(item):
        out = _select_fields(item, fields)
        if "api_base" in out and not _model_options_allowed(item):
            out.pop("api_base")
        return out
    if isinstance(value, dict) and isinstance(value.get(wrapped), list):
        value = {wrapped: [item_view(item) for item in value[wrapped]]}
    elif isinstance(value, list):
        value = [item_view(item) for item in value]
    else:
        value = {wrapped: []}
    return status | {"data": value}


def _patch_profile(node: dict, change: dict, allowed) -> dict:
    if not isinstance(change, dict) or not change or set(change) - set(allowed):
        raise ValueError("只允许保存控制台支持的字段")
    result = dict(node) if isinstance(node, dict) else {}
    for key, value in change.items():
        nested = allowed[key] if isinstance(allowed, dict) else None
        if nested is not None:
            value = _patch_profile(result.get(key, {}), value, nested)
        else:
            valid = (
                type(value) is bool if key in {"enable", "reply_with_quote", "display_reasoning_text", "datetime_system_prompt", "dual_output"}
                else type(value) is int and 1 <= value <= 5000 if key == "words_count_threshold"
                else isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1 if key == "trigger_probability"
                else isinstance(value, list) and len(value) <= 32 and all(_provider_id(s) for s in value)
                if key == "fallback_provider_ids" else isinstance(value, str) and len(value) <= 160 and not _has_control(value)
            )
            if key == "interval":
                m = re.fullmatch(r"\s*(\d{1,2}(?:\.\d{1,3})?)\s*,\s*(\d{1,2}(?:\.\d{1,3})?)\s*", value) if valid else None
                valid = bool(m and 0 <= float(m[1]) <= float(m[2]) <= 60)
            if not valid:
                raise ValueError(f"无效设置：{key}")
        result[key] = value
    return result


async def _profile_write(body: dict, expected, req: Request) -> JSONResponse:
    try:
        _patch_profile({}, body, _PROFILE_FIELDS)
    except ValueError as exc:
        return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
    selected = body.get("provider_settings", {}).get("default_image_caption_provider_id")
    fallback = body.get("agent_runner", {}).get("config", {}).get("model", {}).get("fallback_provider_ids", [])
    ids = set(([selected] if selected else []) + fallback)
    if (not isinstance(expected, dict) or ids != expected.keys()
            or not all(_provider_id(pid) and _provider_base_allowed(base) for pid, base in expected.items())):
        return JSONResponse({"code": -1, "message": "需要确认识图或备用模型的服务地址"}, status_code=400)
    tok = await astrbot_jwt()
    if not tok:
        return JSONResponse(_NO_PANEL_CREDS, status_code=502)
    try:
        tok, response = await _astrbot_admin_call(tok, "GET", "/api/v1/config-profiles/default")
        current = (_upstream_json(response).get("data") or {}).get("config") if response.status_code == 200 else None
        if not isinstance(current, dict):
            return JSONResponse({"code": -1, "message": "无法读取当前配置"}, status_code=502)
        merged = _patch_profile(current, body, _PROFILE_FIELDS)
        for pid, base in expected.items():
            if not await _model_remote_allowed(tok, pid, expected_endpoint=base,
                                               required_type="openai_chat_completion", require_enabled=True):
                return JSONResponse({"code": -1, "message": "所选识图或备用模型未启用，或地址已改变，请刷新"}, status_code=409)
        if not _gate_ok(req):
            return _reauth_required()
        _, response = await _astrbot_admin_call(tok, "PUT", "/api/v1/config-profiles/default", json=merged, timeout=30.0)
    except ValueError as exc:
        return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
    except (AttributeError, httpx.HTTPError):
        return JSONResponse({"code": -1, "message": "管家配置接口不可用"}, status_code=502)
    if not _write_ok(response):
        return JSONResponse({"code": -1, "message": "管家未保存配置"}, status_code=502)
    return JSONResponse({"status": "ok", "data": {}})


async def _bounded_body(request: Request, limit: int = 1024 * 1024) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and (not re.fullmatch(r"[0-9]{1,12}", declared) or int(declared) > limit):
        raise ValueError("Invalid or oversized request body")
    body = bytearray()
    try:
        async with asyncio.timeout(30):
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    raise ValueError("请求体太大")
                body.extend(chunk)
    except TimeoutError:
        raise ValueError("Request body took too long") from None
    return bytes(body)


def _unique_object(pairs: list) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return obj


def _invalid_constant(_text: str):
    raise ValueError("Non-finite JSON number")


async def _json_object(req: Request, *, limit: int = 1024 * 1024) -> tuple[dict, JSONResponse | None]:
    try:
        raw = await _bounded_body(req, limit)
    except ValueError:
        return {}, JSONResponse({"code": -1, "message": "请求体太大"}, status_code=413)
    try:
        body = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_invalid_constant) if raw else {}
        if isinstance(body, dict):
            return body, None
    except (ValueError, RecursionError):
        pass
    return {}, JSONResponse({"code": -1, "message": "需要合法 JSON 对象"}, status_code=400)


def _provider_id(value) -> bool:
    return (isinstance(value, str) and value == value.strip() and value.casefold() not in (".", "..", "by-id", "models", "providers", "schema")
            and bool(BRAIN_PROVIDER_ID.fullmatch(value)))


def _source_create(body: dict) -> bool:
    cfg = body.get("config")
    if set(body) != {"config"} or not isinstance(cfg, dict) or set(cfg) != {"id", "provider", "type", "api_base", "key", "timeout"}:
        return False
    key = cfg["key"]
    return (_provider_id(cfg["id"]) and cfg["provider"] == "openai"
            and cfg["type"] in ("openai_chat_completion", "openai_embedding")
            and isinstance(cfg["api_base"], str) and _provider_base_allowed(cfg["api_base"])
            and isinstance(key, list) and len(key) == 1 and isinstance(key[0], str) and 1 <= len(key[0]) <= BRAIN_KEY_MAX
            and key[0].isascii() and not _has_control(key[0]) and type(cfg["timeout"]) is int
            and BRAIN_TIMEOUT_MIN <= cfg["timeout"] <= BRAIN_TIMEOUT_MAX)


def _model_create(body: dict) -> bool:
    return (set(body) == {"id", "provider_source_id", "enable", "model"} and _provider_id(body["id"])
            and _provider_id(body["provider_source_id"]) and body["enable"] is False and isinstance(body["model"], str)
            and 0 < len(body["model"].strip()) <= BRAIN_MODEL_MAX and not _has_control(body["model"]))


async def _model_remote_allowed(tok: str, pid: str, *, expected_endpoint, from_source=False,
                                required_type=None, require_enabled=False) -> bool:
    """Resolve the same provider/source combination the upstream uses before initiating a connection."""
    expected_base = model_base(expected_endpoint)
    if not _provider_id(pid) or expected_base is None:
        return False
    try:
        cfg = {}
        if not from_source:
            tok, r = await _astrbot_admin_call(tok, "GET", f"/api/v1/providers/{quote(pid, safe='')}")
            cfg = (_upstream_json(r).get("data") or {}).get("provider") if r.status_code == 200 else None
            if not isinstance(cfg, dict) or (require_enabled and cfg.get("enable") is not True):
                return False
        sid = pid if from_source else cfg.get("provider_source_id")
        source = {}
        if sid:
            if not _provider_id(sid):
                return False
            _, r = await _astrbot_admin_call(tok, "GET", f"/api/v1/provider-sources/{quote(sid, safe='')}")
            source = (_upstream_json(r).get("data") or {}).get("provider_source") if r.status_code == 200 else None
            if not isinstance(source, dict):
                return False
        effective = {**source, **cfg}
        return model_base(effective.get("api_base")) == expected_base and _model_options_allowed(effective, required_type)
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def _gateway_query(request: Request, path: str) -> dict | None:
    allowed = {"conversations": {"page": (1, 100000), "page_size": (1, 200)},
               "stats/provider-tokens": {"days": (1, 7)}}.get(path, {})
    params = {}
    for key, value in request.query_params.multi_items():
        if (path.startswith("conversations/") and key == "user_id" and key not in params
                and re.fullmatch(r"[^/?#%\\\x00-\x20\x7f]{1,160}", value)):
            params[key] = value
        elif key not in allowed or key in params or not re.fullmatch(r"[0-9]{1,6}", value) or not allowed[key][0] <= int(value) <= allowed[key][1]:
            return None
        else:
            params[key] = value
    if path.startswith("conversations/") and "user_id" not in params:
        return None
    return params


def _lab_chat(body: dict) -> bool:
    if set(body) - {"message", "session_id", "username", "enable_streaming"} or body.get("session_id") != CHAT_SESSION:
        return False
    if body.get("username", "astrbot") != "astrbot":
        return False
    message = body.get("message")
    if isinstance(message, str):
        return 0 < len(message) <= 16000
    if not isinstance(message, list) or len(message) != 2 or not all(isinstance(item, dict) for item in message):
        return False
    text, image = message
    path = image.get("path")
    return (set(text) == {"type", "text"} and text["type"] == "plain"
            and isinstance(text["text"], str) and len(text["text"]) <= 16000
            and set(image) == {"type", "path"} and image["type"] == "image" and isinstance(path, str)
            and bool(re.fullmatch(r"/AstrBot/data/temp/chat_[a-f0-9]{32}\.(?:png|jpg|jpeg|gif|webp)", path))
            and not (CHAT_UPLOAD_DIR / Path(path).name).is_symlink() and (CHAT_UPLOAD_DIR / Path(path).name).is_file())


@app.api_route("/api/console/astrbot/{path:path}",
               methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def astrbot_gateway(request: Request, path: str = "") -> Response:
    if not allowed_astrbot_path(request.method, path):
        return JSONResponse({"code": -1, "message": "该操作不在控制台白名单内"}, status_code=403)
    query = _gateway_query(request, path)
    if query is None:
        return JSONResponse({"code": -1, "message": "不支持该查询参数"}, status_code=400)
    if request.method in ("GET", "HEAD"):
        return await _gateway(request, "astrbot", "/api/v1", "astrbot", path, None, query)
    body, bad = await _json_object(request)
    if bad is not None:
        return bad
    rt = body.pop("current_token", None)
    if path == "chat":
        if not _lab_chat(body) or not isinstance(body.get("enable_streaming", True), bool):
            return JSONResponse({"code": -1, "message": "只允许试聊会话和本次上传的图片"}, status_code=403)
        return await _gateway(request, "astrbot", "/api/v1", "astrbot", path, json.dumps(body).encode())
    parts = path.split("/")
    if parts[0] in {"providers", "provider-sources"} and len(parts) > 1 and not _provider_id(parts[1]):
        return JSONResponse({"code": -1, "message": "无效的模型或连接代号"}, status_code=400)
    is_trial = path in {f"chat/sessions/{CHAT_SESSION}", f"chat/sessions/{CHAT_SESSION}/stop"}
    if not is_trial and not _check_current_token(rt):
        return _reauth_required()
    profile = path == "config-profiles/default"
    model_test = parts[0] == "providers" and len(parts) == 3 and parts[2] == "test"
    model_enable = request.method == "PATCH" and body.get("enabled") is True
    needs_endpoint = path in {"knowledge-bases", "providers"} or model_test or model_enable
    endpoint = body.pop("expected_endpoint", None) if needs_endpoint else None
    destinations = body.pop("expected_models", {}) if profile else None
    if needs_endpoint and not _provider_base_allowed(endpoint):
        return JSONResponse({"code": -1, "message": "需要确认模型服务地址"}, status_code=400)
    if request.method == "PATCH":
        valid = set(body) == {"enabled"} and type(body["enabled"]) is bool
    elif path == "provider-sources":
        valid = _source_create(body)
    elif path == "providers":
        valid = _model_create(body)
    elif request.method == "DELETE" or is_trial or path == "stats/storage/cleanup" or path.endswith("/test"):
        valid = not body
    elif path == "knowledge-bases":
        name = body.get("name")
        valid = (set(body) == {"name", "embedding_provider_id"} and isinstance(name, str)
                 and 0 < len(name.strip()) <= 100 and not _has_control(name) and _provider_id(body["embedding_provider_id"]))
    elif parts[0] == "personas":
        valid = (set(body) <= {"persona_id", "system_prompt", "begin_dialogs"} and _provider_id(body.get("persona_id"))
                 and isinstance(body.get("system_prompt"), str) and len(body["system_prompt"]) <= 50000
                 and isinstance(body.get("begin_dialogs", []), list) and len(body.get("begin_dialogs", [])) <= 40
                 and (len(parts) == 1 or parts[1] == body["persona_id"]))
    else:
        valid = path == "config-profiles/default"
    if not valid:
        return JSONResponse({"code": -1, "message": "提交字段不在允许范围内"}, status_code=400)
    async with _loop_lock("astrbot_config_write"):
        if not is_trial and not _gate_ok(request):
            return _reauth_required()
        if profile:
            return await _profile_write(body, destinations, request)
        if path == "provider-sources":
            # Upstream POST is an upsert, not create-only. Never replace a shared connection through the creation form.
            tok = await astrbot_jwt()
            if not tok:
                return JSONResponse(_NO_PANEL_CREDS, status_code=502)
            try:
                _, r = await _astrbot_admin_call(tok, "GET", "/api/v1/provider-sources")
                data = _upstream_json(r).get("data")
                items = data.get("provider_sources") if isinstance(data, dict) else None
                if not _write_ok(r) or not isinstance(items, list) or not all(isinstance(x, dict) and isinstance(x.get("id"), str) for x in items):
                    raise ValueError
            except (httpx.HTTPError, ValueError):
                return JSONResponse({"code": -1, "message": "无法核对现有连接，不创建"}, status_code=502)
            if any(x["id"].casefold() == body["config"]["id"].casefold() for x in items):
                return JSONResponse({"code": -1, "message": "连接名已存在，原配置未替换"}, status_code=409)
        if path == "knowledge-bases":
            tok = await astrbot_jwt()
            if not tok or not await _model_remote_allowed(tok, body["embedding_provider_id"], expected_endpoint=endpoint,
                                                          required_type="openai_embedding", require_enabled=True):
                return JSONResponse({"code": -1, "message": "嵌入模型未启用或地址已改变，请刷新"}, status_code=409)
        if path == "providers" or model_test or model_enable:
            tok = await astrbot_jwt()
            if not tok or not await _model_remote_allowed(tok, body.get("provider_source_id", parts[1] if len(parts) > 1 else ""),
                                                          expected_endpoint=endpoint, from_source=path == "providers",
                                                          require_enabled=model_test):
                return JSONResponse({"code": -1, "message": "连接未核验、未启用或地址已改变，请刷新"}, status_code=409)
        if not is_trial and not _gate_ok(request):
            return _reauth_required()
        raw = json.dumps(body).encode() if body or request.method in ("POST", "PATCH", "PUT") else None
        return await _gateway(request, "astrbot", "/api/v1", "astrbot", path, raw, query)


# NapCat 网关只放行这几个接口，而且只放行 POST：它们是控制台取登录状态、取快速登录列表、设快速登录要用的。
# 这个网关带着服务端持有的 NapCat 凭据转发。放行任何一个别的接口都等于把 QQ 账号交出去——比如
# NapCat 的 Debug/call 能执行任意 OneBot 动作，给任何人发消息，完全绕开管家和 QQ 守卫。
_NAPCAT_ALLOWED_POST = frozenset({
    "QQLogin/CheckLoginStatus",
    "QQLogin/GetQuickLoginListNew",
    "QQLogin/SetQuickLogin",
})


@app.api_route("/api/console/napcat/{path:path}",
               methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
@_serialized("astrbot_config_write")
async def napcat_gateway(request: Request, path: str = "") -> Response:
    """Typed login-only status and actions; never relay upstream account lists/errors."""
    if request.method != "POST" or path not in _NAPCAT_ALLOWED_POST or request.url.query:
        return JSONResponse({"code": -1, "message": "拒绝：该 NapCat 接口不在控制台白名单内"}, status_code=403)
    body, bad = await _json_object(request, limit=4096)
    if bad is not None:
        return bad
    login = path == "QQLogin/SetQuickLogin"
    if login and not _check_current_token(body.pop("current_token", None)):
        return _reauth_required()
    if not login and body:
        return JSONResponse({"code": -1, "message": "此操作不接受参数"}, status_code=400)
    if path == "QQLogin/CheckLoginStatus":
        data = _qq_login_data(await napcat_api("/api/" + path))
        return (JSONResponse({"code": 0, "data": data}) if data is not None
                else JSONResponse({"code": -1, "message": "无法读取 QQ 登录状态"}, status_code=502))
    binding = _read_guard_binding()
    bot = binding.get("bot_qq", "")
    ref = hmac.new(_SESSION_KEY, f"qq:{bot}:{binding.get('master_qq', '')}".encode(), "sha256").hexdigest() if bot else ""
    if login and (not ref or set(body) != {"binding_ref"} or not isinstance(body["binding_ref"], str)
                  or not re.fullmatch(r"[a-f0-9]{64}", body["binding_ref"]) or not hmac.compare_digest(body["binding_ref"], ref)):
        return JSONResponse({"code": -1, "message": "QQ 绑定未确认或已改变，请刷新"}, status_code=403)
    quick = await napcat_api("/api/QQLogin/GetQuickLoginListNew") if bot else None
    items = quick.get("data") if quick and quick.get("code") == 0 else None
    available = isinstance(items, list) and any(isinstance(x, dict) and str(x.get("uin")) == bot for x in items)
    if not login:
        return JSONResponse({"code": 0, "data": {"bot_qq_tail": bot[-4:] if available else "", "binding_ref": ref if available else ""}})
    if not available or not _gate_ok(request) or _read_guard_binding() != binding:
        return JSONResponse({"code": -1, "message": "绑定的小号不在快登列表或会话已改变"}, status_code=403)
    result = await napcat_api("/api/QQLogin/SetQuickLogin", {"uin": bot})
    return (JSONResponse({"code": 0, "data": {"submitted": True}}) if result and result.get("code") == 0
            else JSONResponse({"code": -1, "message": "QQ 未确认快登请求"}, status_code=502))


def _read_guard_binding() -> dict:
    try:
        path = DATA / "astrbot/config/vl_guard_config.json"
        _plain_dir(path.parent)
        value = json.loads(_read_local_file(path, 65536), object_pairs_hook=_unique_object)
        if (isinstance(value, dict) and all(isinstance(value.get(k), str) and QQ_DIGITS.fullmatch(value[k])
                                           for k in ("bot_qq", "master_qq")) and value["bot_qq"] != value["master_qq"]):
            return {k: value[k] for k in ("bot_qq", "master_qq")}
    except (OSError, ValueError, RecursionError):
        pass
    return {}


app.include_router(_build_extra_router(sys.modules[__name__]))
app.include_router(office_api.build_router(sys.modules[__name__]))


@app.api_route("/{rest:path}", methods=["GET", "HEAD"])
async def root_fallback(rest: str = "") -> Response:
    if _retired_path(rest) or _normalize_proxy_path(rest)[1]:
        return Response(status_code=404)
    if rest.startswith("assets/") or rest in {"sw.js", "favicon.svg", "manifest.webmanifest", "index.html"}:
        local = _dist_file(rest)
        if local is None:
            return Response(status_code=404)
        return FileResponse(local, media_type={".js": "text/javascript", ".css": "text/css"}.get(local.suffix))
    if not _spa_path(rest):
        return Response(status_code=404)
    index = _dist_file("index.html")
    return FileResponse(index) if index is not None else HTMLResponse(_PLACEHOLDER, status_code=503)


if __name__ == "__main__":   # 仅供开发时直跑；正式入口是 Dockerfile 里的 uvicorn 命令
    import uvicorn
    if not _loopback_free(8080):
        raise SystemExit("端口 8080 已被占用（计划：明示 PID+可改配）——本次直接退出")
    uvicorn.run(app, host="127.0.0.1", port=8080, log_level="info")
