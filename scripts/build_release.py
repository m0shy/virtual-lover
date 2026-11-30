# -*- coding: utf-8 -*-
"""打发行包：把程序本身和捆绑的第三方组件打成一个 zip，用户解压后双击 安装.bat 即可。

这是维护者用的工具，在本机运行（需要 Python 3.11+，不需要 Docker）：

    python scripts/build_release.py            # 生成待签名的 ZIP 候选
    python scripts/build_release.py --no-zip   # 仅生成待验收的展开目录（Windows）

包里有什么：
  - 通过隐私检查的审定源码、构建好的前端、启动器、文档、Dockerfile 与编排文件；
  - vendor/verified/plugins/ 里的核验插件（不含历史 DSH 安装包）。
包里一定没有什么：
  - data/（用户数据）、backups/、release/、.git；
  - GPT-SoVITS-v5/（语音引擎，用户自行安装）、research/、各种缓存。

程序是 AGPL-3.0，所以发行包里带着完整源码（包括前端的 Vue 源码，不只是构建产物）。
只从干净提交的 Git 对象和通过严格校验的组件目录取材。已有制品不会被覆盖。
此命令不代表正式放行，不持有签名密钥。发行前须执行独立发布签名和验证。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from check_privacy import load_terms, report, scan_tree
from component_integrity import directory, portable, read_components, verify_bundle
from frontend_integrity import BUILD_FILES, LICENSE_NOTICE, WEB, compare_dist, file_inventory, rebuild

ROOT = Path(__file__).resolve().parents[1]
RELEASE_DIR = ROOT / "release"
PRODUCT = "Virtual-lover"

# 开发与协作用的文件，用户用不到
EXCLUDE_TOP = {".github", ".githooks", ".gitignore", ".gitattributes"}
# 用户数据和本地大件，无论如何都不能进包
NEVER_TOP = {"data", "backups", "release", ".git", ".zcode", ".agents", ".codex", ".aws", "tmp", "research", "docs-review", "node_modules",
             "__pycache__", "GPT-SoVITS-v5"}

# 缺了任何一个，装出来的产品就不能用
REQUIRED = [
    "安装.bat", "启动.bat", "停止.bat", "备份.bat", "恢复.bat",
    "README.md", "README.en.md", "CONTRIBUTING.md", "SECURITY.md", "LICENSE", "LICENSES/THIRD-PARTY.md",
    "LICENSES/Virtual-lover-legacy-MIT.txt",
    "scripts/wait-docker.bat", "scripts/bootstrap.py", "scripts/backup.py",
    "scripts/start-bg.ps1", "scripts/stop-bg.ps1", "scripts/dsh-token.ps1", "scripts/console-token.ps1", "scripts/voice_engine.py",
    "scripts/secure-data.ps1", "scripts/preflight.ps1", "scripts/check_upstream.py", "scripts/check_plugins.py",
    "scripts/component_integrity.py", "scripts/frontend_integrity.py", "scripts/stack.ps1", "scripts/verify_release.py",
    "scripts/check_privacy.py",
    "scripts/model_policy.py", "scripts/startup_policy.py", "docs/upstream-versions.json",
    "scripts/Dockerfile", "scripts/.dockerignore", "scripts/requirements.lock",
    "docker-compose.yml", ".env.example", ".dockerignore",
    "docker/astrbot.Dockerfile", "docker/astrbot-requirements.hashes", "docker/astrbot-requirements.lock",
    "docker/entrypoint.sh", "docker/sync_plugins.py", "docker/pip-constraints.txt",
    "src/guard/vl_qq_guard.py",
    "src/guard/plugin/main.py", "src/guard/plugin/metadata.yaml", "src/guard/plugin/_conf_schema.json",
    "src/guard/plugin/policy.py", "src/guard/patch_companion_defaults.py",
    "src/qq_native/plugin/main.py", "src/qq_native/plugin/metadata.yaml", "src/qq_native/plugin/_conf_schema.json",
    "src/console/Dockerfile", "src/console/Dockerfile.dockerignore", "src/console/server.py", "src/console/requirements.lock",
    "src/console/security.py", "src/console/templates.py", "src/console/extras.py", "src/console/guard_probe.py", "src/console/schemas.py", "src/console/jobs.py", "src/console/VERSION", "src/console/upstream-versions.json",
    "src/console/office_api.py", "src/console/web/dist/index.html", "src/console/web/src/main.ts",
    "src/dsh/Dockerfile", "src/dsh/.dockerignore", "src/dsh/bridge.py", "src/dsh/office_core.py", "src/dsh/plugin/main.py",
    "src/dsh/plugin/metadata.yaml", "src/dsh/plugin/_conf_schema.json",
    "vendor/manifest.json", "vendor/README.md",
    "docs/运维.md", "docs/语音.md", "docs/privacy.md", "docs/release-status.md",
    "可选功能/启动大脑.bat", "可选功能/启动语音.bat", "可选功能/启动电脑助手.bat",
    "可选功能/停止可选功能.bat",
] + [(WEB / name).as_posix() for name in BUILD_FILES] + [(WEB / "dist" / LICENSE_NOTICE).as_posix()]


def say(msg: str = "") -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("ascii", "replace").decode("ascii"), flush=True)


def die(msg: str) -> None:
    say("[X] " + msg)
    sys.exit(1)


def git(*args: str, input: bytes | None = None) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", "--no-optional-locks", "--no-replace-objects", "-c", "core.fsmonitor=false", *args], cwd=ROOT,
                          env=env, input=input, capture_output=True, check=True, timeout=180).stdout


def source_blobs(commit: str) -> dict[str, bytes]:
    names: dict[str, str] = {}
    folded_paths: dict[str, str] = {}
    for row in git("ls-tree", "-rz", commit).split(b"\0"):
        if not row:
            continue
        meta, raw = row.split(b"\t", 1)
        rel = portable(raw.decode("utf-8"))
        if rel.parts[0].casefold() in EXCLUDE_TOP:
            continue
        if (not meta.startswith((b"100644 blob ", b"100755 blob "))
                or rel.parts[0].casefold() in {s.casefold() for s in NEVER_TOP}
                or any(part.casefold().startswith(".env") and part != ".env.example" for part in rel.parts)
                or rel.parts[0].casefold().startswith("gpt-sovits-")
                or tuple(p.casefold() for p in rel.parts[:2]) in (("vendor", "verified"), ("vendor", "plugins"), ("vendor", "dsh"))):
            raise ValueError(f"Forbidden release tree entry: {rel}")
        oid = meta.split()[-1].decode("ascii")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            raise ValueError(f"Invalid Git object ID: {rel}")
        for path in (*rel.parents, rel):
            name = path.as_posix()
            if folded_paths.setdefault(name.casefold(), name) != name:
                raise ValueError(f"Release tree contains case-colliding paths: {name}")
        names[rel.as_posix()] = oid
    if missing := set(REQUIRED) - names.keys():
        raise ValueError("Missing committed release files: " + ", ".join(sorted(missing)))
    if not any(n.startswith("src/console/web/dist/assets/") and n.endswith(".js") for n in names):
        raise ValueError("Missing committed frontend bundles")
    # No checkout filters, EOL conversion, export-ignore or export-subst.
    batch = git("cat-file", "--batch", input="".join(f"{oid}\n" for oid in names.values()).encode("ascii"))
    blobs = {}
    with io.BytesIO(batch) as stream:
        for name, oid in names.items():
            header = re.fullmatch(rb"([a-f0-9]+) blob ([0-9]+)\n", stream.readline(128))
            if not header or header[1] != oid.encode("ascii"):
                raise ValueError(f"Git did not return the committed blob: {name}")
            size = int(header[2])
            if size >= len(batch) - stream.tell():
                raise ValueError(f"Truncated Git batch response: {name}")
            data = stream.read(size)
            digest = hashlib.new("sha1" if len(oid) == 40 else "sha256", f"blob {size}\0".encode("ascii"))
            digest.update(data)
            if stream.read(1) != b"\n" or digest.hexdigest() != oid:
                raise ValueError(f"Git blob content does not match the tree: {name}")
            blobs[name] = data
        if stream.read(1):
            raise ValueError("Unexpected trailing Git batch data")
    return blobs


def stage_plugins(source: Path, bundle: Path, components: list[dict]) -> list[dict]:
    runtime = [comp for comp in components if "commit" in comp]
    # Older maintenance checkouts may keep a separately verified historical DSH archive.
    verify_bundle(source, components if os.path.lexists(source / "dsh") else runtime)
    bundle.mkdir()
    shutil.copytree(source / "plugins", bundle / "plugins", symlinks=True)
    verify_bundle(bundle, runtime)
    return runtime


def stage(blobs: dict[str, bytes], target: Path) -> list[dict]:
    target.mkdir()
    for rel, data in sorted(blobs.items()):
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".bat"):
            if not data.decode("gbk").lstrip().startswith("@chcp 936"):
                raise ValueError(f"Invalid launcher: {rel}")
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        with dst.open("xb") as out:
            out.write(data)
    return stage_plugins(ROOT / "vendor" / "verified", target / "vendor" / "verified",
                         read_components(target / "vendor" / "manifest.json"))


def make_zip(folder: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "x", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(file_inventory(folder)):
            zf.write(folder / name, f"{folder.name}/{name}")


def verify_zip(path: Path, folder_name: str, inventory: dict[str, str]) -> None:
    expected = {f"{folder_name}/{name}": digest for name, digest in inventory.items()}
    with zipfile.ZipFile(path) as zf:
        entries = zf.infolist()
        if len(entries) != len(expected) or {entry.filename for entry in entries} != expected.keys():
            raise ValueError("ZIP inventory differs from the checked release tree")
        for entry in entries:
            portable(entry.filename)
            if entry.is_dir() or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG):
                raise ValueError("ZIP contains a non-file entry")
            with zf.open(entry) as data:
                # Read to EOF so ZIP CRC checks are also exercised.
                if hashlib.file_digest(data, "sha256").hexdigest() != expected[entry.filename]:
                    raise ValueError(f"ZIP content differs: {entry.filename}")


def publish(candidate: Path, final: Path) -> None:
    if os.path.lexists(final):
        raise FileExistsError(final)
    if os.name == "nt":
        candidate.rename(final)  # Windows rename must fail, not overwrite, if final appears.
    elif not candidate.is_dir():
        os.link(candidate, final)  # Same-volume atomic create-if-absent; staging cleanup drops the other name.
    else:
        raise ValueError("Publishing an expanded directory without overwrite is supported only on Windows")


def write_release_integrity(folder: Path, commit: str, ver: str, components: list[dict]) -> None:
    """Write bundled-inventory SBOM and SHA-256 list (excluding only the list itself)."""
    sbom = {
        "product": PRODUCT,
        "version": ver,
        "source_commit": commit,
        "scope": "Bundled vendor artifacts only; not an inventory of image/runtime dependencies",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "components": [
            {"id": c.get("id"), "version": c.get("version"), "license": c.get("license"),
             "source": c.get("source"), "commit": c.get("commit"), "sha256": c.get("sha256")}
            for c in components
        ],
    }
    with (folder / "SBOM.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(sbom, ensure_ascii=False, indent=2) + "\n")
    lines = [f"{digest}  {name}" for name, digest in sorted(file_inventory(folder).items())]
    with (folder / "SHA256SUMS.txt").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def main() -> int:
    ap = argparse.ArgumentParser(description="打 Virtual-lover 的发行包")
    ap.add_argument("--no-zip", action="store_true", help="只生成目录，不压缩")
    ap.add_argument("--private-terms", type=Path, help="额外的本机私有词表（UTF-8，不打入包）")
    a = ap.parse_args()

    try:
        if git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none"):
            raise ValueError("工作区有未审定的改动；只能从审查后、完全干净的提交构建发行包。")
        commit = git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        checked, findings = scan_tree(ROOT, commit, terms=load_terms(ROOT, a.private_terms))
        if findings:
            report(findings)
            return 1
        say(f"[OK] Privacy checks passed for {checked} committed entries")
        blobs = source_blobs(commit)
        ver = blobs["src/console/VERSION"].decode("utf-8").strip()
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?", ver):
            raise ValueError("Invalid release version")
        name = f"{PRODUCT}-{ver}"
        folder = RELEASE_DIR / name
        zip_path = RELEASE_DIR / f"{name}-win64.zip"
        directory(RELEASE_DIR.parent)
        RELEASE_DIR.mkdir(exist_ok=True)
        directory(RELEASE_DIR)
        if os.path.lexists(folder) or os.path.lexists(zip_path):
            raise ValueError("已有同名发行物；拒绝覆盖。")
        if a.no_zip and os.name != "nt":
            raise ValueError("--no-zip is for Windows only")
        with tempfile.TemporaryDirectory(prefix=".vl-candidate-", dir=RELEASE_DIR) as temp:
            work = Path(temp)
            candidate = work / name
            components = stage(blobs, candidate)
            # Keep npm's deep cache paths out of the release staging tree on Windows.
            with tempfile.TemporaryDirectory(prefix="vl-web-") as build_tmp:
                files = compare_dist(candidate / WEB / "dist", rebuild(candidate / WEB, Path(build_tmp) / "web"))
            say(f"[OK] {len(files)} frontend files match the rebuild from committed inputs")
            write_release_integrity(candidate, commit, ver, components)
            if a.no_zip:
                publish(candidate, folder)
            else:
                candidate_zip = work / zip_path.name
                inventory = file_inventory(candidate)
                make_zip(candidate, candidate_zip)
                verify_zip(candidate_zip, name, inventory)
                with candidate_zip.open("rb+") as f:
                    os.fsync(f.fileno())
                publish(candidate_zip, zip_path)
        output = folder if a.no_zip else zip_path
        say(f"[OK] {output} ({commit})" + ("" if a.no_zip else f" ({human(output.stat().st_size)})"))
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        die(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
