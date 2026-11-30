# -*- coding: utf-8 -*-
"""vl_guard 的两段判定规则。纯 Python，不 import astrbot，可以在宿主机上直接做单元测试：

    python -m unittest discover -s tests -p "test_vl_guard_policy.py" -v

  - should_prune_tool：交给模型之前，哪些工具要拦下。
  - inbound_gate_reason：第二道入站检查，条件与第一道防线等价，并多核对原始事件的几个字段。
"""
from __future__ import annotations

# AstrBot 内置的两个「主动」工具：给别的会话发消息、建定时任务（到期再发消息）。
# 默认不交给模型，只被动回复主号；出站另有第一道防线兜底。
PROACTIVE_TOOLS = ("send_message_to_user", "future_task")

# 陪伴插件里跨窗口递话的工具，永远不交给模型。前七个是这类工具名在各版本里的写法；后四个是这个版本里
# 它的 RELAY_ACTIONS（relay_message、relay_message_many、relay_send、relay_send_many）经
# native_tool_name() 转换出来的真实工具名，2026-11-27 在镜像里打印核实过。
# 名字对不上也不要紧：陪伴插件临时追加的递话工具另按「是它的工具且名字里带 relay」识别。
BLOCKED_COMPANION_TOOLS = frozenset({
    "relay_prepare", "relay_send", "relay_multi_prepare", "relay_multi_send", "relay_cancel",
    "conversation_relay_prepare", "conversation_relay_send",
    "companion_v2_relay_message", "companion_v2_relay_message_many",
    "companion_v2_relay_send", "companion_v2_relay_send_many",
})
# 陪伴插件每次请求时临时追加的工具都是这个类的实例，定义在它的 astrbot_host/core_reply_tools.py 里
COMPANION_TOOL_CLASS = "CoreReplyFunctionTool"
COMPANION_PLUGIN_DIR = "astrbot_plugin_private_companion"

# 原始事件若是消息，这两个字段必须对上；post_type 只能是消息或通知
_MESSAGE_FIELDS = (("message_type", "private"), ("sub_type", "friend"))
_EVENT_KINDS = ("message", "notice")


def _text(value) -> str:
    return str(value if value is not None else "").strip()


def is_companion_tool(tool) -> bool:
    """这个工具是不是陪伴插件临时追加的那种。"""
    cls = type(tool)
    return cls.__name__ == COMPANION_TOOL_CLASS and COMPANION_PLUGIN_DIR in cls.__module__


def in_quiet_hours(spec: str, now=None) -> bool:
    """判断当前是否落在 "23:00-08:00" 这样的免打扰时段里；跨午夜也支持。解析不了返回 False。"""
    text = str(spec or "").strip()
    if not text:
        return False
    try:
        start_s, end_s = text.split("-", 1)
        start_h, start_m = int(start_s.split(":")[0]), int(start_s.split(":")[1])
        end_h, end_m = int(end_s.split(":")[0]), int(end_s.split(":")[1])
        if not (0 <= start_h < 24 and 0 <= end_h < 24 and 0 <= start_m < 60 and 0 <= end_m < 60):
            return False
    except (ValueError, IndexError):
        return False
    import datetime as _dt
    current = now or _dt.datetime.now()
    minutes = current.hour * 60 + current.minute
    start, end = start_h * 60 + start_m, end_h * 60 + end_m
    if start == end:
        return False
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


def should_prune_tool(name: str, from_companion: bool, allow_proactive: bool) -> bool:
    """这个工具要不要拦下、不交给模型。

    递话工具永远拦；两个主动工具默认拦，配置里明确允许（allow_proactive_tools）时才放。
    """
    name = _text(name)
    if not name:
        return False
    lowered = name.lower()
    if lowered in BLOCKED_COMPANION_TOOLS:
        return True
    if from_companion and "relay" in lowered:
        return True
    return name in PROACTIVE_TOOLS and not allow_proactive


def raw_event_reason(raw) -> str | None:
    """AstrBot 收到的原始事件合不合规矩。合规返回 None，否则返回原因。拿不到原始事件（不是字典）时也返回 None。

    为什么通知事件也算合规：aiocqhttp 适配器把私聊里的通知（戳一戳、撤回）也转成「好友私聊」类型的
    消息对象送进同一条处理链（镜像里的 aiocqhttp_platform_adapter.py 第 75-82、165-188 行）。第一道
    防线放行主号在私聊里的通知事件，这里要和它等价，否则正常状态下主号戳一戳也会被拦。
    """
    if not isinstance(raw, dict):
        return None
    kind = _text(raw.get("post_type"))
    if kind not in _EVENT_KINDS:
        return f"原始事件里的 post_type 不是 {' 或 '.join(_EVENT_KINDS)}"
    if kind == "message":
        for key, want in _MESSAGE_FIELDS:
            if _text(raw.get(key)) != want:
                return f"原始事件里的 {key} 不是 {want}"
    if _text(raw.get("group_id")):
        return "原始事件里带群号"
    return None


def inbound_gate_reason(bound: bool, is_friend_message: bool, self_id, sender_id, bot_qq: str,
                        master_qq: str, raw, group_id="") -> str | None:
    """第二道入站检查（只管 QQ 平台的消息）。放行返回 None，否则返回不放行的原因。

    前四条与第一道防线等价：已绑定、是好友私聊、登录的是绑定的小号、发送者是主号。
    后面两条多核对一遍 AstrBot 收到的原始事件（见 raw_event_reason）；
    消息对象上只要带群号也一律不放行（群临时会话在 OneBot 里就长这样）。
    """
    if not bound:
        return "未绑定主号"
    if not is_friend_message:
        return "不是好友私聊"
    if _text(self_id) != _text(bot_qq):
        return "登录的不是绑定的小号"
    if _text(sender_id) != _text(master_qq):
        return "不是主号发来的"
    if _text(group_id):
        return "消息对象带群号"
    return raw_event_reason(raw)
