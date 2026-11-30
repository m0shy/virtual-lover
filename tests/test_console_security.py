# -*- coding: utf-8 -*-
"""控制台后端的安全规则（src/console/server.py）和安装器生成访问口令的规则（scripts/bootstrap.py）。
在宿主机上直接运行，需要本机装有 fastapi、httpx、websockets（不用 Docker）：

    python -m unittest discover -s tests -p "test_console_security.py" -v

在启动应用生命周期之前，把用户数据路径换成临时目录，并把网络探针与上游客户端换成合成设施。
NapCat 上游换成一个跑在线程里的小桩，它记下收到的每一个请求，用来证明「被拒绝的请求没有转发出去」。

测试方法名和断言信息只用英文。
"""
import asyncio
import concurrent.futures
import contextlib
import gc
import importlib.util
import io
import json
import os
import secrets
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import weakref
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import quote, urlunsplit

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "console"))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


server = _load("vl_console_server_under_test", "src/console/server.py")
bootstrap = _load("vl_bootstrap_under_test", "scripts/bootstrap.py")
TOKEN = "0123456789abcdef"
REAL_KEY = "synthetic_provider_key_123456789"
OPENAI = "https://api.openai.com/v1"
DEEPSEEK = "https://api.deepseek.com/v1"
HOST = {"Host": "127.0.0.1:8080"}


