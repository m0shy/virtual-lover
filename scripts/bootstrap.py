# -*- coding: utf-8 -*-
"""Offline initialization. Existing QQ routing is validated, never silently rewritten."""
from __future__ import annotations

import json
import os
import re
import secrets
import string
import tempfile
from pathlib import Path

from startup_policy import (
    MAINTENANCE_DIR,
    ONEBOT_PORT,
    ONEBOT_URL,
    PLATFORM_ID,
    check_astrbot,
    check_napcat,
    dashboard_env,
    plain,
    read_object,
    require_no_restore,
    validate_startup,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CONFIG = DATA / "config"
ASTRBOT_DATA = DATA / "astrbot"
NAPCAT_CONFIG = DATA / "napcat_config"


def write_text(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".vl-config-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_json(path: Path, data: dict) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def make_password(length: int = 32) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isupper() for c in password) and any(c.islower() for c in password) and any(c.isdigit() for c in password):
            return password


def ensure_dirs() -> None:
    for path in (DATA, CONFIG, ASTRBOT_DATA, NAPCAT_CONFIG, DATA / "napcat_data", DATA / "logs",
                 DATA / "console", DATA / "voice", DATA / MAINTENANCE_DIR,
                 ASTRBOT_DATA / "plugins", ASTRBOT_DATA / "temp", ASTRBOT_DATA / "media", CONFIG / "office",
                 DATA / "office", DATA / "office" / "_virtual_lover_out"):
        path.mkdir(exist_ok=True)
        plain(path, directory=True)


def ensure_console_config() -> dict:
    path = CONFIG / "console.json"
    old = read_object(path) if os.path.lexists(path) else {}
    cfg = dict(old)
    cfg.setdefault("astrbot_username", "astrbot")
    if "astrbot_password" not in cfg:
        cfg["astrbot_password"] = make_password()
    if "onebot_token" not in cfg:
        cfg["onebot_token"] = secrets.token_hex(24)
    if not isinstance(cfg["onebot_token"], str) or not cfg["onebot_token"].isascii() or len(cfg["onebot_token"]) < 32:
        raise ValueError("Invalid OneBot token; keep console.json and repair routing offline")
    if not isinstance(cfg["astrbot_username"], str) or not cfg["astrbot_username"].strip():
        raise ValueError("Invalid AstrBot username in console.json")
    env = CONFIG / "astrbot.env"
    env_text = dashboard_env(env, cfg["astrbot_password"])
    token = cfg.get("access_token")
    if token is not None and (not isinstance(token, str) or len(token.strip()) > 128):
        raise ValueError("Invalid console access token in console.json; review it offline")
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{16,64}", token) or cfg.get("access_token_is_initial", False) is not False:
        cfg["access_token"] = secrets.token_urlsafe(32)
    cfg.pop("access_token_is_initial", None)
    cfg["_说明"] = "访问口令仅在本机查看；QQ 接线令牌须在两端一致。请勿分享此文件。"
    if cfg != old:
        write_json(path, cfg)
    if not os.path.lexists(env):
        write_text(env, env_text)
    return cfg


def seed_napcat(token: str) -> None:
    path = NAPCAT_CONFIG / "onebot11.json"
    if not os.path.lexists(path):
        write_json(path, {"network": {"httpServers": [], "httpSseServers": [], "httpClients": [],
                                      "websocketServers": [], "plugins": [], "websocketClients": [{
            "enable": True, "name": "astrbot", "url": ONEBOT_URL, "reportSelfMessage": False,
            "messagePostFormat": "array", "token": token, "debug": False,
            "heartInterval": 30000, "reconnectInterval": 30000,
        }]}})
    check_napcat(path, token)
    webui = NAPCAT_CONFIG / "webui.json"
    if not os.path.lexists(webui):
        write_json(webui, {"host": "::", "port": 6099, "token": secrets.token_urlsafe(32)})


def seed_office() -> None:
    path = CONFIG / "office" / "settings.json"
    if not os.path.lexists(path):
        write_json(path, {"protocol": "vl-office/1", "read_token": secrets.token_urlsafe(32),
                          "write_token": secrets.token_urlsafe(32), "qq_enabled": False})


def seed_astrbot(token: str) -> None:
    path = ASTRBOT_DATA / "cmd_config.json"
    if not os.path.lexists(path):
        write_json(path, {"platform": [{"id": PLATFORM_ID, "type": "aiocqhttp", "enable": True,
                    "ws_reverse_host": "0.0.0.0", "ws_reverse_port": ONEBOT_PORT, "ws_reverse_token": token}],
                    "provider_settings": {"web_search": False, "computer_use_runtime": "none"}})
    check_astrbot(path, token)


def main() -> int:
    try:
        DATA.mkdir(exist_ok=True)
        require_no_restore(DATA)
        ensure_dirs()
        cfg = ensure_console_config()
        seed_astrbot(cfg["onebot_token"])
        seed_napcat(cfg["onebot_token"])
        seed_office()
        validate_startup(DATA)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"[X] 初始化没有完成：{exc}")
        return 1
    print("[初始化] 完成。使用 scripts\\console-token.ps1 在本机查看访问口令。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
