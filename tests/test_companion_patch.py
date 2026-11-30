# -*- coding: utf-8 -*-
"""陪伴插件默认值补丁（src/guard/patch_companion_defaults.py）的单元测试。在宿主机上直接运行：

    python -m unittest discover -s tests -p "test_companion_patch.py" -v

大部分用例用临时目录里的小文件。最后一组用例使用 vendor/verified/plugins/ 中重建的组件，
核对该脚本里写死的哈希和替换规则仍然对得上；没有 vendor/ 的环境（比如 CI）自动跳过。

测试方法名和断言信息只用英文。
"""
import hashlib
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src" / "guard" / "patch_companion_defaults.py"
VENDOR_COMPANION = ROOT / "vendor" / "verified" / "plugins" / "astrbot_plugin_private_companion"

spec = importlib.util.spec_from_file_location("patch_companion_defaults", SCRIPT)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def forget_companion_modules(before):
    """before 是测试开始时 sys.path 的快照。verify() 会往 sys.path 里加目录、把 companion_v2 包导入进来；
    测试之间要把这些痕迹清掉，免得影响别的测试文件，也免得下一个用例拿到上一个用例导入过的模块。"""
    for path in [p for p in sys.path if p not in before]:
        sys.path.remove(path)
    for name in [n for n in sys.modules if n == "companion_v2" or n.startswith("companion_v2.")]:
        del sys.modules[name]


class PatchCase(unittest.TestCase):
    """一个临时目录，里面按 PATCHES 的键摆几份小文件。"""

    ORIGINAL = {
        "a/settings.py": 'DEFAULTS = {\n    "kind": "full",\n}\n',
        "a/relay.py": 'DEFAULTS = {\n    "enabled": True,\n    "member_relay_enabled": True,\n}\n',
    }

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.companion = self.root / "companion_x"
        for rel, text in self.ORIGINAL.items():
            path = self.companion / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        self.edits = {
            "a/settings.py": (('"kind": "full"', '"kind": "none"'),),
            "a/relay.py": (('"enabled": True', '"enabled": False'),
                           ('"member_relay_enabled": True', '"member_relay_enabled": False')),
        }
        # 哈希按这些小文件现算，和真实脚本里的常量无关
        self.patches = {}
        for rel, edits in self.edits.items():
            original = self.ORIGINAL[rel]
            self.patches[rel] = patch.PatchedFile(sha256(original), sha256(patch.apply_patches(original, edits)), edits)

    def read(self, rel):
        return (self.companion / rel).read_text(encoding="utf-8")

    def write(self, rel, text):
        (self.companion / rel).write_text(text, encoding="utf-8", newline="\n")


class ApplyPatchesTests(unittest.TestCase):
    def test_replaces_exactly_one_occurrence(self):
        self.assertEqual(patch.apply_patches('{"a": True, "b": True}', (('"a": True', '"a": False'),)),
                         '{"a": False, "b": True}')

    def test_member_relay_enabled_is_not_confused_with_enabled(self):
        # "member_relay_enabled": True 里并不包含 "enabled": True 这个片段，所以各算各的
        text = 'DEFAULTS = {\n    "enabled": True,\n    "member_relay_enabled": True,\n}\n'
        out = patch.apply_patches(text, (('"enabled": True', '"enabled": False'),
                                         ('"member_relay_enabled": True', '"member_relay_enabled": False')))
        self.assertIn('"enabled": False', out)
        self.assertIn('"member_relay_enabled": False', out)

    def test_zero_occurrences_is_an_error(self):
        with self.assertRaises(patch.PatchError):
            patch.apply_patches("nothing here", (('"enabled": True', '"enabled": False'),))

    def test_two_occurrences_is_an_error(self):
        with self.assertRaises(patch.PatchError):
            patch.apply_patches('"enabled": True\n"enabled": True', (('"enabled": True', '"enabled": False'),))


