# -*- coding: utf-8 -*-
"""控制台的用量、记忆时间线和联网范围接口。

从 server.py 拆出的第一块独立路由：build_router(server_module) 接收服务器模块对象，
路由函数在请求时从它读取 DATA/USAGE_CONFIG/MEMORY_DB 等可变配置，测试仍可在 server 上打补丁。
"""
from __future__ import annotations

import asyncio
import copy
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote

if __package__ == "console":
    from .model_policy import MODEL_HOSTS
else:
    from scripts.model_policy import MODEL_HOSTS

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

try:                                            # 包模块（容器）与按文件加载（单测）两种方式
    from .schemas import UsagePricesBody
except ImportError:                             # pragma: no cover
    from schemas import UsagePricesBody


def _memory_db_uri(path: Path) -> str:
    return f"file:{quote(path.as_posix(), safe='/')}?mode=ro"


def _quiet_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_usage_prices(srv) -> dict:
    try:
        raw = json.loads(srv.USAGE_CONFIG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return copy.deepcopy(srv.USAGE_DEFAULT)
    if not isinstance(raw, dict):
        return copy.deepcopy(srv.USAGE_DEFAULT)
    out = copy.deepcopy(srv.USAGE_DEFAULT)
    out["currency"] = str(raw.get("currency") or "CNY")[:8]
    models = raw.get("models")
    if isinstance(models, dict):
        for name, item in list(models.items())[: srv.USAGE_MAX_MODELS]:
            if not isinstance(item, dict):
                continue
            try:
                price = float(item.get("per_million"))
            except (TypeError, ValueError):
                continue
            if math.isfinite(price) and 0 <= price <= 1_000_000:
                out["models"][str(name)[:100]] = {"per_million": price}
    for key in ("daily_budget", "monthly_budget"):
        try:
            value = float(raw.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        out[key] = max(0.0, min(value, 1_000_000_000.0))
    return out


def _usage_cost(tokens: int, model_name: str, prices: dict) -> Optional[float]:
    item = prices.get("models", {}).get(str(model_name or ""))
    if not isinstance(item, dict):
        return None
    try:
        return round(int(tokens) / 1_000_000 * float(item.get("per_million")), 4)
    except (TypeError, ValueError):
        return None


def _read_memory_timeline(srv, limit: int, offset: int, query: str) -> dict:
    db = srv.MEMORY_DB
    if not db.is_file():
        return {"available": False, "reason": "还没有记忆库（先在 QQ 里聊几句）", "items": [], "total": 0}
    try:
        con = sqlite3.connect(_memory_db_uri(db), uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "memories" not in tables:
                return {"available": False, "reason": "记忆库版本没有 memories 表", "items": [], "total": 0}
            where = ""
            args: list = []
            if query.strip():
                where = "WHERE (content LIKE ? OR subject_name LIKE ? OR tags LIKE ?)"
                like = f"%{query.strip()[:100]}%"
                args = [like, like, like]
            total = con.execute(f"SELECT COUNT(*) FROM memories {where}", args).fetchone()[0]
            rows = con.execute(
                f"""SELECT id, memory_type, subject_name, content, importance, occurred_at, created_at, tags
                    FROM memories {where}
                    ORDER BY COALESCE(occurred_at, created_at) DESC LIMIT ? OFFSET ?""",
                [*args, limit, offset]).fetchall()
            items = []
            for row in rows:
                items.append({
                    "id": int(row["id"]),
                    "type": str(row["memory_type"] or ""),
                    "subject": str(row["subject_name"] or ""),
                    "content": str(row["content"] or "")[:1200],
                    "importance": row["importance"],
                    "occurred_at": row["occurred_at"],
                    "created_at": row["created_at"],
                    "tags": str(row["tags"] or "")[:300],
                })
            return {"available": True, "items": items, "total": int(total)}
        finally:
            con.close()
    except (sqlite3.Error, OSError) as exc:
        return {"available": False, "reason": f"记忆库读取失败：{type(exc).__name__}", "items": [], "total": 0}


def _memory_timestamp(value) -> float | None:
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return None
    return ts / 1000 if ts > 1e12 else ts


def _read_memory_daily(srv, day: str, limit: int = 100) -> dict:
    """按日期查看记忆：从最近的 memories 中筛选 occurred_at/created_at 落在当天的记录。"""
    import datetime as _dt
    try:
        target = _dt.date.fromisoformat(day)
    except ValueError:
        raise ValueError("date 需要 YYYY-MM-DD 格式")
    db = srv.MEMORY_DB
    if not db.is_file():
        return {"available": False, "date": day, "items": [], "total": 0}
    try:
        con = sqlite3.connect(_memory_db_uri(db), uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "memories" not in tables:
                return {"available": False, "date": day, "items": [], "total": 0}
            rows = con.execute("""SELECT id, memory_type, subject_name, content, importance, occurred_at, created_at, tags
                                  FROM memories ORDER BY COALESCE(occurred_at, created_at) DESC LIMIT 5000""").fetchall()
            items = []
            for row in rows:
                stamp = _memory_timestamp(row["occurred_at"] if row["occurred_at"] is not None else row["created_at"])
                if stamp is None or _dt.datetime.fromtimestamp(stamp).date() != target:
                    continue
                items.append({
                    "id": int(row["id"]), "type": str(row["memory_type"] or ""),
                    "subject": str(row["subject_name"] or ""),
                    "content": str(row["content"] or "")[:1200],
                    "importance": row["importance"], "occurred_at": row["occurred_at"],
                    "created_at": row["created_at"], "tags": str(row["tags"] or "")[:300],
                })
                if len(items) >= limit:
                    break
            return {"available": True, "date": day, "items": items, "total": len(items)}
        finally:
            con.close()
    except (sqlite3.Error, OSError) as exc:
        return {"available": False, "date": day, "items": [], "total": 0,
                "reason": f"记忆库读取失败：{type(exc).__name__}"}


def _privacy_features(srv) -> list:
    data_root = srv.DATA
    any_cfg = _quiet_json(data_root / "astrbot" / "config" / "astrbot_plugin_anysearch_config.json")
    companion = _quiet_json(data_root / "astrbot" / "config" / "astrbot_plugin_private_companion_config.json")
    news = companion.get("news") if isinstance(companion.get("news"), dict) else {}
    return [
        {"id": "astrbot_metrics", "name": "AstrBot 匿名使用统计", "domains": ["tickstats.soulter.top"],
         "state": "unknown",
         "detail": "本项目编排要求关闭统计。控制台不能读取管家进程中的实际设置；需在受控运行环境核验。"},
        {"id": "anysearch", "name": "联网搜索（Anysearch）", "domains": ["api.anysearch.com"],
         "state": "controlled" if any_cfg else "unknown",
         "detail": "如留有启用配置，查询词和公开网页 URL 可能发送给搜索服务；控制台只列状态，不开放启用。"},
        {"id": "companion_news", "name": "陪伴资讯后台", "domains": ["daily.juya.uk", "api.bilibili.com", "weibo.com"],
         "state": "off" if news.get("source_kind") == "disabled" else "on",
         "detail": "资讯来源与后台维护；在陪伴插件配置里切到 disabled 即停止。"},
        {"id": "qzone", "name": "QQ 空间凭据", "domains": [], "state": "off",
         "detail": "凭据动作始终由 QQ 守卫拒绝，旧配置不能重新开启。"},
        {"id": "dsh", "name": "轻办公", "domains": ["office:6197"], "state": "controlled",
         "detail": "控制台直接预览、计算与另存不调用模型；授权 QQ 只读后，文件名、摘录或结果可能进入当前模型服务。"},
        {"id": "models", "name": "对话、识图与资料索引", "domains": sorted(MODEL_HOSTS), "state": "controlled",
         "detail": "请求由当前配置的模型处理；资料书架上传前核对并确认嵌入提供方。域名白名单不是容器出站防火墙。"},
    ]


def build_router(srv) -> APIRouter:
    router = APIRouter()

    @router.get("/api/console/usage")
    async def console_usage(days: int = 7) -> JSONResponse:
        if days not in (1, 3, 7):
            return JSONResponse({"code": -1, "message": "days 只支持 1、3、7"}, status_code=400)
        tok = await srv.astrbot_jwt()
        if not tok:
            return JSONResponse({"code": -1, "message": "控制台登录不上 AstrBot 面板"}, status_code=502)
        try:
            tok, r = await srv._astrbot_admin_call(tok, "GET", f"/api/v1/stats/provider-tokens?days={days}", timeout=8.0)
        except (httpx.HTTPError, ValueError) as exc:
            return JSONResponse({"code": -1, "message": f"AstrBot 不可达：{type(exc).__name__}"}, status_code=502)
        data = srv._upstream_json(r).get("data") if r.status_code == 200 else None
        if not isinstance(data, dict):
            return JSONResponse({"code": -1, "message": f"用量接口暂时不可用（AstrBot 返回 {r.status_code}）"}, status_code=502)
        prices = await asyncio.to_thread(_read_usage_prices, srv)
        today_by_model = data.get("today_by_model") if isinstance(data.get("today_by_model"), list) else []
        today_tokens = int(data.get("today_total_tokens") or 0)
        range_tokens = int(data.get("range_total_tokens") or 0)
        today_cost, range_cost = 0.0, 0.0
        priced_today, unpriced = 0, []
        for item in today_by_model:
            if not isinstance(item, dict):
                continue
            tokens = int(item.get("tokens") or 0)
            cost = _usage_cost(tokens, str(item.get("provider_model") or ""), prices)
            if cost is None:
                if tokens:
                    unpriced.append(str(item.get("provider_model") or ""))
            else:
                today_cost += cost
                priced_today += tokens
        range_by_provider = data.get("range_by_provider") if isinstance(data.get("range_by_provider"), list) else []
        for item in range_by_provider:
            if not isinstance(item, dict):
                continue
            cost = _usage_cost(int(item.get("tokens") or 0), str(item.get("provider_id") or ""), prices)
            if cost is not None:
                range_cost += cost
        return JSONResponse({"code": 0, "data": {
            "days": days,
            "today": {"tokens": today_tokens, "calls": int(data.get("today_total_calls") or 0),
                      "cost": round(today_cost, 4) if priced_today else None},
            "range": {"tokens": range_tokens, "calls": int(data.get("range_total_calls") or 0),
                      "cost": round(range_cost, 4) if range_by_provider and range_cost else None},
            "today_by_model": today_by_model[:50], "range_by_provider": range_by_provider[:50],
            "trend": (data.get("trend") or {}).get("total_series") or [], "prices": prices,
            "unpriced_models": sorted(set(unpriced))[:20],
            "note": "费用是按你填的每百万 token 单价估算，不是账单；输入/输出价格不同时请按混合均价填写。",
        }})

    @router.put("/api/console/usage/prices")
    async def set_usage_prices(req: Request) -> JSONResponse:
        body, bad = await srv._json_object(req)
        if bad is not None:
            return bad
        unknown = sorted(set(body) - {"currency", "models", "daily_budget", "monthly_budget"})
        if unknown:
            return JSONResponse({"code": -1, "message": "不认识的字段：" + "、".join(unknown)}, status_code=400)
        try:
            UsagePricesBody.model_validate(body)
        except ValidationError as exc:
            first = exc.errors()[0] if exc.errors() else {}
            return JSONResponse({"code": -1, "message": f"价格参数不合法：{first.get('msg', '请检查数值')}"},
                                status_code=400)
        currency = body.get("currency", "CNY")
        if not isinstance(currency, str) or len(currency.strip()) > 8 or srv._has_control(currency):
            return JSONResponse({"code": -1, "message": "币种只能填几个字符，例如 CNY"}, status_code=400)
        models = body.get("models", {})
        if not isinstance(models, dict) or len(models) > srv.USAGE_MAX_MODELS:
            return JSONResponse({"code": -1, "message": f"models 必须是最多 {srv.USAGE_MAX_MODELS} 项的映射"}, status_code=400)
        clean_models = {}
        for name, item in models.items():
            if not isinstance(name, str) or not name.strip() or len(name) > 100 or srv._has_control(name):
                return JSONResponse({"code": -1, "message": "模型名不合法"}, status_code=400)
            if not isinstance(item, dict):
                return JSONResponse({"code": -1, "message": "每个模型的价格必须是一个对象"}, status_code=400)
            raw_price = item.get("per_million")
            if isinstance(raw_price, bool) or not isinstance(raw_price, (int, float)):
                return JSONResponse({"code": -1, "message": "per_million 必须是数字"}, status_code=400)
            price = float(raw_price)
            if not math.isfinite(price) or price < 0 or price > 1_000_000:
                return JSONResponse({"code": -1, "message": "per_million 要在 0 到 1000000 之间"}, status_code=400)
            clean_models[name.strip()] = {"per_million": price}
        budgets = {}
        for key in ("daily_budget", "monthly_budget"):
            raw = body.get(key, 0)
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                return JSONResponse({"code": -1, "message": f"{key} 必须是数字"}, status_code=400)
            value = float(raw)
            if not math.isfinite(value) or value < 0 or value > 1_000_000_000:
                return JSONResponse({"code": -1, "message": f"{key} 不在合理范围"}, status_code=400)
            budgets[key] = value
        cfg = {"currency": currency.strip() or "CNY", "models": clean_models, **budgets}
        try:
            await asyncio.to_thread(srv._atomic_write_json, srv.USAGE_CONFIG, cfg)
        except OSError as exc:
            return JSONResponse({"code": -1, "message": f"保存失败：{exc}"}, status_code=500)
        return JSONResponse({"code": 0, "data": {"prices": cfg, "detail": "用量价格已保存"}})

    @router.get("/api/console/memory/timeline")
    async def memory_timeline(limit: int = 30, offset: int = 0, q: str = "") -> JSONResponse:
        limit = max(1, min(int(limit), srv.MEMORY_TIMELINE_MAX))
        offset = max(0, int(offset))
        data = await asyncio.to_thread(_read_memory_timeline, srv, limit, offset, str(q or ""))
        return JSONResponse({"code": 0, "data": data})

    @router.get("/api/console/jobs")
    async def list_jobs(limit: int = 30) -> JSONResponse:
        return JSONResponse({"code": 0, "data": {"items": srv.JOBS.list(limit)}})

    @router.put("/api/console/kb/{kb_id}/documents/{name}")
    @srv._serialized("astrbot_config_write")
    async def kb_upload_document(kb_id: str, name: str, req: Request) -> JSONResponse:
        if not srv._check_current_token(req.headers.get("x-vl-current-token")):
            return srv._reauth_required()
        pid = unquote(req.headers.get("x-vl-embedding-provider", ""))
        endpoint = req.headers.get("x-vl-embedding-endpoint")
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", kb_id) or not srv._provider_id(pid)
                or not srv._provider_base_allowed(endpoint)
                or not re.fullmatch(r"[^./\\<>:\"|?*%\x00-\x1f\x7f][^/\\<>:\"|?*%\x00-\x1f\x7f]{0,155}\.(?i:txt|csv)", name)
                or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".", 1)[0].strip(), re.I)):
            return JSONResponse({"code": -1, "message": "请选择已确认提供方的 UTF-8 文本或 CSV 文件"}, status_code=400)
        try:
            data = await srv._bounded_body(req, 8 * 1024 * 1024)
        except ValueError:
            return JSONResponse({"code": -1, "message": "文件超过 8 MB 或上传超时"}, status_code=413)
        try:
            if not data or b"\0" in data:
                raise ValueError
            data.decode("utf-8-sig")
        except ValueError:
            return JSONResponse({"code": -1, "message": "文件不是非空 UTF-8 文本"}, status_code=400)
        if not srv._gate_ok(req):
            return srv._reauth_required()
        with srv.JOBS.track("上传资料") as finish:
            tok = await srv.astrbot_jwt()
            if not tok:
                return JSONResponse({"code": -1, "message": "AstrBot 鉴权不可用"}, status_code=502)
            try:
                base_path = f"/api/v1/knowledge-bases/{quote(kb_id, safe='')}"
                tok, response = await srv._astrbot_admin_call(tok, "GET", base_path)
                kb = srv._upstream_json(response).get("data")
                if (not srv._write_ok(response) or not isinstance(kb, dict) or kb.get("embedding_provider_id") != pid
                        or not await srv._model_remote_allowed(tok, pid, expected_endpoint=endpoint,
                                                              required_type="openai_embedding", require_enabled=True)):
                    return JSONResponse({"code": -1, "message": "嵌入提供方未核验或已改变；未上传"}, status_code=409)
                if not srv._gate_ok(req):
                    return srv._reauth_required()
                _, response = await srv._astrbot_admin_call(
                    tok, "POST", base_path + "/documents", files=[("files", (name, data, "text/plain"))],
                    data={"kb_id": kb_id}, timeout=120.0)
            except (httpx.HTTPError, ValueError):
                return JSONResponse({"code": -1, "message": "提交结果未知，重试前请检查资料书架"}, status_code=502)
            upstream = srv._upstream_json(response).get("data")
            task_id = upstream.get("task_id") if isinstance(upstream, dict) else None
            if not srv._write_ok(response) or not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", task_id):
                return JSONResponse({"code": -1, "message": "AstrBot 未确认提交"}, status_code=502)
            finish("submitted", "已提交 AstrBot 索引，尚未确认完成")
            return JSONResponse({"code": 0, "message": "文件已提交索引"})

    @router.post("/api/console/memory/{memory_id}/delete")
    async def memory_delete(memory_id: str, req: Request) -> JSONResponse:
        """通过 Memory Companion 的页面 API 删除一条记忆：先取 CSRF，再取一次性确认串，最后删除。"""
        if not re.fullmatch(r"[1-9][0-9]{0,18}", memory_id):
            return JSONResponse({"code": -1, "message": "记忆 ID 不合法"}, status_code=400)
        body, bad = await srv._json_object(req, limit=2048)
        if bad is not None:
            return bad
        if set(body) != {"current_token"} or not srv._check_current_token(body.get("current_token")):
            return srv._reauth_required()
        with srv.JOBS.track("删除记忆") as finish:
            tok = await srv.astrbot_jwt()
            if not tok:
                return JSONResponse({"code": -1, "message": "AstrBot 鉴权不可用"}, status_code=502)
            base = "/api/v1/plugins/extensions/astrbot_plugin_memory_companion/page"
            try:
                tok, response = await srv._astrbot_admin_call(tok, "GET", base + "/ui/csrf", timeout=10)
                token = (srv._upstream_json(response).get("data") or {}).get("token")
                if response.status_code != 200 or not isinstance(token, str) or not token:
                    raise ValueError
                tok, response = await srv._astrbot_admin_call(tok, "POST", base + "/ui/confirm-nonce", timeout=10,
                    json={"route": "/memory/delete", "payload": {"id": memory_id}, "csrf_token": token})
                confirm = (srv._upstream_json(response).get("data") or {}).get("confirm")
                if response.status_code != 200 or not isinstance(confirm, str) or not confirm:
                    raise ValueError
                _, response = await srv._astrbot_admin_call(tok, "POST", base + "/memory/delete", timeout=15,
                    json={"id": memory_id, "confirm": confirm, "csrf_token": token})
                result = srv._upstream_json(response)
            except (httpx.HTTPError, ValueError, AttributeError):
                return JSONResponse({"code": -1, "message": "记忆组件未确认删除；请检查记录"}, status_code=502)
            if response.status_code != 200 or result.get("status") == "error" or not (
                result.get("status") == "ok" or result.get("ok") is True or result.get("code") == 0
            ):
                return JSONResponse({"code": -1, "message": "记忆组件未确认删除；请检查记录"}, status_code=502)
            finish("done", "已确认删除")
            return JSONResponse({"code": 0, "message": "这条记忆已删除"})

    @router.get("/api/console/memory/daily")
    async def memory_daily(date: str = "", limit: int = 100) -> JSONResponse:
        import datetime as _dt
        day = str(date or "").strip() or _dt.date.today().isoformat()
        try:
            data = await asyncio.to_thread(_read_memory_daily, srv, day, max(1, min(int(limit), 200)))
        except ValueError as exc:
            return JSONResponse({"code": -1, "message": str(exc)}, status_code=400)
        return JSONResponse({"code": 0, "data": data})

    @router.get("/api/console/privacy")
    async def console_privacy() -> JSONResponse:
        return JSONResponse({"code": 0, "data": {"features": await asyncio.to_thread(_privacy_features, srv),
                                                 "note": "这里列的是产品层已知的主要出口；第三方插件自己的联网行为以插件配置为准。"}})

    return router
