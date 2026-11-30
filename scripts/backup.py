# -*- coding: utf-8 -*-
"""用户数据的备份与恢复。数据只有一份，就是 data/ 目录。

由 备份.bat / 恢复.bat 调用（在 tools 容器里运行，见 docker-compose.yml）：

    backup.py create --interactive
    backup.py list
    backup.py restore --interactive
    backup.py verify <备份名>

约定：
  - 备份落在 backups/<时间戳>/data/，默认不自动删除历史备份。
  - 备份里有 API Key、聊天记录和 QQ 登录态：每份备份都自带 README-DO-NOT-UPLOAD.txt 与
    .gitignore，不要外传。
  - create 与 restore 都应当在应用服务**停止**时运行（两个 bat 会先 docker compose stop）。
    宿主机可选进程也必须关闭。脚本不会在原库上执行检查点。

不加密时只用标准库；加密备份（create --encrypt）需要 cryptography（tools 镜像已装）。
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import warnings
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional
from urllib.parse import quote

from startup_policy import MAINTENANCE_DIR, RESTORE_PENDING, require_no_restore, unique_object

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
BACKUPS = ROOT / "backups"
DEFAULT_KEEP = 0
STAMP = "%Y%m%d-%H%M%S"
DB_SUFFIXES = (".db", ".sqlite", ".sqlite3")
RESTORE_PREFIX = ".vl-restore-"
ARCHIVE_LIMIT = 256 * 1024**3
ARCHIVE_MEMBERS = 250_000

# 复制时跳过：日志与 Python 缓存（都能再生）。data/astrbot/plugins 也跳过：组件程序不属于用户
# 数据，它们在 Docker 卷里，由管家镜像在每次启动时带入（见 docker/sync_plugins.py）；万一
# data/ 里留有旧版本的副本，也不收进备份。
# 组件的配置与数据在 data/config/ 与 data/astrbot/plugin_data/，照常备份。备份里会附一份组件清单。
SKIP_DIR_NAMES = {"logs", "__pycache__", ".git"}
STALE_PLUGIN_CODE = Path("astrbot") / "plugins"
PLUGINS = ROOT / "plugins"       # tools 容器里只读挂载的那个 Docker 卷

NOTICE = """这是 Virtual-lover 的用户数据备份。

里面有：聊天记录、她记住的事、人格、各插件的配置、API Key、QQ 登录态。
== 不要上传到网盘、不要发给别人、不要放进任何代码仓库。 ==

