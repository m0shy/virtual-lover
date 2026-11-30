# -*- coding: utf-8 -*-
"""控制台的 QQ 安全守卫状态（probe_guard）和主号一键绑定（PUT /api/console/guard/binding）的单元测试。
在宿主机上直接运行，需要本机装有 fastapi、httpx（不用 Docker）：

    python -m unittest discover -s tests -p "test_console_guard.py" -v

复用 test_console_security.py 的夹具：临时数据目录 + 指向它的控制台模块。AstrBot 上游换成一个跑在
线程里的小桩，它记下收到的每个请求，用来证明「写回 AstrBot 的配置没有丢字段」。

测试方法名和断言信息只用英文。
"""
import concurrent.futures
import contextlib
import copy
import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_console_security import HOST, TOKEN, ConsoleCase, server


class StubAstrBot:
    """假的上游 AstrBot。

    登录接口发一个假凭据；插件配置读接口回一份现成配置（连带它的配置定义），写接口把请求体记下来，并且
    真的存进去——「绑定两次」这类用例看到的行为才和真上游一致。

    profile / master_aware / master_aware_schema 默认是 None，对应的接口回 404，相当于「这一处同步不了」；
    需要它们的用例自己赋值。fail_puts 里列出的写接口一律回 500。
    """
    GUARD = "/api/v1/plugins/vl_guard/config"
    AWARE = "/api/v1/plugins/astrbot_plugin_master_aware/config"
    PROFILE = "/api/v1/config-profiles/default"
    AWARE_NAME = "astrbot_plugin_master_aware"

    def __init__(self, config):
        outer = self
        self.config = config
        self.profile = None                     # config-profiles/default 的 config；None = 这个接口回 404
        self.master_aware_installed = False     # 装了认主插件才有它的配置接口
        self.master_aware = None                # 认主插件的配置；接口开着而这里是 None = 装了但读不到配置
        self.master_aware_schema = None         # 认主插件的配置定义（metadata 里的 items）
        self.fail_puts = set()                  # 这些写接口一律回 500
        self.drop_gets = set()                 # 这些读接口不等请求完就掐断连接
        self.fail_message = "boom"
        self.requests = []
        self.expired_once = False               # 第一次读守卫配置回 401，用来测「凭据过期后强换重试」

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, body):
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.requests.append(("GET", self.path, self.headers.get("Authorization")))
                if self.path in outer.drop_gets:         # 连接被掐断：客户端这边抛的是异常，不是一个状态码
                    self.close_connection = True
                    return
                if self.path == "/api/v1/auth/setup-status":
                    self._send(200, {"status": "ok", "data": {"setup_required": False}})
                elif self.path == outer.GUARD and outer.expired_once:
                    outer.expired_once = False
                    self._send(401, {"status": "error", "message": "Token expired"})
                elif self.path == outer.GUARD:
                    self._send(200, outer.plugin_reply("vl_guard", outer.config, {"bot_qq": {"type": "string"}}))
                elif self.path == outer.AWARE and outer.master_aware_installed:
                    self._send(200, outer.plugin_reply(outer.AWARE_NAME, outer.master_aware, outer.master_aware_schema))
                elif self.path == outer.PROFILE and outer.profile is not None:
                    self._send(200, {"status": "ok", "data": {"config": outer.profile, "metadata": {}}})
                else:
                    self._send(404, {"status": "error", "message": "Not Found"})

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append(("POST", self.path, self.headers.get("Authorization")))
                self._send(200, {"status": "ok", "data": {"token": "ASTRBOT-JWT-1"}})

            def do_PUT(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
                body = json.loads(raw)
                outer.requests.append(("PUT", self.path, self.headers.get("Authorization"), body))
                if self.path in outer.fail_puts:
                    self._send(500, {"status": "error", "message": outer.fail_message})
                    return
                if self.path == outer.GUARD:
                    outer.config = body
                elif self.path == outer.AWARE:
                    outer.master_aware = body
                elif self.path == outer.PROFILE:
                    outer.profile = body
                self._send(200, {"status": "ok", "message": "保存成功~", "data": {}})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True).start()

    @staticmethod
    def plugin_reply(name, config, schema):
        """和真 AstrBot 的插件配置接口同一个形状：没装 / 没加载时照样回 200，只是 config 和 metadata 为 null。"""
        if config is None:
            return {"status": "ok", "data": {"plugin_name": name, "config": None, "metadata": None, "i18n": {}}}
        return {"status": "ok", "data": {"plugin_name": name, "config": config, "i18n": {},
                                         "metadata": {name: {"description": f"{name} 配置", "type": "object",
                                                             "items": schema or {}}}}}

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def status_file(**fields):
    """vl_guard 插件写的那份状态（守卫在位、已绑定、刚写过）。"""
    base = {"guard_ok": True, "bound": True, "bot_qq_tail": "0001", "master_qq_tail": "0002",
            "connected_tails": ["0001"], "connected_count": 1, "astrbot_version": "4.29.1",
            "aiocqhttp_version": "1.4.4", "constraint_active": True, "written_at": int(time.time()),
            "written_at_text": "2026-11-27 12:00:00"}
    base.update(fields)
    return base


