# -*- coding: utf-8 -*-
"""QQ 收发守卫的单元测试。在宿主机上直接运行，不需要 Docker，也不需要 AstrBot 或 aiocqhttp。

    python -m unittest discover -s tests -p "test_qq_boundary.py" -v

被测的是 src/guard/vl_qq_guard.py 里的纯函数，以及它对两个挂钩点的包装。aiocqhttp 不在宿主机上，
所以用两个最小的假类代替：它们只需要有被包装的那两个方法。

测试方法名和断言信息只用英文：unittest 会把它们写到终端，中文在非中文代码页下会乱码或报错。
"""
import asyncio
import importlib
import inspect
import json
import logging
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "guard"))

import vl_qq_guard  # noqa: E402  （路径在上一行才加进去）

BOT, MASTER, OTHER = "10001", "20002", "30003"
ORIGINAL_ENV = os.environ.get("VL_GUARD_BINDING")


def tearDownModule():
    # 把环境变量和模块恢复成测试前的样子，免得影响别的测试文件
    if ORIGINAL_ENV is None:
        os.environ.pop("VL_GUARD_BINDING", None)
    else:
        os.environ["VL_GUARD_BINDING"] = ORIGINAL_ENV
    importlib.reload(vl_qq_guard)


def private_msg(sender=MASTER, bot=BOT, **extra):
    """一条好友私聊。OneBot 发来的 QQ 号是整数，这里保持一致。"""
    payload = {"post_type": "message", "message_type": "private", "sub_type": "friend",
               "self_id": int(bot), "user_id": int(sender), "message": "hello"}
    payload.update(extra)
    return payload


def group_msg(sender=MASTER, bot=BOT, group=987654):
    return {"post_type": "message", "message_type": "group", "sub_type": "normal",
            "self_id": int(bot), "user_id": int(sender), "group_id": group, "message": "hello"}