恢复方法：运行仓库根目录的 恢复.bat，选择这份备份（它会先停容器，并把当前数据另存）。
"""


def say(msg: str = "") -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("ascii", "replace").decode("ascii"), flush=True)


def die(msg: str, code: int = 1) -> None:
    say("[X] " + msg)
    sys.exit(code)


def is_skipped(rel: Path) -> bool:
    if rel.parts and (rel.parts[0].startswith(RESTORE_PREFIX) or rel.parts[0] == MAINTENANCE_DIR):
        return True
    if rel.parts[:2] == STALE_PLUGIN_CODE.parts:
        return True
    return any(part in SKIP_DIR_NAMES for part in rel.parts) or rel.suffix == ".pyc"


INVENTORY_NOTE = ("组件程序本身不在这个备份里。\n"
                  "捆绑的组件不用管：下次启动时管家镜像会自动装回。\n"
                  "非捆绑组件需另行离线核验；新版不会自动执行。\n")


def plugin_inventory() -> str:
    """已装组件的清单（目录名、版本、仓库），写进备份备查。"""
    if not PLUGINS.is_dir():
        return "（读不到组件目录）\n"
    lines = []
    for folder in sorted(p for p in PLUGINS.iterdir() if p.is_dir() and not p.name.startswith(".")):
        info = {}
        meta = folder / "metadata.yaml"
        if meta.is_file():
            for ln in meta.read_text(encoding="utf-8", errors="replace").splitlines():
                key, sep, value = ln.partition(":")
                if sep and key.strip() in ("version", "repo", "display_name"):
                    info.setdefault(key.strip(), value.strip().strip("'\""))
        lines.append(f"{folder.name}  {info.get('version', '?')}  "
                     f"{info.get('display_name', '')}  {info.get('repo', '')}".rstrip())
    if not lines:
        return "（没有装任何组件）\n"
    return INVENTORY_NOTE + "\n" + "\n".join(lines) + "\n"


def _plain_path(path: Path) -> int:
    info = path.lstat()
    if (path.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
        raise ValueError(f"拒绝链接或重解析点：{path.name}")
    return info.st_mode


def _portable_relative(name: str) -> PurePosixPath:
    parts = name.split("/")
    if any(not part or part in (".", "..") or part.endswith((" ", "."))
           or re.search(r'[\x00-\x1f\x7f<>:"\\|?*]', part)
           or PureWindowsPath(part).is_reserved() for part in parts):
        raise ValueError("备份中有不安全或不可移植的文件名")
    return PurePosixPath(*parts)


def data_files(root: Path, *, include_excluded: bool = False) -> list[Path]:
    """盘点普通文件，不跟随链接、不吞掉读取错误。"""
    if not stat.S_ISDIR(_plain_path(root)):
        raise ValueError(f"不是数据目录：{root}")
    files = []

    def visit(folder: Path) -> None:
        for p in folder.iterdir():
            rel = p.relative_to(root)
            if is_skipped(rel) and not include_excluded:
                continue
            _portable_relative(rel.as_posix())
            mode = _plain_path(p)
            if stat.S_ISDIR(mode):
                visit(p)
            elif stat.S_ISREG(mode):
                files.append(rel)
            else:
                raise ValueError(f"拒绝非常规文件：{rel}")

    visit(root)
    return sorted(files)


def is_db(rel: Path) -> bool:
    return rel.suffix.lower() in DB_SUFFIXES


def db_of_sidecar(rel: Path):
    """'x.db-wal' / 'x.db-shm' → 'x.db'；不是预写日志文件则返回 None。"""
    for suffix in ("-wal", "-shm", "-journal"):
        if rel.name.endswith(suffix):
            return rel.parent / rel.name[:-len(suffix)]
    return None


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def sqlite_uri(db_file: Path, mode: str) -> str:
    """打开数据库用的 SQLite URI；mode 是 ro（只读）或 rw（读写，文件必须已存在）。

    路径要做百分号转义：SQLite 把 ? 当查询串、# 当片段、% 当转义序列来解析原样的路径。路径里真有
    这些字符时（目录名带 # 或 %），不转义就会去打开另一个文件、或者直接报错，检查结果就不对了。
    """
    return f"file:{quote(db_file.as_posix(), safe='/')}?mode={mode}"


def check_integrity(db_file: Path):
    """数据库副本的完整性检查：True 完整，False 损坏，None 表示它不是标准 SQLite
    （例如加密库或别的格式），无从检查，按普通文件对待。

    只读打开一个 WAL 模式的库时，SQLite 会在它旁边建一对空的预写日志文件（-wal、-shm）。
    原本没有的，查完就删掉：备份里不该多出检查时产生的文件（恢复时它们还会被原样拷回去）。"""
    sidecars = [db_file.with_name(db_file.name + suffix) for suffix in ("-wal", "-shm")]
    existed = [p.exists() for p in sidecars]
    try:
        con = sqlite3.connect(sqlite_uri(db_file, "ro"), uri=True, timeout=5)
        try:
            return con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            con.close()
    except sqlite3.Error as exc:
        text = str(exc).lower()
        return None if "not a database" in text or "encrypted" in text else False
    finally:
        for path, had in zip(sidecars, existed):
            if not had:
                try:
                    path.unlink()
                except OSError:
                    pass


def list_backups() -> list:
    if not BACKUPS.is_dir():
        return []
    items = []
    for p in BACKUPS.iterdir():
        if p.name.startswith(".") or p.name.endswith("_不完整"):
            continue
        try:
            mode = _plain_path(p)
            if stat.S_ISREG(mode) and p.suffix == ".vlbak":
                items.append(p)
            elif stat.S_ISDIR(mode) and stat.S_ISDIR(_plain_path(p / "data")):
                items.append(p)
        except (FileNotFoundError, ValueError):
            continue
    return sorted(items)


def fresh_folder(prefix: str = "") -> Path:
    """Pick an unused name in a bounded number of attempts, including encrypted archives."""
    base = prefix + time.strftime(STAMP)
    for attempt in range(64):
        folder = BACKUPS / (base if not attempt else f"{base}-{secrets.randbelow(10000):04d}")
        if not os.path.lexists(folder) and not os.path.lexists(folder.with_suffix(".vlbak")):
            return folder
    raise FileExistsError("Could not reserve a new backup name")


def publish_backup(staged: Path, target: Path) -> None:
    """A briefly held Windows file handle can block publication of validated data."""
    delays = (0.05, 0.15, 0.30)
    for attempt in range(len(delays) + 1):
        if os.path.lexists(target):
            raise FileExistsError(target)
        try:
            staged.rename(target)
            return
        except OSError as exc:
            if attempt == len(delays) or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delays[attempt])


def copy_tree(src: Path, dst: Path) -> int:
    """把 src 下需要备份的文件复制到 dst，返回文件数。"""
    n = 0
    for rel in data_files(src):
        dst.joinpath(rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, dst / rel)
        n += 1
    return n


def check_databases(data: Path) -> list:
    """SQLite may update WAL sidecars even in read-only mode; never open the verified source."""
    entries = set(data_files(data))
    result = []
    for rel in sorted(entries):
        if not is_db(rel):
            continue
        with tempfile.TemporaryDirectory(prefix=".vl-db-check-", dir=BACKUPS) as isolated:
            path = Path(isolated)
            for suffix in ("", "-wal", "-shm", "-journal"):
                source = rel.with_name(rel.name + suffix)
                if source in entries:
                    shutil.copyfile(data / source, path / source.name)
            result.append((str(rel), check_integrity(path / rel.name)))
    return result


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(data: Path, *, include_excluded: bool = False) -> dict:
    items = {}
    seen = set()
    for rel in data_files(data, include_excluded=include_excluded):
        name = rel.as_posix()
        if name.casefold() in seen:
            raise ValueError(f"备份有大小写冲突：{name}")
        seen.add(name.casefold())
        p = data / rel
        items[name] = {"size": p.stat().st_size, "sha256": _sha256_file(p)}
    return items


def write_manifest(folder: Path, data: Path) -> None:
    items = inventory(data)
    (folder / "manifest.json").write_text(json.dumps({"version": 1, "files": items}, ensure_ascii=False,
                                                      indent=2) + "\n", encoding="utf-8")


def read_manifest(folder: Path) -> dict:
    manifest = folder / "manifest.json"
    if not stat.S_ISREG(_plain_path(manifest)):
        raise ValueError("备份清单不是普通文件")
    if manifest.stat().st_size > 64 * 1024**2:
        raise ValueError("备份清单过大")
    body = json.loads(manifest.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if not isinstance(body, dict) or body.get("version") != 1 or not isinstance(body.get("files"), dict):
        raise ValueError("备份清单格式不对")
    items = body["files"]
    names = set()
    for rel, info in items.items():
        path = _portable_relative(rel)
        if (rel.casefold() in names or is_skipped(path) or not isinstance(info, dict)
                or type(info.get("size")) is not int or info["size"] < 0
                or not re.fullmatch(r"[0-9a-f]{64}", str(info.get("sha256")))):
            raise ValueError(f"备份清单文件记录无效：{rel}")
        names.add(rel.casefold())
    return items


def _match_inventory(data: Path, expected: dict) -> list[str]:
    actual = inventory(data, include_excluded=True)
    return [p for p in sorted(expected.keys() | actual.keys()) if expected.get(p) != actual.get(p)]


def check_manifest(folder: Path, data: Path) -> list:
    try:
        return _match_inventory(data, read_manifest(folder))
    except FileNotFoundError:
        return ["备份缺少完整性清单或数据目录"]
    except (OSError, ValueError) as exc:
        return [str(exc)]


def _verified_inventory(folder: Path, *, allow_legacy: bool = False) -> dict:
    data = folder / "data"
    try:
        expected = read_manifest(folder)
    except FileNotFoundError:
        if not allow_legacy:
            raise ValueError("缺少完整性清单。旧备份请先在隔离副本上检查；正式恢复不会隐式跳过校验。") from None
        say("[!] 旧备份没有历史清单，只能检查当前内容，不能证明来源或未被修改。")
        expected = inventory(data, include_excluded=True)
        if any(is_skipped(PurePosixPath(name)) for name in expected):
            raise ValueError("旧备份含不应进入恢复目录的文件")
    unexpected = _match_inventory(data, expected)
    if unexpected:
        raise ValueError("清单校验失败（文件被改动、缺失或未登记）：" + "、".join(unexpected[:10]))
    return expected


def _crypto():
    """延迟导入加密库：不加密备份时不需要它；tools 镜像里会装。"""
    try:
        from cryptography.hazmat.primitives import hashes  # noqa: F401
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
        return Cipher, algorithms, modes, Scrypt
    except ImportError as exc:
        raise RuntimeError("加密备份需要 cryptography 包（运行 安装.bat 重建 tools 镜像）") from exc


ENCRYPT_MAGIC = b"VLBAK1"
ENCRYPT_CHUNK = 1024 * 1024


def _derive_key(password: str, salt: bytes) -> bytes:
    _, _, _, Scrypt = _crypto()
    return Scrypt(salt=salt, length=32, n=2 ** 14, r=8, p=1).derive(password.encode("utf-8"))


def encrypt_backup(folder: Path, password: str, target: Optional[Path] = None) -> Path:
    """把一份完整备份目录打包成 AES-256-GCM 单文件 .vlbak，成功后删除明文目录。"""
    if not password:
        raise RuntimeError("加密密码为空")
    import tarfile
    with tempfile.TemporaryFile(dir=folder.parent) as tar_data:
        with tarfile.open(fileobj=tar_data, mode="w:gz") as tar:
            for child in sorted(folder.iterdir()):
                tar.add(child, arcname=child.name)
        tar_data.seek(0)
        salt, nonce = os.urandom(16), os.urandom(12)
        key = _derive_key(password, salt)
        Cipher, algorithms, modes, _ = _crypto()
        encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
        target = target or folder.with_name(folder.name + ".vlbak")
        temp = target.parent / f".vlbak-{secrets.token_hex(12)}"
        try:
            with temp.open("xb") as dst:
                dst.write(ENCRYPT_MAGIC + salt + nonce)
                while chunk := tar_data.read(ENCRYPT_CHUNK):
                    dst.write(encryptor.update(chunk))
                dst.write(encryptor.finalize())
                dst.write(encryptor.tag)
                dst.flush()
                os.fsync(dst.fileno())
            publish_backup(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        return target


def decrypt_backup(archive: Path, password: str, dest: Path) -> None:
    """解密 .vlbak 到 dest；先校验 GCM tag，再安全解包 tar。"""
    import tarfile
    with archive.open("rb") as src, tempfile.TemporaryFile(dir=dest.parent) as plain:
        end = os.fstat(src.fileno()).st_size - 16
        if src.read(len(ENCRYPT_MAGIC)) != ENCRYPT_MAGIC or not len(ENCRYPT_MAGIC) + 28 < end < ARCHIVE_LIMIT:
            raise ValueError("不是有效的 .vlbak 加密备份或超过大小限制")
        salt, nonce = src.read(16), src.read(12)
        start = src.tell()
        src.seek(end)
        tag = src.read(16)
        src.seek(start)
        Cipher, algorithms, modes, _ = _crypto()
        decryptor = Cipher(algorithms.AES(_derive_key(password, salt)), modes.GCM(nonce, tag)).decryptor()
        remaining = end - start
        while remaining:
            chunk = src.read(min(remaining, ENCRYPT_CHUNK))
            if not chunk:
                raise ValueError("加密备份不完整")
            remaining -= len(chunk)
            plain.write(decryptor.update(chunk))
        plain.write(decryptor.finalize())
        plain.seek(0)
        seen, total = set(), 0
        with tarfile.open(fileobj=plain, mode="r|gz") as tar:
            for member in tar:
                rel = _portable_relative(member.name)
                folded = rel.as_posix().casefold()
                total += member.size
                if (folded in seen or len(seen) >= ARCHIVE_MEMBERS or total > ARCHIVE_LIMIT
                        or member.size < 0 or not (member.isdir() or member.isreg())
                        or getattr(member, "sparse", None) is not None):
                    raise ValueError("加密备份含不支持的条目、重复路径或超过限制")
                seen.add(folded)
                target = dest.joinpath(*rel.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    content = tar.extractfile(member)
                    if content is None:
                        raise ValueError("加密备份条目无法读取")
                    with content, target.open("xb") as dst:
                        shutil.copyfileobj(content, dst, ENCRYPT_CHUNK)


def materialize_backup(name: str, password: str = "") -> tuple[Path, Optional[Path]]:
    """返回 (含 data/ 的目录, 需要清理的临时目录或 None)。加密备份会解密到临时目录。"""
    p = find_backup(name)
    if p.is_dir():
        return p, None
    if not password:
        die(f"备份 {name} 是加密的，需要在本机交互窗口输入密码")
    temp = Path(tempfile.mkdtemp(prefix=".vl-extract-", dir=BACKUPS))
    try:
        decrypt_backup(p, password, temp)
    except Exception as exc:                      # noqa: BLE001
        shutil.rmtree(temp, ignore_errors=True)
        die(f"解密或校验备份失败（{type(exc).__name__}），未换入任何数据。")
    if not (temp / "data").is_dir():
        shutil.rmtree(temp, ignore_errors=True)
        die("解密后的备份里没有 data/")
    return temp, temp


def broken_databases(data: Path) -> list:
    """data 目录下没通过完整性检查的数据库（相对路径）。"""
    return [rel for rel, ok in check_databases(data) if ok is False]


# ---------------------------------------------------------------- create
def cmd_create(keep: int, password: str = "") -> int:
    _require_no_pending_restore()
    stage_dir = None
    try:
        BACKUPS.mkdir(exist_ok=True)
        if not stat.S_ISDIR(_plain_path(BACKUPS)):
            raise ValueError("备份根目录无效")
        folder = fresh_folder()
        stage_dir = Path(tempfile.mkdtemp(prefix=".vl-create-", dir=BACKUPS))
        target = stage_dir / "data"
        target.mkdir()
        before = inventory(DATA)
        copy_tree(DATA, target)
        if _match_inventory(target, before) or inventory(DATA) != before:
            raise ValueError("备份期间源文件发生变化，请停止所有写入程序后重新尝试")
        bad = broken_databases(target)
        if bad:
            raise ValueError("以下数据库副本未通过完整性检查：" + "、".join(bad))
        stage_dir.joinpath("README-DO-NOT-UPLOAD.txt").write_text(NOTICE, encoding="utf-8")
        stage_dir.joinpath("已装组件.txt").write_text(plugin_inventory(), encoding="utf-8")
        stage_dir.joinpath(".gitignore").write_text("*\n", encoding="utf-8")
        write_manifest(stage_dir, target)
        if _verified_inventory(stage_dir) != before:
            raise ValueError("已落盘的备份不匹配")
        if password:
            folder = encrypt_backup(stage_dir, password, folder.with_suffix(".vlbak"))
            shutil.rmtree(stage_dir)
        else:
            publish_backup(stage_dir, folder)
        stage_dir = None
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        say(f"[X] 备份未完成：{exc}")
        return 1
    finally:
        if stage_dir is not None:
            try:
                shutil.rmtree(stage_dir)
            except OSError:
                say(f"[!] 无法清理受保护的明文临时目录：backups/{stage_dir.name}。不要上传或移动到公开位置。")

    say(f"[备份] 已校验：{len(before)} 个文件，{human(sum(i['size'] for i in before.values()))}，backups/{folder.name}")
    if keep > 0:
        managed = [p for p in list_backups() if re.fullmatch(r"\d{8}-\d{6}(?:-\d{4})?", p.stem)
                   and (p.suffix == ".vlbak" or (p / "manifest.json").is_file())]
        for p in managed[:-keep]:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink(missing_ok=True)
            say(f"       已清理超出保留数量（{keep} 份）的旧备份：{p.name}")
    return 0


# ---------------------------------------------------------------- list / verify
def cmd_list() -> int:
    items = list_backups()
    if not items:
        say("还没有任何备份。运行 备份.bat 创建第一份。")
        return 0
    say(f"共有 {len(items)} 份备份（在 backups/ 目录里）：")
    for p in reversed(items):
        if p.is_file():
            say(f"  {p.name}    加密归档  {human(p.stat().st_size)}")
            continue
        files = data_files(p / "data")
        size = sum((p / "data" / rel).stat().st_size for rel in files)
        say(f"  {p.name}    {len(files)} 个文件  {human(size)}")
    return 0


def find_backup(name: str) -> Path:
    try:
        if len(_portable_relative(name).parts) == 1 and stat.S_ISDIR(_plain_path(BACKUPS)):
            for p in list_backups():
                if p.name == name:
                    return p
    except (ValueError, OSError):
        pass
    die("请指定列表中存在的备份名（运行 backup.py list 可以看到）")


def cmd_verify(name: str, password: str = "", *, allow_legacy: bool = False) -> int:
    folder, temp = materialize_backup(name, password)
    try:
        return _cmd_verify_dir(name, folder, allow_legacy=allow_legacy)
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)


def _cmd_verify_dir(name: str, folder: Path, *, allow_legacy: bool = False) -> int:
    data = folder / "data"
    try:
        files = _verified_inventory(folder, allow_legacy=allow_legacy)
        results = check_databases(data)
    except (OSError, ValueError) as exc:
        die(f"备份 {name} 未通过校验：{exc}")
    bad = [rel for rel, ok in results if ok is False]
    if bad:
        die(f"备份 {name} 有数据库未通过完整性检查：" + "、".join(bad))
    checked = sum(1 for _, ok in results if ok is True)
    say(f"[校验] 备份 {name}：{len(files)} 个文件，{checked} 个数据库通过完整性检查")
    return 0


# ---------------------------------------------------------------- restore
def cmd_restore(name: str, yes: bool, password: str = "") -> int:
    if not yes:
        say("未执行。请明确确认恢复。")
        return 1
    _require_no_pending_restore()
    folder, temp = materialize_backup(name, password)
    try:
        return _cmd_restore_dir(name, folder, yes)
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)


def _require_no_pending_restore() -> None:
    try:
        require_no_restore(DATA)
    except (OSError, ValueError) as exc:
        die(str(exc))


def _cmd_restore_dir(name: str, folder: Path, yes: bool) -> int:
    src = folder / "data"
    say("即将用下面的备份覆盖当前的全部用户数据：")
    say(f"    备份：backups/{name}/")
    say("    当前：data/")
    say("换入前会将当前用户数据另存到 backups/pre-restore-<时间>/ 并校验。")
    if not yes:
        say("未执行。确认无误请加 --yes 重新运行。")
        return 1

    _require_no_pending_restore()
    status = DATA / MAINTENANCE_DIR
    status.mkdir(exist_ok=True)
    pending = status / RESTORE_PENDING
    txn = None
    owns_pending = False
    try:
        expected = _verified_inventory(folder)
        before = inventory(DATA)
        txn = Path(tempfile.mkdtemp(prefix=f"{RESTORE_PREFIX}txn-", dir=DATA))
        staging, holding = txn / "incoming", txn / "original"
        staging.mkdir()
        holding.mkdir()
        copy_tree(src, staging)
        bad_staged = broken_databases(staging)
        if bad_staged:
            raise ValueError("临时副本的数据库未通过完整性检查：" + "、".join(bad_staged))
        if _match_inventory(staging, expected):
            raise ValueError("临时副本与清单不一致")
        for dirname in ("astrbot/plugins", "astrbot/temp", "config/office", "console", "napcat_config", "napcat_data",
                        "voice", "office/_virtual_lover_out"):
            (staging / dirname).mkdir(parents=True, exist_ok=True)
        # Logs are not backed up and must not be replaced during a restore.
        logs = DATA / "logs"
        logs.mkdir(exist_ok=True)
        if not stat.S_ISDIR(_plain_path(logs)):
            raise ValueError("日志目录不是普通目录")
        original = sorted(p.name for p in DATA.iterdir() if not is_skipped(Path(p.name)))
        incoming = sorted(p.name for p in staging.iterdir())
        if before:
            saved = fresh_folder("pre-restore-")
            saved.mkdir()
            keep = saved / "data"
            keep.mkdir()
            copy_tree(DATA, keep)
            if _match_inventory(keep, before) or inventory(DATA) != before:
                raise ValueError("当前数据另存副本或实时数据发生变化")
            write_manifest(saved, keep)
            say(f"[恢复] 当前数据已另存到：backups/{saved.name}/")
        with pending.open("x", encoding="utf-8") as note:
            owns_pending = True
            json.dump({"transaction": txn.name, "original": original, "incoming": incoming}, note,
                      ensure_ascii=False, indent=2)
            note.flush()
            os.fsync(note.fileno())
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        if owns_pending:
            pending.unlink(missing_ok=True)
        if txn is not None:
            shutil.rmtree(txn, ignore_errors=True)
        die(f"恢复中止：{exc}。当前数据没有动。")

    # 只回滚本次已经移走的条目。未动过的原件从来不删除。
    moved_old, moved_new = [], []
    try:
        for item in original:
            os.replace(DATA / item, holding / item)
            moved_old.append(item)
        for item in incoming:
            os.replace(staging / item, DATA / item)
            moved_new.append(item)
        if inventory(DATA) != expected:
            raise ValueError("已换入的内容与清单不一致")
    except Exception as exc:                       # noqa: BLE001 —— 换入失败：把旧数据搬回来
        try:
            for item in reversed(moved_new):
                os.replace(DATA / item, staging / item)
            for item in reversed(moved_old):
                os.replace(holding / item, DATA / item)
            if inventory(DATA) != before:
                raise ValueError("回滚后的内容与原件清单不一致")
        except Exception as rollback_exc:          # noqa: BLE001
            die(f"恢复失败，回滚未完成（{exc}；{rollback_exc}）。保留 {txn.name} 和待恢复标记，请勿启动。")
        pending.unlink()
        shutil.rmtree(txn, ignore_errors=True)
        die(f"恢复失败：{exc}。已自动回滚到恢复前的数据。")

    pending.unlink()
    say(f"[恢复] 完成：{len(expected)} 个文件，已核对换入后的内容。")
    say(f"       原件仍保留在 data/{txn.name}/original/，待人工验收后再处理。")
    say("       组件程序不在备份里，但不用额外操作：捆绑的组件在下次启动时由管家镜像自动装回。")
    return 0


def _prompt_password(twice: bool = False) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("备份密码：")
            if not password or (twice and password != getpass.getpass("再次输入备份密码：")):
                die("密码为空或两次输入不同，已取消。")
            return password
    except (EOFError, OSError, getpass.GetPassWarning):
        die("不能安全隐藏密码，请在本地交互窗口运行。")


def main() -> int:
    ap = argparse.ArgumentParser(description="Virtual-lover 数据备份与恢复")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="备份 data/ 到 backups/<时间戳>/")
    c.add_argument("--keep", type=int, default=DEFAULT_KEEP,
                   help=f"保留最近几份（默认 {DEFAULT_KEEP}；0 表示不限）")
    c.add_argument("--encrypt", action="store_true", help="在窗口中无回显地输入加密密码")
    c.add_argument("--interactive", action="store_true", help="在本机窗口中选择是否加密")
    sub.add_parser("list", help="列出备份")
    v = sub.add_parser("verify", help="校验一份备份")
    v.add_argument("name")
    v.add_argument("--inspect-legacy", action="store_true", help="只检查没有清单的旧备份，不认证其来源")
    r = sub.add_parser("restore", help="用一份备份覆盖当前数据（当前数据会先另存）")
    r.add_argument("name", nargs="?")
    r.add_argument("--yes", action="store_true", help="确认执行")
    r.add_argument("--interactive", action="store_true", help="在本机窗口中选择并确认备份")
    a = ap.parse_args()

    if a.cmd in ("create", "restore") and not DATA.is_dir():
        die(f"找不到数据目录 {DATA}（还没安装过？先运行 安装.bat）")
    if a.cmd == "create":
        if a.interactive:
            try:
                answer = input("输入 ENCRYPT 创建加密备份，输入 PLAIN 创建受保护的明文备份，其它取消：")
            except (EOFError, KeyboardInterrupt):
                return 1
            if answer not in {"ENCRYPT", "PLAIN"}:
                return 1
            a.encrypt = answer == "ENCRYPT"
        return cmd_create(max(a.keep, 0), _prompt_password(twice=True) if a.encrypt else "")
    if a.cmd == "list":
        return cmd_list()
    if a.cmd == "restore" and a.interactive:
        cmd_list()
        try:
            a.name = input("请输入要恢复的备份名（直接回车取消）：").strip()
            if not a.name:
                return 1
            find_backup(a.name)
            a.yes = input("恢复将替换当前用户数据。输入 YES 确认：") == "YES"
        except (EOFError, KeyboardInterrupt):
            return 1
    if not a.name:
        die("必须指定备份名称")
    if a.cmd == "restore" and not a.yes:
        return cmd_restore(a.name, False)
    password = _prompt_password() if find_backup(a.name).is_file() else ""
    if a.cmd == "verify":
        return cmd_verify(a.name, password, allow_legacy=a.inspect_legacy)
    return cmd_restore(a.name, a.yes, password)


if __name__ == "__main__":
    sys.exit(main())
