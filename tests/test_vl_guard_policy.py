# -*- coding: utf-8 -*-
"""vl_guard 判定规则（src/guard/plugin/policy.py）的单元测试。在宿主机上直接运行，不需要 Docker 和 AstrBot。

    python -m unittest discover -s tests -p "test_vl_guard_policy.py" -v

文件末尾还有守卫在不在的两处口径：docker/entrypoint.sh 的启动自检和插件的 guard_present()。

测试方法名和断言信息只用英文：unittest 会把它们写到终端，中文在非中文代码页下会乱码或报错。
"""
import ast
import asyncio
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "guard", "plugin"))

import policy  # noqa: E402  （路径在上一行才加进去）

BOT, MASTER, OTHER, GROUP = "10001", "20002", "30003", "987654"


def raw_private(sender=MASTER, bot=BOT, **extra):
    """AstrBot 收到的原始事件：一条好友私聊。"""
    event = {"post_type": "message", "message_type": "private", "sub_type": "friend",
             "self_id": int(bot), "user_id": int(sender), "message": "hello"}
    event.update(extra)
    return event


class _Tool:
    """最小的假工具：只有名字。"""

    def __init__(self, name):
        self.name = name


def _companion_tool(name):
    """冒充陪伴插件临时追加的工具：类名和所在模块都对得上。"""
    cls = type(policy.COMPANION_TOOL_CLASS, (), {"name": name})
    cls.__module__ = "data.plugins.astrbot_plugin_private_companion.astrbot_host.core_reply_tools"
    return cls()


class PruneToolTests(unittest.TestCase):
    def test_proactive_tools_are_pruned_by_default(self):
        for name in policy.PROACTIVE_TOOLS:
            with self.subTest(name=name):
                self.assertTrue(policy.should_prune_tool(name, False, False))

    def test_proactive_tools_pass_only_when_allowed(self):
        for name in policy.PROACTIVE_TOOLS:
            with self.subTest(name=name):
                self.assertFalse(policy.should_prune_tool(name, False, True))

    def test_named_relay_tools_are_pruned_even_when_allowed_and_from_any_origin(self):
        for name in sorted(policy.BLOCKED_COMPANION_TOOLS):
            with self.subTest(name=name):
                self.assertTrue(policy.should_prune_tool(name, False, False))
                self.assertTrue(policy.should_prune_tool(name, False, True))
                self.assertTrue(policy.should_prune_tool(name, True, True))

    def test_relay_tools_of_the_companion_are_pruned_by_pattern(self):
        # 名字没列进常量、但确实是陪伴插件的递话工具：按「它的工具 + 名字里带 relay」拦下
        for name in ("companion_v2_relay_draft", "companion_v2_CONVERSATION_RELAY", "relay_status_check"):
            with self.subTest(name=name):
                self.assertTrue(policy.should_prune_tool(name, True, True))
                self.assertFalse(policy.should_prune_tool(name, False, False))    # 别的插件的工具不误伤

    def test_ordinary_tools_are_kept(self):
        for name in ("memory_companion_recall", "send_message_to_user ", "futuretask", "send_message",
                     "relay", "", None, 123):
            with self.subTest(name=name):
                self.assertFalse(policy.should_prune_tool(name, False, True))

    def test_blocked_companion_tools_are_the_verified_names(self):
        # 后四个是镜像里打印出来的真实工具名；改动要有据可查
        self.assertTrue({
            "companion_v2_relay_message", "companion_v2_relay_message_many",
            "companion_v2_relay_send", "companion_v2_relay_send_many",
            "relay_prepare", "relay_send", "relay_multi_prepare", "relay_multi_send", "relay_cancel",
            "conversation_relay_prepare", "conversation_relay_send",
        } <= policy.BLOCKED_COMPANION_TOOLS)

    def test_companion_tool_is_recognized_by_class_and_module(self):
        self.assertTrue(policy.is_companion_tool(_companion_tool("companion_v2_memory")))
        # 同名类但不是陪伴插件的模块：不算
        other = type(policy.COMPANION_TOOL_CLASS, (), {"name": "x"})
        other.__module__ = "data.plugins.some_other_plugin.core_reply_tools"
        self.assertFalse(policy.is_companion_tool(other))
        self.assertFalse(policy.is_companion_tool(_Tool("companion_v2_relay_send")))