# 中枢默认配置的样子：管理员名单之外还有别的键，其中有一个不该外泄的 Key
PROFILE = {
    "admins_id": ["30003", "30004"],
    "wake_prefix": ["/"],
    "provider_settings": {"datetime_system_prompt": True},
    "provider_sources": [{"id": "s1", "key": ["sk-FAKEprofilekey123"]}],
}
BOT, MASTER = "10001", "20002"


class GuardCase(ConsoleCase):
    def setUp(self):
        super().setUp()
        self.status_file = self.data / "astrbot" / "vl_guard_status.json"
        server.GUARD_STATUS_FILE = self.status_file

    def write_status(self, **fields):
        self.status_file.write_text(json.dumps(status_file(**fields), ensure_ascii=False), encoding="utf-8")

    def use_stub_astrbot(self, config=None):
        stub = StubAstrBot(config if config is not None else {
            "bot_qq": "10009", "master_qq": "20009", "allow_proactive_tools": True, "defaults_version": "1"})
        return self.register_stub("astrbot", stub)

    def bind(self, bot_qq, master_qq, headers=None, token=TOKEN):
        return self.client.put("/api/console/guard/binding", json={"bot_qq": bot_qq, "master_qq": master_qq, "current_token": token},
                               headers={**HOST, **(headers or {})})