class PatchTreeTests(PatchCase):
    def run_patch(self):
        return patch.patch_tree(self.root, self.patches, "companion_x")

    def test_original_files_are_patched(self):
        self.assertEqual(sorted(self.run_patch()), ["a/relay.py", "a/settings.py"])
        self.assertIn('"kind": "none"', self.read("a/settings.py"))
        self.assertIn('"enabled": False', self.read("a/relay.py"))
        self.assertIn('"member_relay_enabled": False', self.read("a/relay.py"))
        # 别的内容原样保留
        self.assertTrue(self.read("a/relay.py").startswith("DEFAULTS = {\n"))

    def test_running_twice_changes_nothing(self):
        self.run_patch()
        self.assertEqual(self.run_patch(), [])
        self.assertIn('"kind": "none"', self.read("a/settings.py"))

    def test_unknown_upstream_hash_stops_the_build(self):
        self.write("a/settings.py", self.ORIGINAL["a/settings.py"].replace('"full"', '"FULL"'))
        with self.assertRaises(patch.PatchError) as raised:
            self.run_patch()
        self.assertIn("SHA-256", str(raised.exception))
        # 没有一个字被改
        self.assertIn('"FULL"', self.read("a/settings.py"))
        self.assertEqual(self.read("a/relay.py"), self.ORIGINAL["a/relay.py"])

    def test_text_that_matches_but_wrong_hash_is_still_rejected(self):
        # 内容里的目标字符串还在，但文件整体变了（上游在别处改了东西）：一样要停下来
        self.write("a/settings.py", "# upstream comment\n" + self.ORIGINAL["a/settings.py"])
        with self.assertRaises(patch.PatchError):
            self.run_patch()

    def test_missing_file_is_an_error(self):
        os.remove(self.companion / "a/settings.py")
        with self.assertRaises(patch.PatchError):
            self.run_patch()

    def test_unexpected_result_after_patching_is_an_error(self):
        wrong = patch.PatchedFile(sha256(self.ORIGINAL["a/settings.py"]), "0" * 64, self.edits["a/settings.py"])
        with self.assertRaises(patch.PatchError):
            patch.patch_tree(self.root, {"a/settings.py": wrong}, "companion_x")


@unittest.skipUnless((VENDOR_COMPANION / "companion_v2" / "conversation" / "reply_settings.py").is_file(),
                     "vendor/ 里的陪伴插件原件不在（比如 CI），跳过")
class RealVendorFilesTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(forget_companion_modules, list(sys.path))

    def test_real_files_match_the_hardcoded_hashes_and_rules(self):
        # 只读 vendor/ 的原件，在临时目录的副本上打补丁
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        shutil.copytree(VENDOR_COMPANION, root / patch.COMPANION,
                        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
        changed = patch.patch_tree(root)
        self.assertEqual(sorted(changed), sorted(patch.PATCHES))
        for rel, spec in patch.PATCHES.items():
            self.assertEqual(hashlib.sha256((root / patch.COMPANION / rel).read_bytes()).hexdigest(),
                             spec.patched_sha256, rel)
        patch.verify(root)

    def test_unpatched_defaults_are_the_ones_we_override(self):
        # 原件里这三处的值确实还是上游默认（full / 开 / 开），补丁改的就是它们
        self.assertNotIn(str(VENDOR_COMPANION), sys.path)
        sys.path.insert(0, str(VENDOR_COMPANION))
        reply = importlib.import_module("companion_v2.conversation.reply_settings")
        relay = importlib.import_module("companion_v2.conversation.relay_settings")
        web = importlib.import_module("companion_v2.conversation.web_understanding")
        self.assertEqual(reply.PRIVATE_TOOL_DEFAULTS["private_tool_profile"], "full")
        self.assertIs(relay.DEFAULTS["enabled"], True)
        self.assertIs(relay.DEFAULTS["member_relay_enabled"], True)
        self.assertIs(web.DEFAULTS["enabled"], True)


if __name__ == "__main__":
    unittest.main()