class InboundGateTests(unittest.TestCase):
    def reason(self, raw=raw_private(), **changes):
        args = dict(bound=True, is_friend_message=True, self_id=BOT, sender_id=MASTER, bot_qq=BOT,
                    master_qq=MASTER, raw=raw)
        args.update(changes)
        return policy.inbound_gate_reason(**args)

    def test_master_private_message_passes(self):
        self.assertIsNone(self.reason())
        self.assertIsNone(self.reason(raw_private(sender=int(MASTER), bot=int(BOT))))

    def test_master_passes_when_raw_event_is_missing(self):
        # 拿不到原始事件时只按前四条判，不因为缺字段误拦主号
        self.assertIsNone(self.reason(raw=None))
        self.assertIsNone(self.reason(raw="not a dict"))

    def test_the_qzone_flag_alone_is_not_a_pass(self):
        # allow_qzone_cookies 只管出站的 get_cookies。这一道入站门只认「已绑定 + 主号私聊」：
        # 就算绑定文件里带着这个开关，没绑定、或发送者不是主号，一样不放行
        for sender in (int(BOT), int(MASTER) - 1):
            with self.subTest(sender=sender):
                self.assertEqual(self.reason(bound=False, sender_id=sender), "未绑定主号")
                self.assertEqual(self.reason(sender_id=sender), "不是主号发来的")
        self.assertEqual(self.reason(bound=False, raw=None), "未绑定主号")

    def test_unbound_is_rejected(self):
        self.assertEqual(self.reason(bound=False), "未绑定主号")

    def test_non_friend_message_type_is_rejected(self):
        self.assertEqual(self.reason(is_friend_message=False), "不是好友私聊")

    def test_other_login_is_rejected(self):
        self.assertEqual(self.reason(self_id="10009"), "登录的不是绑定的小号")

    def test_other_sender_is_rejected(self):
        self.assertEqual(self.reason(sender_id=OTHER), "不是主号发来的")

    def test_group_id_on_the_message_object_is_rejected_without_raw_event(self):
        # 消息对象上带群号：不管有没有原始事件，一律不放行
        self.assertEqual(self.reason(group_id=GROUP), "消息对象带群号")
        self.assertEqual(self.reason(raw=None, group_id=" 987654 "), "消息对象带群号")

    def test_raw_event_with_group_id_is_rejected(self):
        for extra in ({"group_id": GROUP}, {"group_id": int(GROUP)}, {"group_id": " 987654 "}):
            with self.subTest(extra=extra):
                self.assertEqual(self.reason(raw_private(group_id=extra["group_id"])), "原始事件里带群号")

    def test_raw_event_of_the_wrong_kind_is_rejected(self):
        cases = ((raw_private(message_type="group"), "message_type"),
                 (raw_private(sub_type="group"), "sub_type"),
                 (raw_private(sub_type="other"), "sub_type"),
                 (raw_private(post_type="message_sent"), "post_type"),
                 (raw_private(post_type="request"), "post_type"),
                 (raw_private(post_type="meta_event"), "post_type"),
                 ({}, "post_type"))
        for raw, field in cases:
            with self.subTest(raw=raw):
                self.assertIn(field, self.reason(raw=raw))

    def test_private_notice_from_master_passes(self):
        # 戳一戳、撤回这类通知事件也走这条处理链，第一道防线放行它们，这里要等价
        poke = {"post_type": "notice", "notice_type": "notify", "sub_type": "poke",
                "self_id": int(BOT), "user_id": int(MASTER), "target_id": int(BOT)}
        recall = {"post_type": "notice", "notice_type": "friend_recall", "self_id": int(BOT), "user_id": int(MASTER)}
        for raw in (poke, recall):
            with self.subTest(raw=raw):
                self.assertIsNone(self.reason(raw=raw))

    def test_notice_with_group_id_or_from_someone_else_is_rejected(self):
        poke_in_group = {"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "group_id": int(GROUP),
                         "self_id": int(BOT), "user_id": int(MASTER), "target_id": int(BOT)}
        self.assertEqual(self.reason(raw=poke_in_group), "原始事件里带群号")
        self.assertEqual(self.reason(raw=poke_in_group, group_id=GROUP), "消息对象带群号")
        poke_from_other = dict(poke_in_group, group_id=0)
        self.assertEqual(self.reason(raw=poke_from_other, sender_id=OTHER), "不是主号发来的")

    def test_checks_are_equivalent_to_the_first_gate(self):
        # 第一道防线会放行的那一种，这里也放行；第一道防线会拦的，这里也拦。
        # AstrBot 的 self_id 和 sender_id 本来就是从原始事件里取的，所以这里也照着原始事件传。
        allowed = [raw_private()]
        rejected = [raw_private(sender=OTHER), raw_private(bot="10009"), raw_private(message_type="group"),
                    raw_private(group_id=GROUP), raw_private(sub_type="group"), raw_private(post_type="message_sent")]
        for raw in allowed:
            self.assertIsNone(self.reason(raw=raw, self_id=str(raw["self_id"]), sender_id=str(raw["user_id"])))
        for raw in rejected:
            with self.subTest(raw=raw):
                self.assertIsNotNone(self.reason(raw=raw, self_id=str(raw["self_id"]),
                                                 sender_id=str(raw.get("user_id"))))