class ProbeGuardTests(GuardCase):
    def test_missing_file_means_unknown(self):
        g = server.probe_guard()
        self.assertEqual(g["state"], "unknown")
        self.assertIn("尚未读到守卫状态", g["evidence"])
        self.assertIsNone(g["guard_ok"])
        self.assertFalse(g["bound"])
        self.assertTrue(g["stale"])

    def test_broken_file_means_unknown(self):
        for text in ("{not json", "[1, 2]", '"str"', "{}", json.dumps({"guard_ok": True})):
            with self.subTest(text=text):
                self.status_file.write_text(text, encoding="utf-8")
                self.assertEqual(server.probe_guard()["state"], "unknown")

    def test_ok_state(self):
        self.write_status()
        g = server.probe_guard()
        self.assertEqual(g["state"], "ok")
        self.assertEqual(g["evidence"], "守护中：仅与主号（尾号 0002）私聊")
        self.assertIs(g["guard_ok"], True)
        self.assertTrue(g["bound"])
        self.assertFalse(g["stale"])
        self.assertEqual((g["bot_qq_tail"], g["master_qq_tail"], g["connected_tails"]), ("0001", "0002", ["0001"]))
        self.assertEqual((g["astrbot_version"], g["aiocqhttp_version"], g["constraint_active"]),
                         ("4.29.1", "1.4.4", True))
        self.assertEqual(g["written_at_text"], "2026-11-27 12:00:00")

    def test_ok_when_nothing_is_connected_yet(self):
        # 还没连上 QQ（没登录）不等于小号不匹配：没得比就不报不匹配
        self.write_status(connected_tails=[], connected_count=0)
        self.assertEqual(server.probe_guard()["state"], "ok")

    def test_unbound_state(self):
        self.write_status(bound=False, bot_qq_tail="", master_qq_tail="")
        g = server.probe_guard()
        self.assertEqual(g["state"], "unbound")
        self.assertIn("尚未绑定小号和主号", g["evidence"])

    def test_mismatch_state(self):
        self.write_status(connected_tails=["0009"], connected_count=1)
        g = server.probe_guard()
        self.assertEqual(g["state"], "mismatch")
        self.assertEqual(g["evidence"], "小号不匹配：绑定尾号 0001，实际登录尾号 0009")
        self.write_status(connected_tails=["0009", "0007"])
        self.assertEqual(server.probe_guard()["evidence"], "小号不匹配：绑定尾号 0001，实际登录尾号 0009、0007")

    def test_danger_state_outranks_the_others(self):
        # 守卫失效最要紧：哪怕同时没绑定、状态过期，也先报失效
        for extra in ({}, {"bound": False}, {"written_at": int(time.time()) - 9999}):
            with self.subTest(extra=extra):
                self.write_status(guard_ok=False, **extra)
                g = server.probe_guard()
                self.assertEqual(g["state"], "danger")
                self.assertIn("请重新运行 安装.bat 修复", g["evidence"])
                self.assertIs(g["guard_ok"], False)

    def test_stale_state_is_a_warning(self):
        self.write_status(written_at=int(time.time()) - server.GUARD_STATUS_MAX_AGE - 1)
        g = server.probe_guard()
        self.assertEqual(g["state"], "warn")
        self.assertTrue(g["stale"])
        self.assertIn("未刷新", g["evidence"])
        self.assertIn("vl_guard 插件可能被停用", g["evidence"])
        # 刚好卡在阈值之内不算过期
        self.write_status(written_at=int(time.time()) - server.GUARD_STATUS_MAX_AGE + 5)
        self.assertEqual(server.probe_guard()["state"], "ok")

    def test_stale_outranks_unbound_but_not_danger(self):
        self.write_status(bound=False, written_at=int(time.time()) - 9999)
        self.assertEqual(server.probe_guard()["state"], "warn")

    def test_only_tails_are_passed_through(self):
        # 状态文件异常、带了完整号码或别的东西：透出的仍然只有后 4 位，别的键一个都不透
        self.write_status(bot_qq_tail="10001123", master_qq_tail=20002456, connected_tails=["10001", 30003, "x"],
                          secret="sk-should-not-leak", bot_qq="10001")
        g = server.probe_guard()
        text = json.dumps(g, ensure_ascii=False)
        self.assertNotIn("10001123", text)
        self.assertNotIn("20002456", text)
        self.assertNotIn("should-not-leak", text)
        self.assertNotIn("10001", text)
        self.assertEqual(g["bot_qq_tail"], "1123")
        self.assertEqual(g["master_qq_tail"], "2456")
        self.assertEqual(g["connected_tails"], ["10001"[-4:], "0003"])

    def test_status_is_not_visible_with_a_missing_gate_token(self):
        self.write_status()
        self.write_console_config(access_token="")
        r = self.client.get("/api/console/status", headers=dict(HOST))
        self.assertEqual(r.status_code, 401, r.text)
        self.assertNotIn("guard", r.json())

    def test_status_reports_gate_enabled_when_a_token_is_set(self):
        self.write_status()
        r = self.open_gate()
        self.assertEqual(r.status_code, 200)
        body = self.client.get("/api/console/status", headers=dict(HOST)).json()
        self.assertIs(body["gate_enabled"], True)
        self.assertEqual(body["guard"]["state"], "ok")

    def test_diagnose_carries_guard_twice_for_display(self):
        self.write_status(guard_ok=False)
        r = self.client.get("/api/console/diagnose", headers=dict(HOST))
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["guard"]["state"], "danger")
        self.assertEqual(body["probes"]["guard"]["state"], "danger")
        self.assertIn("gate_enabled", body)

    def test_guard_endpoint_returns_the_probe(self):
        self.write_status(connected_tails=["0009"])
        r = self.client.get("/api/console/guard", headers=dict(HOST))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["state"], "mismatch")

    def test_guard_endpoint_is_behind_the_gate(self):
        self.write_status()
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/console/guard", headers=dict(HOST)).status_code, 401)


