"""Verify exact, canonical component bytes without importing component code."""
from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path, PurePosixPath

SHA256 = re.compile(r"[0-9a-f]{64}\Z")
PLUGIN = re.compile(r"(?:astrbot_plugin|vl)_[a-z0-9_]+\Z")
DSH_ARTIFACT = "dsh/deepseek-ai-dsh-0.2.2-rc.1.tgz"


def mode(path: Path) -> int:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"Link or reparse point is not allowed: {path}")
    return info.st_mode


def portable(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or path.as_posix() != name
            or any(part == "." or part == ".." or part.casefold() == ".git"
                   or part.endswith((".", " ")) or any(c in ':\\*?"<>|' or ord(c) < 32 for c in part)
                   or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])", part.split(".")[0])
                   for part in path.parts)):
        raise ValueError(f"Nonportable path: {name!r}")
    return path


def directory(path: Path) -> None:
    if not stat.S_ISDIR(mode(path)):
        raise ValueError(f"Expected directory: {path}")


def file_digest(path: Path) -> str:
    if not stat.S_ISREG(mode(path)):
        raise ValueError(f"Expected ordinary file: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def directory_digest(folder: Path) -> str:
    directory(folder)
    digest = hashlib.sha256()

    def visit(parent: Path) -> None:
        seen = set()
        for path in sorted(parent.iterdir(), key=lambda p: p.name):
            rel = portable(path.relative_to(folder).as_posix()).as_posix()
            folded = path.name.casefold()
            if folded in seen:
                raise ValueError(f"Case collision: {path}")
            seen.add(folded)
            if stat.S_ISDIR(mode(path)):
                digest.update(b"D\0" + rel.encode("utf-8") + b"\0")
                visit(path)
            else:
                digest.update(b"F\0" + rel.encode("utf-8") + b"\0" + bytes.fromhex(file_digest(path)))

    visit(folder)
    return digest.hexdigest()


def require_entries(folder: Path, names: set[str]) -> None:
    directory(folder)
    actual = {path.name for path in folder.iterdir()}
    if actual != names:
        raise ValueError(f"Unexpected inventory in {folder}: missing={sorted(names - actual)}, "
                         f"extra={sorted(actual - names)}")


def read_components(manifest: Path) -> list[dict]:
    if not stat.S_ISREG(mode(manifest)):
        raise ValueError(f"Invalid manifest: {manifest}")
    payload = json.loads(manifest.read_text("utf-8"))
    if not isinstance(payload, dict) or payload.get("format") != 2:
        raise ValueError("Unsupported component manifest")
    components = payload.get("components")
    ids = set()
    if not isinstance(components, list) or not components:
        raise ValueError("Missing components")
    for comp in components:
        if not isinstance(comp, dict) or not SHA256.fullmatch(str(comp.get("sha256", ""))):
            raise ValueError("Invalid component checksum")
        name = comp.get("id")
        if not isinstance(name, str) or name in ids:
            raise ValueError("Invalid or duplicate component id")
        ids.add(name)
        if name == "@deepseek-ai/dsh":
            if comp.get("artifact") != DSH_ARTIFACT or "commit" in comp:
                raise ValueError("Unexpected DSH archive")
        elif (not PLUGIN.fullmatch(name) or "artifact" in comp
              or not re.fullmatch(r"[0-9a-f]{40}", str(comp.get("commit", "")))
              or not re.fullmatch(r"https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", str(comp.get("source", "")))
              or comp.get("patch") not in (None, name + ".patch")):
            raise ValueError(f"Invalid plugin pin: {name}")
    if ids == {"@deepseek-ai/dsh"}:
        raise ValueError("No plugins in manifest")
    return components


def verify_plugins(folder: Path, components: list[dict]) -> None:
    plugins = [comp for comp in components if "commit" in comp]
    require_entries(folder, {comp["id"] for comp in plugins})
    for comp in plugins:
        path = folder / comp["id"]
        actual = directory_digest(path)
        if actual != comp["sha256"]:
            raise ValueError(f"{comp['id']} digest mismatch: expected {comp['sha256']}, got {actual}")


def verify_bundle(folder: Path, components: list[dict]) -> None:
    artifacts = [comp for comp in components if "artifact" in comp]
    require_entries(folder, {"plugins", "dsh"} if artifacts else {"plugins"})
    verify_plugins(folder / "plugins", components)
    if artifacts:
        require_entries(folder / "dsh", {Path(comp["artifact"]).name for comp in artifacts})
    for comp in artifacts:
        if file_digest(folder / comp["artifact"]) != comp["sha256"]:
            raise ValueError(f"Archive digest mismatch: {comp['artifact']}")
