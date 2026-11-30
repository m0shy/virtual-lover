"""Fail-closed validation shared by bootstrap and the container startup gate."""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import stat
from pathlib import Path

if __package__:
    from .model_policy import model_options_allowed
else:
    from model_policy import model_options_allowed

ONEBOT_URL = "ws://astrbot:6199/ws"
ONEBOT_PORT = 6199
PLATFORM_ID = "napcat"
RESTORE_PENDING = ".vl-restore-in-progress"
MAINTENANCE_DIR = ".vl-maintenance"
NETWORK = {"httpServers", "httpSseServers", "httpClients", "websocketServers", "websocketClients", "plugins"}


def unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON contains duplicate keys")
        result[key] = value
    return result


def plain(path: Path, *, directory: bool = False) -> None:
    st = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if (not check(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not directory and st.st_nlink != 1)):
        raise ValueError(f"Unsafe filesystem entry: {path.name}")


def read_object(path: Path) -> dict:
    plain(path)
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError(f"Configuration too large: {path.name}")
    try:
        body = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ValueError(f"Invalid JSON object: {path.name}") from None
    if not isinstance(body, dict):
        raise ValueError(f"Invalid JSON object: {path.name}")
    return body


def require_no_restore(data: Path) -> None:
    plain(data, directory=True)
    status = data / MAINTENANCE_DIR
    if os.path.lexists(status):
        plain(status, directory=True)
    if os.path.lexists(status / RESTORE_PENDING) or os.path.lexists(data / RESTORE_PENDING):
        raise ValueError("Restore interrupted. Preserve original/staged copies; review them before starting.")


def _token_matches(value, token: str) -> bool:
    return isinstance(value, str) and value.isascii() and hmac.compare_digest(value, token)


def check_napcat(path: Path, token: str) -> None:
    cfg = read_object(path)
    network = cfg.get("network")
    if not isinstance(network, dict) or set(network) - NETWORK:
        raise ValueError(f"Review unknown NapCat network settings in {path.name}")
    if any(cfg.get(key) not in (None, False, "") for key in
           ("musicSignUrl", "imageDownloadProxy", "enableLocalFile2Url")):
        raise ValueError(f"External or local-file forwarding enabled in {path.name}")
    for key in NETWORK - {"websocketClients"}:
        routes = network.get(key, [])
        if not isinstance(routes, list) or any(not isinstance(p, dict) or p.get("enable") is not False for p in routes):
            raise ValueError(f"Disable all {key} entries in {path.name}")
        if key == "plugins" and routes:
            raise ValueError(f"Remove OneBot plugins from {path.name} after preserving a copy")
    clients = network.get("websocketClients")
    if not isinstance(clients, list) or len(clients) != 1 or not isinstance(clients[0], dict):
        raise ValueError(f"Exactly one reverse WebSocket required in {path.name}")
    route = clients[0]
    if (route.get("url") != ONEBOT_URL or route.get("enable") is not True
            or not _token_matches(route.get("token"), token)
            or route.get("reportSelfMessage", False) is not False or route.get("debug", False) is not False):
        raise ValueError(f"Reverse WebSocket URL/token or safety settings do not match in {path.name}")


def _check_profile(path: Path, cfg: dict) -> None:
    settings = cfg.get("provider_settings", {})
    if (not isinstance(settings, dict) or settings.get("computer_use_runtime", "none") != "none"
            or settings.get("enable_computer_use", False) is not False):
        raise ValueError(f"Computer Use must be disabled in {path.name}")
    voice = [cfg.get(key, {}) for key in ("provider_tts_settings", "provider_stt_settings")]
    if any(not isinstance(v, dict) or v.get("enable", False) is not False for v in voice):
        raise ValueError(f"Voice providers must be disabled in {path.name}; preserve the old configuration")


def _check_models(cfg: dict) -> None:
    sources, providers = cfg.get("provider_sources", []), cfg.get("provider", [])
    if any(not isinstance(group, list) or any(not isinstance(item, dict) for item in group) for group in (sources, providers)):
        raise ValueError("Invalid AstrBot model settings")
    by_id = {}
    for src in sources:
        key = src.get("id")
        if not isinstance(key, str) or key in by_id:
            raise ValueError("Invalid or duplicate model source ID")
        by_id[key] = src
    provider_ids = set()
    for provider in providers:
        pid = provider.get("id")
        if not isinstance(pid, str) or not pid or pid in provider_ids or type(provider.get("enable", True)) is not bool:
            raise ValueError("Invalid or duplicate model ID or enable state")
        provider_ids.add(pid)
        if provider.get("enable", True) is False:
            continue
        sid = provider.get("provider_source_id")
        if sid not in (None, "") and (not isinstance(sid, str) or sid not in by_id):
            raise ValueError("Invalid model provider reference")
        effective = {**by_id.get(sid, {}), **provider}
        if not model_options_allowed(effective):
            raise ValueError("An active model uses an unreviewed endpoint/type/options. Preserve the entry and disable it offline.")


