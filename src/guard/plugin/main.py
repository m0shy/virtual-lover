# -*- coding: utf-8 -*-
"""vl_guard：QQ 安全守卫的插件这一层——第二道防线，加上产品的默认值。

第一道防线在 aiocqhttp 里（src/guard/vl_qq_guard.py，构建镜像时接进去的）。它不经过任何插件，
在面板里停用本插件也关不掉它。这个插件做五件事：

  1. 加载时自检：第一道防线还在不在。不在就写一条醒目的错误日志，状态文件里也标出来。
  2. 状态文件：/AstrBot/data/vl_guard_status.json。加载时写一次，之后每 60 秒刷新。它是给控制台
     显示绑定和守卫状态用的；控制台要记得看写入时间，超过了两三分钟就该当作过期。
  3. 第二道入站检查：用最高优先级的监听器，把「是不是主号发来的私聊」再核对一遍，连 AstrBot 收到的
     原始事件也核对。第一道防线已经丢掉的事件根本到不了这里，所以这里真拦下了什么，就说明第一道
     出了问题。
  4. 产品默认值：独立记录每个完成的步骤；已有版本 1 完成标记时不重置用户选择。
  5. 交给模型之前的最后一道把关：每次请求模型之前，把陪伴插件的递话工具拿掉；默认也把 AstrBot
     内置的两个主动工具（给别的会话发消息、建定时任务）拿掉，配置里明确允许时才留。

这个插件不做的事：
  - 不「自动修复」第一道防线。它不在了只报告，修复靠重新运行 安装.bat。
  - 不写陪伴插件自己的配置库。它的递话开关、工具档位、网页直读是窗口级设置，存在它自己的
    数据库里，要从这里去写就得绕过它的授权。发给第三方的递话由第一道防线在出站口拦住。
  - 第二道入站检查不是绝对的闸门：一个会话如果指定了插件白名单且不含本插件，AstrBot 会把
    本插件的监听器筛掉。真正的闸门是第一道防线。
"""
from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import aiocqhttp
import aiocqhttp.api_impl
import vl_qq_guard
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.platform import MessageType
from astrbot.api.star import Context, Star, register

from . import policy  # AstrBot 把插件目录当包加载；规则本身是可以单独测的纯 Python

STATUS_PATH = Path("/AstrBot/data/vl_guard_status.json")
STATUS_INTERVAL_SECONDS = 60
# 产品默认值应用过一次就记下这个版本号。以后要新增或修改默认值，把它加一，才会再应用一次。
DEFAULTS_VERSION = "1"
QQ_PLATFORM = "aiocqhttp"

# 默认停用联网搜索和 QQ 办公。QQ 办公只能经控制台显式授权。
PLUGINS_OFF_BY_DEFAULT = ("astrbot_plugin_anysearch", "vl_dsh")
# 默认停用的记忆工具：改写核心记忆、删笔记、调整关系分量。其余记忆工具照常开着。
TOOL_OWNER = "astrbot_plugin_memory_companion"
TOOLS_OFF_BY_DEFAULT = ("memory_companion_core_memory", "memory_companion_note_delete",
                       "memory_companion_person_weight")
# AstrBot 内置的两个主动工具（send_message_to_user、future_task）故意不写进上面这张清单：实测过，用
# deactivate_llm_tool_async 停用它们当时生效，但 AstrBot 不保存内置工具的停用状态，容器重启后就复原。
# 所以改成每次请求模型之前把它们从交给模型的清单里拿掉，见 prune_tools。
COMPANION_PLUGIN = "astrbot_plugin_private_companion"


def _tail(value) -> str:
    """QQ 号只留后 4 位。状态文件是给界面显示用的，不写完整号码。"""
    text = str(value if value is not None else "").strip()
    return text[-4:] if len(text) >= 4 else ""


def _version(distribution: str) -> str:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def guard_present() -> bool:
    """第一道防线的三个挂钩点是不是都还在：入站口、反向连接的出站口、HTTP 那条出站的路。
    和入口脚本的启动自检是同一口径——少任何一个都算守卫不在了。"""
    return bool(getattr(aiocqhttp.CQHttp._handle_event, "__vl_guard__", False)
                and getattr(aiocqhttp.api_impl.WebSocketReverseApi.call_action, "__vl_guard__", False)
                and getattr(aiocqhttp.api_impl.HttpApi.call_action, "__vl_guard__", False))


