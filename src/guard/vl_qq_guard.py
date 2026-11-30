# -*- coding: utf-8 -*-
"""QQ 收发守卫：她只和绑定的主号私聊，其余一律拒绝。

接法（见 docker/astrbot.Dockerfile）：构建镜像时，在 aiocqhttp 包的 __init__.py 末尾追加一段 import。
只要 aiocqhttp 被导入，守卫就生效。AstrBot 在面板里重启时会按 sys.argv 重新起一个 Python 进程，
守卫照样在。本模块导入失败时 aiocqhttp 也导入失败，QQ 适配器起不来：出错时 QQ 停用，
而不是毫无防护地照常收发。

挂钩点（aiocqhttp 1.4.4，已对照镜像里的源码核实）：

  - 入站：aiocqhttp/__init__.py 的 CQHttp._handle_event(self, payload)。反向 WebSocket 和 HTTP 上报的
    事件都先进这里，这时 AstrBot 还没有转换消息，也没有下载媒体。不通过的事件在这里直接丢弃。
  - 出站：aiocqhttp/api_impl.py 的 WebSocketReverseApi.call_action(self, action, **params)。
    AstrBot 的回复、Context.send_message、插件直接拿 event.bot 调用、陪伴插件直接用反向 API，
    最后都经过这一个函数。
  - 另一条出站的路：同文件里的 HttpApi.call_action。aiocqhttp 的 UnifiedApi 在反向连接不可用时会
    改走它。AstrBot 没有配 HTTP 接口地址，这条路本来走不通；这里把它整个封死，免得以后谁配上了
    就绕过出站检查。

规则是默认拒绝，只放行白名单。哪些动作放行、为什么，见 _TO_MASTER、_SET_ONLINE_STATUS、
_READ_ONLY_ALLOWED 和 EXPLICIT_DENY 旁边的说明。

约束：顶层只 import 标准库，不 import aiocqhttp 或 astrbot（它们在挂钩时由调用方用参数传进来）。
日志里不出现消息正文，只写方向、动作或事件类型、QQ 号的后 4 位、原因；并且限流，见 _log_throttled。
"""
import functools
import json
import logging
import os
import re
import time

BINDING_PATH = os.environ.get("VL_GUARD_BINDING", "/AstrBot/data/config/vl_guard_config.json")
# 这是 AstrBot 给插件 vl_guard 存配置的文件（star_manager.py:1169-1170 的 f"{名}_config.json"，
# 目录 = get_astrbot_config_path() = /AstrBot/data/config）。01b 会建这个插件，控制台经 AstrBot API 写它。
# 01a 阶段这个文件不存在 → 未绑定 → 全部拒绝，这是正确行为。

_log = logging.getLogger("astrbot")    # AstrBot 核心日志器的名字，见 astrbot/core/__init__.py:36
_clock = time.monotonic

_QQ = re.compile(r"[0-9]{5,11}")
# 登录凭据不属于双账号私聊能力。不接受旧配置中的例外。
_CREDENTIAL = re.compile(r"cookie|credential|token|key")

# 只允许发给主号的动作。每一条都要求 user_id 是主号，并且参数里没有 group_id。
_TO_MASTER = {
    "send_private_msg": "回复主号的正常通道",
    "send_private_forward_msg": "回复太长时的合并转发",
    "upload_private_file": "给主号发文件",
    "friend_poke": "戳一戳主号，只影响和主号的会话",
    "set_input_status": "向主号显示「正在输入」，只影响和主号的会话",
    "mark_private_msg_as_read": "标记主号私聊已读，只影响和主号的会话",
}

