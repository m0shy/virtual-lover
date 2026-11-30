"""Verify a detached OpenSSH signature before extracting a release ZIP."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

NAMESPACE = "virtual-lover-release-v1"
PUBLISHER = "virtual-lover-release"


def ssh_keygen() -> str:
    # Do not let a file next to an untrusted download shadow the system verifier.
    if os.name == "nt":
        program = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH" / "ssh-keygen.exe"
        if program.is_absolute() and program.is_file():
            return str(program)
    else:
        program = shutil.which("ssh-keygen", path="/usr/bin:/usr/local/bin:/bin")
        if program:
            return program
    raise RuntimeError("Install the trusted system OpenSSH client with SSH signature support")


def verify(archive: Path, signature: Path, allowed_signers: Path) -> None:
    archive, signature, allowed_signers = (p.resolve(strict=True) for p in (archive, signature, allowed_signers))
    if archive.suffix.casefold() != ".zip" or not all(p.is_file() for p in (archive, signature, allowed_signers)):
        raise ValueError("Expected a ZIP, a detached signature and a trusted allowed_signers file")
    if allowed_signers in {archive, signature} or signature == archive:
        raise ValueError("ZIP, signature and allowed_signers must be separate files")
    if os.name == "nt" and any(str(p).startswith("\\\\") or ":" in str(p.relative_to(p.anchor))
                               for p in (archive, signature, allowed_signers)):
        raise ValueError("Use ordinary local files in a trusted directory")
    with archive.open("rb") as data:
        result = subprocess.run(
            [ssh_keygen(), "-Y", "verify", "-n", NAMESPACE, "-I", PUBLISHER,
             "-f", str(allowed_signers), "-s", str(signature)],
            stdin=data, capture_output=True, check=False, timeout=180,
        )
    if result.returncode:
        raise ValueError("Rejected: ZIP or signature is invalid, or the publisher is not authorized by allowed_signers")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--allowed-signers", type=Path, required=True,
                        help="Trusted publisher list provisioned independently of the ZIP and signature")
    args = parser.parse_args()
    try:
        verify(args.archive, args.signature, args.allowed_signers)
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"[X] Release verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"[OK] ZIP signature verified for {PUBLISHER} against the supplied trust list")
    return 0


if __name__ == "__main__":
    sys.exit(main())