# ====================================================================== 守卫在不在：两处自检是同一口径
# 第一道防线挂在 aiocqhttp 的三个地方。docker/entrypoint.sh 启动前查一遍，vl_guard 插件加载时
# （guard_present）也查一遍：少任何一处都算守卫不在了。这里对三处标记的全部 8 种组合各核对一遍，
# 两处结论必须相同。aiocqhttp 不在宿主机上，用一个只有这三个挂钩点的假包代替。
HOOKS = (("inbound", "CQHttp._handle_event"),
         ("ws-outbound", "api_impl.WebSocketReverseApi.call_action"),
         ("http-outbound", "api_impl.HttpApi.call_action"))
HOOK_NAMES = tuple(name for name, _ in HOOKS)
COMBINATIONS = tuple(absent for n in range(len(HOOKS) + 1) for absent in itertools.combinations(HOOK_NAMES, n))
ENTRYPOINT = os.path.join(ROOT, "docker", "entrypoint.sh")
PLUGIN_MAIN = os.path.join(ROOT, "src", "guard", "plugin", "main.py")
MARKER = "__vl_guard__"
# 假包里哪些挂钩点不带标记，由环境变量 VL_TEST_MISSING_MARKERS 点名（逗号分隔）
FAKE_PACKAGE = '''
import os

_missing = set(filter(None, os.environ.get("VL_TEST_MISSING_MARKERS", "").split(",")))


class CQHttp:
    async def _handle_event(self, payload):
        return None


if "inbound" not in _missing:
    CQHttp._handle_event.__vl_guard__ = True

from . import api_impl  # noqa: E402,F401
'''
FAKE_API_IMPL = '''
import os

_missing = set(filter(None, os.environ.get("VL_TEST_MISSING_MARKERS", "").split(",")))


class WebSocketReverseApi:
    async def call_action(self, action, **params):
        return None


class HttpApi:
    async def call_action(self, action, **params):
        return None


if "ws-outbound" not in _missing:
    WebSocketReverseApi.call_action.__vl_guard__ = True
if "http-outbound" not in _missing:
    HttpApi.call_action.__vl_guard__ = True
'''


def fake_aiocqhttp(missing):
    """进程内用的假 aiocqhttp：三个挂钩点各是一个协程函数，没被点名的带守卫标记。"""
    def hooked(hook):
        async def call(*args, **kwargs):
            return None
        if hook not in missing:
            setattr(call, MARKER, True)
        return call

    classes = {name: type(name, (), {}) for name in ("CQHttp", "WebSocketReverseApi", "HttpApi")}
    for hook, attribute in HOOKS:
        owner, name = attribute.split(".")[-2], attribute.split(".")[-1]
        setattr(classes[owner], name, hooked(hook))
    api_impl = types.ModuleType("aiocqhttp.api_impl")
    api_impl.WebSocketReverseApi = classes["WebSocketReverseApi"]
    api_impl.HttpApi = classes["HttpApi"]
    module = types.ModuleType("aiocqhttp")
    module.CQHttp = classes["CQHttp"]
    module.api_impl = api_impl
    return module