class GuardCase(unittest.TestCase):
    """每个用例有自己的临时目录，并重新加载一份守卫模块，互不影响。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "vl_guard_config.json")
        self._tick = 1_700_000_000
        self.guard = self._reload()

    def _reload(self):
        os.environ["VL_GUARD_BINDING"] = self.path
        return importlib.reload(vl_qq_guard)

    def write(self, text, mtime=None):
        """写绑定文件，并把 mtime 设成一个我们指定的值：这样「文件变了」是完全可控的。"""
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)
        self._tick += 10
        stamp = self._tick if mtime is None else mtime
        os.utime(self.path, (stamp, stamp))

    def bind(self, bot=BOT, master=MASTER, mtime=None):
        self.write(json.dumps({"bot_qq": bot, "master_qq": master}), mtime)
        return self.guard

    def bound(self, **kwargs):
        """写入绑定并返回读出来的结果。既当语句用（先绑定），也当表达式用（看读出来是什么）。"""
        self.bind(**kwargs)
        return self.guard.load_binding()


class LoadBindingTests(GuardCase):
    def test_file_missing_means_unbound(self):
        # 绑定文件不存在 → 未绑定
        self.assertEqual(self.guard.load_binding(), {})

    def test_broken_json_means_unbound(self):
        # JSON 坏了 → 未绑定
        self.write("{not json")
        self.assertEqual(self.guard.load_binding(), {})

    def test_non_object_json_means_unbound(self):
        # 是合法 JSON 但不是对象 → 未绑定
        self.write('["10001", "20002"]')
        self.assertEqual(self.guard.load_binding(), {})

    def test_only_bot_filled_means_unbound(self):
        # 只填了小号
        self.write(json.dumps({"bot_qq": BOT, "master_qq": ""}))
        self.assertEqual(self.guard.load_binding(), {})

    def test_only_master_filled_means_unbound(self):
        # 只填了主号
        self.write(json.dumps({"bot_qq": "", "master_qq": MASTER}))
        self.assertEqual(self.guard.load_binding(), {})

    def test_missing_keys_mean_unbound(self):
        self.write(json.dumps({"defaults_version": "1"}))
        self.assertEqual(self.guard.load_binding(), {})

    def test_same_account_means_unbound(self):
        # 两个号相同 → 未绑定
        self.assertEqual(self.bound(bot=BOT, master=BOT), {})

    def test_non_digit_account_means_unbound(self):
        # 号码里有字母、符号或空格
        for bad in ("2000a", "2000 2", "200-02", "２０００２"):
            with self.subTest(bad=bad):
                self.assertEqual(self.bound(master=bad), {})

    def test_wrong_length_account_means_unbound(self):
        # 短于 5 位或多于 11 位
        for bad in ("2000", "123456789012"):
            with self.subTest(bad=bad):
                self.assertEqual(self.bound(master=bad), {})
        for bad in ("1000", "123456789012"):
            with self.subTest(bad=bad):
                self.assertEqual(self.bound(bot=bad), {})

    def test_valid_binding_is_loaded(self):
        self.assertEqual(self.bound(), {"bot_qq": BOT, "master_qq": MASTER})

    def test_numeric_json_values_and_spaces_are_normalized(self):
        # 配置里可能把 QQ 号存成数字，或者带首尾空格
        self.write(json.dumps({"bot_qq": 10001, "master_qq": " 20002 "}))
        self.assertEqual(self.guard.load_binding(), {"bot_qq": BOT, "master_qq": MASTER})

    def test_legacy_qzone_switch_is_ignored(self):
        self.write(json.dumps({"bot_qq": BOT, "master_qq": MASTER, "allow_qzone_cookies": True}))
        self.assertEqual(self.guard.load_binding(), {"bot_qq": BOT, "master_qq": MASTER})

    def test_returned_dict_is_a_copy(self):
        # 调用方改了返回值，不能影响下一次读取
        self.bind()
        g = self.guard
        first = g.load_binding()
        first["master_qq"] = "99999"
        self.assertEqual(g.load_binding()["master_qq"], MASTER)

    def test_change_takes_effect_without_restart_when_mtime_changes(self):
        # 改了绑定文件，不重新加载模块：新值立即生效。两次写入内容长度相同，只有 mtime 变了。
        self.bound()
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        self.bind(bot=BOT, master="20009")
        self.assertEqual(self.guard.load_binding()["master_qq"], "20009")

    def test_change_takes_effect_even_if_mtime_does_not_change(self):
        # 同一个 mtime、内容长度不同：靠大小发现变化
        stamp = 1_700_000_500
        self.bound(mtime=stamp)
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        self.write(json.dumps({"bot_qq": BOT, "master_qq": "2000299"}), mtime=stamp)
        self.assertEqual(self.guard.load_binding()["master_qq"], "2000299")

    def test_unchanged_file_is_read_only_once(self):
        # 文件没变就不重读：数一下真正打开文件的次数
        self.bind()
        reads = []
        original = self.guard._read_binding

        def counting_read():
            reads.append(1)
            return original()

        self.guard._read_binding = counting_read
        for _ in range(5):
            self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        self.assertEqual(len(reads), 1)

    def test_cache_expires_even_when_file_state_looks_unchanged(self):
        # 实测过的情况（Docker Desktop 的目录挂载 + AstrBot 自己的保存方式）：两次保存落在同一个时钟
        # 刻度里、内容长度相同，mtime、大小、inode 全都不变。只看文件状态会一直用旧绑定，
        # 所以缓存有一个时间上限。
        stamp = 1_700_000_500
        clock = [1000.0]
        self.guard._clock = lambda: clock[0]
        self.bound(mtime=stamp)
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        # 主号换成了另一个位数相同的号，文件的 mtime 和大小都没变
        self.write(json.dumps({"bot_qq": BOT, "master_qq": "20009"}), mtime=stamp)
        st = os.stat(self.path)
        self.assertEqual((st.st_mtime, st.st_size), (stamp, len(json.dumps({"bot_qq": BOT, "master_qq": "20009"}))))
        # 还在有效期内：沿用缓存里的旧值
        clock[0] += 1.0
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        # 过了有效期：重读，拿到新值
        clock[0] += self.guard._CACHE_TTL_SECONDS
        self.assertEqual(self.guard.load_binding()["master_qq"], "20009")

    def test_fresh_read_sees_the_new_value_while_the_file_state_and_ttl_say_unchanged(self):
        # vl_guard 写状态文件时用 fresh=True：mtime、大小、inode 都没变，缓存也还在有效期内，
        # 照样立刻读到文件里现在的值
        stamp = 1_700_000_500
        clock = [1000.0]
        self.guard._clock = lambda: clock[0]
        self.bound(mtime=stamp)
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        first = os.stat(self.path)
        first_state = (first.st_mtime_ns, first.st_size, first.st_ino)
        # 主号换成了另一个位数相同的号
        self.write(json.dumps({"bot_qq": BOT, "master_qq": "20009"}), mtime=stamp)
        second = os.stat(self.path)
        self.assertEqual((second.st_mtime_ns, second.st_size, second.st_ino), first_state)
        clock[0] += 1.0                                        # 离缓存写入只过了 1 秒，不到 2 秒
        self.assertLess(clock[0] - 1000.0, self.guard._CACHE_TTL_SECONDS)
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER, "without fresh the cached value is kept")
        self.assertEqual(self.guard.load_binding(fresh=True)["master_qq"], "20009")

    def test_fresh_read_refreshes_the_cache_for_ordinary_calls(self):
        stamp = 1_700_000_500
        clock = [1000.0]
        self.guard._clock = lambda: clock[0]
        self.bound(mtime=stamp)
        self.guard.load_binding()
        self.write(json.dumps({"bot_qq": BOT, "master_qq": "20009"}), mtime=stamp)
        self.assertEqual(self.guard.load_binding(fresh=True)["master_qq"], "20009")
        # 缓存已经换成新值：之后不带 fresh 的读取不会再退回旧绑定
        clock[0] += 1.0
        self.assertEqual(self.guard.load_binding()["master_qq"], "20009")

    def test_fresh_is_off_by_default(self):
        # 不传参数就是原来的行为：文件没变、缓存没过期就不重读
        clock = [1000.0]
        self.guard._clock = lambda: clock[0]
        self.bind()
        reads = []
        original = self.guard._read_binding
        self.guard._read_binding = lambda: (reads.append(1), original())[1]
        self.guard.load_binding()
        self.assertEqual(len(reads), 1)
        for _ in range(3):                                     # 文件没变、没过期：不重读
            self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)
        self.assertEqual(len(reads), 1)
        self.assertEqual(self.guard.load_binding(fresh=True)["master_qq"], MASTER)
        self.assertEqual(len(reads), 2)

    def test_fresh_read_of_a_missing_or_broken_file_reports_unbound(self):
        self.bound()
        self.assertTrue(self.guard.load_binding())
        os.remove(self.path)
        self.assertEqual(self.guard.load_binding(fresh=True), {})
        self.bind()
        self.assertTrue(self.guard.load_binding())
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(self.guard.load_binding(fresh=True), {})
        self.assertEqual(self.guard.load_binding(), {})

    def test_expired_cache_is_reread_at_most_once_per_ttl(self):
        # 有效期到了才重读，所以重读的频率有上限
        self.bind()
        reads = []
        original = self.guard._read_binding
        clock = [1000.0]
        self.guard._clock = lambda: clock[0]
        self.guard._read_binding = lambda: (reads.append(1), original())[1]
        for _ in range(5):
            self.guard.load_binding()
        self.assertEqual(len(reads), 1)
        clock[0] += self.guard._CACHE_TTL_SECONDS + 0.5
        for _ in range(3):
            self.guard.load_binding()
        self.assertEqual(len(reads), 2)

    def test_deleting_file_means_unbound_immediately(self):
        self.bind()
        g = self.guard
        self.assertTrue(g.load_binding())
        os.remove(self.path)
        self.assertEqual(g.load_binding(), {})
        self.assertFalse(g.inbound_allowed(g.load_binding(), private_msg())[0])

    def test_invalid_file_logs_one_warning_per_change(self):
        # 绑定文件无效时记一条告警，方便排查「她为什么不回话」；同一个文件只记一条，不刷屏——
        # 缓存到期后重读同一个无效文件，也不再记
        clock = [1000.0]
        self.guard._clock = lambda: clock[0]
        self.write(json.dumps({"bot_qq": BOT, "master_qq": ""}))
        with self.assertLogs("astrbot", level="WARNING") as captured:
            for _ in range(3):
                self.guard.load_binding()
            clock[0] += self.guard._CACHE_TTL_SECONDS + 1
            for _ in range(3):
                self.guard.load_binding()
        self.assertEqual(len(captured.records), 1)
        self.bind()
        self.assertEqual(self.guard.load_binding()["master_qq"], MASTER)

    def test_missing_file_is_not_logged_as_error(self):
        # 还没绑定是正常状态，不应该刷告警
        with self.assertNoLogs("astrbot", level="WARNING"):
            self.guard.load_binding()


class InboundTests(GuardCase):
    def allowed(self, payload):
        return self.guard.inbound_allowed(self.guard.load_binding(), payload)

    def test_meta_events_pass_even_when_unbound(self):
        # 心跳、生命周期：拦掉会让连接状态出问题
        for payload in ({"post_type": "meta_event", "meta_event_type": "lifecycle", "sub_type": "connect",
                         "self_id": 10001},
                        {"post_type": "meta_event", "meta_event_type": "heartbeat", "self_id": 10001, "status": {}}):
            with self.subTest(payload=payload):
                self.assertEqual(self.allowed(payload)[0], True)
        # 登录的不是绑定的小号时，元事件也照样放行
        self.assertEqual(self.allowed({"post_type": "meta_event", "meta_event_type": "heartbeat",
                                       "self_id": 555555})[0], True)

    def test_unbound_rejects_everything_except_meta_events(self):
        # 未绑定时，连主号的私聊也不放行
        for payload in (private_msg(), group_msg(),
                        {"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "self_id": 10001,
                         "user_id": 20002},
                        {"post_type": "request", "request_type": "friend", "self_id": 10001, "user_id": 30003}):
            with self.subTest(payload=payload):
                self.assertEqual(self.allowed(payload)[0], False)

    def test_other_self_id_is_rejected(self):
        # 登录的不是绑定的小号
        self.bound()
        ok, reason = self.allowed(private_msg(bot=OTHER))
        self.assertFalse(ok)
        self.assertIn("小号", reason)

    def test_master_private_message_is_allowed(self):
        self.bound()
        ok, reason = self.allowed(private_msg())
        self.assertTrue(ok)
        self.assertIn("主号", reason)

    def test_self_id_as_string_is_accepted(self):
        self.bound()
        self.assertEqual(self.allowed(private_msg(self_id=" 10001 ", user_id="20002"))[0], True)

    def test_other_friend_private_message_is_rejected(self):
        # 别的好友私聊
        self.bound()
        ok, reason = self.allowed(private_msg(sender=OTHER))
        self.assertFalse(ok)
        self.assertIn("主号", reason)

    def test_group_message_is_rejected(self):
        # 主号在群里发消息
        self.bound()
        for sender in (MASTER, OTHER):
            with self.subTest(sender=sender):
                ok, reason = self.allowed(group_msg(sender=sender))
                self.assertFalse(ok)
                self.assertIn("私聊", reason)

    def test_group_temp_session_is_rejected(self):
        # 群临时会话：消息类型是 private，但 sub_type 是 group，并且带群号
        self.bound()
        payload = private_msg(sub_type="group", group_id=987654)
        self.assertFalse(self.allowed(payload)[0])

    def test_private_message_with_group_id_is_rejected(self):
        # 即使 sub_type 是 friend，只要带群号也拒绝
        self.bound()
        payload = private_msg(group_id=987654)
        self.assertFalse(self.allowed(payload)[0])
        self.assertIn("群", self.allowed(payload)[1])

    def test_non_friend_sub_type_is_rejected(self):
        # 不是好友发来的私聊
        self.bound()
        for sub_type in ("group", "other", ""):
            with self.subTest(sub_type=sub_type):
                self.assertFalse(self.allowed(private_msg(sub_type=sub_type))[0])

    def test_message_sent_is_rejected(self):
        # 小号自己在别的设备上发出的消息
        self.bound()
        self.assertFalse(self.allowed(private_msg(sender=BOT, post_type="message_sent"))[0])

    def test_requests_are_rejected(self):
        # 加好友、加群请求
        self.bound()
        for payload in ({"post_type": "request", "request_type": "friend", "self_id": 10001, "user_id": 30003,
                         "comment": "hi"},
                        {"post_type": "request", "request_type": "group", "sub_type": "add", "self_id": 10001,
                         "user_id": MASTER, "group_id": 987654}):
            with self.subTest(payload=payload):
                ok, reason = self.allowed(payload)
                self.assertFalse(ok)
                self.assertIn("请求", reason)

    def test_master_private_notice_is_allowed(self):
        # 主号戳一戳、主号撤回
        self.bound()
        for payload in ({"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "self_id": 10001,
                         "user_id": 20002, "target_id": 10001},
                        {"post_type": "notice", "notice_type": "friend_recall", "self_id": 10001,
                         "user_id": 20002, "message_id": 1}):
            with self.subTest(payload=payload):
                self.assertTrue(self.allowed(payload)[0])

    def test_notices_from_others_or_in_groups_are_rejected(self):
        self.bound()
        for payload in ({"post_type": "notice", "notice_type": "notify", "sub_type": "poke", "self_id": 10001,
                         "user_id": 30003, "target_id": 10001},
                        {"post_type": "notice", "notice_type": "group_increase", "sub_type": "approve",
                         "self_id": 10001, "user_id": 20002, "group_id": 987654}):
            with self.subTest(payload=payload):
                self.assertFalse(self.allowed(payload)[0])

    def test_unknown_post_type_is_rejected(self):
        self.bound()
        for payload in (private_msg(post_type="whatever"), {"self_id": 10001, "user_id": 20002}):
            with self.subTest(payload=payload):
                self.assertFalse(self.allowed(payload)[0])

    def test_non_dict_payload_is_rejected(self):
        self.bound()
        for payload in (None, "text", 123, [{"post_type": "message"}]):
            with self.subTest(payload=payload):
                self.assertFalse(self.allowed(payload)[0])


class OutboundTests(GuardCase):
    def setUp(self):
        super().setUp()
        self.bound()
        self.b = self.guard.load_binding()

    def allowed(self, action, params=None, connected=(BOT,)):
        return self.guard.outbound_allowed(self.b, action, params or {}, set(connected))

    def test_private_actions_to_master_are_allowed(self):
        # 任务书出站表里的动作，加上动作清点后放行的两个
        cases = [("send_private_msg", {"user_id": MASTER, "message": "hi"}),
                 ("send_private_forward_msg", {"user_id": MASTER, "messages": []}),
                 ("upload_private_file", {"user_id": MASTER, "file": "a.txt", "name": "a.txt"}),
                 ("friend_poke", {"user_id": MASTER}),
                 ("set_input_status", {"user_id": MASTER, "event_type": 1}),
                 ("send_msg", {"user_id": MASTER, "message_type": "private", "message": "hi"}),
                 ("send_msg", {"user_id": MASTER, "message": "hi"})]
        for action, params in cases:
            with self.subTest(action=action, params=params):
                self.assertTrue(self.allowed(action, params)[0])

    def test_private_actions_to_others_are_rejected(self):
        # 发给非主号
        cases = [("send_private_msg", {"user_id": OTHER, "message": "hi"}),
                 ("send_private_forward_msg", {"user_id": OTHER}),
                 ("upload_private_file", {"user_id": OTHER, "file": "a.txt"}),
                 ("friend_poke", {"user_id": OTHER}),
                 ("set_input_status", {"user_id": OTHER, "event_type": 1}),
                 ("send_msg", {"user_id": OTHER, "message_type": "private"}),
                 ("send_private_msg", {"message": "no recipient"})]
        for action, params in cases:
            with self.subTest(action=action, params=params):
                self.assertFalse(self.allowed(action, params)[0])

    def test_group_id_in_params_is_rejected(self):
        # 群临时会话：发给主号但带群号
        cases = [("send_private_msg", {"user_id": MASTER, "group_id": 987654, "message": "hi"}),
                 ("send_msg", {"user_id": MASTER, "message_type": "private", "group_id": 987654}),
                 ("friend_poke", {"user_id": MASTER, "group_id": 987654})]
        for action, params in cases:
            with self.subTest(action=action):
                self.assertFalse(self.allowed(action, params)[0])

    def test_send_msg_with_other_message_type_is_rejected(self):
        for message_type in ("group", "discuss", "guild"):
            with self.subTest(message_type=message_type):
                self.assertFalse(self.allowed("send_msg", {"user_id": MASTER, "message_type": message_type})[0])

    def test_group_send_actions_are_rejected(self):
        # 群消息、群合并转发、群戳一戳，即使是主号在群里也不行
        cases = [("send_group_msg", {"group_id": 987654, "message": "hi"}),
                 ("send_group_forward_msg", {"group_id": 987654}),
                 ("group_poke", {"group_id": 987654, "user_id": MASTER}),
                 ("upload_group_file", {"group_id": 987654, "file": "a.txt"})]
        for action, params in cases:
            with self.subTest(action=action):
                self.assertFalse(self.allowed(action, params)[0])

    def test_credential_actions_are_rejected(self):
        # 所有凭据动作一律拒绝，不再给 QQ 空间留例外。
        for action in ("get_credentials", "get_csrf_token", "get_clientkey", "get_rkey",
                       "get_rkey_server", "get_cookie_list", "get_api_key"):
            with self.subTest(action=action):
                ok, reason = self.allowed(action, {})
                self.assertFalse(ok)
                self.assertIn("凭据", reason)
        ok, reason = self.allowed("get_cookies", {"domain": "user.qzone.qq.com"})
        self.assertFalse(ok)
        self.assertIn("凭据", reason)

    def test_read_only_actions_are_allowed(self):
        # 只读白名单里的每一个（处理主号私聊要用到的那些都在里面）
        for action in ("get_login_info", "get_msg", "get_friend_list", "get_version_info", "get_status",
                       "get_forward_msg", "get_image", "get_file", "get_private_file_url", "get_stranger_info"):
            with self.subTest(action=action):
                self.assertTrue(self.allowed(action, {})[0])

    def test_read_only_allowlist_is_exactly_these_actions(self):
        # 白名单逐个点名。增减都要连着这行一起改，让它留痕
        self.assertEqual(self.guard._READ_ONLY_ALLOWED, frozenset({
            "get_login_info", "get_version_info", "get_status", "get_msg", "get_forward_msg", "get_image",
            "get_file", "get_private_file_url", "get_stranger_info", "get_friend_list"}))

    def test_group_and_unlisted_get_actions_are_rejected(self):
        # 不再按 get_ 前缀整体放行：带群号的一律拒绝，没点名的一律拒绝（包括上游以后新加的）
        for action in ("get_group_msg_history", "get_group_list", "get_group_member_list", "get_qun_album_list",
                       "get_unknown_future_action", "get_group_info", "get_group_member_info", "get_group_file_url",
                       "get_essence_msg_list", "get_cookies", "get"):
            with self.subTest(action=action):
                ok, reason = self.allowed(action, {"user_id": MASTER})
                self.assertFalse(ok)
                self.assertNotEqual(reason, "只读查询", reason)

    def test_group_history_under_a_friend_history_name_is_rejected(self):
        # 读聊天记录：带群号就拒绝，哪怕 user_id 是主号
        ok, reason = self.allowed("get_friend_msg_history", {"user_id": MASTER, "group_id": 987654})
        self.assertFalse(ok)
        self.assertEqual(reason, "只能读取主号的私聊记录")

    def test_friend_history_of_other_people_is_rejected(self):
        for params in ({"user_id": OTHER}, {"user_id": OTHER, "group_id": 987654}, {}):
            with self.subTest(params=params):
                ok, reason = self.allowed("get_friend_msg_history", params)
                self.assertFalse(ok)
                self.assertEqual(reason, "只能读取主号的私聊记录")

    def test_friend_history_of_master_is_allowed(self):
        self.assertEqual(self.allowed("get_friend_msg_history", {"user_id": MASTER}), (True, "读取主号的私聊记录"))
        self.assertTrue(self.allowed("get_friend_msg_history", {"user_id": int(MASTER), "message_seq": 0})[0])

    def test_actions_outside_whitelist_are_rejected(self):
        # 默认拒绝：改资料、好友关系、群设置，以及空动作
        for action in ("set_diy_online_status", "set_qq_profile", "delete_friend",
                       "set_friend_add_request", "set_group_ban", "set_group_leave",
                       "set_restart", "bot_exit", ".handle_quick_operation_async",
                       "handle_quick_operation", "can_send_image", "Send_Poke", "", None, 123):
            with self.subTest(action=action):
                self.assertFalse(self.allowed(action, {"user_id": MASTER})[0])

    def test_online_status_with_only_known_numeric_params_is_allowed(self):
        # set_online_status 放行。陪伴插件就是这样调的（presence.py:67）
        for params in ({"status": 10, "ext_status": 0, "battery_status": 0},
                       {"status": 30, "ext_status": 0, "battery_status": 0, "self_id": BOT},
                       {"status": "10", "ext_status": "0", "battery_status": "100"},
                       {}):
            with self.subTest(params=params):
                self.assertTrue(self.allowed("set_online_status", params)[0])

    def test_online_status_with_an_unknown_param_is_rejected(self):
        # 只放行三个状态参数。多带任何一个别的参数都拒绝，哪怕它的值是数字
        for extra in ({"wording": "在线"}, {"nickname": "x"}, {"text": 1}, {"face_id": 21, "wording": "hi"}):
            with self.subTest(extra=extra):
                params = {"status": 10, "ext_status": 0, "battery_status": 0}
                params.update(extra)
                ok, reason = self.allowed("set_online_status", params)
                self.assertFalse(ok)
                self.assertIn("在线状态只接受", reason)

    def test_online_status_values_must_be_numbers(self):
        # 这三个字段在协议端会被当数字用；不是数字的一律不放过去
        for params in ({"status": "在线"}, {"status": "10a"}, {"status": True}, {"status": None}):
            with self.subTest(params=params):
                self.assertFalse(self.allowed("set_online_status", params)[0])

    def test_online_status_name_variants_are_normalized(self):
        self.assertTrue(self.allowed("  Set_Online_Status ", {"status": 10})[0])
        self.assertTrue(self.allowed("SET_ONLINE_STATUS", {"status": 10})[0])

    def test_diy_online_status_is_rejected_including_name_variants(self):
        # 自定义状态里的文字所有好友都看得到。换成大小写或加空格也照样拒绝
        for action, params in (("set_diy_online_status", {"face_id": 21, "face_type": 1, "wording": "在线"}),
                               ("  Set_Diy_Online_Status ", {"wording": "在线"}),
                               ("SET_DIY_ONLINE_STATUS", {}),
                               ("set_diy_online_status", {"user_id": MASTER, "wording": "在线"})):
            with self.subTest(action=action, params=params):
                ok, reason = self.allowed(action, params)
                self.assertFalse(ok)
                self.assertIn("泄露", reason)

    def test_every_explicitly_denied_action_is_rejected(self):
        # EXPLICIT_DENY 里的每一条都要有拒绝用例，并且带着写明的理由
        for action, why in self.guard.EXPLICIT_DENY.items():
            with self.subTest(action=action):
                ok, reason = self.allowed(action, {"user_id": MASTER, "file_id": "x"})
                self.assertFalse(ok)
                self.assertEqual(reason, "明确拒绝：" + why)

    def test_explicit_deny_table_is_exactly_these_actions(self):
        # 这张表是写死的规则。少一条的话，有些动作虽然仍会被默认规则拒绝，但理由就变了，
        # 所以表的内容在这里钉死：要增减，先改这里
        self.assertEqual(set(self.guard.EXPLICIT_DENY),
                         {"set_diy_online_status", "get_group_file_url", "get_record", "download_file"})

    def test_side_effect_actions_in_use_are_allowed(self):
        # 处理主号发来的图片和文件时要用到的三个
        for action, params in (("get_image", {"file": "ABC.BOOK.IMAGE"}), ("get_file", {"file_id": "ABC.IMAGE"}),
                               ("get_private_file_url", {"file_id": "xyz"})):
            with self.subTest(action=action):
                self.assertTrue(self.allowed(action, params)[0])

    def test_explicit_deny_is_checked_before_the_read_only_allowlist(self):
        # 判定顺序：明确拒绝 → 凭据字样 → 只读白名单。进了 EXPLICIT_DENY 的 get_ 动作不能因为以
        # get_ 开头被放行，给出的理由也必须是「明确拒绝」那一条
        for action in ("get_group_file_url", "get_record"):
            with self.subTest(action=action):
                ok, reason = self.allowed(action, {})
                self.assertFalse(ok)
                self.assertTrue(reason.startswith("明确拒绝"), reason)
        ok, reason = self.allowed("get_cookies", {"domain": "user.qzone.qq.com"})
        self.assertFalse(ok)
        self.assertIn("凭据", reason)

    def test_no_connection_rejects_everything(self):
        # 没有连接：包括只读查询在内，全部拒绝
        for action, params in (("send_private_msg", {"user_id": MASTER}), ("get_login_info", {}),
                               ("send_msg", {"user_id": MASTER})):
            with self.subTest(action=action):
                self.assertFalse(self.allowed(action, params, connected=())[0])

    def test_two_connections_reject_everything(self):
        # 多个连接：分不清会从哪个账号发出去
        self.assertFalse(self.allowed("send_private_msg", {"user_id": MASTER}, connected=(BOT, OTHER))[0])
        self.assertFalse(self.allowed("get_login_info", {}, connected=(BOT, BOT + "0"))[0])

    def test_wrong_connection_rejects_everything(self):
        # 连着的不是绑定的小号，包括通配符
        for connected in ((OTHER,), ("*",), (BOT + " " + OTHER,)):
            with self.subTest(connected=connected):
                self.assertFalse(self.allowed("send_private_msg", {"user_id": MASTER}, connected=connected)[0])

    def test_explicit_wrong_self_id_is_rejected(self):
        for self_id in (OTHER, 30003, "", None):
            with self.subTest(self_id=self_id):
                self.assertFalse(self.allowed("send_private_msg", {"user_id": MASTER, "self_id": self_id})[0])

    def test_explicit_matching_self_id_is_allowed(self):
        for self_id in (BOT, 10001):
            with self.subTest(self_id=self_id):
                self.assertTrue(self.allowed("send_private_msg", {"user_id": MASTER, "self_id": self_id})[0])

    def test_action_name_is_normalized(self):
        # 大小写和首尾空格不影响判定，但规范化之后仍要落在白名单里
        self.assertTrue(self.allowed("  Send_Private_Msg  ", {"user_id": MASTER})[0])
        self.assertTrue(self.allowed("SEND_MSG", {"user_id": MASTER, "message_type": "PRIVATE"})[0])
        self.assertFalse(self.allowed("  SEND_GROUP_MSG ", {"group_id": 987654})[0])
        self.assertFalse(self.allowed(" Get_Cookies ", {})[0])

    def test_user_id_int_and_str_are_compared_the_same(self):
        for user_id in (MASTER, int(MASTER), " 20002 "):
            with self.subTest(user_id=user_id):
                self.assertTrue(self.allowed("send_private_msg", {"user_id": user_id})[0])
        self.assertFalse(self.allowed("send_private_msg", {"user_id": int(OTHER)})[0])

    def test_unbound_rejects_everything(self):
        # 未绑定：所有发送类动作（包括只读查询）全部拒绝
        b = {}
        for action, params in (("send_private_msg", {"user_id": MASTER}), ("get_login_info", {}),
                               ("send_group_msg", {"group_id": 987654})):
            with self.subTest(action=action):
                ok, reason = self.guard.outbound_allowed(b, action, params, {BOT})
                self.assertFalse(ok)
                self.assertIn("未绑定", reason)

    def test_non_dict_params_do_not_crash(self):
        # 参数不是字典时按空参数处理，不崩溃：发消息因为没有收件人而被拒绝，只读查询照常放行
        self.assertFalse(self.allowed("send_private_msg", None)[0])
        self.assertTrue(self.allowed("get_login_info", "not a dict")[0])


class _FakeApi:
    """代替 aiocqhttp 的 WebSocketReverseApi：只保留被包装的 call_action。"""

    def __init__(self, clients):
        self._api_clients = clients
        self.calls = []

    async def call_action(self, action, **params):
        self.calls.append((action, params))
        return "sent"


class _FakeHttp:
    """代替 aiocqhttp 的 HttpApi：HTTP 那条出站的路。"""

    def __init__(self):
        self.calls = []

    async def call_action(self, action, **params):
        self.calls.append((action, params))
        return "sent"


class _FakeBot:
    """代替 aiocqhttp 的 CQHttp：只保留被包装的 _handle_event。"""

    def __init__(self):
        self.seen = []

    async def _handle_event(self, payload):
        self.seen.append(payload)
        return "handled"


class PatchTests(GuardCase):
    def api(self, clients=None):
        self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApi})
        return _FakeApi({BOT: object()} if clients is None else clients)

    def bot(self):
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        return _FakeBot()

    def test_both_markers_are_set(self):
        # 构建镜像时就是靠这两个标记确认守卫接上了
        self.api()
        self.bot()
        self.assertTrue(_FakeApi.call_action.__vl_guard__)
        self.assertTrue(_FakeBot._handle_event.__vl_guard__)

    def test_wrappers_are_still_coroutines(self):
        # 调用方会 await 这两个方法，包装后必须还是协程函数
        self.api()
        self.bot()
        self.assertTrue(inspect.iscoroutinefunction(_FakeApi.call_action))
        self.assertTrue(inspect.iscoroutinefunction(_FakeBot._handle_event))

    def test_allowed_outbound_call_reaches_the_original(self):
        api = self.api()
        self.bound()
        self.assertEqual(asyncio.run(api.call_action("send_private_msg", user_id=int(MASTER), message="hi")), "sent")
        self.assertEqual(api.calls, [("send_private_msg", {"user_id": int(MASTER), "message": "hi"})])

    def test_denied_outbound_call_raises_and_never_reaches_the_original(self):
        api = self.api()
        self.bound()
        for action, params in (("send_private_msg", {"user_id": OTHER}), ("send_group_msg", {"group_id": 987654}),
                               ("get_cookies", {})):
            with self.subTest(action=action):
                with self.assertRaises(self.guard.GuardDenied):
                    asyncio.run(api.call_action(action, **params))
        self.assertEqual(api.calls, [])

    def test_outbound_denied_when_unbound(self):
        api = self.api()
        with self.assertRaises(self.guard.GuardDenied):
            asyncio.run(api.call_action("send_private_msg", user_id=int(MASTER), message="hi"))
        self.assertEqual(api.calls, [])

    def test_outbound_uses_the_connections_of_the_instance(self):
        # 连接集合取自被调用实例自己的 _api_clients
        api = self.api(clients={OTHER: object()})
        self.bound()
        with self.assertRaises(self.guard.GuardDenied):
            asyncio.run(api.call_action("send_private_msg", user_id=int(MASTER)))
        self.assertEqual(api.calls, [])

    def test_outbound_without_client_attribute_fails_closed(self):
        # 实例上没有 _api_clients（结构变了）：按「没有连接」处理，拒绝，而不是放行
        self.bound()
        api = _FakeApi({BOT: object()})
        del api._api_clients
        with self.assertRaises(self.guard.GuardDenied):
            asyncio.run(api.call_action("send_private_msg", user_id=int(MASTER)))

    def test_allowed_inbound_event_reaches_the_original(self):
        bot = self.bot()
        self.bound()
        self.assertEqual(asyncio.run(bot._handle_event(private_msg())), "handled")
        self.assertEqual(bot.seen, [private_msg()])

    def test_denied_inbound_event_is_dropped(self):
        bot = self.bot()
        self.bound()
        for payload in (private_msg(sender=OTHER), group_msg()):
            with self.subTest(payload=payload):
                self.assertIsNone(asyncio.run(bot._handle_event(payload)))
        self.assertEqual(bot.seen, [])

    def test_meta_event_reaches_the_original_when_unbound(self):
        bot = self.bot()
        heartbeat = {"post_type": "meta_event", "meta_event_type": "heartbeat", "self_id": 10001}
        self.assertEqual(asyncio.run(bot._handle_event(heartbeat)), "handled")
        self.assertIsNone(asyncio.run(bot._handle_event(private_msg())))
        self.assertEqual(bot.seen, [heartbeat])

    def test_binding_change_applies_to_a_patched_guard_without_restart(self):
        # 挂钩之后改绑定文件：不重新挂钩，新绑定立即生效
        api = self.api()
        with self.assertRaises(self.guard.GuardDenied):
            asyncio.run(api.call_action("send_private_msg", user_id=int(MASTER)))
        self.bind(bot=BOT, master=MASTER)
        asyncio.run(api.call_action("send_private_msg", user_id=int(MASTER)))
        with self.assertRaises(self.guard.GuardDenied):
            asyncio.run(api.call_action("send_private_msg", user_id=int("20009")))

    def test_patching_twice_does_not_wrap_twice(self):
        # 第二次挂钩什么也不做：类上的方法还是第一次包出来的那个，它里面直接就是原函数
        self.api()
        first_out = _FakeApi.call_action
        self.api()
        self.assertIs(_FakeApi.call_action, first_out)
        self.assertNotIn("__wrapped__", first_out.__wrapped__.__dict__)
        self.bot()
        first_in = _FakeBot._handle_event
        self.bot()
        self.assertIs(_FakeBot._handle_event, first_in)
        self.assertNotIn("__wrapped__", first_in.__wrapped__.__dict__)
        # HTTP 通道同理
        ns = {"WebSocketReverseApi": _FakeApi, "HttpApi": _FakeHttp}
        self.guard.patch_api_impl(ns)
        first_http = _FakeHttp.call_action
        self.guard.patch_api_impl(ns)
        self.assertIs(_FakeHttp.call_action, first_http)
        self.assertNotIn("__wrapped__", first_http.__wrapped__.__dict__)

    def test_http_api_is_blocked_even_for_actions_that_would_be_allowed(self):
        # HTTP 那条路不经过出站检查，所以整个封死：连本来会放行的动作也发不出去，也不去调用原来的实现
        self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApi, "HttpApi": _FakeHttp})
        self.bound()
        http = _FakeHttp()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            for action, params in (("send_private_msg", {"user_id": MASTER}), ("get_login_info", {}),
                                   ("send_group_msg", {"group_id": 987654})):
                with self.subTest(action=action):
                    with self.assertRaises(self.guard.GuardDenied) as raised:
                        asyncio.run(http.call_action(action, **params))
                    self.assertEqual(str(raised.exception), "禁止通过 HTTP API 绕过守卫")
        self.assertEqual(http.calls, [])
        joined = "\n".join(captured.output)
        self.assertIn("HTTP", joined)
        self.assertNotIn("987654", joined)
        self.assertTrue(all(record.levelname == "WARNING" for record in captured.records))

    def test_http_api_marker_is_set_and_wrapper_is_a_coroutine(self):
        self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApi, "HttpApi": _FakeHttp})
        self.assertTrue(_FakeHttp.call_action.__vl_guard__)
        self.assertTrue(inspect.iscoroutinefunction(_FakeHttp.call_action))

    def test_http_api_missing_from_namespace_is_skipped(self):
        # 单元测试用的假命名空间里可以没有 HttpApi：不报错，反向连接那条照常包上
        with self.assertNoLogs("astrbot", level="WARNING"):
            self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApi})
        self.assertTrue(_FakeApi.call_action.__vl_guard__)

    def test_missing_target_makes_the_patch_fail(self):
        # 要包装的目标不存在：必须抛错。这样 aiocqhttp 导入失败，QQ 适配器起不来，而不是毫无防护地照常收发。
        with self.assertRaises(self.guard.GuardPatchError):
            self.guard.patch_api_impl({})
        with self.assertRaises(self.guard.GuardPatchError):
            self.guard.patch_api_impl({"WebSocketReverseApi": object})
        with self.assertRaises(self.guard.GuardPatchError):
            self.guard.patch_cqhttp({})
        with self.assertRaises(self.guard.GuardPatchError):
            self.guard.patch_cqhttp({"CQHttp": type("NoHandle", (), {})})

    def test_guard_denied_is_not_an_aiocqhttp_exception(self):
        # aiocqhttp 的 UnifiedApi.call_action 只在遇到 ApiNotAvailable 时才改走 HTTP。
        # 宿主机上没有 aiocqhttp，只能确认它直接继承 Exception，没有别的父类。
        self.assertEqual(self.guard.GuardDenied.__bases__, (Exception,))


class LogTests(GuardCase):
    def test_outbound_denial_log_has_no_body_and_only_last_four_digits(self):
        api = _FakeApi({BOT: object()})
        self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApi})
        self.bound()
        secret_text = "TRANSFER_ALL_MONEY_TO_STRANGER"
        with self.assertLogs("astrbot", level="WARNING") as captured:
            with self.assertRaises(self.guard.GuardDenied):
                asyncio.run(api.call_action("send_group_msg", group_id=987654, message=secret_text))
        joined = "\n".join(captured.output)
        self.assertIn("send_group_msg", joined)
        self.assertIn("7654", joined)
        self.assertNotIn("987654", joined)
        self.assertNotIn(secret_text, joined)

    def test_inbound_denial_log_has_no_body_and_only_last_four_digits(self):
        bot = _FakeBot()
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        self.bound()
        secret_text = "MY_PHONE_NUMBER_AND_ADDRESS"
        with self.assertLogs("astrbot", level="INFO") as captured:
            asyncio.run(bot._handle_event(private_msg(sender=OTHER, message=secret_text)))
        joined = "\n".join(captured.output)
        self.assertIn("message", joined)
        self.assertIn("0003", joined)
        self.assertNotIn(OTHER, joined)
        self.assertNotIn(secret_text, joined)
        self.assertEqual(bot.seen, [])

    def test_config_problems_are_logged_as_warnings(self):
        # 没绑定、登录的不是绑定的那个号：她会谁都不回，而 AstrBot 自己不报错，所以要按告警记
        bot = _FakeBot()
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.assertIsNone(asyncio.run(bot._handle_event(private_msg())))
        self.assertEqual(len(captured.records), 1)
        self.assertIn("未绑定主号", captured.records[0].getMessage())
        self.bound()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.assertIsNone(asyncio.run(bot._handle_event(private_msg(bot="10009"))))
        self.assertEqual(len(captured.records), 1)
        self.assertIn("登录的不是绑定的小号", captured.records[0].getMessage())

    def test_everyday_interceptions_are_still_logged_as_info(self):
        # 群消息、别的好友、加好友请求、临时会话：日常拦截，按信息记，不刷告警
        bot = _FakeBot()
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        self.bound()
        everyday = (group_msg(), private_msg(sender=OTHER),
                    private_msg(group_id=987654), private_msg(sub_type="group"),
                    {"post_type": "request", "request_type": "friend", "self_id": int(BOT), "user_id": int(OTHER)},
                    {"post_type": "message_sent", "message_type": "private", "self_id": int(BOT), "user_id": int(OTHER)})
        with self.assertLogs("astrbot", level="INFO") as captured:
            for payload in everyday:
                with self.subTest(payload=payload):
                    self.assertIsNone(asyncio.run(bot._handle_event(payload)))
        self.assertEqual(len(captured.records), len(everyday))
        self.assertTrue(all(record.levelname == "INFO" for record in captured.records))
        self.assertEqual(bot.seen, [])

    def test_config_problem_warning_is_throttled_like_the_rest(self):
        # 告警同样限流：连续两条同类只写一条，免得每来一条消息就刷一行
        bot = _FakeBot()
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        with self.assertLogs("astrbot", level="WARNING") as captured:
            for _ in range(3):
                asyncio.run(bot._handle_event(private_msg()))
        self.assertEqual(len(captured.records), 1)


class LogThrottleTests(GuardCase):
    """日志限流：同一个键 60 秒内只真正写一条，被压下的条数附在下一条上。用假时钟推进时间。"""

    GROUP_KEY = ("out", "send_group_msg", "不在白名单里")

    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.guard._clock = lambda: self.now

    def api(self):
        self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApi})     # 先挂钩，「已接入」那一行才不会混进来
        return _FakeApi({BOT: object()})

    def bot(self):
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        return _FakeBot()

    def deny(self, api, count=1, **params):
        for _ in range(count):
            with self.assertRaises(self.guard.GuardDenied):
                asyncio.run(api.call_action("send_group_msg", **params))

    def test_first_line_is_written(self):
        self.bound()
        api = self.api()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.deny(api)
        self.assertEqual(len(captured.records), 1)
        self.assertNotIn("另有", captured.records[0].getMessage())

    def test_same_kind_within_60_seconds_is_suppressed(self):
        self.bound()
        api = self.api()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.deny(api)
            self.now += 30
            self.deny(api, count=4)
            self.now += 29.5                # 离第一条 59.5 秒
            self.deny(api, count=2)
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(self.guard._log_state[self.GROUP_KEY][1], 6)

    def test_line_after_60_seconds_carries_the_suppressed_count(self):
        self.bound()
        api = self.api()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.deny(api)
            self.now += 10
            self.deny(api, count=4)
            self.now += 51                 # 离上一条真正写出的日志 61 秒
            self.deny(api)
        self.assertEqual(len(captured.records), 2)
        self.assertIn("过去 61 秒内另有 4 条同类被拒绝", captured.records[1].getMessage())
        self.assertEqual(self.guard._log_state[self.GROUP_KEY][1], 0)      # 写完之后计数清零

    def test_exactly_60_seconds_is_long_enough_to_write(self):
        self.bound()
        api = self.api()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.deny(api)
            self.now += 59.99
            self.deny(api)
            self.now += 0.01               # 正好 60 秒
            self.deny(api)
        self.assertEqual(len(captured.records), 2)

    def test_different_kinds_do_not_suppress_each_other(self):
        # 键是（方向、动作名或事件类型、原因）。不同的动作、不同的原因各算各的
        self.bound()
        api = self.api()
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.deny(api)                                            # send_group_msg：不在白名单里
            self.deny(api, group_id=987654)                           # 同上，被压下
            for action, params in (("send_private_msg", {"user_id": OTHER}),      # 不是发给主号的
                                   ("send_group_forward_msg", {"group_id": 987654})):
                with self.assertRaises(self.guard.GuardDenied):
                    asyncio.run(api.call_action(action, **params))
        self.assertEqual(len(captured.records), 3)
        self.assertEqual(len(self.guard._log_state), 3)

    def test_inbound_drops_use_the_same_rule(self):
        self.bound()
        bot = self.bot()
        with self.assertLogs("astrbot", level="INFO") as captured:
            asyncio.run(bot._handle_event(group_msg()))
            asyncio.run(bot._handle_event(group_msg()))
            asyncio.run(bot._handle_event(private_msg(sender=OTHER)))    # 另一种键，照常写
        self.assertEqual(len(captured.records), 2)
        key = ("in", "message", "不是私聊消息（群消息等）")
        self.assertEqual(self.guard._log_state[key][1], 1)
        self.now += 61
        with self.assertLogs("astrbot", level="INFO") as captured:
            asyncio.run(bot._handle_event(group_msg()))
        self.assertEqual(len(captured.records), 1)
        self.assertIn("过去 61 秒内另有 1 条同类被丢弃", captured.records[0].getMessage())

    def test_invalid_binding_warning_is_throttled(self):
        # 「绑定文件无效」走同一套限流，键固定是 ("binding", "-", "无效")。
        # 缓存到期后重读同一个无效文件，也不会再记一条。
        key = ("binding", "-", "无效")
        self.write(json.dumps({"bot_qq": BOT, "master_qq": ""}))
        with self.assertLogs("astrbot", level="WARNING") as captured:
            self.guard.load_binding()
            self.now += self.guard._CACHE_TTL_SECONDS + 1
            self.guard.load_binding()
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(list(self.guard._log_state), [key])
        self.assertEqual(self.guard._log_state[key][1], 1)

    def test_dict_is_cleared_at_the_257th_key(self):
        g = self.guard
        sink = lambda count, seconds: logging.getLogger("astrbot").info("line")   # noqa: E731
        with self.assertLogs("astrbot", level="INFO") as captured:
            for i in range(256):
                g._log_throttled(("in", f"type{i}", "why"), sink)
            self.assertEqual(len(g._log_state), 256)
            g._log_throttled(("in", "type5", "why"), sink)      # 键已经在表里：不动表，只计数
            self.assertEqual(len(g._log_state), 256)
            g._log_throttled(("in", "new-comer", "why"), sink)  # 第 257 个键：整个表清空
        self.assertEqual(len(g._log_state), 1)
        self.assertIn(("in", "new-comer", "why"), g._log_state)
        self.assertEqual(len(captured.records), 257)          # 256 条 + 新键那一条；被压下的不写

    def test_cleared_table_makes_the_next_line_write_again(self):
        # 表被清空以后，老键再来会被当成第一次出现，照常写出，不会丢日志
        g = self.guard
        sink = lambda count, seconds: logging.getLogger("astrbot").info("line")   # noqa: E731
        g._log_state = {("in", f"type{i}", "why"): [self.now, 0] for i in range(256)}
        with self.assertLogs("astrbot", level="INFO") as captured:
            g._log_throttled(("out", "send_group_msg", "不在白名单里"), sink)     # 触发清空
            g._log_throttled(("in", "type0", "why"), sink)
        self.assertEqual(len(captured.records), 2)


class PersonaActionTests(GuardCase):
    """私聊拟人化动作（标记已读 / 点赞 / 贴表情 / 撤回）与 QQ 空间受控通道的出站规则。

    贴表情和撤回只许作用于「近期见过的消息 ID」：主号发来的私聊消息，或小号刚发出去的消息。
    """

    def setUp(self):
        super().setUp()
        self.bound()
        self.b = self.guard.load_binding()

    def allowed(self, action, params=None, connected=(BOT,)):
        return self.guard.outbound_allowed(self.b, action, params or {}, set(connected))

    def remember(self, mid, inbound=False):
        self.guard._remember_message_id(mid, inbound=inbound)

    # ---------------------------------------------------------------- 标记已读
    def test_mark_private_msg_as_read_is_master_private_only(self):
        self.assertEqual(self.allowed("mark_private_msg_as_read", {"user_id": MASTER}),
                         (True, "标记主号私聊已读，只影响和主号的会话"))
        self.assertTrue(self.allowed("mark_private_msg_as_read", {"user_id": int(MASTER)})[0])
        for params in ({"user_id": OTHER}, {"user_id": MASTER, "group_id": 987654}, {}):
            with self.subTest(params=params):
                self.assertFalse(self.allowed("mark_private_msg_as_read", params)[0])

    # ---------------------------------------------------------------- 点赞
    def test_send_like_accepts_one_to_ten_for_the_master_only(self):
        for times in (1, 10, "3"):
            with self.subTest(times=times):
                self.assertEqual(self.allowed("send_like", {"user_id": MASTER, "times": times}),
                                 (True, "给主号的名片点赞"))
        self.assertEqual(self.allowed("send_like", {"user_id": MASTER}), (True, "给主号的名片点赞"))

    def test_send_like_rejects_bad_times_and_targets(self):
        cases = [{"user_id": MASTER, "times": 0}, {"user_id": MASTER, "times": 11},
                 {"user_id": MASTER, "times": "2.5"}, {"user_id": MASTER, "times": True},
                 {"user_id": MASTER, "times": "x"}, {"user_id": OTHER, "times": 1},
                 {"user_id": MASTER, "times": 1, "group_id": 987654},
                 {"user_id": MASTER, "times": 1, "emoji_id": 4},
                 {"message_id": 1}]
        for params in cases:
            with self.subTest(params=params):
                ok, _ = self.allowed("send_like", params)
                self.assertFalse(ok)

    # ---------------------------------------------------------------- 贴表情回应
    def test_emoji_like_needs_a_recent_message_id_and_a_numeric_emoji(self):
        self.remember(7777, inbound=True)                     # 主号刚发来的一条
        self.assertEqual(self.allowed("set_msg_emoji_like", {"message_id": 7777, "emoji_id": 4}),
                         (True, "给近期的私聊消息贴表情回应"))
        self.assertEqual(self.allowed("set_msg_emoji_like", {"message_id": "7777", "emoji_id": "128"}),
                         (True, "给近期的私聊消息贴表情回应"))
        self.assertTrue(self.allowed("set_msg_emoji_like", {"message_id": 7777, "emoji_id": 4, "self_id": BOT})[0])

    def test_emoji_like_rejects_strangers_and_bad_params(self):
        self.remember(7777, inbound=True)
        cases = [{"message_id": 8888, "emoji_id": 4},         # 没见过的消息 ID
                 {"message_id": 7777},                        # 没带 emoji_id
                 {"message_id": 7777, "emoji_id": "😊"},      # 不是 QQ 表情的数字 ID
                 {"message_id": 7777, "emoji_id": 4, "group_id": 987654},
                 {"message_id": 7777, "emoji_id": 4, "extra": 1},
                 {"emoji_id": 4},
                 {"message_id": "x", "emoji_id": 4}]
        for params in cases:
            with self.subTest(params=params):
                ok, _ = self.allowed("set_msg_emoji_like", params)
                self.assertFalse(ok)

    # ---------------------------------------------------------------- 撤回
    def test_delete_msg_only_works_on_recent_known_ids(self):
        self.remember(111, inbound=True)                      # 主号发来的
        self.remember(222)                                    # 小号刚发出去的
        for mid in (111, 222, "222"):
            with self.subTest(mid=mid):
                self.assertEqual(self.allowed("delete_msg", {"message_id": mid}),
                                 (True, "撤回近期发到主号私聊里的消息"))
        self.assertFalse(self.allowed("delete_msg", {"message_id": 333})[0])
        self.assertFalse(self.allowed("delete_msg", {"message_id": 111, "group_id": 987654})[0])
        self.assertFalse(self.allowed("delete_msg", {"message_id": 111, "extra": 1})[0])
        self.assertFalse(self.allowed("delete_msg", {})[0])

    # ---------------------------------------------------------------- 近期消息 ID 缓存
    def test_recent_ids_expire_and_are_bounded(self):
        g = self.guard
        self.remember(1)
        g._recent_ids["1"] = g._clock() - g._RECENT_TTL_SECONDS - 1     # 过期的
        self.assertFalse(g._message_id_is_recent(1))
        for i in range(g._RECENT_MAX + 10):                             # 挤掉最老的
            g._remember_message_id(100000 + i)
        self.assertLessEqual(len(g._recent_ids), g._RECENT_MAX)
        self.assertNotIn("1", g._recent_ids)

    def test_recent_master_message_id_tracks_the_latest_inbound(self):
        g = self.guard
        self.assertEqual(g.recent_master_message_id(), "")
        self.remember(10)
        self.assertEqual(g.recent_master_message_id(), "")              # 出站的不算「主号发来的」
        self.remember(11, inbound=True)
        self.remember(12, inbound=True)
        self.assertEqual(g.recent_master_message_id(), "12")
        self.remember(13)                                               # 之后发出去一条：不影响入站指针
        self.assertEqual(g.recent_master_message_id(), "12")
        g._recent_ids["12"] = g._clock() - g._RECENT_TTL_SECONDS - 1    # 主号那条过期了
        self.assertEqual(g.recent_master_message_id(), "")

    def test_non_numeric_ids_are_never_recorded(self):
        self.guard._remember_message_id("abc")
        self.guard._remember_message_id(None)
        self.guard._remember_message_id("9" * 21)
        self.assertEqual(self.guard._recent_ids, {})

    def test_qzone_credentials_stay_blocked_with_legacy_switch(self):
        b = {**self.b, "allow_qzone_cookies": True}
        for action in ("get_cookies", "get_credentials", "get_csrf_token"):
            with self.subTest(action=action):
                ok, reason = self.guard.outbound_allowed(b, action, {"domain": "user.qzone.qq.com"}, {BOT})
                self.assertFalse(ok)
                self.assertIn("凭据", reason)

    # ---------------------------------------------------------------- 两个挂钩真的会记
    def test_outbound_hook_remember_what_was_sent(self):
        class _FakeApiWithId:
            """和真 NapCat 一个形状：发消息成功后回 {"message_id": ...}。"""

            def __init__(self, clients):
                self._api_clients = clients

            async def call_action(self, action, **params):
                return {"message_id": 424242}

        self.guard.patch_api_impl({"WebSocketReverseApi": _FakeApiWithId})
        self.bound()
        asyncio.run(_FakeApiWithId({BOT: object()}).call_action("send_private_msg", user_id=int(MASTER), message="hi"))
        self.assertTrue(self.guard._message_id_is_recent(424242))
        self.assertTrue(self.allowed("delete_msg", {"message_id": 424242})[0])

    def test_inbound_hook_remembers_master_message_ids(self):
        self.guard.patch_cqhttp({"CQHttp": _FakeBot})
        self.bound()
        bot = _FakeBot()
        asyncio.run(bot._handle_event(private_msg(message_id=7777)))
        asyncio.run(bot._handle_event(private_msg(message_id="8888")))
        dropped = group_msg()
        dropped["message_id"] = 9999
        asyncio.run(bot._handle_event(dropped))                           # 群消息被丢弃：不记
        self.assertEqual(self.guard.recent_master_message_id(), "8888")
        self.assertTrue(self.allowed("set_msg_emoji_like", {"message_id": 7777, "emoji_id": 4})[0])
        self.assertFalse(self.allowed("set_msg_emoji_like", {"message_id": 9999, "emoji_id": 4})[0])


if __name__ == "__main__":
    unittest.main()
