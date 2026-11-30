"""Authenticated console side of the local, versioned Office bridge."""
from __future__ import annotations

import asyncio
import hmac
import json
import re
import secrets
import stat
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

PROTOCOL = "vl-office/1"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
READ = {"inspect", "calc", "find", "read"}
WRITE = {"export", "transform", "replace_docx", "xlsx_set"}
PLUGIN = "vl_dsh"


def config_path(srv):
    return srv.DATA / "config" / "office" / "settings.json"


def _check_stat(path, *, directory=False):
    st = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not directory and st.st_nlink != 1)):
        raise ValueError("Unsafe office configuration path")
    return st


def load(srv) -> dict | None:
    path = config_path(srv)
    try:
        _check_stat(path.parent, directory=True)
        if _check_stat(path).st_size > 4096:
            raise ValueError("Office configuration too large")
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if (not isinstance(doc, dict) or set(doc) != {"protocol", "read_token", "write_token", "qq_enabled"}
            or doc["protocol"] != PROTOCOL or type(doc["qq_enabled"]) is not bool
            or any(not isinstance(doc[k], str) or not TOKEN.fullmatch(doc[k]) for k in ("read_token", "write_token"))
            or hmac.compare_digest(doc["read_token"], doc["write_token"])):
        raise ValueError("Invalid office configuration")
    return doc


def _err(status: int, text: str) -> JSONResponse:
    return JSONResponse({"code": -1, "message": text}, status_code=status)


def _ok(**data) -> JSONResponse:
    return JSONResponse({"code": 0, "data": data})


async def _bridge(srv, settings: dict, operation: str, payload: dict | None = None) -> tuple[int, dict]:
    try:
        async with srv.client.stream(
            "GET" if payload is None else "POST", f"{srv.OFFICE_URL}/v1/{operation}",
            **({} if payload is None else {"json": payload}), follow_redirects=False, timeout=15,
            headers={"X-VL-Office-Token": settings["write_token"], "X-VL-Office-Protocol": PROTOCOL},
        ) as response:
            if response.is_redirect or response.headers.get("content-type") != "application/json":
                return 502, {}
            body = json.loads(await srv._upstream_bytes(response, 1024 * 1024))
            return response.status_code, body if isinstance(body, dict) else {}
    except (httpx.HTTPError, ValueError, RecursionError):
        return 502, {}


async def probe(srv) -> dict:
    try:
        cfg = await asyncio.to_thread(load, srv)
    except (OSError, ValueError, RecursionError):
        return {"state": "degraded", "evidence": "办公设置无效，已拒绝访问"}
    if cfg is None:
        return {"state": "unconfigured", "evidence": "尚未启用轻办公"}
    code, doc = await _bridge(srv, cfg, "health")
    online = code == 200 and doc.get("ok") is True and doc.get("protocol") == PROTOCOL
    return {"state": "ready" if online else "down", "evidence": "办公桥与专用目录就绪" if online else "新版办公桥未通过校验"}


def build_router(srv) -> APIRouter:
    router = APIRouter(prefix="/api/console/dsh")

    @router.get("/status")
    async def status() -> JSONResponse:
        try:
            cfg = await asyncio.to_thread(load, srv)
        except (OSError, ValueError, RecursionError):
            return _ok(configured=False, qq_enabled=False, state="degraded", evidence="办公设置无效；请保留并检查设置文件。")
        return _ok(configured=cfg is not None, qq_enabled=bool(cfg and cfg["qq_enabled"]), **(await probe(srv)))

    @router.put("/config")
    @srv._serialized("office_settings")
    async def configure(req: Request) -> JSONResponse:
        body, bad = await srv._json_object(req)
        if bad is not None:
            return bad
        if set(body) != {"qq_enabled", "current_token"} or type(body["qq_enabled"]) is not bool:
            return _err(400, "办公目录固定，只可修改是否授权 QQ 只读访问")
        if not srv._check_current_token(body["current_token"]):
            return _err(403, "请用当前控制台口令确认此操作")
        try:
            cfg = await asyncio.to_thread(load, srv)
            _check_stat(config_path(srv).parent, directory=True)
        except (OSError, ValueError, RecursionError):
            return _err(409, "办公设置或路径不可用，已保留原文件")

        new = {"protocol": PROTOCOL, "read_token": secrets.token_urlsafe(32),
               "write_token": cfg["write_token"] if cfg else secrets.token_urlsafe(32), "qq_enabled": False}
        try:
            await asyncio.to_thread(srv._atomic_write_json, config_path(srv), new)
        except OSError:
            return _err(503, "无法持久保存办公设置")
        if not body["qq_enabled"]:
            return _ok(qq_enabled=False, detail="已关闭 QQ 的办公读取权限")
        try:
            if (await probe(srv))["state"] != "ready":
                return _err(503, "办公桥未通过协议验证，QQ 仍未授权")
            tok = await srv.astrbot_jwt()
            if not tok:
                return _err(502, "管家未就绪，QQ 仍未授权")
            async with srv._loop_lock("astrbot_config_write"):
                tok, response = await srv._write_plugin_config(tok, PLUGIN, {"office_read_token": new["read_token"]})
                if not srv._write_ok(response):
                    return _err(502, "管家没有保存只读令牌，QQ 仍未授权")
                _, response = await srv._astrbot_admin_call(tok, "PATCH", f"/api/v1/plugins/{quote(PLUGIN)}/enabled",
                                                              json={"enabled": True}, timeout=20)
                if not srv._write_ok(response):
                    return _err(502, "管家没有启用办公插件，QQ 仍未授权")
            await asyncio.to_thread(srv._atomic_write_json, config_path(srv), {**new, "qq_enabled": True})
        except (OSError, httpx.HTTPError, ValueError):
            return _err(502, "无法完成 QQ 授权，QQ 仍未授权")
        return _ok(qq_enabled=True, detail="仅绑定的 QQ 好友私聊可读取。资料可能进入当前使用的模型服务。")

    @router.post("/office")
    @srv._serialized("office_settings")
    async def office(req: Request) -> JSONResponse:
        body, bad = await srv._json_object(req)
        if bad is not None:
            return bad
        op = body.pop("op", None)
        if not isinstance(op, str) or op not in READ | WRITE:
            return _err(400, "未知办公操作")
        token = body.pop("current_token", None)
        if op in WRITE and not srv._check_current_token(token):
            return _err(403, "另存副本需要当前控制台口令")
        try:
            cfg = await asyncio.to_thread(load, srv)
        except (OSError, ValueError, RecursionError):
            return _err(409, "办公设置无效")
        if cfg is None:
            return _err(503, "尚未初始化轻办公")
        code, data = await _bridge(srv, cfg, op, body)
        if code != 200 or data.get("ok") is not True or not isinstance(data.get("result"), dict):
            return _err(400 if code == 400 else 502, str(data.get("error") or "办公桥未完成操作")[:240])
        return _ok(ok=True, result=data["result"])

    return router
