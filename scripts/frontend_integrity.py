"""Independently build the console frontend and compare the exact file inventory."""
from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from component_integrity import directory, file_digest, mode, portable

WEB = Path("src/console/web")
BUILD_FILES = ("index.html", "package.json", "package-lock.json", "tsconfig.json", "tsconfig.app.json",
               "tsconfig.node.json", "vite.config.ts")
NODE_VERSION = "v24.18.0"
LICENSE_NOTICE = "assets/THIRD-PARTY-LICENSES.md"


def file_inventory(root: Path) -> dict[str, str]:
    directory(root)
    out: dict[str, str] = {}

    def visit(folder: Path) -> None:
        folded = set()
        for child in sorted(folder.iterdir()):
            rel = portable(child.relative_to(root).as_posix()).as_posix()
            if child.name.casefold() in folded:
                raise ValueError(f"Case collision: {rel}")
            folded.add(child.name.casefold())
            if stat.S_ISDIR(mode(child)):
                visit(child)
            else:
                out[rel] = file_digest(child)

    visit(root)
    return out


class IndexAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "link"}:
            attr = dict(attrs)
            arg = "src" if tag == "script" else "href"
            self.refs.append((tag, attr.get("type") if tag == "script" else attr.get("rel"), attr.get(arg)))


def verify_dist(dist: Path) -> dict[str, str]:
    files = file_inventory(dist)
    if not {"index.html", "sw.js", "manifest.webmanifest", "favicon.svg", LICENSE_NOTICE} <= files.keys():
        raise ValueError("Incomplete frontend output")
    if not (dist / LICENSE_NOTICE).read_text(encoding="utf-8").strip():
        raise ValueError("Empty frontend license notice")
    parser = IndexAssets()
    parser.feed((dist / "index.html").read_text(encoding="utf-8"))
    entry_scripts, styles = 0, 0
    for tag, kind, url in parser.refs:
        if (not isinstance(url, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]+", url)
                or portable(url[1:]).as_posix() not in files):
            raise ValueError("The console HTML references a missing or nonlocal asset")
        if tag == "script":
            if kind != "module" or not re.fullmatch(r"/assets/index-[\w-]+\.js", url):
                raise ValueError("The console HTML has an unexpected script entry")
            entry_scripts += 1
        elif kind == "stylesheet":
            styles += 1
    if entry_scripts != 1 or styles < 1:
        raise ValueError("The console HTML lacks its expected entry module or stylesheet")
    return files


def compare_dist(expected: Path, candidate: Path) -> dict[str, str]:
    old, new = verify_dist(expected), verify_dist(candidate)
    if old != new:
        changed = [name for name in sorted(old.keys() | new.keys()) if old.get(name) != new.get(name)]
        raise ValueError("Frontend does not match the independent rebuild: " + ", ".join(changed[:12]))
    return old


def rebuild(web: Path, work: Path) -> Path:
    directory(web)
    work.mkdir()
    for name in BUILD_FILES:
        file_digest(web / name)
        shutil.copyfile(web / name, work / name)
    for name in ("src", "public"):
        for rel in file_inventory(web / name):
            dst = work / name / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(web / name / rel, dst)
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    node = shutil.which("node.exe" if os.name == "nt" else "node")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("NPM_CONFIG_", "NODE_", "VITE_"))}
    user_config, global_config = work / ".npm-user-empty", work / ".npm-global-empty"
    user_config.touch(exist_ok=False)
    global_config.touch(exist_ok=False)
    env.update(npm_config_cache=str(work / "npm-cache"), npm_config_userconfig=str(user_config),
               npm_config_globalconfig=str(global_config), npm_config_registry="https://registry.npmjs.org/",
               CI="true", TZ="UTC")
    if not npm or not node or subprocess.check_output([node, "--version"], env=env, text=True, timeout=10).strip() != NODE_VERSION:
        raise ValueError(f"Independent build requires Node.js {NODE_VERSION} and its npm")
    subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=work, env=env, check=True, timeout=600)
    subprocess.run([npm, "run", "build", "--ignore-scripts"], cwd=work, env=env, check=True, timeout=300)
    return work / "dist"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--compare-built", type=Path, help="Compare an existing independent build; do not run npm")
    options.add_argument("--keep-build", type=Path, help="Keep the verified build in a new directory for further testing")
    args = parser.parse_args()
    web = Path(__file__).resolve().parents[1] / WEB
    try:
        if args.compare_built is not None:
            files = compare_dist(web / "dist", args.compare_built)
        elif args.keep_build is not None:
            files = compare_dist(web / "dist", rebuild(web, args.keep_build.absolute()))
        else:
            with tempfile.TemporaryDirectory(prefix="vl-frontend-") as tmp:
                files = compare_dist(web / "dist", rebuild(web, Path(tmp) / "web"))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"[X] {exc}")
        return 1
    print(f"[OK] {len(files)} frontend files match the independent build byte for byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