# 小号自己的在线状态。只改小号自己的在线/离开等枚举状态，不带任何文字，第三方拿不到信息。
# 只放行这个动作接受的三个参数名（status、ext_status、battery_status），值必须是数字：协议端会把它们
# 当数字用（research/NapCatQQ 的 napcat-onebot/action/extends/SetOnlineStatus.ts）。多带任何一个别的
# 参数都拒绝，免得哪个版本多出一个能填文字的字段。
_SET_ONLINE_STATUS = "set_online_status"
_ONLINE_STATUS_PARAMS = frozenset({"status", "ext_status", "battery_status"})

# 放行的只读查询，逐个点名。不再按 get_ 前缀整体放行：get_ 开头的动作里有读群聊天记录、拉群成员、
# 读群文件这类带群号的，还有上游以后可能新加的，名字看不出来有没有副作用。
# 其中三个会让协议端下载文件，但处理主号发来的东西时要用，见下面「有副作用」那一段说明。
_READ_ONLY_ALLOWED = frozenset({
    "get_login_info",
    "get_version_info",
    "get_status",
    "get_msg",
    "get_forward_msg",
    "get_image",
    "get_file",
    "get_private_file_url",
    "get_stranger_info",
    "get_friend_list",
})
# 读聊天记录单独判：只许读主号的私聊记录，不许带群号，也不许读别人的。
_FRIEND_HISTORY = "get_friend_msg_history"

# 明确拒绝的动作，每条写明理由。默认本来就是拒绝，单独列出来是为了把理由留在代码里；判定时最先查它，
# 后面按只读白名单放行的规则碰不到它们。
EXPLICIT_DENY = {
    # 自定义状态文字对所有好友可见，是向第三方泄露信息的通道
    "set_diy_online_status": "自定义状态文字对所有好友可见，是向第三方泄露信息的通道",
    # 名字里带 group 的一律拒绝：主号私聊用不到群文件
    "get_group_file_url": "带群号的动作，主号私聊用不到群文件",
    # 会让协议端下载或写盘，当前代码不用
    "get_record": "会让协议端下载或写盘，当前代码不用",
    "download_file": "会让协议端下载或写盘，当前代码不用",
}

# 明确拒绝的动作之外，所有带群号的 get_*（get_group_*、get_qun_* 等）和没点名的 get_* 一律拒绝。

# ---------------------------------------------------------------- 私聊拟人化动作与近期消息 ID
# 这三个动作是对「小号自己参与的私聊会话」的小动作，逐个校验参数，而且贴表情和撤回只许作用于
# 刚刚见过的消息 ID（见下面的近期缓存）：对陌生人或群消息贴表情、撤回别人的消息，从这里就断掉。
_EMOJI_LIKE = "set_msg_emoji_like"
_DELETE_MSG = "delete_msg"
_SEND_LIKE = "send_like"
_SEND_LIKE_MAX = 10                     # OneBot 名片赞单次上限（NapCat 的 SendLike 示例也是 10）
_EMOJI_LIKE_PARAMS = frozenset({"self_id", "message_id", "emoji_id"})
_DELETE_MSG_PARAMS = frozenset({"self_id", "message_id"})
_SEND_LIKE_PARAMS = frozenset({"self_id", "user_id", "times"})
_MSG_ID = re.compile(r"[0-9]{1,20}")    # OneBot 的 message_id 是数字；NapCat 的贴表情也按数字找消息
_EMOJI_ID = re.compile(r"[0-9]{1,12}")  # QQ 表情 ID 同样是纯数字

# 近期见过的消息 ID：入站放行的主号私聊消息、出站成功发出去的消息。有界、限时，纯内存。
_RECENT_MAX = 512
_RECENT_TTL_SECONDS = 900.0             # 15 分钟前的消息 ID 就不再算「近期」
_recent_ids: dict = {}                  # ID → 放行时间（monotonic）；dict 保插入序，挤掉最老的
_recent_inbound_id = ""                 # 最近一条主号私聊消息的 ID（贴表情回应的默认目标）


