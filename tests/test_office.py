# -*- coding: utf-8 -*-
"""轻办公核心（src/dsh/office_core.py）的单元测试。

    python -m unittest discover -s tests -p "test_office.py" -v

全部在临时目录里造样本文件，不碰 data/。XLSX / DOCX 用最小 zip + XML 现场拼出来，
不依赖 openpyxl / python-docx。
"""
import hashlib
import importlib.util
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


office = load("vl_office_under_test", "src/dsh/office_core.py")


def write_xlsx(path: Path, rows: list[list[str]], sheet_name: str = "账单") -> None:
    """写一个最小可解析的 XLSX：所有字符串走 sharedStrings，数字直接写在 v 里。"""
    shared: list[str] = []
    index: dict[str, int] = {}
    for row in rows:
        for cell in row:
            if isinstance(cell, str) and cell not in index:
                index[cell] = len(shared)
                shared.append(cell)
    sheet_rows = []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, cell in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if isinstance(cell, (int, float)):
                cells.append(f'<c r="{ref}"><v>{cell}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="s"><v>{index[cell]}</v></c>')
        sheet_rows.append('<row r="%d">%s</row>' % (r, "".join(cells)))
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel_ns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    workbook = (f'<workbook {ns} {rel_ns}><sheets>'
                f'<sheet name="{sheet_name}" sheetId="1" r:id="rId1"/>'
                f'</sheets></workbook>')
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
            ' Target="worksheets/sheet1.xml"/></Relationships>')
    sheet = f'<worksheet {ns}><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
    strings = (f'<sst {ns} count="{len(shared)}" uniqueCount="{len(shared)}">'
               + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
        zf.writestr("xl/sharedStrings.xml", strings)


def write_docx(path: Path, paragraphs: list[str], table: list[list[str]] | None = None) -> None:
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = []
    for text in paragraphs:
        body.append(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>")
    if table:
        trs = []
        for row in table:
            tcs = ["<w:tc><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:tc>" % cell for cell in row]
            trs.append("<w:tr>%s</w:tr>" % "".join(tcs))
        body.append("<w:tbl>%s</w:tbl>" % "".join(trs))
    xml = f"<w:document {ns}><w:body>{''.join(body)}</w:body></w:document>"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)


class OfficeCoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "发票").mkdir()

    def write(self, rel: str, text: str, encoding: str = "utf-8") -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding=encoding)
        return path

    def test_csv_inspect_reports_shape_and_preview(self):
        self.write("账单.csv", "日期,金额,备注\n2026-11-01,1200.50,餐费\n2026-11-02,301,交通\n")
        data = office.inspect(str(self.root), "账单.csv")
        self.assertEqual(data["kind"], "csv")
        self.assertIn("3 列", data["summary"])
        self.assertIn("2 行", data["summary"])
        self.assertEqual(data["headers"], ["日期", "金额", "备注"])
        self.assertEqual(data["preview"][1][1], "1200.50")

    def test_csv_sum_handles_currency_commas_and_skips_text(self):
        self.write("发票/账单.csv",
                   "项目,金额\n餐费,\"1,200.50\"\n交通,¥301\n折扣,(50)\n备注,不是数字\n")
        data = office.calculate(str(self.root), "发票/账单.csv", "金额", "sum")
        self.assertEqual(data["value"], "1451.5")
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["skipped"], 1)

    def test_csv_avg_min_max_count(self):
        self.write("a.csv", "值\n10\n20\n30\n")
        self.assertEqual(office.calculate(str(self.root), "a.csv", "值", "avg")["value"], "20")
        self.assertEqual(office.calculate(str(self.root), "a.csv", "值", "min")["value"], "10")
        self.assertEqual(office.calculate(str(self.root), "a.csv", "值", "max")["value"], "30")
        self.assertEqual(office.calculate(str(self.root), "a.csv", "1", "count")["value"], "3")

    def test_xlsx_set_updates_existing_cell_and_keeps_source(self):
        write_xlsx(self.root / "表.xlsx", [["项目", "金额"], ["餐费", 100]])
        src = self.root / "表.xlsx"
        before = hashlib.sha256(src.read_bytes()).hexdigest()
        data = office.set_xlsx_cells(str(self.root), "表.xlsx", {"B2": "999"})
        out = self.root / data["path"]
        self.assertEqual(out.parent, self.root / "_virtual_lover_out")
        with zipfile.ZipFile(out) as zf:
            self.assertIn(b"<v>999</v>", zf.read("xl/worksheets/sheet1.xml"))
        with self.assertRaises(office.OfficeError):
            office.calculate(str(self.root), data["path"], "金额", "sum")
        self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), before)

    def test_docx_replace_creates_new_copy_and_keeps_source(self):
        src = self.root / "说明.docx"
        write_docx(src, ["项目：旧名字", "第二段"])
        before = hashlib.sha256(src.read_bytes()).hexdigest()
        data = office.replace_docx_text(str(self.root), "说明.docx", "旧名字", "新名字")
        out = self.root / data["path"]
        self.assertEqual(out.parent, self.root / "_virtual_lover_out")
        with zipfile.ZipFile(out) as zf:
            self.assertIn("新名字", zf.read("word/document.xml").decode("utf-8"))
        with self.assertRaises(office.OfficeError):
            office.inspect(str(self.root), data["path"])
        self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), before)

    def test_csv_transform_multiplies_and_writes_a_new_copy(self):
        src = self.write("a.csv", "项目,金额\n餐费,100\n交通,50\n备注,x\n")
        before = hashlib.sha256(src.read_bytes()).hexdigest()
        data = office.transform_table(str(self.root), "a.csv", "金额", "multiply", "1.1")
        self.assertEqual(data["changed"], 2)
        self.assertEqual(data["skipped"], 1)
        out = self.root / data["path"]
        self.assertIn("110", out.read_text("utf-8-sig"))
        self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), before)

    def test_csv_export_is_a_new_copy_and_source_never_changes(self):
        src = self.write("发票/账单.csv", "日期,金额,备注\n2026-11-01,1200.50,餐费\n")
        before = hashlib.sha256(src.read_bytes()).hexdigest()
        data = office.export_csv(str(self.root), "发票/账单.csv", "日期,金额")
        self.assertTrue(data["path"].startswith("_virtual_lover_out/"))
        out = self.root / data["path"]
        self.assertTrue(out.is_file())
        self.assertIn("日期,金额", out.read_text("utf-8-sig"))
        self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), before)

    def test_path_traversal_and_absolute_paths_are_rejected(self):
        self.write("ok.txt", "hello")
        bad = ["../ok.txt", "..\\ok.txt", str(self.root / "ok.txt"), "C:\\Windows\\win.ini",
               "/etc/passwd", "发票/../../ok.txt"]
        for rel in bad:
            with self.subTest(rel=rel):
                with self.assertRaises(office.OfficeError):
                    office.inspect(str(self.root), rel)

    def test_xlsx_inspect_and_calculate(self):
        write_xlsx(self.root / "发票" / "账单.xlsx", [
            ["项目", "金额"], ["餐费", 1200.5], ["交通", 301], ["备注", "不是数字"],
        ])
        seen = office.inspect(str(self.root), "发票/账单.xlsx")
        self.assertEqual(seen["kind"], "xlsx")
        self.assertEqual(seen["headers"], ["项目", "金额"])
        self.assertEqual(seen["meta"]["sheet"], "账单")
        data = office.calculate(str(self.root), "发票/账单.xlsx", "金额", "sum")
        self.assertEqual(data["value"], "1501.5")
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["sheet"], "账单")

    def test_docx_inspect_extracts_paragraphs_and_table(self):
        write_docx(self.root / "说明.docx", ["第一段", "第二段"], [["项目", "金额"], ["餐费", "10"]])
        data = office.inspect(str(self.root), "说明.docx")
        self.assertEqual(data["kind"], "docx")
        self.assertIn("第一段", data["preview"])
        self.assertTrue(any("项目 | 金额" in line for line in data["preview"]))

    def test_unsupported_and_empty_files_are_reported(self):
        self.write("x.pdf", "%PDF-1.4")
        with self.assertRaises(office.OfficeError):
            office.inspect(str(self.root), "x.pdf")
        self.write("empty.csv", "")
        with self.assertRaises(office.OfficeError):
            office.inspect(str(self.root), "empty.csv")

    def test_missing_column_error_does_not_echo_document_headers(self):
        self.write("a.csv", "姓名,金额\n小明,10\n")
        with self.assertRaises(office.OfficeError) as ctx:
            office.calculate(str(self.root), "a.csv", "不存在的列", "sum")
        self.assertIn("找不到指定列", str(ctx.exception))
        self.assertNotIn("姓名", str(ctx.exception))
        self.assertNotIn("金额", str(ctx.exception))

    def test_percent_and_negative_parentheses(self):
        self.write("a.csv", "值\n50%\n")
        self.assertEqual(office.calculate(str(self.root), "a.csv", "值", "sum")["value"], "0.5")
        self.write("b.csv", "值\n(25)\n")
        self.assertEqual(office.calculate(str(self.root), "b.csv", "值", "sum")["value"], "-25")

    def test_read_content_returns_text_and_truncation_flag(self):
        self.write("资料.txt", "第一行\n第二行")
        data = office.read_content(str(self.root), "资料.txt", max_chars=4)
        self.assertTrue(data["text"].startswith("第一行"))
        self.assertEqual(len(data["text"]), 4)
        self.assertIs(data["truncated"], True)

    def test_find_files_matches_names_and_suffixes_without_leaving_root(self):
        self.write("发票/11月账单.csv", "a,b\n1,2\n")
        self.write("发票/说明.txt", "hello")
        data = office.find_files(str(self.root), "账单")
        self.assertEqual([x["path"] for x in data["items"]], ["发票/11月账单.csv"])
        data = office.find_files(str(self.root), ".txt")
        self.assertEqual([x["path"] for x in data["items"]], ["发票/说明.txt"])
        data = office.find_files(str(self.root), "不存在")
        self.assertEqual(data["items"], [])

    def test_gbk_text_is_readable(self):
        self.write("旧文件.txt", "你好，世界", encoding="gbk")
        data = office.inspect(str(self.root), "旧文件.txt")
        self.assertIn("你好", data["preview"][0])


if __name__ == "__main__":
    unittest.main()