class GuardBindingTests(GuardCase):
    def writes(self, stub, path=None):
        return [r for r in stub.requests if r[0] == "PUT" and (path is None or r[1] == path)]

    @staticmethod
    def synced(r):
        return r.json()["data"]["synced"]

    def fresh_profile(self):
        stub = self.use_stub_astrbot()
        stub.profile = copy.deepcopy(PROFILE)
        return stub

    # ---------------------------------------------------------------- the guard binding itself
    def test_invalid_numbers_are_refused_without_touching_astrbot(self):
        stub = self.use_stub_astrbot()
        for bot, master in (("", ""), ("1234", MASTER), ("123456789012", MASTER), ("1000a", MASTER),
                           ("１０００１", MASTER), (MASTER, MASTER), ("  ", MASTER), (BOT, None)):
            with self.subTest(bot=bot, master=master):
                r = self.bind(bot, master)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertIn("QQ 号", r.json()["message"])
        self.assertEqual(stub.requests, [])

    def test_non_json_body_is_refused(self):
        r = self.client.put("/api/console/guard/binding", content=b"nope", headers={**HOST, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400)

    def test_binding_keeps_every_other_config_field(self):
        stub = self.use_stub_astrbot()
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual((data["bot_qq_tail"], data["master_qq_tail"]), ("0001", "0002"))
        self.assertEqual(set(data["synced"]), {"admins", "master_aware"})
        guard_writes = self.writes(stub, StubAstrBot.GUARD)
        self.assertEqual(len(guard_writes), 1)
        self.assertEqual(guard_writes[0][3], {"bot_qq": BOT, "master_qq": MASTER,
                                             "allow_proactive_tools": True, "defaults_version": "1"})

    def test_sync_targets_the_upstream_does_not_have_are_reported_not_fatal(self):
        # This stub answers 404 for the admin list and for the master-aware plugin: the binding still succeeds,
        # both syncs are reported as failed with the upstream status, and only the guard write happened
        stub = self.use_stub_astrbot()
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({k: v["state"] for k, v in self.synced(r).items()}, {"admins": "failed", "master_aware": "failed"})
        self.assertIn("404", self.synced(r)["admins"]["detail"])
        self.assertIn("404", self.synced(r)["master_aware"]["detail"])
        self.assertEqual(len(self.writes(stub)), 1)

    def test_response_and_log_never_carry_full_numbers(self):
        self.use_stub_astrbot()
        r = self.bind(BOT, MASTER)
        self.assertNotIn(BOT, r.text)
        self.assertNotIn(MASTER, r.text)

    def test_reads_before_writing_with_the_held_credential(self):
        stub = self.use_stub_astrbot()
        self.bind(BOT, MASTER)
        kinds = [(m, p, a) for m, p, a, *rest in stub.requests]
        self.assertEqual(kinds[0][0:2], ("POST", "/api/auth/login"))          # 先用面板账号换凭据
        self.assertIn(("GET", StubAstrBot.GUARD, "Bearer ASTRBOT-JWT-1"), kinds)
        guard = [(m, p) for m, p, _ in kinds if p == StubAstrBot.GUARD]
        self.assertEqual(guard, [("GET", StubAstrBot.GUARD), ("PUT", StubAstrBot.GUARD)])   # read, then write, once each

    def test_expired_credential_is_renewed_and_retried(self):
        stub = self.use_stub_astrbot()
        stub.expired_once = True
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        reads = [x for x in stub.requests if x[0] == "GET" and x[1] == StubAstrBot.GUARD]
        self.assertEqual(len(reads), 2)                                      # 401 之后强换凭据再读了一次
        logins = [x for x in stub.requests if x[0] == "POST" and x[1] == "/api/auth/login"]
        self.assertEqual(len(logins), 2)

    def test_astrbot_unreachable_is_reported_not_crashed(self):
        # 上游连不上，第一件失败的事就是登录：提示要把「管家没起来」这种可能说出来
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 502, r.text)
        self.assertIn("登录不上 AstrBot 面板", r.json()["message"])
        self.assertIn("管家可能还没起来", r.json()["message"])

    def test_missing_dashboard_credentials_are_reported(self):
        self.write_console_config(access_token=TOKEN)
        self.use_stub_astrbot()
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 502)
        self.assertIn("登录不上 AstrBot 面板", r.json()["message"])

    def test_foreign_origin_is_rejected(self):
        stub = self.use_stub_astrbot()
        r = self.bind(BOT, MASTER, {"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.writes(stub), [])

    def test_binding_is_behind_the_gate_when_one_is_set(self):
        stub = self.use_stub_astrbot()
        self.client.cookies.clear()
        self.assertEqual(self.bind(BOT, MASTER).status_code, 401)
        self.assertEqual(self.writes(stub), [])

    def test_wrong_confirmation_does_not_contact_astrbot(self):
        stub = self.use_stub_astrbot()
        self.assertEqual(self.bind(BOT, MASTER, token="incorrect").status_code, 403)
        self.assertEqual(stub.requests, [])

    # ---------------------------------------------------------------- admin list sync
    def test_admin_list_sync_adds_the_master_and_writes_everything_else_back_unchanged(self):
        stub = self.fresh_profile()
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.synced(r)["admins"]["state"], "done")
        writes = self.writes(stub, StubAstrBot.PROFILE)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][3], {**PROFILE, "admins_id": ["30003", "30004", MASTER]})   # every other key intact
        for secret in (BOT, MASTER, "sk-FAKEprofilekey123", "30003"):
            self.assertNotIn(secret, r.text)

    def test_admin_list_sync_writes_nothing_when_the_master_is_already_an_admin(self):
        stub = self.use_stub_astrbot()
        stub.profile = {**PROFILE, "admins_id": [MASTER, "30003"]}
        r = self.bind(BOT, MASTER)
        self.assertEqual(self.synced(r)["admins"], {"state": "already", "detail": "主号本来就在管理员名单里"})
        self.assertEqual(self.writes(stub, StubAstrBot.PROFILE), [])          # a save reloads the pipeline: skip it

    def test_binding_twice_syncs_the_admin_list_once(self):
        stub = self.fresh_profile()
        self.assertEqual(self.synced(self.bind(BOT, MASTER))["admins"]["state"], "done")
        self.assertEqual(self.synced(self.bind(BOT, MASTER))["admins"]["state"], "already")
        self.assertEqual(len(self.writes(stub, StubAstrBot.PROFILE)), 1)
        self.assertEqual(stub.profile["admins_id"], ["30003", "30004", MASTER])

    def test_admin_list_sync_hands_odd_shapes_without_dropping_what_the_user_typed(self):
        for admins, expected in ((None, [MASTER]), ([30003, " 30004 "], [30003, " 30004 ", MASTER]),
                                 ("30003", ["30003", MASTER]), ([MASTER, 30003], [MASTER, 30003])):
            with self.subTest(admins=admins):
                stub = self.use_stub_astrbot()
                stub.profile = {**copy.deepcopy(PROFILE), "admins_id": admins}
                r = self.bind(BOT, MASTER)
                self.assertEqual(r.status_code, 200, r.text)
                writes = self.writes(stub, StubAstrBot.PROFILE)
                if admins == [MASTER, 30003]:
                    self.assertEqual((self.synced(r)["admins"]["state"], writes), ("already", []))
                else:
                    self.assertEqual(writes[0][3]["admins_id"], expected)

    def test_admin_list_sync_reads_before_it_writes(self):
        stub = self.fresh_profile()
        self.bind(BOT, MASTER)
        order = [m for m, p, *_ in stub.requests if p == StubAstrBot.PROFILE]
        self.assertEqual(order, ["GET", "PUT"])                              # never a blind write over a stale copy

    # ---------------------------------------------------------------- master-aware plugin sync
    def aware(self, config, schema=None):
        stub = self.use_stub_astrbot()
        stub.master_aware_installed = True
        stub.master_aware = config
        stub.master_aware_schema = schema
        return stub

    def test_master_aware_sync_follows_the_list_shape_and_keeps_other_fields(self):
        stub = self.aware({"master_qq": ["30003"], "title": "主人", "impersonation_guard": True},
                          {"master_qq": {"type": "list"}})
        r = self.bind(BOT, MASTER)
        self.assertEqual(self.synced(r)["master_aware"]["state"], "done")
        writes = self.writes(stub, StubAstrBot.AWARE)
        self.assertEqual(writes[0][3], {"master_qq": ["30003", MASTER], "title": "主人", "impersonation_guard": True})
        self.assertEqual(stub.master_aware["master_qq"], ["30003", MASTER])

    def test_master_aware_sync_follows_the_string_shape(self):
        for current, expected in (("30003，30004", "30003,30004," + MASTER), ("30003, 30004 ", "30003, 30004," + MASTER),
                                  ("", MASTER), ("  ", MASTER)):
            with self.subTest(current=current):
                stub = self.aware({"master_qq": current})
                r = self.bind(BOT, MASTER)
                self.assertEqual(self.synced(r)["master_aware"]["state"], "done", r.text)
                self.assertEqual(self.writes(stub, StubAstrBot.AWARE)[0][3]["master_qq"], expected)

    def test_master_aware_sync_asks_the_plugin_schema_when_the_key_does_not_exist_yet(self):
        for schema, expected in (({"master_qq": {"type": "list"}}, [MASTER]), ({"master_qq": {"type": "string"}}, MASTER),
                                 ({"master_qq": {"type": "text"}}, MASTER), ({}, [MASTER]), (None, [MASTER])):
            with self.subTest(schema=schema):
                stub = self.aware({"title": "主人"}, schema)
                r = self.bind(BOT, MASTER)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.writes(stub, StubAstrBot.AWARE)[0][3], {"title": "主人", "master_qq": expected})

    def test_master_aware_sync_writes_nothing_when_the_master_is_already_there(self):
        for current in ([MASTER, "30003"], MASTER, f"30003,{MASTER}", f"30003，{MASTER}"):
            with self.subTest(current=current):
                stub = self.aware({"master_qq": current})
                r = self.bind(BOT, MASTER)
                self.assertEqual(self.synced(r)["master_aware"]["state"], "already")
                self.assertEqual(self.writes(stub, StubAstrBot.AWARE), [])

    def test_master_aware_sync_is_skipped_when_the_plugin_is_not_installed(self):
        stub = self.use_stub_astrbot()
        stub.master_aware_installed = True                         # AstrBot answers 200 with a null config
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.synced(r)["master_aware"]["state"], "not_installed")
        self.assertEqual(self.writes(stub, StubAstrBot.AWARE), [])

    def test_master_aware_sync_is_reported_when_its_config_cannot_be_read(self):
        self.use_stub_astrbot()                                   # 404 for the plugin's config
        r = self.bind(BOT, MASTER)
        self.assertEqual((r.status_code, self.synced(r)["master_aware"]["state"]), (200, "failed"))

    def test_both_syncs_run_after_the_guard_binding_and_in_a_fixed_order(self):
        stub = self.fresh_profile()
        stub.master_aware_installed = True
        stub.master_aware = {"master_qq": []}
        self.bind(BOT, MASTER)
        order = [(m, p) for m, p, *_ in stub.requests if m == "PUT"]
        self.assertEqual(order, [("PUT", StubAstrBot.GUARD), ("PUT", StubAstrBot.PROFILE), ("PUT", StubAstrBot.AWARE)])

    # ---------------------------------------------------------------- a failed sync never undoes the binding
    def test_failed_syncs_are_reported_and_the_binding_stands(self):
        stub = self.fresh_profile()
        stub.master_aware_installed = True
        stub.master_aware = {"master_qq": []}
        stub.fail_puts = {StubAstrBot.PROFILE, StubAstrBot.AWARE}
        stub.fail_message = f"rejected {MASTER} for {BOT} with key sk-FAKEprofilekey123"
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((stub.config["bot_qq"], stub.config["master_qq"]), (BOT, MASTER))   # the binding itself was saved
        synced = self.synced(r)
        self.assertEqual({k: v["state"] for k, v in synced.items()}, {"admins": "failed", "master_aware": "failed"})
        self.assertIn("AstrBot 返回 500", synced["admins"]["detail"])
        self.assertIn("rejected ****", synced["admins"]["detail"])          # the reason survives, the numbers do not
        for secret in (BOT, MASTER, "sk-FAKEprofilekey123"):
            self.assertNotIn(secret, r.text)

    def test_one_failed_sync_does_not_stop_the_other(self):
        stub = self.fresh_profile()
        stub.fail_puts = {StubAstrBot.PROFILE}
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.synced(r)["admins"]["state"], "failed")
        self.assertEqual(self.synced(r)["master_aware"]["state"], "failed")  # this stub has no master-aware plugin: 404
        stub = self.fresh_profile()
        stub.master_aware_installed = True
        stub.master_aware = {"master_qq": []}
        stub.fail_puts = {StubAstrBot.AWARE}
        r = self.bind(BOT, MASTER)
        self.assertEqual(self.synced(r)["admins"]["state"], "done")         # the admin sync still ran
        self.assertEqual(self.synced(r)["master_aware"]["state"], "failed")

    def test_an_upstream_that_drops_the_connection_is_reported_not_raised(self):
        # A dropped connection surfaces as an exception, not as a status code. It still has to come back as
        # a failed sync, and the binding that was already saved still stands
        stub = self.fresh_profile()
        stub.master_aware_installed = True
        stub.master_aware = {"master_qq": []}
        stub.drop_gets = {StubAstrBot.PROFILE, StubAstrBot.AWARE}
        r = self.bind(BOT, MASTER)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(stub.config["master_qq"], MASTER)
        self.assertEqual({k: v["state"] for k, v in self.synced(r).items()}, {"admins": "failed", "master_aware": "failed"})
        self.assertIn("没能同步（", self.synced(r)["admins"]["detail"])
        self.assertEqual(self.writes(stub, StubAstrBot.PROFILE) + self.writes(stub, StubAstrBot.AWARE), [])
        for secret in (BOT, MASTER):
            self.assertNotIn(secret, r.text)

    def test_a_failed_sync_is_logged_with_tails_only(self):
        self.use_stub_astrbot()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.bind(BOT, MASTER)
        self.assertIn("没同步成功", out.getvalue())
        self.assertIn(MASTER[-4:], out.getvalue())
        self.assertNotIn(MASTER, out.getvalue())
        self.assertNotIn(BOT, out.getvalue())