def check_astrbot_runtime(root: Path) -> None:
    mcp = root / "mcp_server.json"
    if os.path.lexists(mcp) and read_object(mcp) != {"mcpServers": {}}:
        raise ValueError("MCP execution is disabled: retain and move the previous mcp_server.json out of runtime data")
    for name in ("site-packages", "skills"):
        path = root / name
        if os.path.lexists(path):
            plain(path, directory=True)
            if any(path.iterdir()):
                raise ValueError(f"Unreviewed AstrBot {name} directory; retain it outside runtime data")
    cfg = read_object(root / "cmd_config.json")
    _check_profile(root / "cmd_config.json", cfg)
    _check_models(cfg)
    for name in ("config", "config_profiles"):
        profiles = root / name
        if not os.path.lexists(profiles):
            continue
        plain(profiles, directory=True)
        for profile in sorted(profiles.glob("*.json")):
            body = read_object(profile)
            _check_profile(profile, body)
            if {"provider", "provider_sources"} & body.keys():
                _check_models(body)
            if "platform" in body and (not isinstance(body["platform"], list) or
                                      any(not isinstance(p, dict) or p.get("enable", True) is not False for p in body["platform"])):
                raise ValueError(f"Unexpected platform definition in {profile.name}")


def check_astrbot(path: Path, token: str) -> None:
    cfg = read_object(path)
    platforms = cfg.get("platform")
    if not isinstance(platforms, list) or any(not isinstance(p, dict) or type(p.get("enable")) is not bool for p in platforms):
        raise ValueError(f"Invalid AstrBot platform list in {path.name}")
    active = [p for p in platforms if p["enable"]]
    if len(active) != 1:
        raise ValueError("AstrBot must enable exactly one QQ platform (local webchat is built in)")
    p = active[0]
    if (p.get("id") != PLATFORM_ID or p.get("type") != "aiocqhttp"
            or p.get("ws_reverse_host") != "0.0.0.0" or p.get("ws_reverse_port") != ONEBOT_PORT
            or not _token_matches(p.get("ws_reverse_token"), token)):
        raise ValueError("AstrBot OneBot adapter does not match the required QQ connection")
    check_astrbot_runtime(path.parent)


def dashboard_env(path: Path, password) -> str:
    if not isinstance(password, str) or not re.fullmatch(r"[A-Za-z0-9]{1,128}", password):
        raise ValueError("Unsupported AstrBot bootstrap password; review console.json and astrbot.env offline")
    expected = f"ASTRBOT_DASHBOARD_INITIAL_PASSWORD={password}\n"
    if os.path.lexists(path):
        plain(path)
        with path.open("rb") as stream:
            actual = stream.read(256).decode("utf-8-sig").replace("\r\n", "\n")
        if actual not in (expected, expected.rstrip("\n")):
            raise ValueError("astrbot.env differs from console.json; preserve and review both files offline")
    return expected


def validate_startup(data: Path) -> None:
    require_no_restore(data)
    for name in ("config", "astrbot", "napcat_config", "napcat_data", "voice", "logs", "console", MAINTENANCE_DIR,
                 "config/office", "office", "office/_virtual_lover_out"):
        plain(data / name, directory=True)
    cfg = read_object(data / "config" / "console.json")
    if (not isinstance(cfg.get("access_token"), str) or not re.fullmatch(r"[!-~]{16,64}", cfg["access_token"])
            or cfg.get("access_token_is_initial", False) is not False
            or not isinstance(cfg.get("astrbot_username"), str) or not cfg["astrbot_username"].strip()
            or not isinstance(cfg.get("astrbot_password"), str) or not cfg["astrbot_password"].strip()):
        raise ValueError("Console credentials missing or invalid; use the local installer/recovery command")
    env = data / "config" / "astrbot.env"
    plain(env)
    dashboard_env(env, cfg["astrbot_password"])
    token = cfg.get("onebot_token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ValueError("OneBot token missing or invalid")
    check_astrbot(data / "astrbot" / "cmd_config.json", token)
    napcat = data / "napcat_config"
    check_napcat(napcat / "onebot11.json", token)
    for profile in sorted(napcat.glob("onebot11_*.json")):
        if not re.fullmatch(r"onebot11_[0-9]{5,11}\.json", profile.name):
            raise ValueError("Unexpected account-specific OneBot configuration filename")
        check_napcat(profile, token)
    web = napcat / "webui.json"
    if os.path.lexists(web):
        doc = read_object(web)
        if (not isinstance(doc.get("token"), str) or len(doc["token"]) < 12
                or doc.get("port", 6099) != 6099 or doc.get("disableWebUI", False) is not False):
            raise ValueError("Review NapCat WebUI token and port in webui.json; no host port should be published")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, nargs="?", default=Path("/vl/data"))
    parser.add_argument("--marker-only", action="store_true")
    parser.add_argument("--astrbot-runtime", action="store_true")
    args = parser.parse_args()
    try:
        (check_astrbot_runtime if args.astrbot_runtime else require_no_restore if args.marker_only else validate_startup)(args.data)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"[X] Startup blocked: {exc}")
        return 1
    print("[OK] Startup policy verified" if not args.marker_only else "[OK] No interrupted restore")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
