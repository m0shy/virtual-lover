# -*- coding: utf-8 -*-
"""vl_qq_native：QQ 原生互动插件——让伴生体在主号私聊里会贴表情、发表情包、戳一戳、点赞、发图。

这个目录是源码。构建管家镜像时它被带进镜像（docker/astrbot.Dockerfile），容器每次启动时
由镜像的入口脚本对齐到插件目录（docker/sync_plugins.py）；不经过 data/。

职责边界：
  - 只提供五个小动作工具：qq_react_emoji / qq_send_sticker / qq_poke_master / qq_send_like /
    qq_send_local_image。没有「给任何号码发消息」之类的通用工具——群聊和别人，从这里就到不了。
  - 只在主号私聊里生效：以 vl_qq_guard 的绑定为准（和电脑助手同一套门）；非主号、群聊一律拒绝。
  - 贴表情的目标消息 ID 取自守卫的「近期消息」缓存（主号刚发来的私聊、或刚发出去的消息）；
    协议层的出站守卫还会再查一遍——越界的动作在这里就会被拒，插件只是如实转述。
  - 素材库与相册都在 /AstrBot/data/media/ 下（宿主机 data/astrbot/media/，经 compose 的
    data/astrbot 挂载进容器）：发表情包从 stickers/ 挑，发图从 images/ 挑；两个目录都只按
    文件名取，绝不接受路径——目录穿越从工具参数这一层就不可能。
  - 失败如实：素材库空着就退回 QQ 自带小黄脸；戳一戳在冷却里、赞用完了，都如实告诉模型，
    让它转告主人，而不是假装成功。

表情 ID 映射取自 NapCat 自带的 face_config.json（research/NapCatQQ/packages/napcat-core/external/
face_config.json，2026-11-28 导出核对），全部是它自己声明承认的经典表情 ID。

工具的注册、事件模型见 vl_dsh（同一个骨架）。本插件不依赖 aiohttp。
"""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Face, Image
from astrbot.api.star import Context, Star, register

try:
    from vl_qq_guard import load_binding, recent_master_message_id
except ImportError:                              # 宿主机上单独跑测试：按未绑定处理，五个工具全都不放行
    load_binding = None
    recent_master_message_id = None

FRIEND = "FriendMessage"
NO_MASTER = "尚未绑定主号，QQ 原生互动拒绝工作"
NO_CLIENT = "这一路拿不到 QQ 协议端（不是 QQ 私聊消息），已拒绝"

STICKERS_DIR = Path("/AstrBot/data/media/stickers")
IMAGES_DIR = Path("/AstrBot/data/media/images")
META_NAME = "meta.json"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
META_MAX_BYTES = 256 * 1024
POKE_ACTION = "friend_poke"              # NapCat 的戳一戳动作（research/NapCatQQ 的 packet/SendPoke.ts）

# 情绪 → QQ 经典表情 ID。全部取自 NapCat 自带的 face_config.json（QSid），在它那边渲染和贴表情都认这张表
EMOTION_FACES = {
    "开心": 14, "微笑": 14, "呲牙": 13,
    "赞": 76, "点赞": 76, "喜欢": 66, "爱心": 66,
    "笑哭": 182, "害羞": 6, "委屈": 106, "无语": 462,
    "抱抱": 222, "拥抱": 49, "惊讶": 0, "惊呆": 0,
    "大哭": 9, "流泪": 5, "疑问": 32, "疑惑": 32,
    "睡": 8, "晚安": 8, "困": 25,
    "得意": 4, "偷笑": 20, "可爱": 21, "坏笑": 101, "白眼": 22,
}