def _prune_recent(now: float) -> None:
    """丢掉过期的；还超上限就从最老的开始挤。"""
    stale = [k for k, ts in _recent_ids.items() if now - ts > _RECENT_TTL_SECONDS]
    for k in stale:
        _recent_ids.pop(k, None)
    while len(_recent_ids) > _RECENT_MAX:
        _recent_ids.pop(next(iter(_recent_ids)), None)


def _remember_message_id(mid, inbound: bool = False) -> None:
    """记下一条刚见过的消息 ID。不是纯数字的（协议端以后改成别的形态）不记，宁缺勿滥。"""
    global _recent_inbound_id
    text = _norm(mid)
    if not _MSG_ID.fullmatch(text):
        return
    now = _clock()
    _recent_ids[text] = now
    _prune_recent(now)                      # 插入之后再挤：缓存里永远不超过 _RECENT_MAX 条
    if inbound:
        _recent_inbound_id = text


def _message_id_is_recent(mid) -> bool:
    text = _norm(mid)
    if not _MSG_ID.fullmatch(text):
        return False
    ts = _recent_ids.get(text)
    return ts is not None and _clock() - ts <= _RECENT_TTL_SECONDS


def recent_master_message_id() -> str:
    """最近一条已放行的主号私聊消息的 ID；近期没有就返回空串。

    给自研插件用（贴表情回应默认作用于它）。守卫和插件在同一个进程里，直接读这份缓存，
    不用插件自己去记一遍事件。
    """
    now = _clock()
    _prune_recent(now)
    if _recent_inbound_id and _clock() - _recent_ids.get(_recent_inbound_id, 0.0) <= _RECENT_TTL_SECONDS:
        return _recent_inbound_id
    return ""

# 有副作用（会让协议端下载文件）但处理主号发来的东西时要用到、所以留在只读白名单里的三个动作：
#   get_image、get_file   主号引用了一条带图片的消息时，为了让模型看到那张图。先试 get_image 的四种
#                         写法，都失败了才轮到 get_file。位置：镜像里的
#                         astrbot/core/utils/quoted_message/image_resolver.py:33-38
#   get_private_file_url  主号私聊发文件时取下载地址。位置：镜像里的
#                         astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py:279-283；
#                         另有上面那个图片解析器的兜底（image_resolver.py:59）


class GuardDenied(Exception):
    """动作被守卫拒绝。

    它故意不继承 aiocqhttp 的任何异常：aiocqhttp 的 UnifiedApi.call_action 只在遇到 ApiNotAvailable
    时才改走 HTTP，换成别的异常类型就可能被它接住，然后从另一条路发出去。
    """


class GuardPatchError(RuntimeError):
    """要包装的目标和预期的 aiocqhttp 结构对不上。

    抛出后 aiocqhttp 导入失败，QQ 适配器起不来。宁可 QQ 不可用，也不让守卫悄悄不生效。
    """


def _norm(value) -> str:
    """各种 ID 统一转成去掉首尾空白的字符串再比较。QQ 号在事件里是整数，在配置里可能是字符串。"""
    return str(value if value is not None else "").strip()


def _tail(value) -> str:
    """QQ 号只留后 4 位，写日志用。"""
    text = _norm(value)
    return text[-4:] if len(text) >= 4 else ("***" if text else "无")


def _is_number(value) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit())


# ---------------------------------------------------------------- 日志限流
# 她被拉进活跃群时，每条群消息都会被丢弃。每丢一条写一行日志，会把有用的日志冲掉。
# 所以同一个键（方向、动作名或事件类型、原因）在 _LOG_INTERVAL_SECONDS 内只真正写一条，其余的只计数；
# 下一次真正写的那一行，附上这段时间压下了多少条。
_LOG_STATE_MAX_KEYS = 256
_LOG_INTERVAL_SECONDS = 60.0
_log_state: dict = {}                 # 键 → [上次真正写日志的时间, 被压下的条数]
# 入站被丢弃的原因里，这几种说明配置有问题（见 inbound_allowed 的原因文字），按告警记
_CONFIG_PROBLEMS = ("未绑定主号", "登录的不是绑定的小号")


