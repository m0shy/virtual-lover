"""Trust checks using only synthetic data, plugin trees and archives."""
from __future__ import annotations

import concurrent.futures
import hashlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import bootstrap  # noqa: E402
import build_release  # noqa: E402
import check_plugins  # noqa: E402
import startup_policy  # noqa: E402
from component_integrity import DSH_ARTIFACT, directory_digest, file_digest, verify_bundle  # noqa: E402
from frontend_integrity import LICENSE_NOTICE, compare_dist, file_inventory, verify_dist  # noqa: E402

spec = importlib.util.spec_from_file_location("vl_sync_under_test", ROOT / "docker/sync_plugins.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)


class StartupTests(TempCase):
    def setUp(self):
        super().setUp()
        self.data = self.root / "synthetic-data"
        for attr, location in [("DATA", self.data), ("CONFIG", self.data / "config"),
                               ("ASTRBOT_DATA", self.data / "astrbot"), ("NAPCAT_CONFIG", self.data / "napcat_config")]:
            self.enterContext(patch.object(bootstrap, attr, location))
        self.assertEqual(bootstrap.main(), 0)
        startup_policy.validate_startup(self.data)

    def test_fresh_install_has_no_private_persona_model_or_account(self):
        astrbot = json.loads((self.data / "astrbot/cmd_config.json").read_bytes())
        self.assertEqual(astrbot.get("personas", []), [])
        self.assertEqual(astrbot.get("provider", []), [])
        self.assertEqual(astrbot.get("provider_sources", []), [])
        schema = json.loads((ROOT / "src/guard/plugin/_conf_schema.json").read_bytes())
        self.assertEqual([schema[key]["default"] for key in ("bot_qq", "master_qq")], ["", ""])
        settings = json.loads((self.data / "config/office/settings.json").read_bytes())
        credentials = json.loads((self.data / "config/console.json").read_bytes())
        self.assertIs(settings["qq_enabled"], False)
        self.assertNotEqual(settings["read_token"], settings["write_token"])
        self.assertNotEqual(credentials["access_token"], credentials["onebot_token"])
        self.assertFalse((self.data / "astrbot/config").exists())
        self.assertEqual(list((self.data / "napcat_data").iterdir()), [])

    def test_account_specific_file_must_contain_only_the_expected_reverse_client(self):
        parent = self.data / "napcat_config"
        fixture = json.loads((parent / "onebot11.json").read_bytes())
        account = parent / "onebot11_123456789.json"
        account.write_text(json.dumps(fixture), encoding="utf-8")
        startup_policy.validate_startup(self.data)
        fixture["network"]["httpServers"] = [{"enable": True}]
        account.write_text(json.dumps(fixture), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Disable all httpServers"):
            startup_policy.validate_startup(self.data)
        prior = account.read_bytes()
        self.assertEqual(bootstrap.main(), 1)
        self.assertEqual(account.read_bytes(), prior)

    def test_environment_drift_and_restore_marker_block_startup(self):
        env = self.data / "config" / "astrbot.env"
        previous = env.read_bytes()
        env.write_bytes(previous + b"UNREVIEWED_SETTING=enabled\n")
        with self.assertRaisesRegex(ValueError, "astrbot.env differs"):
            startup_policy.validate_startup(self.data)
        env.write_bytes(previous)
        pending = self.data / startup_policy.MAINTENANCE_DIR / startup_policy.RESTORE_PENDING
        pending.touch()
        with self.assertRaisesRegex(ValueError, "Restore interrupted"):
            startup_policy.validate_startup(self.data)

    def test_unreviewed_runtime_code_and_legacy_model_are_not_silently_enabled(self):
        plugins = self.data / "astrbot" / "site-packages"
        plugins.mkdir()
        marker = plugins / "unexpected.txt"
        marker.touch()
        with self.assertRaisesRegex(ValueError, "Unreviewed AstrBot site-packages"):
            startup_policy.validate_startup(self.data)
        marker.unlink()
        cfg = self.data / "astrbot" / "cmd_config.json"
        data = json.loads(cfg.read_bytes())
        data["provider"] = [{"id": "outside", "enable": True, "type": "openai_chat_completion",
                             "api_base": "https://example.invalid/v1"}]
        cfg.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unreviewed endpoint"):
            startup_policy.validate_startup(self.data)


class PluginTransactionTests(TempCase):
    def setUp(self):
        super().setUp()
        self.source = self.root / "built"
        self.dest = self.root / "volume"
        self.manifest = self.root / "manifest.json"
        self.names = sorted(sync.REQUIRED)
        for name in self.names:
            folder = self.source / name
            folder.mkdir(parents=True)
            (folder / "metadata.yaml").write_bytes(f"name: {name}\n".encode())
        for attr, path in [("SRC", self.source), ("DST", self.dest), ("MANIFEST", self.manifest)]:
            self.enterContext(patch.object(sync, attr, path))
        sync.write_manifest()
        sync.sync()

    def test_trusting_the_old_mark_cannot_mask_missing_or_altered_bytes(self):
        changed = self.dest / self.names[0] / "metadata.yaml"
        changed.write_bytes(b"old bytes")
        (self.dest / self.names[1] / "metadata.yaml").unlink()
        mark = self.dest / sync.MARK
        mark.write_text('{"unrelated": "ignored"}', encoding="utf-8")
        sync.sync()
        for name in self.names:
            self.assertEqual((self.dest / name / "metadata.yaml").read_bytes(),
                             (self.source / name / "metadata.yaml").read_bytes())
        originals = list((self.dest / sync.QUARANTINE).glob(f"*/original/{self.names[0]}/metadata.yaml"))
        self.assertEqual([p.read_bytes() for p in originals], [b"old bytes"])
        self.assertFalse((self.dest / sync.PENDING).exists())

    def test_unknown_root_entry_and_image_drift_are_refused(self):
        unknown = self.dest / "unreviewed.txt"
        unknown.write_bytes(b"kept")
        with self.assertRaisesRegex(ValueError, "Unreviewed entry"):
            sync.sync()
        self.assertEqual(unknown.read_bytes(), b"kept")
        unknown.unlink()
        (self.source / self.names[0] / "unexpected.txt").touch()
        with self.assertRaisesRegex(ValueError, "Image plugin fingerprint mismatch"):
            sync.sync()

    def test_partial_install_restores_previous_entries(self):
        self.simulate_failed_install(rollback_fails=False)

    def test_failed_rollback_leaves_marker_and_original_for_review(self):
        self.simulate_failed_install(rollback_fails=True)

    def simulate_failed_install(self, *, rollback_fails):
        for name in self.names:
            (self.dest / name / "metadata.yaml").write_bytes(f"previous {name}".encode())
        rename = Path.rename
        second = self.names[1]

        def fail(path, new):
            if path.name == second and (path.parent.name == "incoming" or (rollback_fails and path.parent.name == "original")):
                raise OSError("synthetic move failure")
            return rename(path, new)

        with patch.object(Path, "rename", fail), self.assertRaisesRegex(
            ValueError if rollback_fails else OSError, "rollback incomplete" if rollback_fails else "synthetic move failure",
        ):
            sync.sync()
        self.assertEqual((self.dest / sync.PENDING).exists(), rollback_fails)
        if rollback_fails:
            kept = list((self.dest / sync.QUARANTINE).glob(f"*/original/{second}/metadata.yaml"))
            self.assertEqual([p.read_bytes() for p in kept], [f"previous {second}".encode()])
            with self.assertRaisesRegex(ValueError, "Interrupted plugin transaction"):
                sync.sync()
        else:
            for name in self.names:
                self.assertEqual((self.dest / name / "metadata.yaml").read_bytes(), f"previous {name}".encode())


class ReleaseIntegrityTests(TempCase):
    def test_release_only_copies_verified_runtime_plugins(self):
        source, target = self.root / "developer", self.root / "release"
        plugin_id = "astrbot_plugin_fixture"
        plugin = source / "plugins" / plugin_id
        plugin.mkdir(parents=True)
        (plugin / "main.py").write_bytes(b"# reviewed fixture\n")
        archive = source / DSH_ARTIFACT
        archive.parent.mkdir()
        archive.write_bytes(b"historical archive fixture")
        runtime = {"id": plugin_id, "commit": "a" * 40, "sha256": directory_digest(plugin)}
        history = {"id": "@deepseek-ai/dsh", "artifact": DSH_ARTIFACT, "sha256": file_digest(archive)}
        self.assertEqual(build_release.stage_plugins(source, target, [runtime, history]), [runtime])
        self.assertEqual({p.name for p in target.iterdir()}, {"plugins"})
        verify_bundle(target, [runtime])
        with self.assertRaisesRegex(ValueError, "extra"):
            verify_bundle(source, [runtime])
        target_without_history = self.root / "without-history"
        plugin_only = self.root / "runtime-only"
        (plugin_only / "plugins" / plugin_id).mkdir(parents=True)
        (plugin_only / "plugins" / plugin_id / "main.py").write_bytes((plugin / "main.py").read_bytes())
        self.assertEqual(build_release.stage_plugins(plugin_only, target_without_history, [runtime, history]), [runtime])
        verify_bundle(target_without_history, [runtime])
        self.assertEqual(archive.read_bytes(), b"historical archive fixture")

    def test_release_reads_git_blobs_without_checkout_filters(self):
        data = b"@chcp 936\n@echo fixture\n"
        oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest().encode()
        entry = b"100644 blob " + oid + b"\tstart.bat\0"
        response = oid + f" blob {len(data)}\n".encode() + data + b"\n"
        with patch.object(build_release, "REQUIRED", ["start.bat"]), patch.object(
            build_release, "git", side_effect=[entry + entry.replace(b"start.bat", b"src/console/web/dist/assets/index-fixture.js"),
                                               response * 2],
        ) as git:
            blobs = build_release.source_blobs("test-commit")
            self.assertEqual(blobs["start.bat"], data)
            git.assert_called_with("cat-file", "--batch", input=(oid + b"\n") * 2)
        with (patch.object(build_release, "read_components", return_value=[]),
              patch.object(build_release, "stage_plugins", return_value=[])):
            stage = self.root / "release"
            build_release.stage(blobs, stage)
            self.assertEqual((stage / "start.bat").read_bytes(), data.replace(b"\n", b"\r\n"))
            self.assertEqual((stage / "src/console/web/dist/assets/index-fixture.js").read_bytes(), data)

    def test_release_rejects_unsafe_tree_and_bad_batch(self):
        asset = b"100644 blob " + b"a" * 40 + b"\tsrc/console/web/dist/assets/index-fixture.js\0"
        for suffix, error in ((asset.replace(b"src/console", b"Src/other"), "case-colliding"),
                              (asset.replace(b"100644", b"120000"), "Forbidden"),
                              (asset.replace(b"src/console/web/dist/assets/index-fixture.js", b".env"), "Forbidden"),
                              (b"", "committed blob")):
            with self.subTest(error=error), patch.object(build_release, "REQUIRED", []), patch.object(
                build_release, "git", side_effect=[asset + suffix, b"a" * 40 + b" missing\n"],
            ):
                with self.assertRaisesRegex(ValueError, error):
                    build_release.source_blobs("test-commit")

    def test_component_cleanup_handles_read_only_objects_and_requires_expected_parent(self):
        stage = self.root / 'stage'
        stage.mkdir()
        obj = stage / 'object'
        obj.write_bytes(b'fixture')
        with self.assertRaisesRegex(ValueError, 'no longer belongs'):
            check_plugins.remove_stage(stage, stage)
        self.assertEqual(obj.read_bytes(), b'fixture')
        obj.chmod(stat.S_IREAD)
        try:
            check_plugins.remove_stage(stage, self.root)
        finally:
            if obj.exists():
                obj.chmod(stat.S_IWRITE)
        self.assertFalse(stage.exists())

    def test_zip_checks_inventory_types_and_exact_content(self):
        folder = self.root / "Candidate"
        folder.mkdir()
        (folder / "sample.txt").write_bytes(b"trusted bytes")
        expected = file_inventory(folder)
        valid = self.root / "candidate.zip"
        build_release.make_zip(folder, valid)
        build_release.verify_zip(valid, folder.name, expected)
        for index, (entry, value, kind, message) in enumerate([
            ("Candidate/extra.txt", b"extra", 0, "inventory"),
            ("Candidate/sample.txt", b"edited", 0, "content differs"),
            ("Candidate/sample.txt", b"trusted bytes", 0o120000, "non-file entry"),
        ]):
            with self.subTest(message=message):
                path = self.root / f"bad-{index}.zip"
                info = zipfile.ZipInfo(entry)
                info.create_system = 3
                info.external_attr = kind << 16
                with zipfile.ZipFile(path, "x") as out:
                    out.writestr(info, value)
                with self.assertRaisesRegex(ValueError, message):
                    build_release.verify_zip(path, folder.name, expected)

    def test_publish_rechecks_no_overwrite_after_initial_existence_check(self):
        final = self.root / "final.zip"
        candidates = [self.root / "first.zip", self.root / "second.zip"]
        for path in candidates:
            path.write_bytes(path.name.encode())
        real_exists = os.path.lexists
        barrier = threading.Barrier(2)

        def lexists(path):
            answer = real_exists(path)
            if path == final:
                barrier.wait(timeout=5)
            return answer

        def publish(path):
            try:
                build_release.publish(path, final)
            except FileExistsError:
                return None
            return path

        with patch.object(build_release.os.path, "lexists", lexists):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
                winners = [p for p in workers.map(publish, candidates) if p is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(final.read_bytes(), winners[0].name.encode())

    def test_frontend_comparison_rejects_an_extra_asset_even_if_html_is_unchanged(self):
        current, other = self.root / "current", self.root / "rebuilt"
        for folder in (current, other):
            (folder / "assets").mkdir(parents=True)
            for name in ("sw.js", "manifest.webmanifest", "favicon.svg", "assets/index-v1.js", "assets/index-v1.css", LICENSE_NOTICE):
                (folder / name).write_bytes(b"fixture")
            (folder / "index.html").write_text('<script type="module" src="/assets/index-v1.js"></script>'
                                              '<link rel="stylesheet" href="/assets/index-v1.css">', encoding="utf-8")
        self.assertEqual(len(compare_dist(current, other)), 7)
        (current / "assets" / "unused.js").touch()
        with self.assertRaisesRegex(ValueError, "does not match"):
            compare_dist(current, other)

    def test_frontend_requires_a_notice(self):
        dist = self.root / "work"
        (dist / "assets").mkdir(parents=True)
        for name in ("index.html", "sw.js", "manifest.webmanifest", "favicon.svg"):
            (dist / name).touch()
        with self.assertRaisesRegex(ValueError, "Incomplete frontend"):
            verify_dist(dist)
        (dist / LICENSE_NOTICE).touch()
        with self.assertRaisesRegex(ValueError, "Empty frontend license notice"):
            verify_dist(dist)