@register(
    "vl_qq_native",
    "Virtual-lover",
    "QQ 原生互动（主号私聊五小动作）：贴表情回应、表情包、戳一戳、名片赞、本机图片。",
    "0.1.0",
)
class VlQqNativePlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | dict | None = None):
        super().__init__(context)
        self.config = config or {}
        self._poke_at = 0.0                      # 上一次戳一戳的时间（monotonic）
        self._like_day = ""                      # 点赞计数所属的日期（本地时区）
        self._like_sent = 0                      # 今天已经赞出去多少次

    async def terminate(self) -> None:
        """没有要清理的外部资源：连接都是按次即用即弃的。这里只把计数清掉，重载插件后重新计。"""

    # ---------------- 门：启用 + 主号私聊（与 vl_dsh 同一套，但不再有第二个白名单） ----------------
    def _gate(self, event: AstrMessageEvent) -> str | None:
        """返回拒绝理由；None=放行。群聊拒绝 + 非主号拒绝，绑定以安全守卫为准。"""
        if not self._cfg_bool("enabled", True):
            return "QQ 原生互动未启用（插件配置里可开）"
        if str(getattr(event, "message_type", "") or "") != FRIEND:
            return "QQ 原生互动只在主号私聊里，群里不给用哦"
        master = self._bound_master()
        if not master:
            return NO_MASTER
        if str(event.get_sender_id() or "") != master:
            return "QQ 原生互动只听主号的"
        return None

    @staticmethod
    def _bound_master() -> str:
        """安全守卫里绑定的主号（守卫随镜像装在 site-packages 根目录，容器里一定能导入）。"""
        if load_binding is None:
            return ""
        try:
            return str((load_binding() or {}).get("master_qq") or "").strip()
        except Exception as e:                   # noqa: BLE001 —— 读不到绑定就当作没绑定
            logger.warning(f"[vl_qq_native] 读不到安全守卫的绑定：{e!r}")
            return ""

    def _cfg_bool(self, key: str, default: bool) -> bool:
        v = self.config.get(key, default)
        return str(v).lower() in ("1", "true", "yes", "on") if isinstance(v, str) else bool(v)

    def _cfg_int(self, key: str, default: int, low: int, high: int) -> int:
        try:
            v = int(self.config.get(key, default))
        except (TypeError, ValueError):
            v = default
        return max(low, min(high, v))

    # ---------------- 基础动作 ----------------
    @staticmethod
    async def _bot_action(event: AstrMessageEvent, action: str, **params):
        """经当前事件里的 QQ 协议端发一个动作。出站守卫在协议层把关，被拒时异常如实抛上来。"""
        client = getattr(event, "bot", None)
        call = getattr(client, "call_action", None)
        if not callable(call):
            raise RuntimeError(NO_CLIENT)
        return await call(action, **params)

    async def _send_chain(self, event: AstrMessageEvent, chain: list) -> None:
        """把一串消息段发到当前这条主号私聊里。"""
        await event.send(MessageChain(chain=chain))

    def _like_budget_left(self) -> int:
        today = time.strftime("%Y-%m-%d")
        if today != self._like_day:
            self._like_day, self._like_sent = today, 0
        cap = self._cfg_int("like_daily_cap", 20, 0, 100)
        return max(0, cap - self._like_sent)

    # ---------------- 素材库 ----------------
    @staticmethod
    def _safe_name(name: str, what: str) -> str:
        """素材文件名只许是「安全字符 + 允许的扩展名」；路径、空白、目录穿越在这里就拦下。"""
        text = str(name or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", text):
            raise ValueError(f"{what}文件名只许用字母、数字、点、横线和下划线（不带路径）：{text[:60] or '（空）'}")
        if Path(text).suffix.lower() not in IMAGE_EXTS:
            raise ValueError(f"{what}只支持 " + "、".join(sorted(IMAGE_EXTS)) + "：text")
        return text

    @classmethod
    def _pick_sticker(cls, emotion: str, name: str) -> Path:
        """按情绪标签或文件名从素材库挑一张。挑不出就抛 LookupError，调用方退回小黄脸。"""
        root = STICKERS_DIR
        if not root.is_dir():
            raise LookupError("stickers")
        tags = {}
        try:
            tags = json.loads((root / META_NAME).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            tags = {}
        if not isinstance(tags, dict):
            tags = {}
        files = [p for p in root.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
        if not files:
            raise LookupError("stickers")
        wanted = str(emotion or "").strip()
        by_name = [p for p in files if name and name.lower() in p.name.lower()]
        by_tag = [p for p in files if wanted and str((tags.get(p.name) or {}).get("emotion") or "") == wanted]
        by_filename = [p for p in files if wanted and wanted in p.stem]
        pool = by_tag or by_name or by_filename or (files if not wanted else [])
        if not pool:
            raise LookupError("emotion")
        return random.choice(pool)

    # ---------------- 五个工具 ----------------
    @filter.llm_tool(name="qq_react_emoji")
    async def qq_react_emoji(self, event: AstrMessageEvent, emotion: str):
        """给主人刚发的那条 QQ 消息贴一个表情回应（消息旁边的小表情）。想对主人刚说的话表达态度时用。

        Args:
            emotion (str): 情绪。支持 开心/赞/爱心/笑哭/委屈/抱抱/惊讶/无语/害羞/大哭/疑问/晚安/得意/偷笑/可爱/坏笑/白眼
        """
        bad = self._gate(event)
        if bad:
            return bad
        key = str(emotion or "").strip()
        face_id = EMOTION_FACES.get(key)
        if face_id is None:
            return f"「{key[:12]}」不在支持的情绪里：{ '、'.join(sorted(set(EMOTION_FACES))) }"
        target = ""
        if recent_master_message_id is not None:
            try:
                target = recent_master_message_id()
            except Exception as e:               # noqa: BLE001 —— 读不到缓存就走事件的这条消息
                logger.warning(f"[vl_qq_native] 读不到守卫的近期消息缓存：{e!r}")
        if not target:
            target = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
        if not str(target).strip():
            return "现在没有可回应的消息——主人最近没有发过私聊消息"
        try:
            await self._bot_action(event, "set_msg_emoji_like", message_id=target, emoji_id=str(face_id))
        except Exception as e:                   # noqa: BLE001 —— 守卫或协议端拒绝：如实转述
            return f"贴表情没有成功：{str(e)[:120]}"
        return f"已在主人的消息上贴了表情回应（{key}）"

    @filter.llm_tool(name="qq_send_sticker")
    async def qq_send_sticker(self, event: AstrMessageEvent, emotion: str):
        """从表情包素材库挑一张发到 QQ 私聊。想发个表情包活跃气氛、或用表情代替说话时用。

        Args:
            emotion (str): 想表达的情绪标签（如 开心/委屈/摸鱼/晚安/无语）。素材库里打了这个标签的就随机挑一张。
        """
        bad = self._gate(event)
        if bad:
            return bad
        try:
            path = self._pick_sticker(emotion, "")
        except LookupError:
            # 素材库空着、或没有这个标签的：温柔退回 QQ 自带小黄脸，不让模型无话可说
            face_id = EMOTION_FACES.get(str(emotion or "").strip(), 14)
            try:
                await self._send_chain(event, [Face(id=face_id)])
            except Exception as e:               # noqa: BLE001
                return f"表情包素材库还没备好，连小黄脸也没发出去：{str(e)[:120]}"
            return f"表情包素材库里还没有「{emotion[:12]}」的图，改发了一个 QQ 自带表情"
        except ValueError as e:
            return str(e)
        try:
            await self._send_chain(event, [Image.fromFileSystem(str(path))])
        except Exception as e:                   # noqa: BLE001
            return f"表情包没有发出去：{str(e)[:120]}"
        return f"已发表情包：{path.name}"

    @filter.llm_tool(name="qq_poke_master")
    async def qq_poke_master(self, event: AstrMessageEvent):
        """在 QQ 里戳一戳主人（会话窗口里的拍一拍动作）。想引起主人注意、撒娇或打招呼时用，别连续用。"""
        bad = self._gate(event)
        if bad:
            return bad
        master = self._bound_master()
        cooldown = self._cfg_int("poke_cooldown_seconds", 60, 0, 3600)
        now = time.monotonic()
        if cooldown and now - self._poke_at < cooldown:
            return f"刚刚才戳过主人，先歇一歇（冷却 {cooldown} 秒）"
        try:
            await self._bot_action(event, POKE_ACTION, user_id=master)
        except Exception as e:                   # noqa: BLE001
            return f"戳一戳没有成功：{str(e)[:120]}"
        self._poke_at = now
        return f"已戳了戳主人（冷却 {cooldown} 秒）"

    @filter.llm_tool(name="qq_send_like")
    async def qq_send_like(self, event: AstrMessageEvent, times: int = 1):
        """给主人的 QQ 名片点赞。想哄主人开心、表达欣赏时用；一次最多 10 个赞，一天有总量上限。

        Args:
            times (int): 点赞次数，1 到 10。省略时按 1 次。
        """
        bad = self._gate(event)
        if bad:
            return bad
        master = self._bound_master()
        try:
            times = int(times)
        except (TypeError, ValueError):
            return "点赞次数要是一个整数"
        times = max(1, min(10, times))
        left = self._like_budget_left()
        if left <= 0:
            return "今天的名片赞已经用完了，明天再来吧"
        times = min(times, left)
        try:
            await self._bot_action(event, "send_like", user_id=master, times=str(times))
        except Exception as e:                   # noqa: BLE001
            return f"点赞没有成功：{str(e)[:120]}"
        self._like_sent += times
        return f"已给主人的名片点了 {times} 个赞（今天这个工具还剩 {self._like_budget_left()} 个）"

    @filter.llm_tool(name="qq_send_local_image")
    async def qq_send_local_image(self, event: AstrMessageEvent, name: str):
        """把本机相册里的图片发给主人。主人想看某张图、或需要展示什么时用。只发文件名，不带路径。

        Args:
            name (str): 相册里的图片文件名（如 cat.png）。只支持 png/jpg/jpeg/gif/webp。
        """
        bad = self._gate(event)
        if bad:
            return bad
        try:
            text = self._safe_name(name, "图片")
        except ValueError as e:
            return str(e)
        path = IMAGES_DIR / text
        try:
            resolved = path.resolve(strict=False)
            resolved.relative_to(IMAGES_DIR.resolve())
        except (OSError, ValueError):
            return "图片路径不对，已拒绝"
        if not resolved.is_file():
            return f"相册里没有叫「{text}」的图片"
        try:
            await self._send_chain(event, [Image.fromFileSystem(str(resolved))])
        except Exception as e:                   # noqa: BLE001
            return f"图片没有发出去：{str(e)[:120]}"
        return f"已把 {text} 发给了主人"
