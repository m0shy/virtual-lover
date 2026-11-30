# -*- coding: utf-8 -*-
"""轻办公的本地文件核心：TXT / CSV / DOCX / XLSX 的查看、确定性计算与导出。

这个模块跑在宿主机上的电脑助手桥里（src/dsh/bridge.py 导入它），只用 Python 标准库：
不装 openpyxl / python-docx，也不调用任何模型。这样「算出来的数」只由文件本身决定，
不会因为模型看错一行而变。

安全边界：
  - 所有路径都必须是 read_cwd 白名单目录里的相对路径；绝对路径、盘符、UNC、..、符号链接
    跳到目录外，一律拒绝。解析后还会再核对一次最终路径确实在白名单里。
  - 原文件只读；所有写操作都在 _virtual_lover_out/ 创建新副本。
  - 大小、行数、单元格数都有上限；超过就明确报错，不返回半份结果。

文件格式的解析取舍：
  - CSV 用 csv.Sniffer 猜分隔符（逗号 / 分号 / 制表符 / 竖线），猜不出来按扩展名回退；
    文本编码依次尝试 UTF-8（含 BOM）、UTF-16（含 BOM）、GB18030。
  - XLSX 只读单元格的缓存值（Excel 保存时算好的值）。公式本身不重新计算；如果公式没有
    缓存值，该格按空处理，并在 meta 里标出来。共享字符串、inlineStr、布尔值都支持。
  - DOCX 只抽段落文字和表格文字，不处理图片、批注、修订痕迹。
"""
from __future__ import annotations

import csv
import io
import os
import re
import secrets
import stat
import time
import zipfile
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path, PureWindowsPath
from xml.dom import Node, minidom
from xml.etree import ElementTree
from xml.parsers.expat import ExpatError

MAX_FILE_BYTES = 20 * 1024 * 1024          # 单个文件上限：20 MB
MAX_ROWS = 100_000                         # 单个表格最多读这么多行
MAX_CELLS = 2_000_000                      # 行 × 列的上限，防止超大表把内存吃光
MAX_COLS = 200                             # 预览和计算最多看前 200 列
MAX_ZIP_MEMBER = 16 * 1024 * 1024
MAX_ZIP_TOTAL = 64 * 1024 * 1024
MAX_ZIP_MEMBERS = 2048
PREVIEW_ROWS = 20                          # 表格预览行数（不含表头）
OUT_SUBDIR = "_virtual_lover_out"

TEXT_EXTS = {".txt", ".md", ".markdown"}
TABLE_EXTS = {".csv", ".tsv"}
SUPPORTED_EXTS = TEXT_EXTS | TABLE_EXTS | {".docx", ".xlsx"}
_OPS = {"sum", "avg", "min", "max", "count"}
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_CURRENCY = str.maketrans("", "", "¥￥$€£ 元")


class OfficeError(Exception):
    """轻办公的失败原因。消息是给用户看的中文，不包含堆栈。"""