def guard_present_of(missing):
    """插件自己的 guard_present()：从 src/guard/plugin/main.py 里原样取出来，对着假 aiocqhttp 运行。
    插件本体一导入就要 astrbot，宿主机上没有，所以不走导入，只编译这一个函数。"""
    with open(PLUGIN_MAIN, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    function = next((node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "guard_present"),
                    None)
    if function is None:
        raise AssertionError("guard_present() was not found in " + PLUGIN_MAIN)
    namespace = {"aiocqhttp": fake_aiocqhttp(missing)}
    exec(compile(ast.Module(body=[function], type_ignores=[]), PLUGIN_MAIN, "exec"), namespace)
    return namespace["guard_present"]()


def entrypoint_check_code():
    """入口脚本里启动自检那一行交给 python 的代码，原样取出来。"""
    with open(ENTRYPOINT, encoding="utf-8") as f:
        match = re.search(r'^if ! python -c "(.*)" 2>/dev/null; then$', f.read(), re.M)
    if match is None:
        raise AssertionError("the self-check line was not found in " + ENTRYPOINT)
    return match.group(1)


class GuardPresenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fake_root = tmp.name
        package = os.path.join(tmp.name, "aiocqhttp")
        os.mkdir(package)
        for name, source in (("__init__.py", FAKE_PACKAGE), ("api_impl.py", FAKE_API_IMPL)):
            with open(os.path.join(package, name), "w", encoding="utf-8") as f:
                f.write(source)

    def env(self, missing):
        return dict(os.environ, PYTHONPATH=self.fake_root, PYTHONDONTWRITEBYTECODE="1",
                    VL_TEST_MISSING_MARKERS=",".join(missing))

    def entrypoint_check_passes(self, missing):
        r = subprocess.run([sys.executable, "-c", entrypoint_check_code()], env=self.env(missing),
                           capture_output=True, text=True)
        self.assertIn(r.returncode, (0, 1), r.stderr[-400:])
        return r.returncode == 0

    def run_entrypoint_script(self, missing):
        """Run an isolated copy with an empty restore path and synthetic startup/sync checks."""
        from pathlib import Path
        root = Path(self.fake_root)
        check = root / "check.py"
        check.write_text("# synthetic successful check\n", encoding="utf-8")
        script = Path(ENTRYPOINT).read_text(encoding="utf-8")
        for container_path, local in (("/vl/restore-status/.vl-restore-in-progress", root / "pending"),
                                      ("/opt/vl/startup_policy.py", check), ("/opt/vl/sync_plugins.py", check),
                                      ("/AstrBot/data", root)):
            if container_path not in script:
                self.fail(f"Entrypoint contract changed: {container_path}")
            literal = local.as_posix().replace("'", "'\"'\"'")
            script = script.replace(container_path, f"'{literal}'")
        path = root / "entrypoint.sh"
        path.write_text(script, encoding="utf-8", newline="\n")
        r = subprocess.run(["sh", str(path), sys.executable, "-c", "import aiocqhttp; print('started-with-guard')"],
                           cwd=root, env=self.env(missing), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        return r.returncode, r.stdout + r.stderr

    def setUp_sh(self):
        if shutil.which("sh") is None:
            self.skipTest("sh is not on PATH: Git Bash or a POSIX shell is needed for this case")

    def test_plugin_guard_present_needs_all_three_markers(self):
        for absent in COMBINATIONS:
            with self.subTest(absent=absent):
                self.assertEqual(guard_present_of(absent), not absent)

    def test_entrypoint_check_needs_all_three_markers(self):
        for absent in COMBINATIONS:
            with self.subTest(absent=absent):
                self.assertEqual(self.entrypoint_check_passes(absent), not absent)

    def test_losing_only_the_http_outbound_marker_is_detected_by_both_checks(self):
        # HTTP 那条出站的路以前不在启动自检里：只少它一个，两处都必须判定守卫不在了
        self.assertFalse(guard_present_of(("http-outbound",)))
        self.assertFalse(self.entrypoint_check_passes(("http-outbound",)))

    def test_both_checks_agree_on_every_combination(self):
        for absent in COMBINATIONS:
            with self.subTest(absent=absent):
                self.assertEqual(guard_present_of(absent), self.entrypoint_check_passes(absent))

    def test_whole_entrypoint_script_refuses_to_start_when_any_marker_is_missing(self):
        self.setUp_sh()
        for absent in COMBINATIONS[1:]:
            with self.subTest(absent=absent):
                code, out = self.run_entrypoint_script(absent)
                self.assertEqual(code, 1, out[-400:])
                self.assertIn("QQ 安全守卫不在了", out)
                self.assertIn("保留镜像和插件卷", out)
                self.assertNotIn("started-with-guard", out)

    def test_whole_entrypoint_script_starts_when_the_guard_is_in_place(self):
        self.setUp_sh()
        code, out = self.run_entrypoint_script(())
        self.assertEqual(code, 0, out[-400:])
        self.assertIn("started-with-guard", out)
        self.assertNotIn("守卫不在了", out)


# ====================================================================== 插件停用时的收尾：terminate()
# 和上面一样不走导入（插件本体一导入就要 astrbot）：只把 terminate 和它要停的后台循环原样取出来，
# 装进一个最小的类里跑。守卫本身的判定（second_gate / prune_tools / guard_present）这里一概不碰。
def plugin_with_terminate():
    """返回 (只带 terminate 与 _status_loop 的最小类, 它写出的告警列表)。"""
    with open(PLUGIN_MAIN, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "VlGuardPlugin")
    wanted = {"terminate", "_status_loop"}
    body = [node for node in cls.body if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    if {node.name for node in body} != wanted:
        raise AssertionError("terminate / _status_loop were not found in " + PLUGIN_MAIN)
    mini = ast.ClassDef(name="MiniGuardPlugin", bases=[], keywords=[], body=body, decorator_list=[])
    warnings = []
    logger = types.SimpleNamespace(warning=warnings.append, info=lambda *a: None, error=lambda *a: None)
    namespace = {"asyncio": asyncio, "STATUS_INTERVAL_SECONDS": 60, "logger": logger}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[mini], type_ignores=[])), PLUGIN_MAIN, "exec"), namespace)
    return namespace["MiniGuardPlugin"], warnings