class GuardProactiveTests(GuardCase):
    """安全守卫的「允许主动发消息与定时提醒」开关：读和写都经服务端，只回一个开关值。"""

    def setUp(self):
        super().setUp()
        self.config = {"bot_qq": BOT, "master_qq": MASTER, "allow_proactive_tools": False, "defaults_version": "1"}

    def get(self, headers=None):
        return self.client.get("/api/console/guard/proactive", headers={**HOST, **(headers or {})})

    def put(self, allow, headers=None, raw=None):
        if raw is None:
            return self.client.put("/api/console/guard/proactive", json={"allow": allow, "current_token": TOKEN},
                                   headers={**HOST, **(headers or {})})
        return self.client.put("/api/console/guard/proactive", content=raw, headers={**HOST, "Content-Type": "application/json"})

    def writes(self, stub):
        return [r for r in stub.requests if r[0] == "PUT"]

    def test_reads_the_flag_and_nothing_else(self):
        self.use_stub_astrbot(self.config)
        r = self.get()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"code": 0, "data": {"allow_proactive_tools": False}})
        for secret in (BOT, MASTER, "bot_qq", "master_qq"):
            self.assertNotIn(secret, r.text)

    def test_turning_it_on_and_off_writes_only_that_flag(self):
        stub = self.use_stub_astrbot(self.config)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):               # both real changes are logged; nothing else is
            r = self.put(True)
            self.assertEqual(self.get().json()["data"], {"allow_proactive_tools": True})   # reads back what was just saved
            self.put(False)
        self.assertEqual(r.json(), {"code": 0, "data": {"allow_proactive_tools": True}})
        self.assertEqual(self.writes(stub)[0][1:4], ("/api/v1/plugins/vl_guard/config", "Bearer ASTRBOT-JWT-1",
                                                     {**self.config, "allow_proactive_tools": True}))   # every other field intact
        self.assertEqual(stub.config, self.config)
        self.assertEqual(out.getvalue().count("已打开") + out.getvalue().count("已关上"), 2)   # each real change is logged once
        self.assertNotIn(MASTER, out.getvalue())

    def test_nothing_is_written_or_logged_when_the_flag_already_matches(self):
        # Setting the value it already has changes nothing upstream, so nothing is written and nothing is logged:
        # a log line here would claim a change that never happened
        stub = self.use_stub_astrbot({**self.config, "allow_proactive_tools": True})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.put(True).json()["data"], {"allow_proactive_tools": True})
        self.assertEqual(self.writes(stub), [])
        self.assertNotIn("主动发消息", out.getvalue())

    def test_only_a_boolean_is_accepted(self):
        stub = self.use_stub_astrbot(self.config)
        for bad in ("yes", 1, None, [], {}):
            with self.subTest(allow=bad):
                r = self.put(None, raw=json.dumps({"allow": bad}))
                self.assertEqual((r.status_code, r.json()["code"]), (400, -1))
        for raw in (b"[]", b"null", b"not json"):
            with self.subTest(raw=raw):
                self.assertEqual(self.put(None, raw=raw).status_code, 400)
        self.assertEqual(self.writes(stub), [])

    def test_is_behind_the_gate_and_the_origin_check(self):
        stub = self.use_stub_astrbot(self.config)
        self.client.cookies.clear()
        self.assertEqual(self.get().status_code, 401)
        self.assertEqual(self.put(True).status_code, 401)
        self.unlock()
        r = self.put(True, {"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.writes(stub), [])

    def test_a_missing_guard_plugin_is_reported(self):
        stub = self.use_stub_astrbot(self.config)
        stub.config = None                                     # AstrBot answers 200 but has no config for the plugin
        r = self.get()
        self.assertEqual(r.status_code, 502)
        self.assertIn("没有这个插件", r.json()["message"])

    def test_a_refused_write_is_reported_without_the_numbers(self):
        stub = self.use_stub_astrbot(self.config)
        stub.fail_puts = {StubAstrBot.GUARD}
        stub.fail_message = f"refused for {MASTER}"
        r = self.put(True)
        self.assertEqual(r.status_code, 502)
        self.assertIn("AstrBot 没有保存成功（500）", r.json()["message"])
        self.assertIn("refused for ****", r.json()["message"])
        self.assertNotIn(MASTER, r.text)

    def test_binding_and_proactive_toggle_preserve_both_updates(self):
        stub = self.use_stub_astrbot(self.config)
        together = threading.Barrier(2)

        def run(fn):
            together.wait(timeout=5)
            return fn().status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(run, lambda: self.bind("10003", "20004"))
            b = pool.submit(run, lambda: self.put(True))
            self.assertEqual((a.result(), b.result()), (200, 200))
        self.assertEqual(stub.config, {**self.config, "bot_qq": "10003", "master_qq": "20004", "allow_proactive_tools": True})
        guard_ops = [r[0] for r in stub.requests if r[1] == StubAstrBot.GUARD]
        self.assertEqual(guard_ops, ["GET", "PUT", "GET", "PUT"])

class RetiredQzoneTests(GuardCase):
    def test_old_console_route_cannot_read_or_enable_qzone(self):
        stub = self.use_stub_astrbot({"bot_qq": BOT, "master_qq": MASTER, "allow_qzone_cookies": True})
        path = "/api/console/guard/qzone"
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.put(path, json={"allow": True, "current_token": TOKEN}).status_code, 404)
        self.assertEqual(stub.requests, [])


if __name__ == "__main__":
    unittest.main()