def _local(tag: str) -> str:
    """XML 标签去掉命名空间，返回本地名。"""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _decode_text(raw: bytes) -> str:
    """按 BOM、UTF-8、GB18030 的顺序把字节解成文本。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise OfficeError("这个文本文件的编码认不出来（试过 UTF-8 和 GB18030）")


def _has_control(text: str) -> bool:
    return bool(_CONTROL.search(text))


def plain(path: Path, *, directory: bool = False) -> os.stat_result:
    st = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if (not check(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not directory and st.st_nlink != 1)):
        raise OfficeError("不接受链接、联接点、硬链接或非常规文件")
    return st


def resolve_root(text: str) -> Path:
    root = Path(text)
    if (not text or not root.is_absolute() or root == Path(root.anchor) or root.anchor.startswith("\\\\")
            or ".." in root.parts):
        raise OfficeError("需要指定普通的专用目录")
    for parent in reversed((root, *root.parents)):
        plain(parent, directory=True)
    return root


def _safe_part(part: str) -> bool:
    return bool(part and not part.startswith(".") and not part.endswith((" ", "."))
                and not re.search(r'[\x00-\x1f\x7f<>:"|?*]', part)
                and not PureWindowsPath(part).is_reserved())


@contextmanager
def _directory_handle(directory: Path):
    if os.name == "nt":  # production always runs in the Linux office container
        resolve_root(str(directory))
        yield None
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(directory.anchor, flags)
    try:
        for name in directory.parts[1:]:
            nxt = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _input(path: Path):
    with _directory_handle(path.parent) as parent:
        if parent is None:
            before = plain(path)
            fd = os.open(path, os.O_RDONLY | os.O_BINARY)
        else:
            before = None
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            st = os.fstat(stream.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > MAX_FILE_BYTES
                    or (before is not None and not os.path.samestat(st, before))):
                raise OfficeError("文件不是受支持的普通文件，或超过大小限制")
            yield stream


def _read_file(path: Path) -> bytes:
    with _input(path) as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise OfficeError("文件超过大小限制")
    return raw


@contextmanager
def _output(root: Path, name: str):
    # Open a verified directory and create a new name exclusively; never follow or replace an existing entry.
    out = root / OUT_SUBDIR
    with _directory_handle(root) as root_fd:
        try:
            if root_fd is None:
                out.mkdir()
            else:
                os.mkdir(OUT_SUBDIR, mode=0o700, dir_fd=root_fd)
        except FileExistsError:
            pass
        if root_fd is None:
            plain(out, directory=True)
            fd = None
        else:
            fd = os.open(OUT_SUBDIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        path = out / name
        target = path if fd is None else name
        try:
            stream_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                                0o600, dir_fd=fd)
            try:
                with os.fdopen(stream_fd, "wb") as stream:
                    yield stream
                    stream.flush()
                    os.fsync(stream.fileno())
            except BaseException:
                if fd is None:
                    path.unlink(missing_ok=True)
                else:
                    os.unlink(name, dir_fd=fd)
                raise
        finally:
            if fd is not None:
                os.close(fd)


def _out_name(path: Path, label: str, ext: str) -> str:
    return f"{path.stem[:50]}-{label}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(6)}.{ext}"


def resolve_file(root_text: str, rel_text: str) -> tuple[Path, Path]:
    """把白名单目录里的相对路径解析成一个真实文件，返回 (文件路径, 白名单根路径)。

    Raises:
        OfficeError: 目录没有配置、路径越界、文件不存在、类型不支持或文件过大。
    """
    root_real = resolve_root(root_text)
    rel = str(rel_text or "").strip().strip('"').strip("'")
    if not rel:
        raise OfficeError("请给出白名单目录里的文件路径（例如 发票/11月.csv）")
    if len(rel) > 260 or _has_control(rel):
        raise OfficeError("文件路径不合法")
    norm = rel.replace("\\", "/")
    if norm.startswith("//") or re.match(r"^[A-Za-z]:", norm) or norm.startswith("/"):
        raise OfficeError("只接受白名单目录里的相对路径，不接受绝对路径或盘符")
    parts = norm.split("/")
    if any(not _safe_part(p) or p.casefold() == OUT_SUBDIR for p in parts):
        raise OfficeError("路径不合法，输出目录也不允许作为输入")
    candidate = root_real.joinpath(*parts)
    try:
        for index in range(1, len(parts)):
            plain(root_real.joinpath(*parts[:index]), directory=True)
        size = plain(candidate).st_size
    except OSError as exc:
        raise OfficeError("白名单目录里找不到这个文件") from exc
    suffix = candidate.suffix.lower()
    if suffix not in SUPPORTED_EXTS:
        raise OfficeError("支持的格式是 TXT / MD / CSV / TSV / DOCX / XLSX")
    if size > MAX_FILE_BYTES:
        raise OfficeError(f"文件超过 {MAX_FILE_BYTES // (1024 * 1024)} MB，先拆分或压缩后再试")
    return candidate, root_real


def read_content(root_text: str, rel_text: str, max_chars: int = 12000) -> dict:
    """读取一个文件的内容，供 DSH 摘要使用。只返回文本或文档摘要，不返回二进制。

    路径边界与 inspect 相同；超过 max_chars 的正文截断并标 truncated，让模型知道材料不完整。
    """
    path, _root = resolve_file(root_text, rel_text)
    suffix = path.suffix.lower()
    if suffix in TEXT_EXTS:
        text = _decode_text(_read_file(path))
    elif suffix in TABLE_EXTS:
        headers, rows = _read_csv_table(path)
        lines = [" | ".join(headers)] + [" | ".join(r) for r in rows[:50]]
        text = "\n".join(lines)
    elif suffix == ".xlsx":
        headers, rows, meta = _read_xlsx_table(path)
        lines = [f"工作表：{meta['sheet']}"] + [" | ".join(headers)] + [" | ".join(r) for r in rows[:50]]
        text = "\n".join(lines)
    elif suffix == ".docx":
        text = _read_docx_text(path)
    else:
        raise OfficeError("这个格式只能查看摘要，不能作为纯文本交给模型")
    truncated = len(text) > max_chars
    return {"name": path.name, "size": path.stat().st_size, "text": text[:max_chars],
            "truncated": truncated, "chars": len(text)}


def find_files(root_text: str, query: str, limit: int = 50) -> dict:
    """在白名单目录里按文件名关键词或后缀找文件，返回相对路径列表。

    不跟随符号链接、不进入隐藏目录和 _virtual_lover_out，避免把目录外的文件带出来；
    只返回路径和大小，不读取内容。
    """
    root_real = resolve_root(root_text)
    keyword = str(query or "").strip().lower()
    if not keyword:
        raise OfficeError("请给出要找的关键词或后缀")
    if _has_control(keyword) or len(keyword) > 80:
        raise OfficeError("关键词不合法")
    limit = max(1, min(int(limit), 100))
    skip_dirs = {"node_modules", "__pycache__", ".git", OUT_SUBDIR}
    found: list[dict] = []
    seen = 0
    for current, dirs, files in os.walk(root_real, followlinks=False):
        safe_dirs = []
        for d in dirs:
            seen += 1
            if seen > 20000:
                raise OfficeError("目录条目太多")
            if d.casefold() not in skip_dirs and _safe_part(d):
                try:
                    plain(Path(current) / d, directory=True)
                except (OSError, OfficeError):
                    continue
                safe_dirs.append(d)
        dirs[:] = safe_dirs
        for name in files:
            seen += 1
            if seen > 20000:
                raise OfficeError("目录里的文件太多，先缩小目录范围再找")
            if not _safe_part(name) or Path(name).suffix.lower() not in SUPPORTED_EXTS:
                continue
            if keyword.startswith("."):
                matched = name.lower().endswith(keyword)
            else:
                matched = keyword in name.lower()
            if not matched:
                continue
            p = Path(current) / name
            try:
                st = plain(p)
                rel = p.relative_to(root_real).as_posix()
                found.append({"path": rel, "size": st.st_size})
            except (OSError, OfficeError):
                continue
            if len(found) >= limit:
                return {"items": found, "truncated": True}
    return {"items": found, "truncated": False}


@contextmanager
def _office_zip(path: Path):
    try:
        with _input(path) as stream, zipfile.ZipFile(stream) as zf:
            entries = zf.infolist()
            names = set()
            if len(entries) > MAX_ZIP_MEMBERS or sum(i.file_size for i in entries) > MAX_ZIP_TOTAL:
                raise OfficeError("文档内部的数据太大或条目过多")
            for entry in entries:
                name = entry.orig_filename.rstrip("/")
                if (name.casefold() in names or entry.file_size > MAX_ZIP_MEMBER or entry.flag_bits & 1
                        or "\\" in name or not all(_safe_part(p) or p == ".rels" for p in name.split("/"))
                        or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise OfficeError("文档包含异常或重复的内部条目")
                names.add(name.casefold())
            yield zf
    except (zipfile.BadZipFile, NotImplementedError) as exc:
        raise OfficeError("文档结构损坏或格式不受支持") from exc


def _xml_text(raw: bytes) -> str:
    text = raw.decode("utf-8-sig")
    if re.search(r"<!DOCTYPE|<!ENTITY|\x00", text, re.I):
        raise OfficeError("不接受 XML 文档类型声明或实体定义")
    return text


def _read_zip_member(zf: zipfile.ZipFile, name: str) -> bytes:
    """读取 zip 里的一个成员，并对解压后的大小设上限。"""
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise OfficeError(f"文件结构不完整：缺少 {name}") from exc
    if info.file_size > MAX_ZIP_MEMBER:
        raise OfficeError("文档内部的数据太大，已停止解析")
    return zf.read(name)


def _csv_text(path: Path) -> str:
    try:
        raw = _read_file(path)
    except OSError as exc:
        raise OfficeError(f"读文件失败：{exc}") from exc
    return _decode_text(raw)


def _read_csv_table(path: Path) -> tuple[list[str], list[list[str]]]:
    """读 CSV/TSV，返回 (表头, 数据行)。空行跳过，行数有上限。"""
    text = _csv_text(path)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows: list[list[str]] = []
    width = 0
    try:
        for row in reader:
            if not any(str(cell).strip() for cell in row):
                continue
            if len(rows) >= MAX_ROWS + 1:          # +1 是表头
                raise OfficeError(f"表格超过 {MAX_ROWS} 行，先拆分后再试")
            if len(row) > MAX_COLS:
                raise OfficeError(f"表格超过 {MAX_COLS} 列")
            width = max(width, len(row))
            if (len(rows) + 1) * width > MAX_CELLS:
                raise OfficeError("表格单元格太多")
            rows.append(row)
    except csv.Error as exc:
        raise OfficeError(f"CSV 解析失败：{exc}") from exc
    if not rows:
        raise OfficeError("这个表格是空的")
    return rows[0], rows[1:]


def _xlsx_sheets(path: Path) -> tuple[list[dict], dict[str, str], list[str]]:
    """读出工作簿的 (工作表清单, 关系表, 共享字符串)。工作表清单里每项含 name 与 zip 路径。"""
    with _office_zip(path) as zf:
        try:
            wb_raw = _read_zip_member(zf, "xl/workbook.xml")
            wb = ElementTree.fromstring(_xml_text(wb_raw))
        except (ElementTree.ParseError, zipfile.BadZipFile) as exc:
            raise OfficeError("这个 XLSX 文件的结构看不懂（可能损坏了）") from exc
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in zf.namelist():
            rel_root = ElementTree.fromstring(_xml_text(_read_zip_member(zf, "xl/_rels/workbook.xml.rels")))
            for rel in rel_root:
                if _local(rel.tag) == "Relationship":
                    rid, target = rel.get("Id"), rel.get("Target")
                    if rid and target and rel.get("TargetMode") != "External":
                        rels[rid] = target
        sheets: list[dict] = []
        for elem in wb.iter():
            if _local(elem.tag) != "sheet":
                continue
            name = str(elem.get("name") or "")
            rid = str(elem.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id") or "")
            target = rels.get(rid) or ""
            if target.startswith("/"):
                member = target.lstrip("/")
            elif target:
                member = "xl/" + target.lstrip("./")
            else:
                member = "xl/worksheets/sheet%d.xml" % (len(sheets) + 1)
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", member) or member not in zf.namelist():
                raise OfficeError("工作表引用异常")
            sheets.append({"name": name or f"Sheet{len(sheets) + 1}", "member": member})
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = ElementTree.fromstring(_xml_text(_read_zip_member(zf, "xl/sharedStrings.xml")))
            for si in sroot:
                if _local(si.tag) != "si":
                    continue
                shared.append("".join(str(t.text or "") for t in si.iter() if _local(t.tag) == "t"))
        if not sheets:
            raise OfficeError("这个工作簿里没有工作表")
        return sheets, {s["name"]: s["member"] for s in sheets}, shared


def _col_index(ref: str) -> int:
    """Excel 单元格引用（如 C12）里的列号，1 起。解析不了返回 0。"""
    match = re.fullmatch(r"([A-Z]{1,3})[1-9][0-9]{0,6}", ref)
    if not match:
        return 0
    value = 0
    for ch in match[1]:
        value = value * 26 + (ord(ch) - 64)
    return value


def _read_xlsx_table(path: Path, sheet_name: str = "") -> tuple[list[str], list[list[str]], dict]:
    """读 XLSX 的一个工作表，返回 (表头, 数据行, 元信息)。"""
    sheets, by_name, shared = _xlsx_sheets(path)
    if sheet_name:
        if sheet_name not in by_name:
            raise OfficeError("找不到工作表「%s」，可选：%s" % (sheet_name, "、".join(s["name"] for s in sheets)))
        member = by_name[sheet_name]
        chosen = sheet_name
    else:
        member = sheets[0]["member"]
        chosen = sheets[0]["name"]
    try:
        with _office_zip(path) as zf:
            root = ElementTree.fromstring(_xml_text(_read_zip_member(zf, member)))
    except zipfile.BadZipFile as exc:
        raise OfficeError("这个 XLSX 文件的结构看不懂（可能损坏了）") from exc
    except ElementTree.ParseError as exc:
        raise OfficeError("这个工作簿的内容看不懂（可能损坏了）") from exc

    rows: list[list[str]] = []
    formula_cells = 0
    max_width = 0
    for row_elem in root.iter():
        if _local(row_elem.tag) != "row":
            continue
        cells: dict[int, str] = {}
        next_col = 1
        for cell in row_elem:
            if _local(cell.tag) != "c":
                continue
            idx = _col_index(cell.get("r") or "") or next_col
            next_col = idx + 1
            if idx > MAX_COLS:
                raise OfficeError(f"工作表超过 {MAX_COLS} 列")
            kind = str(cell.get("t") or "")
            value = ""
            has_formula = False
            for child in cell:
                tag = _local(child.tag)
                if tag == "f":
                    has_formula = True
                elif tag == "v":
                    value = str(child.text or "")
                elif tag == "is":
                    value = "".join(str(t.text or "") for t in child.iter() if _local(t.tag) == "t")
            if has_formula:
                formula_cells += 1
            if kind == "s":
                try:
                    value = shared[int(value)] if value.isdigit() and len(value) <= 8 else ""
                except (ValueError, IndexError):
                    value = ""
            elif kind == "b":
                value = "TRUE" if value == "1" else "FALSE"
            cells[idx] = value
        if not cells:
            continue
        if len(rows) >= MAX_ROWS + 1:
            raise OfficeError(f"工作表超过 {MAX_ROWS} 行，先拆分后再试")
        width = max(cells)
        max_width = max(width, max_width)
        if (len(rows) + 1) * max_width > MAX_CELLS:
            raise OfficeError("表格单元格太多，已停止解析")
        rows.append([cells.get(i, "") for i in range(1, width + 1)])
    if not rows:
        raise OfficeError("工作表「%s」是空的" % chosen)
    width = max(len(r) for r in rows)
    if width > MAX_COLS:
        width = MAX_COLS
    rows = [(r + [""] * width)[:width] for r in rows]
    meta = {"sheet": chosen, "sheets": [s["name"] for s in sheets], "formula_cells": formula_cells}
    return rows[0], rows[1:], meta


def _read_docx_text(path: Path) -> str:
    """抽 DOCX 的段落与表格文字。"""
    try:
        with _office_zip(path) as zf:
            root = ElementTree.fromstring(_xml_text(_read_zip_member(zf, "word/document.xml")))
    except zipfile.BadZipFile as exc:
        raise OfficeError("这个 DOCX 文件的结构看不懂（可能损坏了）") from exc
    except ElementTree.ParseError as exc:
        raise OfficeError("这个 DOCX 的内容看不懂（可能损坏了）") from exc
    lines: list[str] = []
    body = next((elem for elem in root if _local(elem.tag) == "body"), root)
    for elem in list(body):
        tag = _local(elem.tag)
        if tag == "p":
            text = "".join(str(t.text or "") for t in elem.iter() if _local(t.tag) == "t").strip()
            if text:
                lines.append(text)
        elif tag == "tbl":
            for tr in elem:
                if _local(tr.tag) != "tr":
                    continue
                cells = []
                for tc in tr:
                    if _local(tc.tag) != "tc":
                        continue
                    cells.append("".join(str(t.text or "") for t in tc.iter() if _local(t.tag) == "t").strip())
                if any(cells):
                    lines.append(" | ".join(cells))
    if not lines:
        raise OfficeError("这个 DOCX 里没有可读的文字")
    return "\n".join(lines)


def _table_summary(kind: str, headers: list[str], rows: list[list[str]], extra: str = "") -> str:
    head = "、".join(h[:80] for h in headers[:8] if h.strip()) or "（无表头）"
    more = "…" if len(headers) > 8 else ""
    return f"{kind}表格：{len(headers)} 列 × {len(rows)} 行{('（' + extra + '）') if extra else ''}；表头：{head}{more}"


def inspect(root_text: str, rel_text: str) -> dict:
    """看一眼文件：类型、大小、行列数、摘要和预览。

    Raises:
        OfficeError: 路径不合法、文件不存在或格式不支持。
    """
    path, _root = resolve_file(root_text, rel_text)
    suffix = path.suffix.lower()
    result = {"name": path.name, "kind": suffix.lstrip("."), "size": path.stat().st_size,
              "mtime": int(path.stat().st_mtime)}
    if suffix in TEXT_EXTS:
        text = _decode_text(_read_file(path))
        lines = text.splitlines()
        preview = [ln for ln in lines[:40] if ln.strip()][:PREVIEW_ROWS]
        result.update(kind="text", summary=f"文本文件：{len(lines)} 行，约 {len(text)} 字",
                      preview=[ln[:300] for ln in preview], meta={"lines": len(lines), "chars": len(text)})
        return result
    if suffix in TABLE_EXTS:
        headers, rows = _read_csv_table(path)
        result.update(kind="csv", summary=_table_summary("CSV ", headers, rows),
                      headers=[h[:160] for h in headers], preview=[[s[:160] for s in r] for r in [headers, *rows[:PREVIEW_ROWS]]],
                      meta={"rows": len(rows), "columns": len(headers)})
        return result
    if suffix == ".xlsx":
        headers, rows, meta = _read_xlsx_table(path)
        extra = "公式单元格 %d 个按 Excel 缓存值读" % meta["formula_cells"] if meta["formula_cells"] else ""
        result.update(kind="xlsx", summary=_table_summary("Excel ", headers, rows, extra),
                      headers=[h[:160] for h in headers], preview=[[s[:160] for s in r] for r in [headers, *rows[:PREVIEW_ROWS]]],
                      meta={"rows": len(rows), "columns": len(headers), **meta})
        return result
    text = _read_docx_text(path)
    lines = text.splitlines()
    return {**result, "kind": "docx", "summary": f"Word 文档：{len(lines)} 段，约 {len(text)} 字",
            "preview": [ln[:300] for ln in lines[:PREVIEW_ROWS]],
            "meta": {"paragraphs": len(lines), "chars": len(text)}}


def _parse_number(raw: str) -> Decimal | None:
    """把一个单元格解析成数字；不是数字返回 None。

    支持千分位逗号、货币符号、全角空格、括号负数、百分号（12% = 0.12）。
    """
    text = str(raw or "").strip()
    if not text or len(text) > 128:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = text.translate(_CURRENCY).replace("\u3000", "").replace(" ", "")
    text = text.replace(",", "").replace("，", "").replace("－", "-").replace("＋", "+")
    percent = text.endswith("%")
    if percent:
        text = text[:-1]
    if not _NUMBER.fullmatch(text):
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if percent:
        value /= Decimal(100)
    return -value if negative else value


def _format_decimal(value: Decimal) -> str:
    """去掉多余的小数零；平均数和百分数最多保留 6 位。"""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _pick_column(headers: list[str], column) -> tuple[int, str]:
    """按表头名或 1 起的列号找列，返回 (下标, 显示名)。"""
    wanted = str(column or "").strip()
    if not wanted:
        raise OfficeError("请指定要计算的列：表头名或列号（第一列是 1）")
    for i, header in enumerate(headers):
        if header.strip() == wanted:
            return i, header.strip() or f"第 {i + 1} 列"
    for i, header in enumerate(headers):
        if header.strip().casefold() == wanted.casefold():
            return i, header.strip() or f"第 {i + 1} 列"
    if wanted.isascii() and wanted.isdigit() and len(wanted) <= 3:
        idx = int(wanted) - 1
        if 0 <= idx < len(headers):
            return idx, headers[idx].strip() or f"第 {idx + 1} 列"
    raise OfficeError("找不到指定列，请核对列名或列号")


def calculate(root_text: str, rel_text: str, column, op: str = "sum", sheet_name: str = "") -> dict:
    """对 CSV/TSV/XLSX 的一列做确定性计算。

    Args:
        root_text: 白名单目录。
        rel_text: 白名单里的相对文件路径。
        column: 表头名或 1 起的列号。
        op: sum / avg / min / max / count。
        sheet_name: XLSX 的工作表名；空串用第一张表。

    Returns:
        {kind, column, op, value, count, skipped, rows, sheet?}

    Raises:
        OfficeError: 路径、表格或列不合法，或者没有可计算的数字。
    """
    op = str(op or "sum").strip().lower()
    if op not in _OPS:
        raise OfficeError("计算方式只支持 sum（求和）、avg（平均）、min（最小）、max（最大）、count（计数）")
    path, _root = resolve_file(root_text, rel_text)
    suffix = path.suffix.lower()
    sheet = ""
    if suffix in TABLE_EXTS:
        headers, rows = _read_csv_table(path)
        kind = "csv"
    elif suffix == ".xlsx":
        headers, rows, meta = _read_xlsx_table(path, str(sheet_name or "").strip())
        kind = "xlsx"
        sheet = meta["sheet"]
    else:
        raise OfficeError("计算只支持 CSV / TSV / XLSX 表格")
    idx, display = _pick_column(headers, column)
    numbers: list[Decimal] = []
    skipped = 0
    for row in rows:
        raw = row[idx] if idx < len(row) else ""
        if not str(raw).strip():
            continue
        value = _parse_number(raw)
        if value is None:
            skipped += 1
        else:
            numbers.append(value)
    if op != "count" and not numbers:
        raise OfficeError("列「%s」里没有可计算的数字（有 %d 个非空单元格不是数字）" % (display, skipped))
    if op == "sum":
        value = sum(numbers, Decimal(0))
    elif op == "avg":
        value = sum(numbers, Decimal(0)) / Decimal(len(numbers))
    elif op == "min":
        value = min(numbers)
    elif op == "max":
        value = max(numbers)
    else:
        value = Decimal(len(numbers))
    return {"kind": kind, "column": display, "op": op, "value": _format_decimal(value),
            "count": len(numbers), "skipped": skipped, "rows": len(rows), **({"sheet": sheet} if sheet else {})}


def _copy_members(path: Path) -> dict[str, bytes]:
    with _office_zip(path) as zin:
        members = {i.filename: _read_zip_member(zin, i.filename) for i in zin.infolist() if not i.is_dir()}
    for name, data in members.items():
        lowered = name.casefold()
        if (re.search(r"(?:^|/)(?:activex|embeddings|externallinks|customui|webextensions|querytables)(?:/|$)", lowered)
                or lowered.endswith((".bin", ".vml")) or lowered == "xl/connections.xml"):
            raise OfficeError("含可执行对象、外部数据源或宏的文件只可读取")
        if not lowered.endswith((".xml", ".rels")):
            continue
        text = _xml_text(data)
        for e in ElementTree.fromstring(text).iter():
            local = _local(e.tag).lower()
            if (e.get("TargetMode", "").lower() == "external"
                    or local in {"fldsimple", "instrtext", "oleobject", "altchunk", "olelink", "f", "formula", "formula1", "formula2", "definedname"}):
                raise OfficeError("含外部关系、活动字段或公式的文档只可读取；请先在办公软件中另存为纯内容")
    return members


def _write_zip(root: Path, name: str, members: dict[str, bytes]) -> str:
    if any(len(b) > MAX_ZIP_MEMBER for b in members.values()) or sum(map(len, members.values())) > MAX_ZIP_TOTAL:
        raise OfficeError("生成的副本太大")
    with _output(root, name) as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as zout:
        for member, data in members.items():
            zout.writestr(member, data)
    return f"{OUT_SUBDIR}/{name}"


def _dom(raw: bytes):
    try:
        return minidom.parseString(_xml_text(raw).encode("utf-8"))
    except ExpatError as exc:
        raise OfficeError("文档 XML 无法解析") from exc


def _csv_cell(value: str) -> str:
    visible = value.lstrip(" \t\r\n\ufeff\u200b\u00a0")
    dangerous = visible.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or value.startswith(("\t", "\r", "\n"))
    if dangerous and not re.fullmatch(r"[+-]?(?:[0-9]{1,100}(?:\.[0-9]{1,100})?|\.[0-9]{1,100})", value):
        return "'" + value
    return value


def _write_csv(root: Path, name: str, rows) -> str:
    with _output(root, name) as binary:
        text = io.TextIOWrapper(binary, encoding="utf-8-sig", newline="")
        try:
            csv.writer(text).writerows([_csv_cell(cell) for cell in row] for row in rows)
            text.flush()
        finally:
            text.detach()
    return f"{OUT_SUBDIR}/{name}"


def replace_docx_text(root_text: str, rel_text: str, find_text: str, replace_text: str) -> dict:
    """在 DOCX 的文字节点中做逐字替换，另存一份新 DOCX；原文件和格式都不动。"""
    path, root = resolve_file(root_text, rel_text)
    if path.suffix.lower() != ".docx":
        raise OfficeError("文字替换只支持 DOCX")
    find = str(find_text or "")
    if not find or len(find) > 500 or len(replace_text) > 500 or _has_control(find + replace_text):
        raise OfficeError("要替换的文字不能为空")
    replacement = str(replace_text or "")
    members = _copy_members(path)
    changed = 0
    for name in list(members):
        if not re.fullmatch(r"word/(?:document|(?:header|footer)[0-9]+)\.xml", name):
            continue
        with _dom(members[name]) as doc:
            count = 0
            for element in doc.getElementsByTagNameNS("http://schemas.openxmlformats.org/wordprocessingml/2006/main", "t"):
                for node in element.childNodes:
                    if node.nodeType == Node.TEXT_NODE:
                        n = node.data.count(find)
                        if n and (len(node.data) + n * max(0, len(replacement) - len(find)) > MAX_ZIP_MEMBER or count + n > 10000):
                            raise OfficeError("替换次数或生成内容过多")
                        if n:
                            node.data = node.data.replace(find, replacement)
                            element.setAttributeNS("http://www.w3.org/XML/1998/namespace", "xml:space", "preserve")
                            count += n
            if count:
                members[name] = doc.toxml(encoding="utf-8")
                changed += count
    if not changed:
        raise OfficeError("文档里没有找到要替换的文字")
    return {"path": _write_zip(root, _out_name(path, "替换", "docx"), members), "changed": changed, "kind": "docx"}


def transform_table(root_text: str, rel_text: str, column, operation: str, amount, sheet_name: str = "") -> dict:
    """对 CSV/TSV 的一列做简单变换并另存一份 CSV 副本，原文件不动。

    operation 支持 multiply（乘）和 add（加）。非数字单元格原样保留并计数，方便用户核对。
    """
    path, root = resolve_file(root_text, rel_text)
    if path.suffix.lower() not in TABLE_EXTS:
        raise OfficeError("变换目前只支持 CSV / TSV；XLSX 先导出成 CSV 再处理")
    headers, rows = _read_csv_table(path)
    idx, display = _pick_column(headers, column)
    op = str(operation or "").strip().lower()
    if op not in ("multiply", "add"):
        raise OfficeError("变换方式只支持 multiply（乘）或 add（加）")
    try:
        factor = Decimal(str(amount))
        if not factor.is_finite() or abs(factor) > 10**12 or factor.as_tuple().exponent < -100:
            raise ValueError("Number out of range")
    except (InvalidOperation, ValueError):
        raise OfficeError("变换数值不是合法数字") from None
    out_rows = [list(headers)]
    changed = skipped = 0
    for row in rows:
        out_row = list(row)
        while len(out_row) < len(headers):
            out_row.append("")
        raw = out_row[idx]
        if not str(raw).strip():
            out_rows.append(out_row)
            continue
        value = _parse_number(raw)
        if value is None:
            skipped += 1
        else:
            out_row[idx] = _format_decimal(value * factor if op == "multiply" else value + factor)
            changed += 1
        out_rows.append(out_row)
    return {"path": _write_csv(root, _out_name(path, "变换", "csv"), out_rows), "rows": len(rows), "changed": changed,
            "skipped": skipped, "column": display, "operation": op}


def set_xlsx_cells(root_text: str, rel_text: str, edits: dict, sheet_name: str = "") -> dict:
    """修改 XLSX 中已存在单元格的值并另存新工作簿；保留原文件与其他工作表。"""
    path, root = resolve_file(root_text, rel_text)
    if path.suffix.lower() != ".xlsx":
        raise OfficeError("单元格写回只支持 XLSX")
    if not isinstance(edits, dict) or not 1 <= len(edits) <= 30 or any(
            not isinstance(ref, str) or not _col_index(ref) or not isinstance(value, str)
            or len(value) > 500 or _has_control(value) for ref, value in edits.items()):
        raise OfficeError('edits 不能为空，例如 {"B2": "100"}')
    sheets, by_name, _shared = _xlsx_sheets(path)
    if sheet_name:
        if sheet_name not in by_name:
            raise OfficeError(f"找不到工作表「{sheet_name}」")
        member = by_name[sheet_name]
    else:
        member = sheets[0]["member"]
    members = _copy_members(path)
    if member not in members:
        raise OfficeError("工作表在读取时发生变化")
    changed = set()
    with _dom(members[member]) as doc:
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        for cell in doc.getElementsByTagNameNS(ns, "c"):
            ref = cell.getAttribute("r")
            if ref not in edits:
                continue
            if ref in changed:
                raise OfficeError("工作表有重复的单元格")
            changed.add(ref)
            while cell.firstChild:
                cell.removeChild(cell.firstChild).unlink()
            text = edits[ref]
            number = _parse_number(text)
            prefix = cell.prefix + ":" if cell.prefix else ""
            if number is not None:
                if cell.hasAttribute("t"):
                    cell.removeAttribute("t")
                value = doc.createElementNS(ns, prefix + "v")
                value.appendChild(doc.createTextNode(_format_decimal(number)))
            else:
                cell.setAttribute("t", "inlineStr")
                value = doc.createElementNS(ns, prefix + "is")
                txt = doc.createElementNS(ns, prefix + "t")
                txt.setAttributeNS("http://www.w3.org/XML/1998/namespace", "xml:space", "preserve")
                txt.appendChild(doc.createTextNode(text))
                value.appendChild(txt)
            cell.appendChild(value)
        if not changed:
            raise OfficeError("没有找到可修改的单元格（只支持已存在的单元格）")
        members[member] = doc.toxml(encoding="utf-8")
    return {"path": _write_zip(root, _out_name(path, "改表", "xlsx"), members), "changed": len(changed), "skipped": len(edits) - len(changed),
            "kind": "xlsx", "sheet": sheet_name or sheets[0]["name"]}


def export_csv(root_text: str, rel_text: str, columns: str = "", sheet_name: str = "") -> dict:
    """把表格导出成 UTF-8 CSV 副本，写到白名单目录下的 _virtual_lover_out/。

    原文件一个字节都不动；同名文件已存在时自动加序号，绝不覆盖。

    Returns:
        {path, rows, columns}
    """
    path, root = resolve_file(root_text, rel_text)
    suffix = path.suffix.lower()
    sheet = ""
    if suffix in TABLE_EXTS:
        headers, rows = _read_csv_table(path)
    elif suffix == ".xlsx":
        headers, rows, meta = _read_xlsx_table(path, str(sheet_name or "").strip())
        sheet = meta["sheet"]
    else:
        raise OfficeError("导出只支持 CSV / TSV / XLSX 表格")
    wanted = [part.strip() for part in re.split(r"[,，]", str(columns or "")) if part.strip()]
    indexes: list[int] = []
    if wanted:
        for item in wanted:
            idx, _display = _pick_column(headers, item)
            if idx not in indexes:
                indexes.append(idx)
    else:
        indexes = list(range(len(headers)))
    def selected():
        yield [headers[i] for i in indexes]
        for row in rows:
            yield [row[i] if i < len(row) else "" for i in indexes]

    rel_out = _write_csv(root, _out_name(path, "导出", "csv"), selected())
    return {"path": rel_out, "rows": len(rows), "columns": [headers[i][:160] for i in indexes], **({"sheet": sheet} if sheet else {})}