def constraint_active() -> bool:
    """镜像是不是用 PIP_CONSTRAINT 钉住了 aiocqhttp 的版本：环境变量指向的文件存在，并且里面提到它。"""
    path = os.environ.get("PIP_CONSTRAINT") or ""
    try:
        return bool(path) and Path(path).is_file() and "aiocqhttp" in Path(path).read_text(encoding="utf-8")
    except OSError:
        return False


@register("vl_guard", "Virtual-lover", "QQ 安全守卫：第二道防线 + 产品默认值", "0.1.0")
class VlGuardPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | dict | None = None):
        super().__init__(context)
        self.config = config or {}
        self.guard_ok = False
        self._status_task: asyncio.Task | None = None
        self._pruned_log: set = set()

    async def initialize(self) -> None:
        self.guard_ok = guard_present()
        if not self.guard_ok:
            logger.error("QQ 守卫没有生效，她现在可能会回复任何人")
        if not bool(self.config.get("allow_proactive_tools", False)):
            logger.info("vl_guard：主动工具 " + "、".join(policy.PROACTIVE_TOOLS)
                        + " 默认不交给模型，每次请求之前裁掉（在 AstrBot 的工具表里停用它们不管用，重启就复原）")
        self.write_status()
        self._status_task = asyncio.create_task(self._status_loop(), name="vl_guard_status")

    async def terminate(self) -> None:
        """停掉后台的状态刷新，并等它真的停下来。只 cancel 不等的话，任务还挂在事件循环里，插件重载时
        会留下「任务已销毁但没跑完」的告警。只收尾，不动任何守卫判定。"""
        task, self._status_task = self._status_task, None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            # 等到了我们要的结果（后台任务被取消）；但如果被取消的是本方法自己（比如停机时带超时等它），
            # 就得照常往上抛。Python 3.11 起能直接问本任务有没有待处理的取消请求；更早的版本退而看
            # 后台任务是不是真的结束了。
            me = asyncio.current_task()
            cancelled_from_outside = me.cancelling() > 0 if hasattr(me, "cancelling") else not task.done()
            if cancelled_from_outside:
                raise
        except Exception as e:                # noqa: BLE001 —— 收尾不能因为写日志失败而中断
            logger.warning(f"vl_guard 停后台任务时出错：{e!r}")
        self._pruned_log.clear()              # 「这套被裁的工具已经记过日志」的清单不跨重载保留

    # ---------------------------------------------------------------- 状态文件
    def connected_tails(self) -> list[str]:
        """当前连着的 QQ 号的后 4 位。拿不到就返回空列表。"""
        tails: set[str] = set()
        manager = getattr(self.context, "platform_manager", None)
        for platform in getattr(manager, "platform_insts", None) or []:
            try:
                if platform.meta().name != QQ_PLATFORM:
                    continue
                clients = getattr(getattr(platform, "bot", None), "_wsr_api_clients", None) or {}
            except Exception:
                continue
            tails.update(_tail(client) for client in clients)
        return sorted(tails)

    def write_status(self) -> dict:
        """把守卫和绑定的现状写成状态文件。先写临时文件再换上去，控制台不会读到写了一半的内容。

        绑定不走缓存：一键绑定是 AstrBot 写完插件配置就热重载本插件，加载时的这次写入紧跟在保存之后。
        实测两次保存落在同一个时钟刻度、内容长度又相同时，文件的 mtime、大小、inode 都不变（见
        vl_qq_guard 里对缓存的说明），守卫的缓存里就还是旧绑定——照抄进状态文件，控制台会在绑定
        之后的两秒里显示成「未绑定」或「登录的不是绑定的小号」。
        """
        binding = vl_qq_guard.load_binding(fresh=True)
        connected = self.connected_tails()
        now = time.time()
        state = {
            "guard_ok": self.guard_ok,
            "bound": bool(binding),
            "bot_qq_tail": _tail(binding.get("bot_qq")),
            "master_qq_tail": _tail(binding.get("master_qq")),
            "connected_tails": connected,
            "connected_count": len(connected),
            "astrbot_version": _version("astrbot"),
            "aiocqhttp_version": _version("aiocqhttp"),
            "constraint_active": constraint_active(),
            "written_at": int(now),
            "written_at_text": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        }
        tmp = STATUS_PATH.with_name(STATUS_PATH.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, STATUS_PATH)
        return state

    async def _status_loop(self) -> None:
        while True:
            await asyncio.sleep(STATUS_INTERVAL_SECONDS)
            try:
                self.write_status()
            except Exception as e:
                logger.warning(f"vl_guard 写状态文件失败：{e}")

    # ---------------------------------------------------------------- 第二道入站检查
    @filter.event_message_type(filter.EventMessageType.ALL, priority=sys.maxsize)
    async def second_gate(self, event: AstrMessageEvent):
        """只管 QQ 平台的消息事件。条件与第一道防线的入站规则等价：已绑定，是好友私聊，
        登录的是绑定的小号，发送者是主号；另外核对 AstrBot 收到的原始事件，并且不许带群号。
        控制台和面板里的本地聊天（webchat）不经过这里。
        """
        if event.get_platform_name() != QQ_PLATFORM:
            return
        binding = vl_qq_guard.load_binding()
        message_obj = getattr(event, "message_obj", None)
        reason = policy.inbound_gate_reason(
            bound=bool(binding), is_friend_message=event.get_message_type() == MessageType.FRIEND_MESSAGE,
            self_id=event.get_self_id(), sender_id=event.get_sender_id(),
            bot_qq=binding.get("bot_qq", ""), master_qq=binding.get("master_qq", ""),
            raw=getattr(message_obj, "raw_message", None), group_id=getattr(message_obj, "group_id", ""))
        if reason is None:
            return
        event.stop_event()
        # 走到这里说明第一道防线漏了。这种事本来就不该发生，所以每次都写，不限流，也不写消息正文。
        logger.error(f"第一道守卫漏过了一个事件：类型 {event.get_message_type()}，"
                     f"对方尾号 {_tail(event.get_sender_id()) or '未知'}。原因：{reason}")

    # ---------------------------------------------------------------- 交给模型之前的把关
    @filter.on_llm_request(priority=-999999)
    async def prune_tools(self, event: AstrMessageEvent, req):
        """请求模型之前的最后一个钩子。陪伴插件是在优先级 250000 的钩子里按会话临时追加工具的，
        AstrBot 按优先级从高到低执行，所以这里一定要排在它后面，才能拿到最终的清单再裁。
        规则见 policy.py。只动交给模型的这份清单，不改 AstrBot 的工具表。"""
        tool_set = getattr(req, "func_tool", None)
        tools = list(getattr(tool_set, "tools", None) or [])
        if not tools:
            return
        allow_proactive = bool(self.config.get("allow_proactive_tools", False))
        if allow_proactive and policy.in_quiet_hours(str(self.config.get("proactive_quiet_hours") or "")):
            allow_proactive = False
            if "quiet_hours" not in self._pruned_log:
                self._pruned_log.add("quiet_hours")
                logger.info("vl_guard：当前在免打扰时段，主动消息工具本次不交给模型")
        kept, removed = [], []
        for tool in tools:
            name = str(getattr(tool, "name", "") or "")
            if policy.should_prune_tool(name, policy.is_companion_tool(tool), allow_proactive):
                removed.append(name)
            else:
                kept.append(tool)
        if not removed:
            return
        remove = getattr(tool_set, "remove_tool", None)
        if callable(remove):                             # AstrBot 自己的方法：原地移除，别的不动
            for name in removed:
                remove(name)
        else:                                            # 将来 AstrBot 改了结构时的退路
            tool_set.tools = kept
        signature = tuple(sorted(removed))
        if signature not in self._pruned_log:            # 同一套被拦的工具只记一次，不每次请求都刷
            self._pruned_log.add(signature)
            logger.info("vl_guard：这些工具没有交给模型：" + "、".join(signature))

    # ---------------------------------------------------------------- 产品默认值
    @filter.on_astrbot_loaded()
    async def on_loaded(self):
        # 这时平台适配器已经在启动了，状态文件里可以带上连接信息
        try:
            self.write_status()
        except Exception as e:
            logger.warning(f"vl_guard 写状态文件失败：{e}")
        if str(self.config.get("defaults_version") or "").strip() == DEFAULTS_VERSION:
            return
        await self.apply_product_defaults()

    async def apply_product_defaults(self) -> None:
        if self.config.get("defaults_version") == DEFAULTS_VERSION:
            return
        raw = self.config.get("defaults_steps")
        done = {key for key in raw if isinstance(key, str)} if isinstance(raw, list) else set()
        steps = [*(('plugin:' + n, self.turn_plugin_off, (n,)) for n in PLUGINS_OFF_BY_DEFAULT),
                 *(('tool:' + n, self.turn_tool_off, (n,)) for n in TOOLS_OFF_BY_DEFAULT),
                 ('news', self.turn_companion_news_off, ())]
        for key, step, args in steps:
            if key in done:
                continue
            try:
                if not await step(*args):
                    logger.error(f"vl_guard：默认值 {key} 未完成；下次仅重试未完成项")
                    continue
                self.config["defaults_steps"] = sorted(done | {key})
                try:
                    self._save_config(self.config)
                except Exception:
                    self.config["defaults_steps"] = sorted(done)
                    raise
                done.add(key)
            except Exception as exc:
                logger.error(f"vl_guard：默认值 {key} 未保存：{type(exc).__name__}")
        if all(key in done for key, _, _ in steps):
            before = self.config.get("defaults_version", "")
            self.config["defaults_version"] = DEFAULTS_VERSION
            try:
                self._save_config(self.config)
            except Exception as exc:
                self.config["defaults_version"] = before
                logger.error(f"vl_guard：默认值已分项保存，但版本记录未保存：{type(exc).__name__}")

    @staticmethod
    def _save_config(config) -> None:
        save = getattr(config, "save_config", None)
        if not callable(save):
            raise RuntimeError("No persistent plugin config")
        save()

    def failed_to_load(self, name: str) -> bool:
        """插件目录在、但这一次没加载成功。这时没法停用它、也拿不到它的工具和配置。
        AstrBot 的插件管理器按目录名记着这些插件（failed_plugin_dict）；这也是 AstrBot 的内部属性，
        升级 AstrBot 时要复核。"""
        manager = getattr(self.context, "_star_manager", None)
        return name in (getattr(manager, "failed_plugin_dict", None) or {})

    async def turn_plugin_off(self, name: str) -> bool:
        """插件级停用：指令和工具一起关掉。AstrBot 把停用的插件记在它的数据库里（data/data_v4.db
        的 preferences 表，键 inactivated_plugins），重启以后仍然停用；用户以后想用了可以自己打开。"""
        star = self.context.get_registered_star(name)
        if star is None:
            return not self.failed_to_load(name)
        if not star.activated:
            return True
        manager = getattr(self.context, "_star_manager", None)
        if manager is None:
            return False
        await manager.turn_off_plugin(name)
        return not star.activated

    def tool_is_active(self, name: str) -> bool | None:
        """工具现在是开着的吗。找不到这个工具时返回 None。"""
        tools = getattr(getattr(self.context, "provider_manager", None), "llm_tools", None)
        tool = tools.get_func(name) if tools is not None else None
        return None if tool is None else bool(tool.active)

    async def turn_tool_off(self, name: str) -> bool:
        """逐个停用记忆工具。AstrBot 把停用的工具名记在同一张表的 inactivated_llm_tools 里，
        插件下次加载时会按它恢复状态，所以重启以后仍然是停用的。"""
        active = self.tool_is_active(name)
        if active is None:
            return not self.failed_to_load(TOOL_OWNER)
        return not active or await self.context.deactivate_llm_tool_async(name)

    async def turn_companion_news_off(self) -> bool:
        """关掉陪伴插件的资讯来源（RSS、热点榜）。它的后台维护靠这个来源，来源关了维护就停了。
        这是它对外的配置项，走 AstrBot 的配置对象写入。
        """
        star = self.context.get_registered_star(COMPANION_PLUGIN)
        config = getattr(star, "config", None) if star is not None else None
        if config is None:
            if star is None and self.failed_to_load(COMPANION_PLUGIN):
                logger.error(f"vl_guard：{COMPANION_PLUGIN} 装了但没加载成功，没法关它的资讯来源，下次启动再核对")
                return False
            logger.info(f"vl_guard：没有装 {COMPANION_PLUGIN} 或它没有配置，不用关资讯")
            return True
        news = config.get("news")
        if not isinstance(news, dict):
            logger.error(f"vl_guard：{COMPANION_PLUGIN} 的配置里没有 news 这一组，没法关资讯")
            return False
        if news.get("source_kind") == "disabled":
            return True
        config["news"] = {**news, "source_kind": "disabled"}
        try:
            self._save_config(config)
        except Exception:
            config["news"] = news
            raise
        logger.info("已按产品默认关闭 陪伴插件的资讯来源")
        return True
