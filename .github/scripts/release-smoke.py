"""Exercise detached verification and independently inspect an unreleased test ZIP."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from component_integrity import portable, read_components, verify_bundle  # noqa: E402
from verify_release import NAMESPACE, PUBLISHER, ssh_keygen  # noqa: E402


def check(condition, description):
    if not condition:
        raise ValueError(description)


def call(*args, cwd, expected=0):
    result = subprocess.run(args, cwd=cwd, capture_output=True, check=False, timeout=180)
    if result.returncode != expected:
        raise RuntimeError(f"Unexpected result ({result.returncode}) from {Path(args[0]).name}: "
                           f"{(result.stdout + result.stderr).decode('utf-8', errors='replace')[-1000:]}")
    return result.stdout


def signed_exercise(archive: Path, scratch: Path) -> None:
    program = ssh_keygen()
    signer = scratch / 'trust'
    download = scratch / 'download'
    signer.mkdir()
    download.mkdir()
    known = signer / 'publisher'
    unknown = signer / 'other-publisher'
    for key in (known, unknown):
        call(program, '-q', '-t', 'ed25519', '-C', 'disposable-test-key', '-N', '', '-f', str(key), cwd=signer)
    trust = signer / 'allowed_signers'
    pubkey = known.with_suffix('.pub').read_text(encoding='ascii').split()[:2]
    trust.write_text(f'{PUBLISHER} namespaces="{NAMESPACE}" {" ".join(pubkey)}\n', encoding='ascii')

    def sign(path: Path, key: Path, namespace: str = NAMESPACE) -> Path:
        call(program, '-Y', 'sign', '-f', str(key), '-n', namespace, str(path), cwd=signer)
        return path.with_name(path.name + '.sig')

    def verify(path: Path, signature: Path, *, expected=0, trust_list=trust) -> None:
        # Run the verifier from trusted source, never from the download or its unpacked contents.
        call(sys.executable, '-I', str(ROOT / 'scripts/verify_release.py'), str(path),
             '--signature', str(signature), '--allowed-signers', str(trust_list),
             cwd=download, expected=expected)

    signature = sign(archive, known)
    verify(archive, signature)
    verify(archive, signature, expected=1, trust_list=signer / 'missing')
    verify(archive, download / 'missing.zip.sig', expected=1)
    wrong_key = download / 'other-publisher.zip'
    wrong_namespace = download / 'other-namespace.zip'
    edited = download / 'changed.zip'
    content = archive.read_bytes()
    wrong_key.write_bytes(content)
    wrong_namespace.write_bytes(content)
    edited.write_bytes(content + b'changed')
    verify(edited, signature, expected=1)
    verify(archive, sign(wrong_key, unknown), expected=1)
    verify(archive, sign(wrong_namespace, known, 'unrelated-artifact'), expected=1)
    print('[OK] Detached signature: accepted correct ZIP and rejected tampering, wrong key/namespace and missing inputs')


def check_package(archive: Path, unpacked: Path) -> None:
    version = (ROOT / 'src/console/VERSION').read_text(encoding='utf-8').strip()
    folder = f'Virtual-lover-{version}'
    check(archive.name == f'{folder}-win64.zip', 'Wrong package filename')
    commit = call('git', 'rev-parse', '--verify', 'HEAD', cwd=ROOT).decode('ascii').strip()
    expected_source = {}
    for record in call('git', 'ls-tree', '-rz', commit, cwd=ROOT).split(b'\0'):
        if record:
            metadata, raw_name = record.split(b'\t', 1)
            name = raw_name.decode('utf-8')
            if name.split('/')[0] not in {'.github', '.githooks', '.gitignore', '.gitattributes'}:
                expected_source[name] = metadata.rsplit(b' ', 1)[1].decode('ascii')
    plugin_path = ROOT / 'vendor/verified/plugins'
    expected_vendor = {p.relative_to(ROOT).as_posix() for p in plugin_path.rglob('*') if p.is_file()}
    entries = set(expected_source) | expected_vendor | {'SBOM.json', 'SHA256SUMS.txt'}
    forbidden = {'data', 'backups', 'release', 'tmp', 'research', 'gpt-sovits-v5', 'node_modules', 'docs-review'}

    with zipfile.ZipFile(archive) as zf:
        actual = zf.namelist()
        check(len(actual) == len(entries) and set(actual) == {f'{folder}/{name}' for name in entries},
              'Unexpected ZIP inventory')
        check(len(actual) == len({name.casefold() for name in actual}), 'Case-colliding ZIP entries')
        digests: dict[str, str] = {}
        prefix = f'{folder}/'
        launchers = 0
        for item in zf.infolist():
            name = portable(item.filename.removeprefix(prefix))
            rel = name.as_posix()
            check(not item.is_dir() and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG), 'Not a regular file')
            check(name.parts[0].casefold() not in forbidden and not any(
                part.casefold().startswith('.env') and part != '.env.example' for part in name.parts
            ) and name.parts[:2] not in {('vendor', 'dsh'), ('vendor', 'plugins')}
                  and name.parts[:3] != ('vendor', 'verified', 'dsh'), 'Private or historical input in ZIP')
            data = zf.read(item)  # Includes CRC validation.
            path = unpacked.joinpath(*name.parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            blob = data
            if path.suffix == '.bat' and rel in expected_source:
                check(data.decode('gbk').startswith('@chcp 936') and b'\r' not in data.replace(b'\r\n', b'')
                      and b'\n' not in data.replace(b'\r\n', b'') and data.endswith(b'\r\n'), 'Bad BAT encoding or line endings')
                launchers += 1
                blob = data.replace(b'\r\n', b'\n')
            if oid := expected_source.get(rel):
                computed = hashlib.new('sha1' if len(oid) == 40 else 'sha256', f'blob {len(blob)}\0'.encode() + blob)
                check(computed.hexdigest() == oid, f'ZIP differs from the committed source: {rel}')
            if rel != 'SHA256SUMS.txt':
                digests[rel] = hashlib.sha256(data).hexdigest()
            with path.open('xb') as saved:
                saved.write(data)

    sums = (unpacked / 'SHA256SUMS.txt').read_text(encoding='utf-8').splitlines()
    check(sums == [f'{digest}  {name}' for name, digest in sorted(digests.items())], 'ZIP checksums do not match')
    check((unpacked / 'src/console/VERSION').read_text(encoding='utf-8').strip() == version, 'Wrong bundled version')
    components = [c for c in read_components(ROOT / 'vendor/manifest.json') if 'commit' in c]
    verify_bundle(unpacked / 'vendor/verified', components)
    sbom = json.loads((unpacked / 'SBOM.json').read_text(encoding='utf-8'))
    check(sbom['version'] == version and sbom['source_commit'] == commit, 'SBOM does not match source')
    check({c['id']: (c['commit'], c['sha256']) for c in sbom['components']}
          == {c['id']: (c['commit'], c['sha256']) for c in components} and len(sbom['components']) == len(components),
          'SBOM does not match bundled runtime components')
    check(re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit) is not None, 'Invalid source commit')
    print(f'[OK] {len(entries)} ZIP files; {len(digests)} SHA-256 checksums; {launchers} GBK/CRLF launchers; '
          f'{len(components)} verified plugins; source {commit}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='vl-release-smoke-') as tmp:
        scratch = Path(tmp).resolve()
        # Never write a test signature next to the original artifact.
        test_archive = scratch / archive.name
        test_archive.write_bytes(archive.read_bytes())
        signed_exercise(test_archive, scratch)
        check_package(test_archive, scratch / 'unpacked')


if __name__ == '__main__':
    main()