class TerminateTests(unittest.TestCase):
    def running_plugin(self):
        plugin, warnings = plugin_with_terminate()
        instance = plugin()
        instance._pruned_log = set()
        instance._status_task = asyncio.create_task(instance._status_loop(), name="vl_guard_status")
        return instance, instance._status_task, warnings

    def test_terminate_stops_the_status_loop_and_waits_until_it_has_actually_stopped(self):
        # 只 cancel 不等的话，terminate 返回的那一刻任务其实还挂在事件循环里；插件重载时会留下
        # 「任务已销毁但没跑完」的告警。
        async def scenario():
            instance, task, warnings = self.running_plugin()
            await asyncio.sleep(0)                     # 循环已经起步，正睡在 asyncio.sleep 上
            self.assertFalse(task.done())
            await instance.terminate()
            self.assertTrue(task.cancelled())          # 返回的时候它已经真的结束了
            self.assertIsNone(instance._status_task)
            self.assertEqual(warnings, [])

        asyncio.run(scenario())

    def test_terminate_clears_the_log_of_tools_already_reported(self):
        async def scenario():
            instance, _, _ = self.running_plugin()
            instance._pruned_log = {("future_task",)}
            await instance.terminate()
            self.assertEqual(instance._pruned_log, set())     # 重载之后第一次裁工具要重新记一条日志

        asyncio.run(scenario())

    def test_terminate_is_harmless_before_initialize_and_when_repeated(self):
        async def scenario():
            plugin, warnings = plugin_with_terminate()
            instance = plugin()
            instance._pruned_log = set()
            instance._status_task = None
            await instance.terminate()                  # 从没启动过后台任务
            instance, task, _ = self.running_plugin()
            await instance.terminate()
            await instance.terminate()                  # 重复调用
            self.assertTrue(task.cancelled())
            self.assertIsNone(instance._status_task)
            self.assertEqual(warnings, [])

        asyncio.run(scenario())

    def test_cancelling_the_terminator_itself_is_passed_on(self):
        # 停机时上层可能带超时等 terminate()。超时触发的取消不能被当成「后台任务已取消」吞掉。
        async def scenario():
            instance, task, _ = self.running_plugin()
            waiter = asyncio.create_task(instance.terminate())
            await asyncio.sleep(0)
            waiter.cancel()
            try:
                await waiter
            except asyncio.CancelledError:
                return "re-raised"
            return "swallowed"

        self.assertEqual(asyncio.run(scenario()), "re-raised")


class QuietHoursTests(unittest.TestCase):
    def test_cross_midnight_and_daytime_windows(self):
        import datetime
        night = datetime.datetime(2026, 1, 1, 23, 30)
        morning = datetime.datetime(2026, 1, 2, 7, 30)
        noon = datetime.datetime(2026, 1, 2, 12, 0)
        self.assertTrue(policy.in_quiet_hours("23:00-08:00", night))
        self.assertTrue(policy.in_quiet_hours("23:00-08:00", morning))
        self.assertFalse(policy.in_quiet_hours("23:00-08:00", noon))
        self.assertTrue(policy.in_quiet_hours("09:00-18:00", noon))
        self.assertFalse(policy.in_quiet_hours("", noon))

    def test_invalid_spec_is_ignored(self):
        import datetime
        self.assertFalse(policy.in_quiet_hours("not-a-time", datetime.datetime.now()))


if __name__ == "__main__":
    unittest.main()
