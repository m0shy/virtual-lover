"""Check effective Compose image references, registry copies and complete hashed lock files."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from component_integrity import read_components

ROOT = Path(__file__).resolve().parents[1]
PIN = re.compile(r"[a-z0-9._-]+/[a-z0-9._-]+@sha256:[a-f0-9]{64}")
REQUIREMENT = re.compile(r"([a-zA-Z0-9_.-]+)==([a-zA-Z0-9_.+!-]+)")
HASH = re.compile(r"--hash=sha256:[a-f0-9]{64}")


def assert_pin(value, pin: str) -> None:
    if not PIN.fullmatch(pin) or value not in {pin, f"docker.io/{pin}", f"m.daocloud.io/docker.io/{pin}"}:
        raise ValueError(f"Effective Compose image does not match {pin}")


def check_compose(spec: dict, pins: dict) -> None:
    services = spec["services"]
    for name, key in (("astrbot", "astrbot"), ("console", "python"), ("office", "python"), ("tools", "python")):
        assert_pin(services[name]["build"]["args"]["BASE"], pins[key]["pinned_image"])
    assert_pin(services["heart"]["image"], pins["napcat"]["pinned_image"])
    ports, = services["console"]["ports"]
    if (ports["host_ip"], ports["target"], ports["protocol"]) != ("127.0.0.1", 8080, "tcp"):
        raise ValueError("The console must publish only on IPv4 loopback")
    for name, svc in services.items():
        if (name != "console" and svc.get("ports")) or svc.get("container_name") or svc.get("restart", "no") != "no":
            raise ValueError(f"Unsafe publication, fixed container name or restart policy: {name}")


def packages(path: Path, *, hashed: bool) -> dict[str, str]:
    result = {}
    pending: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        pending.extend(line.removesuffix("\\").split())
        if line.endswith("\\"):
            continue
        entry = REQUIREMENT.fullmatch(pending[0])
        hashes = pending[1:]
        if not entry or (hashed and not hashes) or (not hashed and hashes) or not all(HASH.fullmatch(h) for h in hashes):
            raise ValueError(f"Expected exact versions{' and wheel hashes' if hashed else ''} in {path.name}")
        name = re.sub(r"[-_.]+", "-", entry[1].lower())
        if name in result:
            raise ValueError(f"Duplicate locked package in {path.name}: {name}")
        result[name] = entry[2]
        pending.clear()
    if not result or pending:
        raise ValueError(f"Empty or unfinished lock input: {path.name}")
    return result


def main() -> int:
    try:
        pins = json.loads((ROOT / "docs/upstream-versions.json").read_text(encoding="utf-8"))
        if pins != json.loads((ROOT / "src/console/upstream-versions.json").read_text(encoding="utf-8")):
            raise ValueError("Console version registry does not match docs")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("COMPOSE_", "DOCKER_"))
               and k.upper() not in {"ASTRBOT_IMAGE", "NAPCAT_IMAGE", "PYTHON_IMAGE", "PIP_INDEX", "VL_CONSOLE_PORT"}}
        result = subprocess.run(["docker", "compose", "--env-file", ".env.example", "-f", "docker-compose.yml",
                                 "--profile", "tools", "config", "--format", "json", "--no-env-resolution"],
                                cwd=ROOT, env=env, capture_output=True, check=True, timeout=30)
        check_compose(json.loads(result.stdout), pins)
        components = read_components(ROOT / "vendor/manifest.json")
        if not any(c["id"] == "@deepseek-ai/dsh" and c["version"] == pins["dsh"]["pinned"] for c in components):
            raise ValueError("Historical DSH archive differs from the version registry")
        for lock, declared in (("docker/astrbot-requirements.hashes", "docker/astrbot-requirements.lock"),
                               ("src/console/requirements.lock", "src/console/requirements.in"),
                               ("scripts/requirements.lock", "scripts/requirements.in")):
            resolved = packages(ROOT / lock, hashed=True)
            expected = packages(ROOT / declared, hashed=False)
            if not expected.items() <= resolved.items() or (lock.endswith(".hashes") and resolved != expected):
                raise ValueError(f"Version drift: {lock}")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError):
            print("[X] Docker Compose could not parse the tracked specification.")
        else:
            print(f"[X] {exc}")
        return 1
    print("[OK] Compose image pins, console publication, vendor versions and package locks match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
