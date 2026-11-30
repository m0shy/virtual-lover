# -*- coding: utf-8 -*-
"""QQ 安全守卫状态探针（从 server.py 拆出的第二个独立模块）。"""
from __future__ import annotations

import json
import time


def probe_guard(srv) -> dict:
    info = {"guard_ok": None, "bound": False, "bot_qq_tail": "", "master_qq_tail": "", "connected_tails": [],
            "stale": True, "written_at": None, "written_at_text": "", "astrbot_version": "",
            "aiocqhttp_version": "", "constraint_active": None}
    try:
        raw = json.loads(srv.GUARD_STATUS_FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("not an object")
        written_at = float(raw.get("written_at"))
    except (OSError, ValueError, TypeError):
        return {"state": "unknown", "evidence": "尚未读到守卫状态（管家可能刚启动或 vl_guard 未加载）", **info}
    age = max(0, int(time.time() - written_at))
    connected = raw.get("connected_tails")
    tails = [srv._tail_only(x) for x in connected if srv._tail_only(x)] if isinstance(connected, list) else []
    guard_ok = raw.get("guard_ok")
    info.update(
        guard_ok=guard_ok if isinstance(guard_ok, bool) else None,
        bound=raw.get("bound") is True,
        bot_qq_tail=srv._tail_only(raw.get("bot_qq_tail")),
        master_qq_tail=srv._tail_only(raw.get("master_qq_tail")),
        connected_tails=tails[:8],
        stale=age > srv.GUARD_STATUS_MAX_AGE,
        written_at=int(written_at),
        written_at_text=str(raw.get("written_at_text") or ""),
        astrbot_version=str(raw.get("astrbot_version") or ""),
        aiocqhttp_version=str(raw.get("aiocqhttp_version") or ""),
        constraint_active=raw.get("constraint_active") if isinstance(raw.get("constraint_active"), bool) else None,
    )
    if info["guard_ok"] is False:
        state, evidence = "danger", "第一道 QQ 安全守卫未生效，请重新运行 安装.bat 修复"
    elif info["stale"]:
        state, evidence = "warn", f"守卫状态已 {age} 秒未刷新（vl_guard 插件可能被停用）"
    elif not info["bound"]:
        state, evidence = "unbound", "尚未绑定小号和主号——目前不会回复任何 QQ 消息"
    elif tails and info["bot_qq_tail"] not in tails:
        state = "mismatch"
        evidence = f"小号不匹配：绑定尾号 {info['bot_qq_tail']}，实际登录尾号 {'、'.join(tails)}"
    else:
        state, evidence = "ok", f"守护中：仅与主号（尾号 {info['master_qq_tail']}）私聊"
    return {"state": state, "evidence": evidence, **info}
