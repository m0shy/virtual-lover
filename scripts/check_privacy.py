"""Check the Git index or a commit for private material, without logging values."""
from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import os
import re
import stat
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from component_integrity import mode, portable

ROOT = Path(__file__).resolve().parents[1]
LOCAL_TERMS = ".githooks/private-terms.local.txt"
LEGACY_TERMS = ".githooks/secret-patterns.local.txt"
MAX_FILE = 2 * 1024 * 1024
MAX_TREE = 48 * 1024 * 1024
OID = rb"[0-9a-f]{40}|[0-9a-f]{64}"
TEXT_EXTENSIONS = frozenset(".bat .cmd .css .html .in .js .json .lock .md .patch .ps1 .py .sh .svg "
                            ".toml .ts .txt .vue .webmanifest .yaml .yml .dockerfile .hashes .dockerignore".split())
TEXT_FILENAMES = frozenset({".coveragerc", ".dockerignore", ".env.example", ".gitattributes", ".gitignore",
                            "dockerfile", "license", "pre-commit", "version"})
PRIVATE_PARTS = frozenset({"data", "backups", "release", "research", "tmp", "docs-review", "node_modules",
                           ".codex", ".agents", ".aws", ".zcode", ".ssh", ".venv", ".pytest_cache", ".ruff_cache",
                           "__pycache__", "playwright-report", "test-results", "napcat_data", "napcat_config"})
PRIVATE_FILES = frozenset({".gitmodules", ".lfsconfig", ".npmrc", ".pypirc", ".netrc", "console.json",
                           "cmd_config.json", "webui.json", "onebot11.json", "bind.json", "allowed_signers",
                           "credentials.json", "secrets.json", "secrets.yml", "secrets.yaml", "personas.json",
                           "persona.json"})
PRIVATE_V4 = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16"))
ULA = ipaddress.ip_network("fc00::/7")

