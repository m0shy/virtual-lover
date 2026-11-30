#!/usr/bin/env python3
"""Verify bundled plugin sources and reconcile the volume before AstrBot imports them."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
import uuid
from pathlib import Path

from component_integrity import PLUGIN, SHA256, directory, directory_digest, mode, require_entries

HERE = Path(__file__).resolve().parent
SRC = HERE / "plugins"
MANIFEST = HERE / "bundled.json"
DST = Path("/AstrBot/data/plugins")
MARK = ".vl-bundled.json"
QUARANTINE = ".vl-quarantine"
PENDING = ".vl-sync-in-progress"
REQUIRED = {"vl_guard", "vl_dsh", "vl_qq_native"}


def write_manifest() -> None:
    components = {p.name: directory_digest(p) for p in sorted(SRC.iterdir())}
    validate_manifest(components)
    with MANIFEST.open("x", encoding="utf-8") as out:
        json.dump(components, out, indent=2)


def validate_manifest(want: dict) -> None:
    if (not isinstance(want, dict) or not REQUIRED <= want.keys()
            or any(not PLUGIN.fullmatch(n) or not isinstance(v, str) or not SHA256.fullmatch(v)
                   for n, v in want.items())):
        raise ValueError("Invalid bundled plugin manifest")


def sync() -> None:
    want = json.loads(MANIFEST.read_text(encoding="utf-8"))
    validate_manifest(want)
    require_entries(SRC, set(want))
    for name, expected in want.items():
        if directory_digest(SRC / name) != expected:
            raise ValueError(f"Image plugin fingerprint mismatch: {name}")

    DST.mkdir(parents=True, exist_ok=True)
    directory(DST)
    pending = DST / PENDING
    if os.path.lexists(pending):
        raise ValueError(f"Interrupted plugin transaction: {pending}; inspect {QUARANTINE} before starting")
    for entry in DST.iterdir():
        if entry.name in want:
            continue
        if entry.name == QUARANTINE:
            directory(entry)
            if any(os.path.lexists(entry / name) for name in ("main.py", QUARANTINE + ".py", "__init__.py")):
                raise ValueError(f"Unsafe quarantine directory: {entry}")
        elif entry.name in (MARK, "组件不在这里.txt") and stat.S_ISREG(mode(entry)):
            continue
        else:
            raise ValueError(f"Unreviewed entry: {entry}; preserve it outside the plugin volume before starting")

    update = []
    for name, expected in want.items():
        try:
            if directory_digest(DST / name) == expected:
                continue
        except (FileNotFoundError, ValueError):
            pass  # Do not follow an altered entry; preserve the entry itself by renaming it.
        update.append(name)

    txn = DST / QUARANTINE / uuid.uuid4().hex
    with pending.open("x", encoding="utf-8") as lock:
        lock.write(txn.relative_to(DST).as_posix() + "\n")
        lock.flush()
        os.fsync(lock.fileno())
    incoming, original = txn / "incoming", txn / "original"
    moved_old, moved_new = [], []
    try:
        incoming.mkdir(parents=True)
        original.mkdir()
        for name in update:
            shutil.copytree(SRC / name, incoming / name, symlinks=True)
            if directory_digest(incoming / name) != want[name]:
                raise ValueError(f"Staged plugin fingerprint mismatch: {name}")
        for name in update:
            target = DST / name
            if os.path.lexists(target):
                target.rename(original / name)
                moved_old.append(name)
            (incoming / name).rename(target)
            moved_new.append(name)
        for name, expected in want.items():
            if directory_digest(DST / name) != expected:
                raise ValueError(f"Installed plugin fingerprint mismatch: {name}")
        # Never treat the previous record's keys as paths. This record is diagnostic only.
        mark = txn / MARK
        mark.write_text(json.dumps({"components": want}, indent=2) + "\n", encoding="utf-8")
        mark.replace(DST / MARK)
    except (OSError, ValueError) as exc:
        try:
            for name in reversed(moved_new):
                (DST / name).rename(incoming / name)
            for name in reversed(moved_old):
                (original / name).rename(DST / name)
        except OSError as rollback_exc:
            raise ValueError(f"Plugin update failed and rollback incomplete. Preserve {pending} and {txn}: "
                             f"{exc}; {rollback_exc}") from rollback_exc
        pending.unlink()
        raise
    pending.unlink()
    incoming.rmdir()
    if moved_old:
        print(f"[Virtual-lover] Previous plugin bytes retained in {original}", flush=True)
    else:
        original.rmdir()
        txn.rmdir()
    print(f"[Virtual-lover] Verified {len(want)} plugins; reconciled {len(update)}. "
          "Activation preferences were not changed.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", action="store_true")
    args = parser.parse_args()
    try:
        write_manifest() if args.manifest else sync()
    except (OSError, ValueError) as exc:
        print(f"[X] Plugin verification did not complete: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
