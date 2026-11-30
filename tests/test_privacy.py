"""Release privacy checks use synthetic data and disposable Git repositories."""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from check_privacy import (  # noqa: E402
    LEGACY_TERMS,
    LOCAL_TERMS,
    CheckError,
    content_findings,
    git,
    load_terms,
    path_rule,
    report,
    scan_tree,
)


class RuleTests(unittest.TestCase):
    def test_paths_fail_closed_and_examples_are_allowed(self):
        for name in ("data/renamed.txt", "notes/.env.production.txt", "docs/安全修补验收.md", "docs/交付说明-local.md",
                     "onebot11_123456789.json", "fixture/private.local.txt", "vendor/verified/plugin/main.py",
                     "seemingly-innocent.docx", "subdir/astrbot.env", "src/../outside.txt", ".gitmodules"):
            with self.subTest(name=name):
                self.assertIsNotNone(path_rule(name, ()))
        for name in (".env.example", "src/guard/plugin/_conf_schema.json", "vendor/patches/reviewed.patch", "启动.bat"):
            with self.subTest(name=name):
                self.assertIsNone(path_rule(name, ()))

    def test_value_rules_do_not_hide_secrets_or_print_matching_text(self):
        token = "sk-" + "SYNTHETIC0008" * 3
        content = f"ZZZZ {token}\napi_key = \"{'x' * 24}\"\n"
        content += "endpoint: https://" + "fixture.internal/v1\n"
        content += "endpoint: https://[" + "fd00::1234]/v1\n"
        content += "url: https://example.invalid/file?" + "%74oken=" + token + "\n"
        findings = content_findings("test.txt", content.encode())
        self.assertEqual({f.rule for f in findings}, {"TOKEN_FORMAT", "CREDENTIAL_LITERAL", "PRIVATE_ENDPOINT", "URL_CREDENTIAL"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report(findings)
        self.assertNotIn(token, out.getvalue())
        self.assertNotIn("fixture.internal", out.getvalue())
        self.assertNotIn("ZZZZ", out.getvalue())
        self.assertIn("test.txt:1", out.getvalue())

    def test_private_terms_use_literal_matching_and_block_binary_and_lfs(self):
        self.assertEqual([f.rule for f in content_findings("file.txt", "测试甲\n".encode("utf-16"), ("测试甲",))],
                         ["PRIVATE_TERM"])
        self.assertEqual([f.rule for f in content_findings("file.txt", b"unexpected\0bytes")], ["UNREVIEWED_ENCODING"])
        self.assertEqual([f.rule for f in content_findings("file.txt", b"version https://" + b"git-lfs.github.com/spec/v1\r\n")],
                         ["UNREVIEWED_LFS_OBJECT"])


class GitPrivacyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="vl-privacy-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        git(self.root, "init", "--template=", "-b", "main")
        git(self.root, "config", "core.autocrlf", "false")

    def stage(self, name: str, value: bytes, *, alternate: bool = False) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        git(self.root, "add", "--", name, use_index=alternate)
        return path

    def commit(self):
        git(self.root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c",
            "commit.gpgsign=false", "commit", "-qm", "Synthetic fixture")

    def test_scans_staged_gbk_not_clean_worktree_and_committed_tree_not_index(self):
        name = "启动.bat"
        label = "合成专用标记"
        fixture = self.stage(name, f"@echo off\r\necho {label}\r\n".encode("gbk"))
        self.commit()
        fixture.write_bytes(b"@echo off\r\necho public\r\n")
        self.assertEqual([(f.line, f.rule) for f in scan_tree(self.root, terms=(label,))[1]], [(2, "PRIVATE_TERM")])
        git(self.root, "add", "--", name)
        self.assertEqual(scan_tree(self.root, terms=(label,)), (1, []))
        self.assertEqual([f.rule for f in scan_tree(self.root, "HEAD", terms=(label,))[1]], ["PRIVATE_TERM"])

    def test_alternate_index_is_scanned_without_touching_parent_index(self):
        self.stage("public.txt", b"public\n")
        alternate = self.root / ".git" / "test-index"
        with patch.dict(os.environ, {"GIT_INDEX_FILE": str(alternate)}):
            self.stage("private.local.txt", b"fixture\n", alternate=True)
            self.assertEqual([f.rule for f in scan_tree(self.root)[1]], ["PRIVATE_PATH"])
        self.assertEqual(scan_tree(self.root), (1, []))

    def test_gitlinks_fail_without_reading_their_targets(self):
        self.stage("public.txt", b"public\n")
        self.commit()
        oid = git(self.root, "rev-parse", "HEAD").strip().decode()
        git(self.root, "update-index", "--add", "--cacheinfo", f"160000,{oid},opaque")
        self.assertEqual([f.rule for f in scan_tree(self.root)[1]], ["NONREGULAR_OR_UNMERGED"])

    def test_local_terms_are_not_logged_or_loaded_from_the_index(self):
        fixture = self.root / LOCAL_TERMS
        fixture.parent.mkdir()
        fixture.write_text("# fixture list\n测试Ａ\n", encoding="utf-8")
        self.assertEqual(load_terms(self.root), ("测试a",))
        self.stage("notes.md", "测试a\n".encode())
        self.assertEqual([f.rule for f in scan_tree(self.root, terms=load_terms(self.root))[1]], ["PRIVATE_TERM"])
        (self.root / LEGACY_TERMS).touch()
        with self.assertRaisesRegex(CheckError, "Legacy local regex list present"):
            load_terms(self.root)


if __name__ == "__main__":
    unittest.main()