class StubNapCat:
    """假的上游 NapCat：登录接口发一个假凭据，其余接口一律回成功，并把每个请求记下来。"""

    def __init__(self):
        outer = self
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append((self.path, self.headers.get("Authorization"), json.loads(raw) if raw else {}))
                if self.path == "/api/auth/login":
                    body = {"code": 0, "message": "ok", "data": {"Credential": "STUB-CREDENTIAL"}}
                elif self.path.endswith("CheckLoginStatus"):
                    body = {"code": 0, "data": {"isLogin": False, "loginPhase": "waiting_scan", "uin": "123456789"}}
                elif self.path.endswith("GetQuickLoginListNew"):
                    body = {"code": 0, "data": [{"uin": "777771", "name": "unbound"}, {"uin": "123456789", "name": "private"}]}
                else:
                    body = {"code": 0, "message": "ok", "data": {}}
                data = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ConsoleCase(unittest.TestCase):
    """临时数据目录 + 指向它的控制台模块。每个用例自己一份，互不影响。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        for name in ("config", "napcat_config", "logs", "console", "astrbot"):
            (self.data / name).mkdir()
        for attr, rel in (("DATA", ""), ("CONSOLE_CONFIG", "config/console.json"), ("NAPCAT_CONFIG", "napcat_config"),
                          ("LOGS", "logs"), ("ASTRBOT_CONFIG", "astrbot/cmd_config.json"),
                          ("STATE_FILE", "console/state.json"), ("GUARD_STATUS_FILE", "astrbot/vl_guard_status.json"),
                          ("CHAT_UPLOAD_DIR", "astrbot/temp"), ("USAGE_CONFIG", "config/usage_prices.json"),
                          ("MEMORY_DB", "astrbot/memory.db")):
            self.enterContext(mock.patch.object(server, attr, self.data / rel))
        self.enterContext(mock.patch.object(server, "JOBS", server.JobRegistry(self.data / "console" / "jobs.json")))
        self.enterContext(mock.patch.object(server, "UPSTREAMS", {k: ("http://127.0.0.1:0", False) for k in server.UPSTREAMS}))
        self.enterContext(mock.patch.object(server, "_tcp_up", return_value=False))
        self.enterContext(mock.patch.dict(os.environ, {"VL_BUILD_ID": "synthetic-build"}))
        for attr, value in (("_STATUS_CACHE", {}), ("_QQ_CACHE", {"ts": 0., "root": "", "nums": []}),
                            ("_ASTRBOT_CFG_CACHE", {"key": None, "data": None}), ("_AB_JWT", {"token": "", "ts": 0.}),
                            ("_NAPCAT_JWT", {"jwt": "", "ts": 0.}), ("_AB_SETUP_CLAIMED", False),
                            ("_SESSION_KEY", b"synthetic-session-key"), ("_gate_fails", {"count": 0, "locked_until": 0.}),
                            ("_monotonic", time.monotonic)):
            self.enterContext(mock.patch.object(server, attr, value))
        self.stub_ports = set()
        self.entire_http_log = []

        async def isolated(request):
            self.entire_http_log.append(request)
            if request.url.host != "127.0.0.1" or request.url.port not in self.stub_ports:
                raise httpx.ConnectError("No synthetic endpoint registered", request=request)
            return await self.transport.handle_async_request(request)

        self.transport = httpx.AsyncHTTPTransport(trust_env=False)
        for attr in ("client", "stream_client"):
            self.enterContext(mock.patch.object(server, attr, httpx.AsyncClient(trust_env=False, transport=httpx.MockTransport(isolated))))
        self.write_console_config(access_token=TOKEN, astrbot_username="astrbot", astrbot_password="pw")
        self._portal = TestClient(server.app, base_url="http://127.0.0.1:8080")
        self.client = self._portal.__enter__()
        self.addCleanup(self._portal.__exit__, None, None, None)
        self.addCleanup(self.client.portal.call, self.transport.aclose)
        self.unlock()

    def write_console_config(self, **cfg):
        (self.data / "config" / "console.json").write_text(json.dumps(cfg), encoding="utf-8")

    def unlock(self, token=TOKEN):
        self.client.cookies.set(server._GATE_COOKIE, server._new_gate_cookie(server._token_digest(token)), path="/")

    def register_stub(self, name, stub):
        self.addCleanup(stub.close)
        server.UPSTREAMS[name] = (stub.base, False)
        self.stub_ports.add(stub.httpd.server_port)
        return stub

    def use_stub_napcat(self):
        stub = self.register_stub("napcat", StubNapCat())
        (self.data / "napcat_config" / "webui.json").write_text(json.dumps({"token": "stub-webui-token"}), encoding="utf-8")
        return stub

    def open_gate(self, token=TOKEN):
        return self.client.post("/api/console/gate", json={"token": token}, headers=dict(HOST))

    def use_stub_upstream(self, prefix, **kwargs):
        return self.register_stub(prefix, StubUpstream(**kwargs))


class ConsoleLogRotationTests(ConsoleCase):
    def test_small_log_is_left_alone(self):
        log = self.data / "logs" / "console.log"
        log.write_text("x" * 10, encoding="utf-8")
        self.assertFalse(server.rotate_console_log(limit=100))
        self.assertEqual(log.read_text(encoding="utf-8"), "x" * 10)
        self.assertFalse((self.data / "logs" / "console.log.1").exists())

    def test_missing_log_is_not_an_error(self):
        self.assertFalse(server.rotate_console_log())

    def test_big_log_is_copied_to_dot_one_and_emptied_in_place(self):
        log = self.data / "logs" / "console.log"
        log.write_text("A" * 5000, encoding="utf-8")
        self.assertTrue(server.rotate_console_log(limit=4096))
        self.assertEqual(log.read_text(encoding="utf-8"), "")
        self.assertEqual((self.data / "logs" / "console.log.1").read_text(encoding="utf-8"), "A" * 5000)

    def test_only_one_old_copy_is_kept(self):
        log = self.data / "logs" / "console.log"
        old = self.data / "logs" / "console.log.1"
        for round_no in range(3):
            log.write_text(str(round_no) * 5000, encoding="utf-8")
            self.assertTrue(server.rotate_console_log(limit=4096))
        self.assertEqual(old.read_text(encoding="utf-8"), "2" * 5000)
        self.assertEqual(sorted(p.name for p in (self.data / "logs").iterdir()), ["console.log", "console.log.1"])

    def test_limit_is_five_megabytes(self):
        self.assertEqual(server.CONSOLE_LOG_MAX_BYTES, 5 * 1024 * 1024)

    def test_lifespan_rotates_at_startup(self):
        log = self.data / "logs" / "console.log"
        log.write_bytes(b"B" * (server.CONSOLE_LOG_MAX_BYTES + 1))     # 启动时用的是默认上限：5MB

        async def scenario():
            async with server._lifespan(server.app):
                self.assertEqual(log.read_text(encoding="utf-8"), "")     # 一启动就轮转了

        asyncio.run(scenario())


class StubUpstream:
    """通用的上游桩：记下每个请求，按脚本逐次回应。

    replies 形如 {("GET", "/api/v1/personas"): [(401, body), (200, body)]}：同一接口第 n 次请求用第 n 个
    回应，用完后沿用最后一个。脚本里没有的接口一律回 200 与 {"status": "ok", "data": {}}。
    login_reply 是「第几次登录 → (状态码, 回应体)」；login_delay 让登录接口慢半拍，好让并发发出的请求
    真的撞在一起。
    """

    LOGIN_PATH = "/api/auth/login"

    def __init__(self, replies=None, login_reply=None, login_delay=0.0, dynamic_reply=None):
        outer = self
        self.replies = replies or {}
        self.login_reply = login_reply or (lambda n: (200, {"status": "ok", "data": {"token": f"JWT-{n}"}}))
        self.login_delay = login_delay
        self.dynamic_reply = dynamic_reply
        self.requests = []                  # (方法, 路径, 带的 Authorization)
        self.payloads = []                  # (方法, 路径, 请求体；没有请求体或不是 JSON 对象时为 None)
        self.logins = 0

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self, with_body):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                outer.requests.append((self.command, self.path, self.headers.get("Authorization")))
                try:
                    payload = json.loads(raw.decode("utf-8")) if raw else None
                except ValueError:
                    payload = None
                outer.payloads.append((self.command, self.path, payload))
                if self.command == "POST" and self.path == outer.LOGIN_PATH:
                    outer.logins += 1
                    time.sleep(outer.login_delay)
                    status, body = outer.login_reply(outer.logins)
                else:
                    dynamic = outer.dynamic_reply(self.command, self.path, payload) if outer.dynamic_reply else None
                    if dynamic is not None:
                        status, body = dynamic
                    else:
                        scripted = outer.replies.get((self.command, self.path), [])
                        status, body = scripted[0] if scripted else (200, {"status": "ok", "data": {}})
                        if len(scripted) > 1:
                            scripted.pop(0)
                data = json.dumps(body, ensure_ascii=False).encode("utf-8") if with_body else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            def do_GET(self):
                self._handle(True)

            def do_HEAD(self):
                self._handle(False)

            def do_POST(self):
                self._handle(True)

            def do_PUT(self):
                self._handle(True)

            def do_PATCH(self):
                self._handle(True)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class BatchABackendHardeningTests(ConsoleCase):
    """后端加固：新端点、日志脱敏、WS 路径穿越、凭据并发、连接不泄漏、状态表缓存、并发写不丢更新。"""

    def upstream_calls(self, stub, method, path):
        return [r for r in stub.requests if r[0] == method and r[1] == path]

    def ws_close_code(self, path):
        """建一次 WS，返回关闭码：握手前被拒是异常，接受之后被关是一条 websocket.close 消息。"""
        try:
            with self.client.websocket_connect(path, headers=dict(HOST)) as ws:
                message = ws.receive()
        except Exception as exc:                                # starlette 的 WebSocketDisconnect
            code = getattr(exc, "code", None)
            if code is None:
                raise
            return code
        return message.get("code") if message["type"] == "websocket.close" else None

    # ---------------------------------------------------------------- 新端点
    def test_healthz_bypasses_gate_but_still_enforces_host_whitelist(self):
        self.client.cookies.clear()
        r = self.client.get("/api/console/healthz", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"ok": True, "version": server.VERSION, "build_id": "synthetic-build"})
        self.assertNotIn(TOKEN, r.text)
        r = self.client.get("/api/console/healthz", headers={"Host": "evil.example:8080"})
        self.assertEqual(r.status_code, 403)
        # Only the gate and healthz skip the lock; everything else still needs the cookie
        self.assertEqual(self.client.get("/api/console/status", headers=dict(HOST)).status_code, 401)
        r = self.client.get("/", headers=dict(HOST))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(TOKEN, r.text)

    def test_gate_lock_clears_cookie_and_requires_auth_and_origin(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.post("/api/console/gate/lock", headers=dict(HOST)).status_code, 401)
        # Log in the real way, so the cookie comes from the gate's own response and is scoped to this host
        self.assertEqual(self.open_gate(TOKEN).status_code, 200)
        self.assertEqual(self.client.get("/api/console/status", headers=dict(HOST)).status_code, 200)

    def test_gate_fails_closed_with_invalid_or_missing_settings(self):
        cfg = self.data / "config/console.json"
        for raw in ('{"access_token":""}', '{"access_token":"short"}', '[]', '{broken', None):
            with self.subTest(raw=raw):
                if raw is None:
                    cfg.unlink()
                else:
                    cfg.write_text(raw, encoding="utf-8")
                self.assertEqual(self.client.get("/api/console/status").status_code, 401)
                self.assertEqual(self.open_gate().status_code, 401)
                self.assertNotIn(TOKEN, self.client.get("/").text)
        self.assertEqual(self.entire_http_log, [])

    def test_sessions_expire_and_config_rotation_invalidates_the_old_cookie(self):
        issued = int(time.time())
        with mock.patch.object(server.time, "time", return_value=issued):
            self.assertEqual(self.open_gate().status_code, 200)
        with mock.patch.object(server.time, "time", return_value=issued + server._GATE_SESSION_SECONDS + 1):
            self.assertEqual(self.client.get("/api/console/status").status_code, 401)
        new_token = "c0d3-rotated-credential"
        self.write_console_config(access_token=new_token)
        self.assertEqual(self.client.get("/api/console/status").status_code, 401)
        self.assertEqual(self.open_gate(new_token).status_code, 200)
        self.assertEqual(self.client.get("/api/console/status").status_code, 200)
        r = self.client.post("/api/console/gate/lock", headers={**HOST, "Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get("/api/console/status", headers=dict(HOST)).status_code, 200)   # a refused lock changes nothing
        r = self.client.post("/api/console/gate/lock", headers={**HOST, "Origin": "http://127.0.0.1:8080"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"code": 0, "data": {"locked": True}})
        set_cookie = r.headers.get("set-cookie", "")
        self.assertTrue(set_cookie.startswith(f"{server._GATE_COOKIE}="), set_cookie)
        self.assertIn("Max-Age=0", set_cookie)
        self.assertIn("Path=/", set_cookie)
        # From now on the browser has no cookie to present: it is locked out again
        self.assertEqual(self.client.get("/api/console/status", headers=dict(HOST)).status_code, 401)
        # Locking only forgets the session. The token itself is untouched, so the user can get back in
        self.assertEqual(self.open_gate("wrong").status_code, 401)
        self.assertEqual(self.open_gate(new_token).status_code, 200)
        self.assertEqual(self.client.get("/api/console/status", headers=dict(HOST)).status_code, 200)

    # ---------------------------------------------------------------- 日志脱敏
    def test_mask_sensitive_log_redacts_tokens_bearer_and_refreshed_qq_numbers(self):
        # No account configured yet: nothing to mask — and the empty answer must not stick forever
        self.assertEqual(server._qq_numbers(), [])
        (self.data / "napcat_config" / "onebot11_123456789.json").write_text("{}", encoding="utf-8")
        server._QQ_CACHE["ts"] = 0                                  # pretend the 60 second cache expired
        self.assertEqual(server._qq_numbers(), ["123456789"])
        raw = ("user 123456789 login Bearer abcdefgh1234 key sk-abcdef123456 ark-12345678-wxyz "
               "X-VL-Token: bridge-secret-9 password=hunter2222 keep=on")
        masked = server.mask_sensitive_log(raw, server._qq_numbers())
        self.assertNotIn("123456789", masked)
        self.assertIn("user 123456****", masked)
        self.assertIn("Bearer ****", masked)
        self.assertNotIn("abcdefgh1234", masked)
        self.assertIn("sk-****", masked)
        self.assertNotIn("abcdef123456", masked)
        self.assertNotIn("ark-12345678", masked)
        self.assertIn("X-VL-Token: ****", masked)
        self.assertIn("password=****", masked)
        self.assertNotIn("hunter2222", masked)
        self.assertIn("keep=on", masked)                            # values shorter than 4 characters are left alone
        # The bound account and master come from the guard's config too
        guard_config = self.data / "astrbot" / "config"
        guard_config.mkdir(parents=True)
        (guard_config / "vl_guard_config.json").write_text(
            json.dumps({"bot_qq": "100010001", "master_qq": "20002"}), encoding="utf-8")
        server._QQ_CACHE["ts"] = 0
        self.assertEqual(server._qq_numbers(), ["123456789", "100010001", "20002"])   # longest first
        masked = server.mask_sensitive_log("from 100010001 to 20002", server._qq_numbers())
        self.assertNotIn("100010001", masked)
        self.assertNotIn("20002", masked)
        self.assertIn("from 100010**** to", masked)                 # 9 digits: the first 6 stay
        self.assertIn("to 20****", masked)                          # 5 digits: the first 2 stay
        self.assertEqual(server.mask_sensitive_log("nothing to mask", ["123456789"]), "nothing to mask")

    # ---------------------------------------------------------------- WebSocket
    def test_jwt_refresh_is_coalesced_under_concurrency(self):
        stub = self.use_stub_upstream("astrbot", login_delay=0.3)  # a slow login: concurrent callers overlap for sure

        async def five_at_once():
            return await asyncio.gather(*(server.astrbot_jwt() for _ in range(5)))

        tokens = self.client.portal.call(five_at_once)
        self.assertEqual(len(set(tokens)), 1, tokens)              # all five share one credential
        self.assertEqual(stub.logins, 1)                           # and only one login was made

        # Control: with the lock replaced by a no-op, the same five callers each log in on their own
        class NoLock:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        def no_lock(name):
            return NoLock()

        server._AB_JWT.update(token="", ts=0.0)
        real_lock = server._loop_lock
        server._loop_lock = no_lock
        self.addCleanup(setattr, server, "_loop_lock", real_lock)
        self.client.portal.call(five_at_once)
        self.assertEqual(stub.logins, 6)                           # one from before, five un-coalesced

    def test_gateway_401_retry_closes_first_upstream_response(self):
        stub = self.use_stub_upstream("astrbot", replies={
            ("GET", "/api/v1/personas"): [(401, {"status": "error", "message": "Token expired"}),
                                          (200, {"status": "ok", "data": [{"id": "p1"}]})],
        })
        events = []
        real_send = server.client.send

        async def recording_send(request, *args, **kwargs):
            resp = await real_send(request, *args, **kwargs)
            if request.url.path != "/api/v1/personas":
                return resp
            events.append(("send", resp))
            real_aclose = resp.aclose

            async def aclose():
                events.append(("close", resp))
                await real_aclose()

            resp.aclose = aclose                                    # record every explicit close
            return resp

        server.client.send = recording_send

        r = self.client.get("/api/console/astrbot/personas", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"], [{"id": "p1"}])
        gets = self.upstream_calls(stub, "GET", "/api/v1/personas")
        self.assertEqual([g[2] for g in gets], ["Bearer JWT-1", "Bearer JWT-2"])   # the second one was re-issued
        self.assertEqual(stub.logins, 2)
        # The rejected response was closed before the retry went out; left open it would hold its
        # connection until garbage collection.
        self.assertEqual([e[0] for e in events][:3], ["send", "close", "send"], events)
        self.assertIs(events[1][1], events[0][1])
        self.assertTrue(events[0][1].is_closed)

    def test_gateway_head_and_masked_json_still_retry_once_on_401(self):
        secret = "ZZZZ-fake-key-value"
        stub = self.use_stub_upstream("astrbot", replies={
            ("HEAD", "/api/v1/personas"): [(401, {}), (200, {})],
            ("GET", "/api/v1/providers"): [(401, {"status": "error", "message": "Token expired"}),
                                           (200, {"status": "ok", "data": {"providers": [{"id": "p1", "key": secret}]}})],
        })
        r = self.client.head("/api/console/astrbot/personas", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.upstream_calls(stub, "HEAD", "/api/v1/personas")), 2)
        r = self.client.get("/api/console/astrbot/providers", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"], {"providers": [{"id": "p1", "key": "****"}]})
        self.assertNotIn(secret, r.text)                            # masked responses stay masked after a retry
        self.assertEqual(len(self.upstream_calls(stub, "GET", "/api/v1/providers")), 2)
        self.assertEqual(stub.logins, 3)                            # one initial login and one forced refresh per path

    def test_lifespan_reopens_closed_clients_and_closes_real_ones_on_shutdown(self):
        class FakeClient:                                           # a test double: not an httpx client
            pass

        async def scenario():
            keep = server.client, server.stream_client
            first_client, first_stream = server._new_client(), server._new_stream_client()
            server.client, server.stream_client = first_client, first_stream
            try:
                async with server._lifespan(server.app):
                    self.assertIs(server.client, first_client)
                self.assertTrue(first_client.is_closed)             # open clients are closed on shutdown
                self.assertTrue(first_stream.is_closed)
                async with server._lifespan(server.app):            # starting again replaces the closed ones
                    self.assertIsNot(server.client, first_client)
                    self.assertIsNot(server.stream_client, first_stream)
                    self.assertFalse(server.client.is_closed)
                self.assertTrue(server.client.is_closed)
                fake = FakeClient()
                server.client = fake
                async with server._lifespan(server.app):
                    self.assertIs(server.client, fake)              # doubles are left alone
                self.assertIs(server.client, fake)
            finally:
                server.client, server.stream_client = keep

        asyncio.run(scenario())

    def test_loop_locks_are_per_event_loop_and_do_not_keep_loops_alive(self):
        refs = []

        def lock_in_a_fresh_loop():
            async def get():
                refs.append(weakref.ref(asyncio.get_running_loop()))
                return server._loop_lock("x")

            return asyncio.run(get())

        async def within_one_loop():
            return server._loop_lock("x") is server._loop_lock("x"), server._loop_lock("x") is server._loop_lock("y")

        self.assertEqual(asyncio.run(within_one_loop()), (True, False))
        first, second = lock_in_a_fresh_loop(), lock_in_a_fresh_loop()
        self.assertIsNot(first, second)                             # different loops, different locks
        del first, second
        gc.collect()
        self.assertTrue(all(ref() is None for ref in refs), "a per-loop lock must not keep a dead event loop alive")

    # ---------------------------------------------------------------- 缓存
    def test_status_cache_invalidates_on_fresh_param_and_config_change(self):
        calls = []
        real_probe = server.probe_guard

        def counting_probe():
            calls.append(1)
            return real_probe()

        server.probe_guard = counting_probe
        self.addCleanup(setattr, server, "probe_guard", real_probe)

        first = self.client.get("/api/console/status", headers=dict(HOST))
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIs(first.json()["gate_enabled"], True)
        self.assertEqual(len(calls), 1)
        second = self.client.get("/api/console/status", headers=dict(HOST))
        self.assertEqual(second.json(), first.json())              # served from the cache: no second round of probes
        self.assertEqual(len(calls), 1)
        forced = self.client.get("/api/console/status?fresh=1", headers=dict(HOST))
        self.assertEqual(forced.status_code, 200, forced.text)
        self.assertEqual(len(calls), 2)                            # ?fresh=1 bypasses the cache
        self.write_console_config(access_token=TOKEN, astrbot_username="new-test-user")
        third = self.client.get("/api/console/status", headers=dict(HOST))
        self.assertIs(third.json()["gate_enabled"], True)
        self.assertEqual(len(calls), 3)

    def test_the_fresh_header_bypasses_the_status_cache_like_the_query_param(self):
        # The single page app refreshes on demand with a request header: it must not change the URL, because its
        # mock test routes match the status endpoint by path.
        calls = []
        real_probe = server.probe_guard

        def counting_probe():
            calls.append(1)
            return real_probe()

        server.probe_guard = counting_probe
        self.addCleanup(setattr, server, "probe_guard", real_probe)
        first = self.client.get("/api/console/status", headers=dict(HOST))
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(len(calls), 1)
        self.client.get("/api/console/status", headers=dict(HOST))                     # plain polling: served from the cache
        self.assertEqual(len(calls), 1)
        refreshed = self.client.get("/api/console/status", headers={**HOST, "X-VL-Fresh": "1"})
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(len(calls), 2)                                                # the header skips the cache
        self.assertEqual(self.client.get("/api/console/status", headers={**HOST, "X-VL-Fresh": "yes"}).status_code, 200)
        self.assertEqual(len(calls), 2)                                                # only the exact value counts
        self.client.get("/api/console/status?fresh=1", headers=dict(HOST))
        self.assertEqual(len(calls), 3)                                                # the query parameter still works

    def test_astrbot_config_is_parsed_once_until_the_file_changes(self):
        path = self.data / "astrbot" / "cmd_config.json"
        first = json.dumps({"provider": [], "provider_sources": []})
        second = json.dumps({"provider": [], "provider_sources": [], "provider_tts_settings": {"enable": False}})
        path.write_text(first, encoding="utf-8")
        real_loads = server.json.loads
        parsed = []

        def counting_loads(text, *args, **kwargs):
            parsed.append(text)
            return real_loads(text, *args, **kwargs)

        server.json.loads = counting_loads                           # json is the standard library module: swapped for this test only
        self.addCleanup(setattr, server.json, "loads", real_loads)

        def probes():
            return (self.client.portal.call(asyncio.to_thread, server.probe_brain),
                    self.client.portal.call(asyncio.to_thread, server.probe_voice))

        self.assertEqual((probes()[0]["state"], probes()[1]["state"]), ("unconfigured", "unconfigured"))
        self.assertEqual(parsed.count(first), 1)                   # two probes, one parse
        probes()
        self.assertEqual(parsed.count(first), 1)                   # the file did not change: no re-read
        path.write_text(second, encoding="utf-8")
        self.assertEqual(probes()[0]["state"], "unconfigured")
        self.assertEqual(parsed.count(second), 1)                  # the file changed: parsed again, once
        path.unlink()
        brain, voice = probes()
        self.assertEqual((brain["state"], brain["evidence"]), ("unknown", "cmd_config 读失败"))
        self.assertEqual(voice["state"], "unconfigured")

    # ---------------------------------------------------------------- 并发写
    def test_concurrent_wizard_steps_do_not_overwrite_each_other(self):
        real_read = server._read_state

        def slow_read():                                           # widen the gap between reading and writing
            state = real_read()
            time.sleep(0.05)
            return state

        server._read_state = slow_read
        self.addCleanup(setattr, server, "_read_state", real_read)
        steps = sorted(server.WIZARD_STEPS)

        def mark(step):
            return self.client.post("/api/console/wizard/step", json={"step": step, "done": True}, headers=dict(HOST))

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(steps)) as pool:
            replies = list(pool.map(mark, steps))
        self.assertEqual([r.status_code for r in replies], [200] * len(steps))
        saved = json.loads((self.data / "console" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["wizard_steps"], {step: True for step in steps})
        self.assertTrue(saved["wizard_done"])
        self.assertEqual([p.name for p in (self.data / "console").iterdir()], ["state.json"])   # no temp files left behind


class BoundaryWorkflowTests(ConsoleCase):
    def test_profile_updates_merge_the_latest_upstream_state_and_hide_unrelated_fields(self):
        path = "/api/v1/config-profiles/default"
        current = {"admins_id": ["30001"], "provider_settings": {"kept": "retained"},
                   "platform_settings": {"segmented_reply": {"enable": True, "only_llm_result": True}}}
        lock = threading.Lock()

        def profile(method, request_path, body):
            nonlocal current
            if request_path != path:
                return None
            if method == "GET":
                with lock:
                    view = json.loads(json.dumps(current))
                time.sleep(0.08)  # Make overlapping reads observable without the server's write lock.
                return 200, {"status": "ok", "data": {"config": view}}
            with lock:
                current = body
            return 200, {"status": "ok", "data": {}}

        stub = self.use_stub_upstream("astrbot", dynamic_reply=profile)
        api = "/api/console/astrbot/config-profiles/default"
        changes = [{"platform_settings": {"segmented_reply": {"interval": "1,2"}}},
                   {"provider_settings": {"datetime_system_prompt": True}}]
        barrier = threading.Barrier(2)

        def write(change):
            barrier.wait(timeout=5)
            return self.client.put(api, json={**change, "current_token": TOKEN})

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual([r.status_code for r in pool.map(write, changes)], [200, 200])
        self.assertEqual([(method, req) for method, req, _ in stub.requests if req == path],
                         [("GET", path), ("PUT", path), ("GET", path), ("PUT", path)])
        self.assertEqual(current["admins_id"], ["30001"])
        self.assertEqual(current["provider_settings"], {"kept": "retained", "datetime_system_prompt": True})
        self.assertEqual(current["platform_settings"]["segmented_reply"],
                         {"enable": True, "only_llm_result": True, "interval": "1,2"})
        visible = self.client.get(api).json()["data"]["config"]
        self.assertNotIn("admins_id", visible)
        self.assertNotIn("kept", visible["provider_settings"])
        count = len(stub.requests)
        self.assertEqual(self.client.put(api, json={"admins_id": ["30002"], "current_token": TOKEN}).status_code, 400)
        self.assertEqual(len(stub.requests), count)

    def test_quick_login_ref_cannot_survive_binding_change(self):
        stub = self.use_stub_napcat()
        config = self.data / "astrbot" / "config"
        config.mkdir()
        binding = config / "vl_guard_config.json"
        binding.write_text('{"bot_qq":"123456789","master_qq":"111112"}', encoding="utf-8")
        base = "/api/console/napcat/QQLogin/"
        quick = self.client.post(base + "GetQuickLoginListNew")
        self.assertEqual(quick.status_code, 200, quick.text)
        found = quick.json()["data"]
        self.assertEqual(found["bot_qq_tail"], "6789")
        self.assertNotIn("123456789", quick.text)
        self.assertNotIn("777771", quick.text)
        self.assertNotIn("private", quick.text)
        binding.write_text('{"bot_qq":"123456789","master_qq":"111113"}', encoding="utf-8")
        data = {"binding_ref": found["binding_ref"], "current_token": TOKEN}
        self.assertEqual(self.client.post(base + "SetQuickLogin", json=data).status_code, 403)
        self.assertFalse(any(p.endswith("SetQuickLogin") for p, _, _ in stub.requests))
        data["binding_ref"] = self.client.post(base + "GetQuickLoginListNew").json()["data"]["binding_ref"]
        result = self.client.post(base + "SetQuickLogin", json=data)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([body for p, _, body in stub.requests if p.endswith("SetQuickLogin")], [{"uin": "123456789"}])

    def test_index_job_is_submitted_only_with_upstream_id_and_never_stays_running(self):
        path = "/api/v1/knowledge-bases/book"
        stub = self.use_stub_upstream("astrbot", replies={
            ("GET", path): [(200, {"status": "ok", "data": {"embedding_provider_id": "embed"}})],
            ("GET", "/api/v1/providers/embed"): [(200, {"status": "ok", "data": {"provider": {
                "id": "embed", "type": "openai_embedding", "enable": True, "api_base": OPENAI,
            }}})],
            ("POST", path + "/documents"): [(200, {"status": "ok", "data": {"task_id": "index_1"}}),
                                               (200, {"status": "ok", "data": {}})],
        })
        api = "/api/console/kb/book/documents/notes.txt"
        headers = {"X-VL-Embedding-Provider": "embed", "X-VL-Embedding-Endpoint": OPENAI, "X-VL-Current-Token": TOKEN}
        self.assertEqual(self.client.put(api, content=b"synthetic notes", headers={**headers, "X-VL-Current-Token": "wrong"}).status_code, 403)
        self.assertEqual(server.JOBS.list(), [])
        stale = self.client.put(api, content=b"synthetic notes", headers={**headers, "X-VL-Embedding-Endpoint": DEEPSEEK})
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertFalse(any(method == "POST" and endpoint == path + "/documents" for method, endpoint, _ in stub.requests))
        for expected in (200, 502):
            reply = self.client.put(api, content=b"synthetic notes", headers=headers)
            self.assertEqual(reply.status_code, expected, reply.text)
        self.assertEqual([j["status"] for j in server.JOBS.list()], ["failed", "submitted", "failed"])
        sent = [r for r in self.entire_http_log if r.method == "POST" and r.url.path == path + "/documents"]
        self.assertEqual(len(sent), 2)
        self.assertIn(b'name="files"; filename="notes.txt"', sent[0].content)
        self.assertIn(b"synthetic notes", sent[0].content)
        self.assertNotIn(TOKEN.encode(), sent[0].content)


class BrainProviderEditTests(ConsoleCase):
    """在线编辑大脑（PATCH /api/console/brain/providers/{id}）：服务端读真配置、只改动过的字段再写回；真 Key 永不被掩码盖掉。"""

    SOURCE = {"id": "my-brain_source", "provider": "openai", "type": "openai_chat_completion",
              "api_base": OPENAI, "key": [REAL_KEY], "timeout": 120}
    PROVIDER = {"id": "my-brain", "provider_source_id": "my-brain_source", "enable": True, "model": "old-model"}

    def setUp(self):
        super().setUp()
        self.synthetic_panel_password = secrets.token_urlsafe(24)
        self.write_console_config(access_token=TOKEN, astrbot_username="astrbot", astrbot_password=self.synthetic_panel_password)
        self.stub = self.use_stub_upstream("astrbot")
        self.serve_brain(self.PROVIDER, self.SOURCE)

    def calls(self):
        """桩收到的、和这次编辑直接相关的请求：(方法, 路径, 凭据)。不含登录和登录后的面板初始设置检查。"""
        return [(m, p, auth) for m, p, auth in self.stub.requests
                if p not in (StubUpstream.LOGIN_PATH, "/api/v1/auth/setup-status")]

    def serve_brain(self, provider, source=None):
        """让桩对「读大脑」「读它的连接配置」回这两份配置。"""
        self.stub.replies[("GET", "/api/v1/providers/" + provider["id"])] = [
            (200, {"status": "ok", "data": {"provider": provider}})]
        if source is not None:
            self.stub.replies[("GET", "/api/v1/provider-sources/" + source["id"])] = [
                (200, {"status": "ok", "data": {"provider_source": source}})]

    def edit(self, provider_id, body, headers=None):
        return self.client.patch("/api/console/brain/providers/" + provider_id,
                                 json={"current_token": TOKEN, "expected_endpoint": OPENAI, **body},
                                 headers={**(headers or {}), **HOST})

    def sent(self, method, path):
        """桩最后一次收到的这个请求的请求体；从没收到过返回 None。"""
        bodies = [payload for m, p, payload in self.stub.payloads if (m, p) == (method, path)]
        return bodies[-1] if bodies else None

    def writes(self):
        return [(m, p) for m, p, _ in self.stub.payloads if m == "PUT"]

    def test_changing_the_model_writes_only_the_model_entry_and_never_echoes_the_key(self):
        r = self.edit("my-brain", {"model": "  new-model  "})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual(set(data), {"id", "model", "api_base", "timeout", "key_set", "key_changed", "changed"})
        self.assertEqual(data["model"], "new-model")
        self.assertEqual(data["api_base"], self.SOURCE["api_base"])
        self.assertEqual((data["key_set"], data["key_changed"], data["changed"]), (True, False, ["model"]))
        self.assertNotIn(REAL_KEY, r.text)
        self.assertNotIn(self.synthetic_panel_password, r.text)
        self.assertEqual(self.sent("PUT", "/api/v1/providers/my-brain"),
                         {"config": {**self.PROVIDER, "model": "new-model"}})
        self.assertEqual(self.writes(), [("PUT", "/api/v1/providers/my-brain")])       # the connection entry is untouched

    def test_a_blank_null_or_masked_key_keeps_the_real_key(self):
        for placeholder in ("", "   ", "****", "********", None):
            with self.subTest(key=placeholder):
                r = self.edit("my-brain", {"timeout": 30, "key": placeholder})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["data"]["key_changed"], False)
                self.assertNotIn(REAL_KEY, r.text)
                self.assertEqual(self.sent("PUT", "/api/v1/provider-sources/my-brain_source"),
                                 {"config": {**self.SOURCE, "timeout": 30}})
        # Leaving the key out of the request means the same thing
        r = self.edit("my-brain", {"timeout": 60.0})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["data"]["timeout"], r.json()["data"]["key_set"]), (60, True))
        self.assertEqual(self.sent("PUT", "/api/v1/provider-sources/my-brain_source"),
                         {"config": {**self.SOURCE, "timeout": 60}})
        self.assertEqual(self.SOURCE["key"], [REAL_KEY])                                # the entry it read was not modified

    def test_a_new_key_replaces_the_whole_key_pool_and_stays_out_of_the_response(self):
        source = {**self.SOURCE, "key": ["sk-POOL-ONE-1111111", "sk-POOL-TWO-2222222"]}
        self.serve_brain(self.PROVIDER, source)
        r = self.edit("my-brain", {"key": "  NEW-KEY-9876  "})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["data"]["key_set"], r.json()["data"]["key_changed"]), (True, True))
        for secret in ("NEW-KEY-9876", "sk-POOL-ONE", "sk-POOL-TWO", REAL_KEY):
            self.assertNotIn(secret, r.text)
        self.assertEqual(self.sent("PUT", "/api/v1/provider-sources/my-brain_source"),
                         {"config": {**source, "key": ["NEW-KEY-9876"]}})
        self.assertEqual(self.writes(), [("PUT", "/api/v1/provider-sources/my-brain_source")])
        # A brain that had no key at all reports one afterwards
        self.serve_brain(self.PROVIDER, {**self.SOURCE, "key": []})
        self.assertEqual(self.edit("my-brain", {"key": "NEW-KEY-9876"}).json()["data"]["key_set"], True)

    def test_a_field_the_model_entry_overrides_is_edited_on_the_model_entry(self):
        # AstrBot merges the connection entry into the model entry and the model entry wins. A field the model entry
        # carries itself is the one in effect, so that is the one to edit; the shared entry stays exactly as it was.
        provider = {**self.PROVIDER, "api_base": OPENAI, "key": ["OVERRIDE-KEY-0000"]}
        self.serve_brain(provider, self.SOURCE)
        r = self.edit("my-brain", {"api_base": OPENAI + "/", "key": "****"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["api_base"], OPENAI + "/")
        self.assertEqual(self.sent("PUT", "/api/v1/providers/my-brain"),
                         {"config": {**provider, "api_base": OPENAI + "/"}})
        self.assertEqual(self.writes(), [("PUT", "/api/v1/providers/my-brain")])
        # A field the model entry does not override still goes to the connection entry
        self.serve_brain(provider, self.SOURCE)
        self.assertEqual(self.edit("my-brain", {"timeout": 90}).status_code, 200)
        self.assertEqual(self.sent("PUT", "/api/v1/provider-sources/my-brain_source"),
                         {"config": {**self.SOURCE, "timeout": 90}})

    def test_a_brain_without_a_connection_entry_is_edited_in_place(self):
        # The old layout: connection details sit on the model entry itself and there is no connection entry to read
        provider = {"id": "legacy-brain", "enable": False, "model": "old",
                    "type": "openai_chat_completion", "api_base": OPENAI, "key": []}
        self.serve_brain(provider)
        r = self.edit("legacy-brain", {"model": "local-v2", "timeout": 300})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["key_set"], False)
        self.assertEqual(self.sent("PUT", "/api/v1/providers/legacy-brain"),
                         {"config": {**provider, "model": "local-v2", "timeout": 300}})
        self.assertFalse(any(p.startswith("/api/v1/provider-sources/") for _, p, _ in self.stub.requests))
        # A new key keeps the shape the entry already used
        self.assertEqual(self.edit("legacy-brain", {"key": "NEW-LOCAL-KEY"}).status_code, 200)
        self.assertEqual(self.sent("PUT", "/api/v1/providers/legacy-brain"), {"config": {**provider, "key": ["NEW-LOCAL-KEY"]}})
        self.serve_brain({**provider, "key": "old-string-key"})
        self.assertEqual(self.edit("legacy-brain", {"key": "NEW-LOCAL-KEY"}).status_code, 200)
        self.assertEqual(self.sent("PUT", "/api/v1/providers/legacy-brain")["config"]["key"], "NEW-LOCAL-KEY")

    def test_values_on_the_boundary_are_accepted_and_normalised(self):
        for body, expected in (({"timeout": 5}, {"timeout": 5}), ({"timeout": 600}, {"timeout": 600}),
                               ({"timeout": 30.5}, {"timeout": 30.5}), ({"timeout": 60.0}, {"timeout": 60}),
                               ({"api_base": f"  {OPENAI}/  "}, {"api_base": OPENAI + "/"}),
                               ({"model": "本地模型-v2"}, {"model": "本地模型-v2"})):
            with self.subTest(body=body):
                r = self.edit("my-brain", body)
                self.assertEqual(r.status_code, 200, r.text)
                for field, value in expected.items():
                    self.assertEqual(r.json()["data"][field], value)

    def test_invalid_input_is_refused_before_astrbot_is_contacted(self):
        with_userinfo = urlunsplit(("https", "fixture:fixture@api.example.invalid", "/v1", "", ""))
        bad_bodies = [
            {"enable": False}, {"model": "x", "extra": 1}, {},
            {"model": ""}, {"model": "a\nb"}, {"model": ["a"]}, {"model": "m" * 201},
            {"api_base": "ftp://api.example.com/v1"}, {"api_base": with_userinfo},
            {"api_base": "https://api.example.com/v1?x=1"}, {"api_base": "https://api.example.com/v1#frag"},
            {"api_base": "https://api.example.com:port/v1"}, {"api_base": "api.example.com/v1"},
            {"api_base": "https://api.example.com/a b"},
            {"timeout": 0}, {"timeout": 601}, {"timeout": True}, {"timeout": "120"},
            {"key": ["sk-x"]}, {"key": "sk x"}, {"key": "sk\nx"}, {"key": "k" * 513},
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                r = self.edit("my-brain", body)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertEqual(r.json()["code"], -1)
        for provider_id in ("a?b", "a#b", "a\\b", "x" * 65):
            with self.subTest(provider_id=provider_id):
                r = self.edit(quote(provider_id, safe=""), {"model": "x"})
                self.assertEqual(r.status_code, 400, r.text)
        # These values cannot be provider IDs even where the HTTP router normalizes a segment first.
        for provider_id in (".", "..", "a/b"):
            with self.subTest(provider_id=provider_id):
                response = self.client.portal.call(server.brain_provider_edit, provider_id, None)
                self.assertEqual(response.status_code, 400)
        # Bodies that are not JSON objects, and NaN (httpx's json= refuses to send it, so encode by hand)
        raw_bodies = [b"[]", b"null", b'"x"', b"not json", json.dumps({"timeout": float("nan")}).encode()]
        for raw in raw_bodies:
            with self.subTest(raw=raw):
                r = self.client.patch("/api/console/brain/providers/my-brain", content=raw,
                                      headers={**HOST, "Content-Type": "application/json"})
                self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stub.requests, [])                                       # not even a login

    def test_editing_is_behind_the_gate_and_the_origin_check(self):
        self.client.cookies.clear()
        self.assertEqual(self.edit("my-brain", {"model": "x"}).status_code, 401)
        self.assertEqual(self.stub.requests, [])
        self.unlock()
        self.assertEqual(self.edit("my-brain", {"model": "x"}, {"Origin": "http://evil.example"}).status_code, 403)
        self.assertEqual(self.stub.requests, [])
        r = self.edit("my-brain", {"model": "x"}, {"Origin": "http://127.0.0.1:8080"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(m, p) for m, p, _ in self.calls()], [("GET", "/api/v1/providers/my-brain"),
                                                                 ("GET", "/api/v1/provider-sources/my-brain_source"),
                                                                 ("PUT", "/api/v1/providers/my-brain")])
        # Other verbs never reach the handler: nothing is sent to AstrBot on their behalf. (The response itself comes
        # from the catch-all route, which hands unmatched /api/… paths to the NapCat proxy.)
        before = len(self.stub.requests)
        for method in ("get", "post", "put", "delete"):
            r = getattr(self.client, method)("/api/console/brain/providers/my-brain", headers=dict(HOST))
            try:
                code = r.json().get("code")
            except ValueError:                                   # the proxy's own failure text is not JSON
                code = None
            self.assertNotEqual(code, 0, (method, r.status_code, r.text[:80]))
        self.assertEqual(len(self.stub.requests), before)

    def test_a_missing_brain_is_a_404_and_upstream_failures_are_502s_that_do_not_leak_keys(self):
        self.stub.replies[("GET", "/api/v1/providers/my-brain")] = [
            (400, {"status": "error", "message": "Provider my-brain not found"})]
        r = self.edit("my-brain", {"model": "x"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("找不到", r.json()["message"])
        self.assertEqual(self.writes(), [])

        # The write is refused and AstrBot's explanation echoes a key of no recognisable shape: it must not get out
        plain = "plainsecret_without_any_prefix_0123456789"
        self.serve_brain(self.PROVIDER, {**self.SOURCE, "key": [plain]})
        self.stub.replies[("PUT", "/api/v1/provider-sources/my-brain_source")] = [
            (500, {"status": "error", "message": f"rejected key {plain} for source my-brain_source"})]
        r = self.edit("my-brain", {"key": "NEW-KEY-3333"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("连接配置没有保存成功", r.json()["message"])
        self.assertIn("rejected key ****", r.json()["message"])
        self.assertNotIn(plain, r.text)
        self.assertNotIn("NEW-KEY-3333", r.text)

        # The connection entry is written first and the model entry second. When the model entry write is
        # refused, the connection entry has already been saved: the reply has to say exactly that
        self.serve_brain(self.PROVIDER, self.SOURCE)
        self.stub.payloads.clear()
        self.stub.replies.pop(("PUT", "/api/v1/provider-sources/my-brain_source"), None)   # connection writes succeed again
        self.stub.replies[("PUT", "/api/v1/providers/my-brain")] = [
            (400, {"status": "error", "message": "Provider ID my-brain already exists"})]
        r = self.edit("my-brain", {"model": "x", "timeout": 30})
        self.assertEqual(r.status_code, 502)
        self.assertIn("连接配置已更新，但模型设置没有保存成功", r.json()["message"])
        self.assertIn("already exists", r.json()["message"])
        self.assertEqual(self.writes(), [("PUT", "/api/v1/provider-sources/my-brain_source"),
                                         ("PUT", "/api/v1/providers/my-brain")])
        self.assertEqual(self.sent("PUT", "/api/v1/provider-sources/my-brain_source"),
                         {"config": {**self.SOURCE, "timeout": 30}})

        # The connection entry is gone: no edit is allowed without verifying the effective recipient.
        self.serve_brain(self.PROVIDER, self.SOURCE)
        self.stub.replies.pop(("PUT", "/api/v1/providers/my-brain"), None)           # the model entry accepts writes again
        self.stub.replies[("GET", "/api/v1/provider-sources/my-brain_source")] = [
            (400, {"status": "error", "message": "Provider source my-brain_source not found"})]
        r = self.edit("my-brain", {"timeout": 30})
        self.assertEqual((r.status_code, "连接配置" in r.json()["message"]), (502, True))
        r = self.edit("my-brain", {"model": "y"})
        self.assertEqual(r.status_code, 502, r.text)

        # AstrBot itself is down
        with socket.socket() as s:                                 # a port nobody listens on
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        server.UPSTREAMS["astrbot"] = (f"http://127.0.0.1:{closed}", True)
        r = self.edit("my-brain", {"model": "x"})
        self.assertEqual((r.status_code, "AstrBot" in r.json()["message"]), (502, True))

    def test_the_connection_entry_is_written_before_the_model_entry(self):
        # AstrBot re-initialises the affected brain after every write, so the connection entry has to go first:
        # the other way round an enabled brain is initialised once with the old address and the old key
        r = self.edit("my-brain", {"model": "m2", "api_base": OPENAI + "/", "timeout": 60, "key": "NEW-KEY-5555"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["changed"], ["api_base", "key", "model", "timeout"])
        self.assertEqual(self.writes(), [("PUT", "/api/v1/provider-sources/my-brain_source"),
                                         ("PUT", "/api/v1/providers/my-brain")])
        self.assertEqual(self.sent("PUT", "/api/v1/provider-sources/my-brain_source"),
                         {"config": {**self.SOURCE, "api_base": OPENAI + "/", "timeout": 60,
                                     "key": ["NEW-KEY-5555"]}})
        self.assertEqual(self.sent("PUT", "/api/v1/providers/my-brain"), {"config": {**self.PROVIDER, "model": "m2"}})
        for secret in (REAL_KEY, "NEW-KEY-5555"):
            self.assertNotIn(secret, r.text)

        # The connection write is refused: nothing else is written, the model entry included
        self.stub.payloads.clear()
        self.stub.replies[("PUT", "/api/v1/provider-sources/my-brain_source")] = [
            (500, {"status": "error", "message": "source refused"})]
        r = self.edit("my-brain", {"model": "m3", "key": "NEW-KEY-6666"})
        self.assertEqual((r.status_code, r.json()["message"]), (502, "连接配置没有保存成功（500）：source refused"))
        self.assertEqual(self.writes(), [("PUT", "/api/v1/provider-sources/my-brain_source")])
        self.assertNotIn("NEW-KEY-6666", r.text)

    def test_an_expired_credential_is_refreshed_once_and_the_edit_goes_through(self):
        self.stub.replies[("GET", "/api/v1/providers/my-brain")] = [
            (401, {"status": "error", "message": "Unauthorized"}),
            (200, {"status": "ok", "data": {"provider": self.PROVIDER}})]
        r = self.edit("my-brain", {"model": "x"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stub.logins, 2)
        tokens = [auth for _, _, auth in self.calls()]
        self.assertTrue(tokens[0].endswith("JWT-1"))
        self.assertTrue(tokens[1:] and all(t.endswith("JWT-2") for t in tokens[1:]), tokens)

    def test_the_change_is_logged_by_field_name_only_and_drops_the_cached_status(self):
        server._STATUS_CACHE.update(key=("stale",), ts=time.time(), data={"ts": 1})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.edit("my-brain", {"api_base": OPENAI + "/", "key": "NEW-KEY-4444"}).status_code,
                             200)
        logged = out.getvalue()
        self.assertIn("已更新大脑 my-brain：api_base、key", logged)
        for secret in ("NEW-KEY-4444", REAL_KEY, OPENAI):
            self.assertNotIn(secret, logged)
        self.assertIsNone(server._STATUS_CACHE.get("data"))

    def test_a_stale_recipient_or_provider_change_is_not_written(self):
        self.assertEqual(self.edit("my-brain", {"model": "mutated", "expected_endpoint": DEEPSEEK}).status_code, 409)
        self.assertEqual(self.edit("my-brain", {"api_base": DEEPSEEK, "key": "synthetic-other-key"}).status_code, 409)
        self.assertEqual(self.writes(), [])

    def test_disallowed_provider_options_are_not_written(self):
        self.serve_brain(self.PROVIDER, {**self.SOURCE, "trust_env": True})
        self.assertEqual(self.edit("my-brain", {"model": "mutated"}).status_code, 403)
        self.assertEqual(self.writes(), [])


def png_header():
    """一张真实 PNG 的文件头（前 12 字节），用来构造「声明很小、实际很大」的上传。"""
    return bytes.fromhex("89504e470d0a1a0a0000000d")


class MediaEndpointsTests(ConsoleCase):
    """素材库（表情包 / 相册图片）的列表、上传、预览、删除与情绪标签。

    目录都在用例自己的临时 data/ 里（data/astrbot/media/{stickers,images}），不碰真实的 data/。
    """

    PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c636000000002000148afa4710000000049454e44ae426082")
    GIF = b"GIF89a" + bytes(8)

    def setUp(self):
        super().setUp()
        self.dir = self.data / "astrbot" / "media" / "stickers"

    def put(self, name, data, headers=None, kind="stickers", emotion=None):
        h = {**(headers or {}), **HOST}
        if emotion is not None:
            h["Origin"] = "http://127.0.0.1:8080"
            return self.client.put(f"/api/console/media/{kind}/{name}?emotion={emotion}", content=data, headers=h)
        return self.client.put(f"/api/console/media/{kind}/{name}", content=data, headers=h)

    def list(self, kind="stickers", headers=None):
        return self.client.get(f"/api/console/media/{kind}", headers={**(headers or {}), **HOST})

    def delete(self, name, token=TOKEN):
        return self.client.request("DELETE", f"/api/console/media/stickers/{name}", json={"current_token": token})

    def test_upload_list_preview_delete_and_tags_round_trip(self):
        self.assertEqual(self.list().json()["data"]["items"], [])                     # 目录还不存在：空清单
        r = self.put("cat.png", self.PNG, emotion="开心")
        self.assertEqual(r.status_code, 200, r.text)
        items = self.list().json()["data"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["name"], items[0]["emotion"], items[0]["size"]), ("cat.png", "开心", len(self.PNG)))
        meta = json.loads((self.dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["cat.png"]["emotion"], "开心")
        r = self.client.get("/api/console/media/stickers/cat.png", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"].split(";")[0], "image/png")
        self.assertEqual(r.content, self.PNG)
        r = self.client.put("/api/console/media/stickers/cat.png/emotion", json={"emotion": "委屈"},
                            headers={**HOST, "Origin": "http://127.0.0.1:8080"})
        self.assertEqual(r.json()["data"]["emotion"], "委屈")
        self.assertEqual(self.delete("cat.png", "incorrect").status_code, 403)
        self.assertEqual((self.dir / "cat.png").read_bytes(), self.PNG)
        r = self.delete("cat.png")
        self.assertEqual(r.json()["data"]["deleted"], "cat.png")
        self.assertFalse((self.dir / "cat.png").exists())
        self.assertNotIn("cat.png", json.loads((self.dir / "meta.json").read_text(encoding="utf-8")))
        self.assertEqual(self.client.get("/api/console/media/stickers/cat.png", headers=dict(HOST)).status_code, 404)
        self.assertEqual(self.delete("cat.png").status_code, 404)

    def test_upload_rejects_bad_names_extensions_magic_and_size(self):
        # 带路径形状的名字（../、a/b、空名）根本不匹配上传路由：落到兜底反代（测试里 502）。
        # 安全要点是「任何写法都不能把文件写进素材目录」
        traversal = [("../evil.png", self.PNG), ("a/b.png", self.PNG), ("", self.PNG)]
        for name, data in traversal:
            with self.subTest(name=name):
                r = self.put(name, data)
                self.assertIn(r.status_code, (400, 404, 405, 502), (name, r.status_code, r.text[:80]))
                self.assertFalse((self.dir / "evil.png").exists())
                self.assertFalse((self.dir / "a").exists())
                self.assertFalse(self.dir.exists())
        # 进得了路由的名字：扩展名、魔数、空文件在处理器里逐个拒绝
        cases = [("x.txt", self.PNG), ("x", self.PNG), ("wrong.webp", b"RIFFxxxxJUNKJUNK"), ("empty.png", b"")]
        for name, data in cases:
            with self.subTest(name=name):
                r = self.put(name, data)
                self.assertEqual(r.status_code, 400, (name, r.text))
        big = png_header() + b"0" * (8 * 1024 * 1024)
        r = self.put("big.png", big)
        self.assertEqual(r.status_code, 413)
        self.assertIn("8 MB", r.json()["message"])
        # 目录穿越的另一条路：预览接口的文件名也一样钉死
        r = self.client.get("/api/console/media/stickers/%2e%2e%2fmeta.json", headers=dict(HOST))
        self.assertIn(r.status_code, (400, 404))


    def test_upload_requires_the_gate_and_the_origin(self):
        self.client.cookies.clear()
        self.assertEqual(self.put("cat.png", self.PNG).status_code, 401)
        self.assertFalse(self.dir.exists())
        self.unlock()
        r = self.put("cat.png", self.PNG, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self.dir.exists())
        # the helper merges HOST last on purpose; the evil host has to be sent on its own
        r = self.client.get("/api/console/media/stickers", headers={"Host": "evil.example:8080"})
        self.assertEqual(r.status_code, 403)

    def test_unknown_kind_is_rejected_and_images_is_a_separate_directory(self):
        r = self.put("cat.png", self.PNG, kind="junk", emotion="x")
        self.assertEqual(r.status_code, 400)
        self.put("dog.gif", self.GIF, kind="images", emotion="开心")
        self.assertTrue((self.data / "astrbot" / "media" / "images" / "dog.gif").is_file())
        self.assertEqual([i["name"] for i in self.list().json()["data"]["items"]], [])
        self.assertEqual([i["name"] for i in self.list("images").json()["data"]["items"]], ["dog.gif"])

    def test_uploading_over_an_existing_name_is_refused_without_mutating_it(self):
        self.put("cat.png", self.PNG, emotion="开心")
        before = (self.dir / "meta.json").read_bytes()
        self.assertEqual(self.put("cat.png", self.PNG, emotion="委屈").status_code, 409)
        self.assertEqual((self.dir / "meta.json").read_bytes(), before)

    def test_meta_json_stays_out_of_the_listing_and_cannot_be_written_as_a_file_name(self):
        self.put("cat.png", self.PNG, emotion="开心")
        self.assertEqual([i["name"] for i in self.list().json()["data"]["items"]], ["cat.png"])
        self.assertEqual(self.put("meta.json", self.PNG).status_code, 400)



class UsageEndpointsTests(ConsoleCase):
    """用量与成本接口：只读 AstrBot 统计，价格表是本地 JSON，不碰上游 Key。"""

    def setUp(self):
        super().setUp()
        self.usage_path = self.data / "config" / "usage_prices.json"
        self.stub = self.use_stub_upstream("astrbot")

    def seed(self, days=7):
        self.stub.replies[("GET", f"/api/v1/stats/provider-tokens?days={days}")] = [(200, {
            "status": "ok", "data": {
                "days": days,
                "today_total_tokens": 1200, "today_total_calls": 3,
                "range_total_tokens": 9000, "range_total_calls": 21,
                "today_by_model": [{"provider_model": "m1", "tokens": 1200}],
                "range_by_provider": [{"provider_id": "p1", "tokens": 9000}],
                "trend": {"total_series": [[1, 10], [2, 20]]},
            }})]

    def test_usage_reports_tokens_and_estimates_from_local_prices(self):
        self.seed()
        self.usage_path.write_text(json.dumps({"currency": "CNY", "models": {"m1": {"per_million": 2},
                                                                           "p1": {"per_million": 2}},
                                               "daily_budget": 10, "monthly_budget": 100}), encoding="utf-8")
        r = self.client.get("/api/console/usage?days=7", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual((data["today"]["tokens"], data["today"]["calls"]), (1200, 3))
        self.assertEqual(data["today"]["cost"], 0.0024)
        self.assertEqual(data["prices"]["daily_budget"], 10)
        self.assertIn("估算", data["note"])

    def test_usage_validates_days_and_saves_prices_atomically(self):
        self.assertEqual(self.client.get("/api/console/usage?days=2", headers=dict(HOST)).status_code, 400)
        body = {"currency": "CNY", "models": {"m1": {"per_million": 1.5}},
                "daily_budget": 5, "monthly_budget": 50}
        r = self.client.put("/api/console/usage/prices", json=body, headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        saved = json.loads(self.usage_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["models"]["m1"]["per_million"], 1.5)
        self.assertEqual(saved["daily_budget"], 5)
        bad = dict(body, models={"m1": {"per_million": -1}})
        self.assertEqual(self.client.put("/api/console/usage/prices", json=bad, headers=dict(HOST)).status_code, 400)

    def test_usage_is_behind_the_gate(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/console/usage", headers=dict(HOST)).status_code, 401)


class MemoryTimelineTests(ConsoleCase):
    """记忆时间线是只读查询；库不存在、表不存在时都要如实说不可用。"""

    def setUp(self):
        super().setUp()
        self.db_path = self.data / "memory.db"
        self.enterContext(mock.patch.object(server, "MEMORY_DB", self.db_path))
        con = sqlite3.connect(self.db_path)
        con.execute("""CREATE TABLE memories (
            id INTEGER PRIMARY KEY, memory_type TEXT, subject_name TEXT, content TEXT,
            importance REAL, occurred_at REAL, created_at REAL, tags TEXT)""")
        con.execute("INSERT INTO memories VALUES (1, 'event', '主人', '第一次一起吃饭', 0.8, 1700000000, 1700000000, '约会')")
        con.execute("INSERT INTO memories VALUES (2, 'preference', '主人', '喜欢喝乌龙茶', 0.5, 1700000100, 1700000100, '饮食')")
        con.commit()
        con.close()

    def test_timeline_lists_and_searches_memories(self):
        r = self.client.get("/api/console/memory/timeline?limit=10&q=乌龙", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertIs(data["available"], True)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["subject"], "主人")
        self.assertIn("乌龙茶", data["items"][0]["content"])

    def test_daily_journal_filters_by_local_date(self):
        import datetime
        day = datetime.date.fromtimestamp(1700000000).isoformat()
        r = self.client.get(f"/api/console/memory/daily?date={day}", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertIs(data["available"], True)
        self.assertEqual(data["date"], day)
        self.assertTrue(any("一起吃饭" in x["content"] for x in data["items"]))

    def test_missing_database_is_reported_as_unavailable(self):
        self.db_path.unlink()
        data = self.client.get("/api/console/memory/timeline", headers=dict(HOST)).json()["data"]
        self.assertIs(data["available"], False)
        self.assertIn("记忆库", data["reason"])


class PrivacyTests(ConsoleCase):
    def test_privacy_lists_main_outbound_features(self):
        r = self.client.get("/api/console/privacy", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["data"]["features"]
        ids = {x["id"] for x in items}
        self.assertIn("astrbot_metrics", ids)
        self.assertIn("qzone", ids)
        self.assertIn("dsh", ids)


if __name__ == "__main__":
    unittest.main()