def _log_throttled(key: tuple, write) -> None:
    """限流写日志。真正要写的时候调用 write(被压下的条数, 距上次写日志的秒数)。"""
    now = _clock()
    if key not in _log_state and len(_log_state) >= _LOG_STATE_MAX_KEYS:
        _log_state.clear()            # 键的种类太多就整个清空，不让内存无限增长
    state = _log_state.get(key)
    if state is not None and now - state[0] < _LOG_INTERVAL_SECONDS:
        state[1] += 1
        return
    _log_state[key] = [now, 0]
    write(state[1] if state else 0, int(now - state[0]) if state else 0)


def _suppressed(count: int, seconds: int, what: str) -> str:
    """限流日志的结尾。没有被压下的条目时什么都不加。"""
    return f"（过去 {seconds} 秒内另有 {count} 条同类被{what}）" if count else ""


# ---------------------------------------------------------------- 绑定
def _read_binding() -> dict:
    try:
        with open(BINDING_PATH, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    bot_qq, master_qq = _norm(data.get("bot_qq")), _norm(data.get("master_qq"))
    if not (_QQ.fullmatch(bot_qq) and _QQ.fullmatch(master_qq)) or bot_qq == master_qq:
        return {}
    return {"bot_qq": bot_qq, "master_qq": master_qq}


# 绑定文件的缓存。key 是文件的 mtime、大小和 inode，None 表示文件不存在。
_cache: dict = {"key": None, "binding": {}, "at": 0.0}

# 缓存最长有效期。光看文件状态不够：实测在 Docker Desktop 的目录挂载上，两次保存如果落在同一个系统
# 时钟刻度里、内容长度又相同，mtime、大小、inode 全都不会变（AstrBot 自己保存插件配置就能复现）。
# 那样守卫会一直用旧绑定，看起来一切正常。所以再加一道时间上限：就算文件状态看不出来，最多这么久
# 也重读一次。
_CACHE_TTL_SECONDS = 2.0


def load_binding(fresh: bool = False) -> dict:
    """返回 {"bot_qq": "...", "master_qq": "..."}，或返回 {} 表示未绑定。

    读不到、JSON 坏了、不是 5~11 位纯数字、两个号相同，都返回 {}。
    按文件 mtime 缓存：文件没变就不重读；文件变了就重读；文件状态没变但缓存超过
    _CACHE_TTL_SECONDS 没更新，也重读。不永久缓存，所以控制台改了绑定，不用重启就生效。
    fresh=True：跳过缓存，按文件现在的状态重读一遍，并刷新缓存。给「要把现状写到别处」的调用方用
    （vl_guard 的状态文件）：绑定刚保存、文件状态又看不出变化时，缓存里可能还是旧的。
    """
    global _cache
    try:
        st = os.stat(BINDING_PATH)
    except OSError:
        key = None                      # 文件不存在。stat 每次都做，所以文件一出现立刻就能发现
    else:
        key = (st.st_mtime_ns, st.st_size, st.st_ino)
    now = _clock()
    if not fresh and key == _cache["key"] and now - _cache["at"] < _CACHE_TTL_SECONDS:
        return dict(_cache["binding"])
    binding = _read_binding() if key is not None else {}
    if key is not None and not binding:
        _log_throttled(("binding", "-", "无效"), lambda count, seconds: _log.warning(
            "QQ 守卫：绑定文件 %s 无效，按未绑定处理。需要 5 到 11 位纯数字的小号和主号，且两者不同。%s",
            BINDING_PATH, _suppressed(count, seconds, "告警")))
    _cache = {"key": key, "binding": binding, "at": now}
    return dict(binding)


# ---------------------------------------------------------------- 规则
def inbound_allowed(b: dict, payload: dict) -> tuple[bool, str]:
    """入站事件是否放行。返回（是否放行，原因）。任何一条不满足就拒绝。

    放行的只有：心跳等元事件；主号发来的好友私聊；主号在私聊里的通知事件（戳一戳、撤回等）。
    群消息、群临时会话、别的好友、小号自己在别处发出的消息、加好友和加群请求，一律拒绝。
    """
    if not isinstance(payload, dict):
        return False, "事件不是对象"
    post_type = _norm(payload.get("post_type"))
    if post_type == "meta_event":
        return True, "心跳或生命周期事件"      # 拦掉它，连接状态会出问题
    if not b:
        return False, "未绑定主号"
    if _norm(payload.get("self_id")) != b["bot_qq"]:
        return False, "登录的不是绑定的小号"
    if post_type == "message_sent":
        return False, "小号自己在别处发出的消息"

    user_id = _norm(payload.get("user_id"))
    is_master = bool(user_id) and user_id == b["master_qq"]
    in_group = bool(_norm(payload.get("group_id")))
    if post_type == "message":
        if _norm(payload.get("message_type")) != "private":
            return False, "不是私聊消息（群消息等）"
        if in_group:
            return False, "带群号的私聊，是群临时会话"
        if _norm(payload.get("sub_type")) != "friend":
            return False, "不是好友发来的私聊"
        if not is_master:
            return False, "不是主号发来的私聊"
        return True, "主号的私聊"
    if post_type == "notice":
        if not is_master:
            return False, "不是主号的通知事件"
        if in_group:
            return False, "带群号的通知事件"
        return True, "主号的通知事件"
    if post_type == "request":
        return False, "加好友或加群请求"
    return False, "其它事件"


def outbound_allowed(b: dict, action: str, params: dict, connected_ids: set[str]) -> tuple[bool, str]:
    """出站动作是否放行。返回（是否放行，原因）。默认拒绝，只放行白名单。

    前置检查，任何一条不满足则所有动作都拒绝：已绑定；当前连接的 QQ 号恰好是绑定的小号
    （没有连接、多个连接、或连的不是小号都不行）；参数里指定了 self_id 时它必须等于小号。

    通过前置检查后先查明确拒绝的动作和登录凭据；然后是白名单：发给主号
    的私聊（含标记已读）、小号自己的在线状态、读主号的私聊记录、逐个点名的只读查询、
    以及三个逐参数校验的私聊小动作（点赞、贴表情、撤回）。其余一律拒绝。
    """
    name = _norm(action).lower()
    p = params if isinstance(params, dict) else {}
    if not b:
        return False, "未绑定主号"
    connected = {_norm(x) for x in (connected_ids or ())}
    if connected != {b["bot_qq"]}:
        return False, f"当前连接的不是绑定的小号（共 {len(connected)} 个连接）"
    if "self_id" in p and _norm(p["self_id"]) != b["bot_qq"]:
        return False, "指定的账号不是绑定的小号"

    if name in EXPLICIT_DENY:
        return False, "明确拒绝：" + EXPLICIT_DENY[name]
    if _CREDENTIAL.search(name):
        return False, "取登录凭据的动作"

    to_master = _norm(p.get("user_id")) == b["master_qq"]
    if name in _TO_MASTER or name == "send_msg":
        if bool(_norm(p.get("group_id"))):
            return False, "带群号"
        if not to_master:
            return False, "不是发给主号的"
        if name == "send_msg" and _norm(p.get("message_type")).lower() not in ("", "private"):
            return False, "不是私聊消息"
        return True, _TO_MASTER.get(name, "回复主号的正常通道")
    if name == _SET_ONLINE_STATUS:
        extra = sorted(set(p) - {"self_id"} - _ONLINE_STATUS_PARAMS)
        if extra:
            return False, "在线状态只接受 status、ext_status、battery_status，多带了：" + "、".join(extra)
        if not all(_is_number(p[field]) for field in p if field in _ONLINE_STATUS_PARAMS):
            return False, "在线状态的三个参数只能是数字"
        return True, "只改小号自己的在线状态"
    if name == _FRIEND_HISTORY:
        if bool(_norm(p.get("group_id"))) or _norm(p.get("user_id")) != b["master_qq"]:
            return False, "只能读取主号的私聊记录"
        return True, "读取主号的私聊记录"
    if name == _SEND_LIKE:
        # 给主号名片点赞：只许主号、不许群号、次数 1~10 的整数（协议端单次上限就是 10）
        extra = sorted(set(p) - _SEND_LIKE_PARAMS)
        if extra:
            return False, "send_like 只接受 user_id 和 times，多带了：" + "、".join(extra)
        if bool(_norm(p.get("group_id"))):
            return False, "带群号"
        if not to_master:
            return False, "只能给主号点赞"
        if "times" in p:
            if not _is_number(p["times"]) or not 1 <= int(str(p["times"]).strip()) <= _SEND_LIKE_MAX:
                return False, f"点赞次数需要在 1 到 {_SEND_LIKE_MAX} 之间"
        return True, "给主号的名片点赞"
    if name in (_EMOJI_LIKE, _DELETE_MSG):
        # 贴表情回应 / 撤回：只许作用于最近见过的消息 ID（主号发来的私聊，或小号刚发出去的）
        allowed_params = _EMOJI_LIKE_PARAMS if name == _EMOJI_LIKE else _DELETE_MSG_PARAMS
        extra = sorted(set(p) - allowed_params)
        if extra:
            return False, (f"{name} 只接受 message_id" + (" 和 emoji_id" if name == _EMOJI_LIKE else "")
                           + "，多带了：" + "、".join(extra))
        if bool(_norm(p.get("group_id"))):
            return False, "带群号"
        if not _message_id_is_recent(p.get("message_id")):
            return False, "不是最近见过的消息 ID（只许对主号私聊里刚出现的消息或刚发出去的消息操作）"
        if name == _EMOJI_LIKE and not _EMOJI_ID.fullmatch(_norm(p.get("emoji_id"))):
            return False, "emoji_id 需要是 QQ 表情的数字 ID"
        return True, ("给近期的私聊消息贴表情回应" if name == _EMOJI_LIKE
                      else "撤回近期发到主号私聊里的消息")
    if name in _READ_ONLY_ALLOWED:
        return True, "只读查询"
    return False, "不在白名单里"


# ---------------------------------------------------------------- 挂钩
def patch_api_impl(ns: dict) -> None:
    """ns 是 aiocqhttp.api_impl 模块的 vars()。包住两条出站的路：
    WebSocketReverseApi.call_action（按规则检查）和 HttpApi.call_action（整个封死）。
    两条各管各的：一条已经包过不影响另一条。"""
    cls = ns.get("WebSocketReverseApi")
    original = getattr(cls, "call_action", None)
    if not callable(original):
        raise GuardPatchError("找不到 aiocqhttp.api_impl.WebSocketReverseApi.call_action，aiocqhttp 的结构可能变了")

    if not getattr(original, "__vl_guard__", False):   # 已经包过，不重复包
        @functools.wraps(original)
        async def call_action(self, action, **params):
            clients = getattr(self, "_api_clients", None) or {}
            allowed, reason = outbound_allowed(load_binding(), action, params, set(clients))
            if not allowed:
                action_name = _norm(action).lower() or "（空）"
                target = params.get("user_id") or params.get("group_id")
                _log_throttled(("out", action_name, reason), lambda count, seconds: _log.warning(
                    "QQ 守卫拒绝出站动作 %s，目标尾号 %s。原因：%s%s",
                    action_name, _tail(target), reason, _suppressed(count, seconds, "拒绝")))
                raise GuardDenied(reason)
            result = await original(self, action, **params)
            # 发出去的私聊消息记下它的 ID：之后「撤回」只许作用于这些刚发出去的消息
            if _norm(action).lower() in ("send_private_msg", "send_msg"):
                try:
                    mid = None
                    if isinstance(result, dict):
                        mid = result.get("message_id")
                        if mid is None and isinstance(result.get("data"), dict):
                            mid = result["data"].get("message_id")
                    if mid is not None:
                        _remember_message_id(mid)
                except Exception:                       # noqa: BLE001 —— 记不住也不能影响这条消息本身
                    pass
            return result

        call_action.__vl_guard__ = True
        cls.call_action = call_action
        _log.info("QQ 守卫已接入出站口：aiocqhttp.api_impl.WebSocketReverseApi.call_action")

    # HTTP 那条路整个封死：只要走到这里就拒绝，不去调用原来的实现。
    # 单元测试用的假命名空间里没有 HttpApi，那就跳过；镜像构建和容器级验收会另外断言它已被包上。
    http_cls = ns.get("HttpApi")
    http_original = getattr(http_cls, "call_action", None) if http_cls is not None else None
    if callable(http_original) and not getattr(http_original, "__vl_guard__", False):
        @functools.wraps(http_original)
        async def http_call_action(self, action, **params):
            action_name = _norm(action).lower() or "（空）"
            _log_throttled(("http", action_name), lambda count, seconds: _log.warning(
                "QQ 守卫拒绝经 HTTP API 发出的动作 %s：这条路不经过出站检查，一律不放行。%s",
                action_name, _suppressed(count, seconds, "拒绝")))
            raise GuardDenied("禁止通过 HTTP API 绕过守卫")

        http_call_action.__vl_guard__ = True
        http_cls.call_action = http_call_action
        _log.info("QQ 守卫已封住 HTTP 通道：aiocqhttp.api_impl.HttpApi.call_action")


def patch_cqhttp(ns: dict) -> None:
    """ns 是 aiocqhttp 包的 globals()。包装 ns["CQHttp"]._handle_event，不通过的入站事件直接丢弃。"""
    cls = ns.get("CQHttp")
    original = getattr(cls, "_handle_event", None)
    if not callable(original):
        raise GuardPatchError("找不到 aiocqhttp.CQHttp._handle_event，aiocqhttp 的结构可能变了")
    if getattr(original, "__vl_guard__", False):
        return

    @functools.wraps(original)
    async def _handle_event(self, payload):
        allowed, reason = inbound_allowed(load_binding(), payload)
        if not allowed:
            known = payload if isinstance(payload, dict) else {}
            post_type = _norm(known.get("post_type")) or "（无类型）"
            peer = known.get("user_id") or known.get("group_id")
            # 没绑定、或登录的不是绑定的那个号，是配置出了问题：她会谁都不回，而 AstrBot 自己不报错。
            # 这两种按告警记；其余（群消息、别的好友、加好友请求等）是日常拦截，按信息记。
            write = _log.warning if reason in _CONFIG_PROBLEMS else _log.info
            _log_throttled(("in", post_type, reason), lambda count, seconds: write(
                "QQ 守卫丢弃入站事件 %s，对方尾号 %s。原因：%s%s",
                post_type, _tail(peer), reason, _suppressed(count, seconds, "丢弃")))
            return None
        # 放行的主号私聊消息记下它的 ID：之后「贴表情回应」「撤回」只许作用于这些刚出现过的消息
        known = payload if isinstance(payload, dict) else {}
        if _norm(known.get("post_type")) == "message":
            try:
                _remember_message_id(known.get("message_id"), inbound=True)
            except Exception:                           # noqa: BLE001 —— 记不住也不能影响这条消息本身
                pass
        return await original(self, payload)

    _handle_event.__vl_guard__ = True
    cls._handle_event = _handle_event
    _log.info("QQ 守卫已接入入站口：aiocqhttp.CQHttp._handle_event")