TOKEN_PREFIXES = re.compile(
    r"(?<![\w-])(?:sk-[A-Za-z0-9_-]{20,}|ark-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|hf_[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|"
    r"xox[baprs]-[A-Za-z0-9-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16})(?![\w-])",
)
AUTH_VALUE = re.compile(r"(?i)\bBearer[ \t]+[A-Za-z0-9._~+/=-]{20,}|"
                        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
CONFIG_SECRET = re.compile(
    r"""(?ix)(?<![\w.-])["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|onebot[_-]?token|
        ws[_-]reverse[_-]token|read[_-]token|write[_-]token|client[_-]secret|app[_-]secret|
        (?:astrbot[_-])?password)["']?[ \t]*[:=][ \t]*
        (?P<quote>["'])[!-~]{12,}?(?P=quote)""",
)
ENV_SECRET = re.compile(
    r"(?i)^\s*(?:export\s+)?(?:[A-Z0-9]+_)*(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|APP_SECRET|PASSWORD)"
    r"\s*=\s*[A-Za-z0-9._~+/=-]{12,}\s*(?:#.*)?$",
)
URL = re.compile(r"\b(?:https?|wss?)://[^\s\"'<>`\\]+", re.IGNORECASE)
CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")
QUERY_SECRETS = frozenset({"key", "apikey", "api_key", "token", "access_token", "password",
                           "x-amz-credential", "x-amz-signature", "x-goog-signature"})


class CheckError(ValueError):
    """An incomplete check; the message must not include private input."""


@dataclass(frozen=True)
class Finding:
    location: str
    rule: str
    line: int = 0

    def __str__(self) -> str:
        return f"{self.location}{':' + str(self.line) if self.line else ''} [{self.rule}]"


def normalized(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def load_terms(root: Path, extra: Path | None = None) -> tuple[str, ...]:
    if os.path.lexists(root / LEGACY_TERMS):
        raise CheckError("Legacy local regex list present. Review it privately and migrate literal terms, then move it out of the checkout.")
    paths = ([root / LOCAL_TERMS] if os.path.lexists(root / LOCAL_TERMS) else []) + ([extra] if extra is not None else [])
    terms: set[str] = set()
    for path in paths:
        try:
            if not stat.S_ISREG(mode(path)):
                raise CheckError("Private term lists must be regular UTF-8 text files.")
            with path.open("rb") as stream:
                raw = stream.read(64 * 1024 + 1)
            if len(raw) > 64 * 1024:
                raise CheckError("Private term list is too large.")
            for line in raw.decode("utf-8-sig").splitlines():
                term = line.strip()
                if term and not term.startswith("#"):
                    if not 2 <= len(term) <= 256 or CONTROL.search(term):
                        raise CheckError("Use one private literal (2 to 256 characters) per line.")
                    terms.add(normalized(term))
        except (OSError, UnicodeError) as exc:
            raise CheckError("Cannot read the private term list as UTF-8.") from exc
        except ValueError as exc:
            if isinstance(exc, CheckError):
                raise
            raise CheckError("Invalid private term list file type.") from exc
    if len(terms) > 256:
        raise CheckError("Too many private terms (limit: 256).")
    return tuple(sorted(terms))


def path_rule(name: str, terms: tuple[str, ...]) -> str | None:
    try:
        path = portable(name)
    except ValueError:
        return "NONPORTABLE_PATH"
    if any(unicodedata.category(c) in {"Cc", "Cf"} for c in name):
        return "NONPORTABLE_PATH"
    parts = tuple(normalized(part) for part in path.parts)
    base = parts[-1]
    if (any(part in PRIVATE_PARTS or part == ".git" or part.startswith("gpt-sovits-")
            or ((part == ".env" or part.startswith(".env.")) and name != ".env.example")
            or part.endswith((".env", ".local")) or ".local." in part for part in parts)
            or base in PRIVATE_FILES or re.fullmatch(r"onebot11(?:_[^/]+)?\.json", base)
            or base.startswith(("交付说明-", "安全修补验收"))):
        return "PRIVATE_PATH"
    if parts[0] == "vendor" and not (parts in {("vendor", "manifest.json"), ("vendor", "readme.md")}
                                     or (len(parts) == 3 and parts[1] == "patches" and base.endswith(".patch"))):
        return "UNREVIEWED_VENDOR"
    if TOKEN_PREFIXES.search(name) or (terms and any(term in normalized(name) for term in terms)):
        return "PRIVATE_NAME"
    if base not in TEXT_FILENAMES and path.suffix.lower() not in TEXT_EXTENSIONS:
        return "UNREVIEWED_FILE_TYPE"
    return None


def decode_text(name: str, data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            if not name.lower().endswith((".bat", ".cmd")):
                raise
            text = data.decode("gbk")
    if CONTROL.search(text):
        raise CheckError("Control characters or unsupported encoding.")
    return text


def url_rule(value: str) -> str | None:
    try:
        url = urlsplit(value.rstrip(".,);}"))
        host = url.hostname
    except ValueError:
        return None  # A code template, not a literal URL.
    if not host:
        return None
    if url.username is not None or any(key.lower() in QUERY_SECRETS and val for key, val in parse_qsl(url.query)):
        return "URL_CREDENTIAL"
    host = host.rstrip(".").lower()
    if host.endswith((".internal", ".local", ".lan", ".corp", ".home.arpa")):
        return "PRIVATE_ENDPOINT"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if (isinstance(address, ipaddress.IPv4Address) and any(address in net for net in PRIVATE_V4)
            or isinstance(address, ipaddress.IPv6Address) and (address.is_link_local or address in ULA)):
        return "PRIVATE_ENDPOINT"
    return None


def content_findings(name: str, data: bytes, terms: tuple[str, ...] = ()) -> list[Finding]:
    if len(data) > MAX_FILE:
        return [Finding(name, "OVERSIZED_FILE")]
    try:
        text = decode_text(name, data)
    except (UnicodeError, CheckError):
        return [Finding(name, "UNREVIEWED_ENCODING")]
    if re.match(r"version https://git-lfs\.github\.com/spec/v1(?:\r?\n|\Z)", text):
        return [Finding(name, "UNREVIEWED_LFS_OBJECT")]
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        rules = {rule for rule, pattern in (("TOKEN_FORMAT", TOKEN_PREFIXES), ("AUTH_VALUE", AUTH_VALUE),
                                             ("PRIVATE_KEY", PRIVATE_KEY), ("CREDENTIAL_LITERAL", CONFIG_SECRET),
                                             ("ENV_CREDENTIAL", ENV_SECRET)) if pattern.search(line)}
        rules.update(rule for match in URL.finditer(line) if (rule := url_rule(match[0])))
        if terms:
            folded = normalized(line)
            if any(term in folded for term in terms):
                rules.add("PRIVATE_TERM")
        hits.extend(Finding(name, rule, number) for rule in sorted(rules))
    return hits


def git(root: Path, *args: str, input: bytes | None = None, use_index: bool = False) -> bytes:
    # Git passes an alternate index to hooks for partial commits. Scan that exact index.
    env = {key: val for key, val in os.environ.items()
           if not key.upper().startswith("GIT_") or (use_index and key.upper() == "GIT_INDEX_FILE")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    try:
        return subprocess.run(["git", "--no-optional-locks", "--no-replace-objects", "-c", "core.fsmonitor=false", *args],
                              cwd=root, env=env, input=input, capture_output=True, check=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise CheckError("Git could not read the requested objects or index.") from exc


def read_blobs(root: Path, ids: list[bytes]) -> dict[bytes, bytes]:
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {}
    if any(not re.fullmatch(OID, oid) for oid in ids):
        raise CheckError("Invalid Git object ID.")
    request = b"\n".join(ids) + b"\n"
    headers = git(root, "cat-file", "--batch-check", input=request).splitlines()
    sizes = []
    if len(headers) != len(ids):
        raise CheckError("Incomplete Git object inventory.")
    for oid, header in zip(ids, headers, strict=True):
        match = re.fullmatch(rb"([a-f0-9]+) blob ([0-9]{1,18})", header)
        if not match or match[1] != oid:
            raise CheckError("A referenced blob is missing or invalid.")
        sizes.append(int(match[2]))
    if max(sizes) > MAX_FILE or sum(sizes) > MAX_TREE:
        raise CheckError("Git content exceeds privacy scan size limits; review the object inventory.")
    blobs = {}
    with io.BytesIO(git(root, "cat-file", "--batch", input=request)) as stream:
        for oid, size in zip(ids, sizes, strict=True):
            header = f"blob {size}".encode("ascii")
            if stream.readline(128) != oid + b" " + header + b"\n":
                raise CheckError("Unexpected Git blob header.")
            data = stream.read(size)
            digest = hashlib.new("sha1" if len(oid) == 40 else "sha256", header + b"\0" + data)
            if len(data) != size or stream.read(1) != b"\n" or digest.hexdigest().encode("ascii") != oid:
                raise CheckError("Git blob does not match its object ID.")
            blobs[oid] = data
        if stream.read(1):
            raise CheckError("Unexpected trailing Git object data.")
    return blobs


def scan_tree(root: Path, revision: str | None = None, *, terms: tuple[str, ...] = ()) -> tuple[int, list[Finding]]:
    try:
        top = Path(git(root, "rev-parse", "--show-toplevel").rstrip(b"\r\n").decode("utf-8"))
    except UnicodeError as exc:
        raise CheckError("Repository root is not valid UTF-8.") from exc
    if top.resolve() != root.resolve():
        raise CheckError("Expected a Git repository at the project root, not a parent repository.")
    if revision is None:
        rows = git(root, "ls-files", "--stage", "-z", use_index=True)
    else:
        oid = git(root, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()
        if not re.fullmatch(OID, oid):
            raise CheckError("Expected a Git commit.")
        rows = git(root, "ls-tree", "-rz", oid.decode("ascii"))
    if not rows or not rows.endswith(b"\0"):
        raise CheckError("The selected Git tree is empty or could not be enumerated.")
    findings = []
    entries: dict[str, bytes] = {}
    spellings = {}
    for index, row in enumerate(rows[:-1].split(b"\0"), 1):
        label = f"Git entry #{index}"
        meta, _, raw = row.partition(b"\t")
        if revision is None:
            match = re.fullmatch(rb"100(?:644|755) (" + OID + rb") 0", meta)
        else:
            match = re.fullmatch(rb"100(?:644|755) blob (" + OID + rb")", meta)
        if not match:
            findings.append(Finding(label, "NONREGULAR_OR_UNMERGED"))
            continue
        try:
            name = raw.decode("utf-8")
        except UnicodeError:
            findings.append(Finding(label, "NONPORTABLE_PATH"))
            continue
        if rule := path_rule(name, terms):
            findings.append(Finding(label, rule))
            continue
        path = portable(name)
        if name in entries or any(spellings.setdefault(normalized(p.as_posix()), p.as_posix()) != p.as_posix()
                                  for p in (*path.parents, path)):
            findings.append(Finding(label, "PATH_COLLISION"))
            continue
        entries[name] = match[1]
    blobs = read_blobs(root, list(entries.values()))
    for name, oid in entries.items():
        findings.extend(content_findings(name, blobs[oid], terms))
    return index, findings


def report(findings: list[Finding]) -> None:
    for finding in findings[:40]:
        print(f"[privacy] {finding}")
    print(f"[privacy] Blocked: {len(findings)} finding(s). Values are not logged.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument("--staged", action="store_true", help="check the entire Git index (default)")
    selector.add_argument("--commit", metavar="REV", help="check one commit, not its ancestors")
    parser.add_argument("--private-terms", type=Path, help="optional private UTF-8 file outside the repository")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        total, findings = scan_tree(ROOT, args.commit, terms=load_terms(ROOT, args.private_terms))
    except (CheckError, OSError) as exc:
        # CheckError messages are intentionally safe; unexpected OS details may include private paths.
        print(f"[privacy] Check did not complete: {exc if isinstance(exc, CheckError) else 'filesystem error'}")
        return 2
    if findings:
        report(findings)
        return 1
    print(f"[privacy] Checked {total} Git entries. No configured privacy rules matched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
