"""Verify or materialize the release/build bundle. Never touch the vendor worktrees."""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path
from urllib.request import urlopen

from component_integrity import directory, file_digest, mode, portable, read_components, verify_bundle

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "vendor" / "verified"
DSH_URL = "https://registry.npmjs.org/@deepseek-ai/dsh/-/dsh-0.2.2-rc.1.tgz"


def git(*args: str, cwd: Path) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    if args[0] == "apply":
        env["GIT_CEILING_DIRECTORIES"] = str(cwd.parent)
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "protocol.file.allow=never",
                           *args], cwd=cwd, env=env, check=True, stdout=subprocess.PIPE, timeout=180).stdout


def export_plugin(comp: dict, caches: Path | None, stage: Path, target: Path) -> None:
    name, commit = comp["id"], comp["commit"]
    if caches is None:
        repo = stage / "repo"
        repo.mkdir()
        git("init", "--bare", cwd=repo)
        git("fetch", "--no-tags", "--depth=1", comp["source"], commit, cwd=repo)
    else:
        repo = caches / name
        directory(repo)
    if git("rev-parse", "--verify", commit + "^{commit}", cwd=repo).decode().strip() != commit:
        raise ValueError(f"Unexpected Git object for {name}")
    paths = set()
    for row in git("ls-tree", "-rz", commit, cwd=repo).split(b"\0"):
        if not row:
            continue
        meta, name_bytes = row.split(b"\t", 1)
        if not meta.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError(f"Refusing non-file component entry in {name}")
        paths.add(portable(name_bytes.decode("utf-8")).as_posix())
    archive = stage / "component.zip"
    git("archive", "--format=zip", f"--output={archive}", commit, cwd=repo)
    target.mkdir()
    with zipfile.ZipFile(archive) as zf:
        entries = [item for item in zf.infolist() if not item.is_dir()]
        if len(entries) != len(paths) or {item.filename for item in entries} != paths:
            raise ValueError(f"Git export differs from the pinned tree: {name}")
        for item in entries:
            path = target / portable(item.filename)
            path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(item) as source, path.open("xb") as out:
                shutil.copyfileobj(source, out)
    if comp.get("patch"):
        patch = ROOT / "vendor" / "patches" / comp["patch"]
        mode(patch)
        # --no-index runs on the export, not the maintainer's index. Do not allow unsafe paths.
        git("apply", "--no-index", "--whitespace=nowarn", str(patch), cwd=target)


def remove_stage(stage: Path, parent: Path) -> None:
    directory(stage)
    checked = stage.resolve(strict=True)
    if checked.parent != parent.resolve(strict=True):
        raise ValueError(f"Stage no longer belongs to the bundle directory: {stage}")

    def onerror(operation, name, info):
        error = info[1]
        path = Path(name)
        if (os.name != "nt" or operation is not os.unlink or not isinstance(error, PermissionError)
                or not path.parent.resolve(strict=True).is_relative_to(checked)
                or not stat.S_ISREG(mode(path))
                or not path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY):
            raise error
        # Only the Git object's read-only attribute in this invocation's scratch tree.
        path.chmod(stat.S_IWRITE)
        operation(name)

    shutil.rmtree(checked, onerror=onerror)


def materialize(target: Path, components: list[dict], caches: Path | None, dsh_cache: Path | None) -> None:
    if os.path.lexists(target):
        raise ValueError(f"Won't overwrite an existing bundle: {target}. Move it aside after review.")
    directory(target.parent)
    work = target.parent / (".vl-bundle-" + uuid.uuid4().hex)
    work.mkdir()
    try:
        sources, candidate = work / "sources", work / "bundle"
        sources.mkdir()
        (candidate / "plugins").mkdir(parents=True)
        for comp in components:
            if "commit" in comp:
                intermediate = sources / comp["id"]
                intermediate.mkdir()
                export_plugin(comp, caches, intermediate, candidate / "plugins" / comp["id"])
                continue
            dst = candidate / comp["artifact"]
            dst.parent.mkdir()
            if dsh_cache is not None:
                if file_digest(dsh_cache) != comp["sha256"]:
                    raise ValueError("The local DSH archive does not match the pin")
                shutil.copyfile(dsh_cache, dst)
            else:
                with urlopen(DSH_URL, timeout=45) as source, dst.open("xb") as out:
                    limit = 256 * 1024 * 1024
                    while chunk := source.read(1024 * 1024):
                        limit -= len(chunk)
                        if limit < 0:
                            raise ValueError("DSH archive exceeds the download limit")
                        out.write(chunk)
        remove_stage(sources, work)
        verify_bundle(candidate, components)
        if os.path.lexists(target):
            raise ValueError(f"Bundle destination appeared during materialization: {target}")
        candidate.rename(target)
    finally:
        remove_stage(work, target.parent)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument("--runtime-only", action="store_true", help="Materialize or verify only the runtime plugins")
    parser.add_argument("--bundle", type=Path, default=BUNDLE)
    parser.add_argument("--git-cache", type=Path, help="Use commit objects only, never working-tree files")
    parser.add_argument("--dsh-cache", type=Path, help="Use an archive only if it matches the pinned hash")
    args = parser.parse_args()
    try:
        components = read_components(ROOT / "vendor" / "manifest.json")
        if args.runtime_only:
            components = [comp for comp in components if "commit" in comp]
        if args.materialize:
            materialize(args.bundle.absolute(), components, args.git_cache, args.dsh_cache)
        verify_bundle(args.bundle, components)
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        print(f"[X] Component bundle: {exc}", file=sys.stderr)
        return 1
    print("[OK] Component bundle matches pinned bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
