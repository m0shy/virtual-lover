"""Local Office API. No model, subprocess, URL fetch, or generic DSH protocol."""
from __future__ import annotations

import hmac
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import office_core

PROTOCOL = "vl-office/1"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
ROOT = Path("/vl/office")
SETTINGS = Path("/vl/office-config/settings.json")
MARKER = Path("/vl/restore-status/.vl-restore-in-progress")
READ = {"inspect", "calc", "find", "read"}
WRITE = {"export", "transform", "replace_docx", "xlsx_set"}
MAX_BODY = 16 * 1024


def credentials(path: Path) -> dict:
    office_core.plain(path.parent, directory=True)
    office_core.plain(path)
    with path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Invalid settings")
    cfg = json.loads(raw.decode("utf-8"))
    if not isinstance(cfg, dict) or set(cfg) != {"protocol", "read_token", "write_token", "qq_enabled"}:
        raise ValueError("Invalid settings")
    if (cfg["protocol"] != PROTOCOL or type(cfg["qq_enabled"]) is not bool
            or any(not isinstance(cfg[k], str) or not TOKEN.fullmatch(cfg[k]) for k in ("read_token", "write_token"))
            or hmac.compare_digest(cfg["read_token"], cfg["write_token"])):
        raise ValueError("Invalid settings")
    return cfg


def perform(root: Path, op: str, body: dict) -> dict:
    required, optional = {
        "inspect": ({"path"}, set()), "read": ({"path"}, set()), "find": ({"query"}, set()),
        "calc": ({"path", "column"}, {"calc_op", "sheet"}),
        "export": ({"path"}, {"columns", "sheet"}),
        "transform": ({"path", "column", "operation", "amount"}, set()),
        "replace_docx": ({"path", "find", "replace"}, set()),
        "xlsx_set": ({"path", "edits"}, {"sheet"}),
    }[op]
    if not required <= body.keys() <= required | optional:
        raise office_core.OfficeError("操作参数不匹配")
    for k, v in body.items():
        if k == "edits":
            if (not isinstance(v, dict) or not 1 <= len(v) <= 30 or
                any(not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", cell) or not isinstance(value, str)
                    or len(value) > 500 for cell, value in v.items())):
                raise office_core.OfficeError("单元格修改须指定 1–30 个已存在的单元格及文本")
        elif k == "amount":
            if type(v) not in (int, float) or not -1e12 <= v <= 1e12:
                raise office_core.OfficeError("数值不合法")
        elif not isinstance(v, str) or len(v) > 500:
            raise office_core.OfficeError("需要简短的文本参数")
    args = str(root), body.get("path", "")
    sheet = body.get("sheet", "")
    if op == "inspect":
        return office_core.inspect(*args)
    if op == "read":
        return office_core.read_content(*args)
    if op == "find":
        return office_core.find_files(str(root), body["query"])
    if op == "calc":
        return office_core.calculate(*args, body["column"], body.get("calc_op", "sum"), sheet)
    if op == "export":
        return office_core.export_csv(*args, body.get("columns", ""), sheet)
    if op == "transform":
        return office_core.transform_table(*args, body["column"], body["operation"], body["amount"])
    if op == "replace_docx":
        return office_core.replace_docx_text(*args, body["find"], body["replace"])
    return office_core.set_xlsx_cells(*args, body["edits"], sheet)


def make_handler(root: Path, settings: Path, marker: Path):
    import os

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(5)
            super().setup()

        def log_message(self, *_args) -> None:
            pass

        def reply(self, status: int, body: dict) -> None:
            self.close_connection = True
            raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self, *, write: bool = False, require_qq: bool = False) -> bool:
            if os.path.lexists(marker):
                self.reply(503, {"ok": False, "error": "恢复未完成"})
                return False
            try:
                cfg = credentials(settings)
            except (OSError, ValueError, office_core.OfficeError, RecursionError):
                self.reply(503, {"ok": False, "error": "办公桥未配置或配置无效"})
                return False
            tokens = self.headers.get_all("X-VL-Office-Token", [])
            if (self.headers.get_all("X-VL-Office-Protocol") != [PROTOCOL] or len(tokens) != 1
                    or not TOKEN.fullmatch(tokens[0])):
                self.reply(403, {"ok": False, "error": "需要新版办公凭据"})
                return False
            if hmac.compare_digest(tokens[0], cfg["write_token"]):
                return True
            if not write and (not require_qq or cfg["qq_enabled"]) and hmac.compare_digest(tokens[0], cfg["read_token"]):
                return True
            self.reply(403, {"ok": False, "error": "此令牌没有该操作权限"})
            return False

        def do_GET(self) -> None:  # noqa: N802
            if self.path != "/v1/health":
                self.reply(404, {"ok": False, "error": "未提供该接口"})
            elif self.authorized(write=True):
                try:
                    office_core.resolve_root(str(root))
                except (OSError, office_core.OfficeError):
                    self.reply(503, {"ok": False, "error": "专用目录不可用"})
                    return
                self.reply(200, {"ok": True, "protocol": PROTOCOL})

        def do_POST(self) -> None:  # noqa: N802
            op = self.path.removeprefix("/v1/")
            if self.path != "/v1/" + op or op not in READ | WRITE:
                self.reply(404, {"ok": False, "error": "未提供该接口"})
                return
            if not self.authorized(write=op in WRITE, require_qq=True):
                return
            lengths = self.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0])
                    or not 1 <= int(lengths[0]) <= MAX_BODY or "Transfer-Encoding" in self.headers
                    or self.headers.get_content_type() != "application/json"):
                self.reply(400, {"ok": False, "error": "需要限定大小的 JSON 请求"})
                return
            try:
                body = json.loads(self.rfile.read(int(lengths[0])))
                if not isinstance(body, dict):
                    raise ValueError("Invalid payload")
            except (TimeoutError, ValueError, RecursionError):
                self.reply(400, {"ok": False, "error": "请求参数无效"})
                return
            try:
                result = perform(root, op, body)
            except office_core.OfficeError as exc:
                self.reply(400, {"ok": False, "error": str(exc)[:240]})
            except (OSError, ValueError, RuntimeError, RecursionError):
                self.reply(400, {"ok": False, "error": "文件无法安全处理"})
            else:
                self.reply(200, {"ok": True, "result": result})

    return Handler


class OfficeServer(ThreadingHTTPServer):
    slots = threading.BoundedSemaphore(4)

    def process_request(self, request, client_address) -> None:
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def main() -> None:
    import os
    if os.path.lexists(MARKER):
        raise SystemExit("Interrupted restore; office server refused startup")
    with OfficeServer(("0.0.0.0", 6197), make_handler(ROOT, SETTINGS, MARKER)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
