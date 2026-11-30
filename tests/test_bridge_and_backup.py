# -*- coding: utf-8 -*-
"""Backup validation and fault injection against synthetic temporary directories only."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import backup  # noqa: E402


class BackupCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(mock.patch.object(backup, "DATA", self.root / "data"))
        self.enterContext(mock.patch.object(backup, "BACKUPS", self.root / "backups"))
        self.enterContext(mock.patch.object(backup, "PLUGINS", self.root / "plugins"))
        self.out = []
        self.enterContext(mock.patch.object(backup, "say", self.out.append))
        self.db = backup.DATA / "astrbot" / "data_v4.db"
        self.db.parent.mkdir(parents=True)

    @property
    def latest(self):
        return sorted(p for p in backup.BACKUPS.iterdir() if p.is_dir() and not p.name.startswith("pre-restore-"))[-1]

    def make_db(self, rows, wal=True):
        con = sqlite3.connect(self.db)
        if wal:
            con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t (n INTEGER)")
        con.executemany("INSERT INTO t VALUES (?)", [(n,) for n in rows])
        con.commit()
        return con

    def rows_in(self, path):
        con = sqlite3.connect(backup.sqlite_uri(path, "ro"), uri=True)
        try:
            return [r[0] for r in con.execute("SELECT n FROM t ORDER BY n")]
        finally:
            con.close()

    def sidecars(self, folder):
        return sorted(p.name for p in (folder / "data" / "astrbot").iterdir())


class BackupCreateTests(BackupCase):
    def test_closed_database_is_copied_without_fabricating_sidecars(self):
        con = self.make_db([1, 2])
        con.execute("INSERT INTO t VALUES (3)")
        con.commit()
        con.close()
        self.assertEqual(backup.cmd_create(0), 0, self.out)
        self.assertEqual(self.sidecars(self.latest), ["data_v4.db"])     # 完整性检查不留下一对空的 -wal / -shm
        self.assertEqual(self.rows_in(self.latest / "data" / "astrbot" / "data_v4.db"), [1, 2, 3])
        self.assertFalse(any("热备" in line for line in self.out))

    def test_stable_existing_wal_is_copied_without_checkpointing_source(self):
        con = self.make_db([1])
        reader = sqlite3.connect(self.db)
        self.addCleanup(reader.close)
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM t").fetchone()              # 这个读者停在旧的快照上
        con.executemany("INSERT INTO t VALUES (?)", [(2,), (3,), (4,), (5,)])
        con.commit()
        self.addCleanup(con.close)

        probe = sqlite3.connect(self.db, timeout=0.2)
        busy = probe.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        probe.close()
        self.assertEqual(busy, 1, "the scenario itself is wrong: the checkpoint was not busy")

        self.assertEqual(backup.cmd_create(0), 0, self.out)
        self.assertEqual(self.sidecars(self.latest), ["data_v4.db", "data_v4.db-shm", "data_v4.db-wal"])
        self.assertEqual(self.rows_in(self.latest / "data" / "astrbot" / "data_v4.db"), [1, 2, 3, 4, 5])
        self.assertFalse(any("热备" in line for line in self.out), self.out)

    def test_source_change_during_copy_prevents_publication(self):
        my_file = backup.DATA / "note.txt"
        my_file.write_text("before", encoding="utf-8")
        copy = backup.copy_tree

        def changing(src, dst):
            count = copy(src, dst)
            my_file.write_text("changed concurrently", encoding="utf-8")
            return count

        with mock.patch.object(backup, "copy_tree", side_effect=changing):
            self.assertEqual(backup.cmd_create(0), 1, self.out)
        self.assertEqual(list(backup.BACKUPS.iterdir()), [])

    def test_file_that_is_not_sqlite_is_copied_as_is(self):
        (self.db.parent / "notes.db").write_bytes(b"\x00\x01not a database at all")
        self.assertEqual(backup.cmd_create(0), 0, self.out)
        self.assertEqual((self.latest / "data" / "astrbot" / "notes.db").read_bytes(), b"\x00\x01not a database at all")
        self.assertFalse(any("热备" in line for line in self.out))

    def test_a_broken_copy_is_not_passed_off_as_a_backup(self):
        self.make_db([1]).close()
        real = backup.check_integrity
        with mock.patch.object(backup, "check_integrity", lambda path: False if real(path) is True else real(path)):
            self.assertEqual(backup.cmd_create(0), 1, self.out)
        self.assertTrue(any("未通过完整性检查" in line for line in self.out), self.out)
        self.assertEqual(list(backup.BACKUPS.iterdir()), [])

    def test_a_folder_that_already_exists_is_never_overwritten(self):
        con = self.make_db([1])
        con.close()
        stamp = "20260101-000000"
        taken = backup.BACKUPS / stamp
        taken.mkdir(parents=True)
        (taken / "keep.txt").write_text("mine", encoding="utf-8")
        with mock.patch.object(backup.time, "strftime", return_value=stamp):
            self.assertEqual(backup.cmd_create(0), 0, self.out)
        self.assertRegex(self.latest.name, stamp + r"-\d{4}$")
        self.assertEqual((taken / "keep.txt").read_text(encoding="utf-8"), "mine")

    def test_transient_windows_publication_failure_is_retried(self):
        staged, target = self.root / "staged", self.root / "published"
        locked = PermissionError("synthetic sharing violation")
        locked.winerror = 32
        with (mock.patch.object(Path, "rename", side_effect=[locked, target]) as move,
              mock.patch.object(backup.time, "sleep") as wait):
            backup.publish_backup(staged, target)
        self.assertEqual(move.call_args_list, [mock.call(target), mock.call(target)])
        wait.assert_called_once_with(0.05)

    def test_publication_retries_are_bounded_and_never_use_an_occupied_name(self):
        staged, target = self.root / "staged", self.root / "published"
        staged.mkdir()
        locked = PermissionError("synthetic access denied")
        locked.winerror = 5
        with (mock.patch.object(Path, "rename", side_effect=locked) as move,
              mock.patch.object(backup.time, "sleep") as wait):
            with self.assertRaises(PermissionError):
                backup.publish_backup(staged, target)
            self.assertEqual((move.call_count, wait.call_count), (4, 3))
            self.assertFalse(target.exists())
            wait.side_effect = lambda _: target.mkdir()
            move.reset_mock()
            with self.assertRaises(FileExistsError):
                backup.publish_backup(staged, target)
            move.assert_called_once()
            self.assertTrue(staged.is_dir() and target.is_dir())


class BackupSpecialPathTests(BackupCase):
    """数据目录和备份目录的名字里有 SQLite URI 拿去当特殊字符的 # 和 %（还有空格和中文）——
    也就是程序装在了一个名字带这些字符的目录里。

    不转义的时候，带 # 的路径会让 SQLite 打开别的东西：完整性检查对着一个空库做，永远回「完整」。
    于是校验备份永远通过，恢复也不会拦下损坏的备份。带 %41 这种十六进制样子的片段则会被解码成另一个
    路径，直接打不开。"""

    SPECIAL = "我的 数据#100%41done"

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(backup, "DATA", self.root / self.SPECIAL / "data"))
        self.enterContext(mock.patch.object(backup, "BACKUPS", self.root / self.SPECIAL / "backups"))
        self.db = backup.DATA / "astrbot" / "data_v4.db"
        self.db.parent.mkdir(parents=True)

    def make_broken_db(self, path):
        """一份坏库：先用长内容把库撑到十几页，再把第 2 页整页清零（做法同 RestoreTests）。"""
        keep, self.db = self.db, path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.make_db(list(range(1000)), wal=False).close()
        self.db = keep
        raw = bytearray(path.read_bytes())
        self.assertGreater(len(raw), 8192)
        raw[4096:8192] = bytes(4096)
        path.write_bytes(bytes(raw))

    def rows(self, path):
        con = sqlite3.connect(path)
        try:
            return [r[0] for r in con.execute("SELECT n FROM t ORDER BY n")]
        finally:
            con.close()

    def test_the_uri_escapes_the_characters_sqlite_treats_specially(self):
        self.assertEqual(backup.sqlite_uri(Path("/a#b/c%d/e f.db"), "ro"), "file:/a%23b/c%25d/e%20f.db?mode=ro")
        self.assertEqual(backup.sqlite_uri(Path("C:/x/y.db"), "rw"), "file:C%3A/x/y.db?mode=rw")

    def test_databases_under_such_a_path_are_really_checked(self):
        self.make_db([1, 2]).close()
        self.assertIs(backup.check_integrity(self.db), True)                         # 好库：完整
        (self.db.parent / "notes.db").write_bytes(b"not a database")
        self.assertIsNone(backup.check_integrity(self.db.parent / "notes.db"))      # 不是数据库：无从检查
        self.make_broken_db(self.db.parent / "broken.db")
        self.assertIs(backup.check_integrity(self.db.parent / "broken.db"), False)  # 坏库：查得出来

    def test_create_copies_the_database_under_such_a_path(self):
        self.make_db([1, 2]).close()
        self.assertEqual(backup.cmd_create(0), 0, self.out)
        self.assertEqual(self.rows(self.latest / "data" / "astrbot" / "data_v4.db"), [1, 2])

    def test_verify_refuses_a_broken_backup_stored_under_such_a_path(self):
        good = backup.BACKUPS / "good" / "data" / "astrbot"
        good.mkdir(parents=True)
        keep, self.db = self.db, good / "data_v4.db"
        self.make_db([1, 2], wal=False).close()
        self.db = keep
        bad = backup.BACKUPS / "bad" / "data"
        self.make_broken_db(bad / "astrbot" / "data_v4.db")
        backup.write_manifest(good.parents[1], good.parent)
        backup.write_manifest(bad.parent, bad)
        self.assertEqual(backup.cmd_verify("good"), 0, self.out)             # 好的备份照常通过
        with self.assertRaises(SystemExit):
            backup.cmd_verify("bad")                                        # 坏的备份必须被认出来
        self.assertTrue(any("未通过完整性检查" in line for line in self.out), self.out)

    def test_restore_refuses_a_broken_backup_and_leaves_the_current_data_alone(self):
        bad = backup.BACKUPS / "bad" / "data"
        self.make_broken_db(bad / "astrbot" / "data_v4.db")
        backup.write_manifest(bad.parent, bad)
        self.make_db([9]).close()
        with self.assertRaises(SystemExit):
            backup.cmd_restore("bad", True)
        self.assertEqual(self.rows(self.db), [9])                           # 当前数据一个都没动
        self.assertFalse((backup.DATA / backup.MAINTENANCE_DIR / backup.RESTORE_PENDING).exists())
        self.assertTrue(any("当前数据没有动" in line for line in self.out), self.out)


class RestoreTests(BackupCase):
    def make_backup(self, name, rows=(1, 2), corrupt=False):
        """造一份备份。要造「坏」的那份时先用长内容把库撑到十几页，再把第 2 页整页清零：
        这样它还是 SQLite 库（表头没动），但完整性检查认得出它坏了。"""
        data = backup.BACKUPS / name / "data" / "astrbot"
        data.mkdir(parents=True)
        keep = self.db
        self.db = data / "data_v4.db"
        con = self.make_db(list(rows), wal=False)
        if corrupt:
            con.executemany("INSERT INTO t VALUES (?)", [(n,) for n in range(1000)])
            con.commit()
        con.close()
        self.db = keep
        if corrupt:
            raw = bytearray((data / "data_v4.db").read_bytes())
            self.assertGreater(len(raw), 8192)
            raw[4096:8192] = bytes(4096)
            (data / "data_v4.db").write_bytes(bytes(raw))
        folder = backup.BACKUPS / name
        backup.write_manifest(folder, folder / "data")
        return folder

    def current(self):
        return sorted(str(p.relative_to(backup.DATA)) for p in backup.DATA.rglob("*") if p.is_file())

    def test_restore_refuses_a_broken_backup_and_leaves_the_current_data_alone(self):
        self.make_backup("bad", corrupt=True)
        current = self.make_db([9])
        current.close()
        (backup.DATA / "important.txt").write_text("do not lose me", encoding="utf-8")
        before = self.current()
        with self.assertRaises(SystemExit):
            backup.cmd_restore("bad", True)
        self.assertEqual(self.current(), before)                 # 当前数据一个字节都没动
        self.assertFalse((backup.DATA / backup.MAINTENANCE_DIR / backup.RESTORE_PENDING).exists())
        self.assertFalse(any(p.name.startswith("pre-restore-") for p in backup.BACKUPS.iterdir()))
        self.assertTrue(any("未通过完整性检查" in line and "当前数据没有动" in line for line in self.out), self.out)

    def test_restore_refuses_without_the_confirmation_flag(self):
        self.make_backup("good")
        con = self.make_db([7])
        con.close()
        before = self.current()
        self.assertEqual(backup.cmd_restore("good", False), 1)
        self.assertEqual(self.current(), before)               # 没有 --yes：什么都没动

    def test_restore_puts_the_backup_in_place_and_keeps_the_old_data(self):
        self.make_backup("good", rows=(1, 2))
        con = self.make_db([7, 8])
        con.close()
        stamp = "20260101-000000"
        (backup.BACKUPS / f"pre-restore-{stamp}" / "data").mkdir(parents=True)       # 同一秒的另存目录已经有一个了
        logs = backup.DATA / "logs"
        logs.mkdir()
        (logs / "retain.log").write_bytes(b"existing logs")
        with mock.patch.object(backup.time, "strftime", return_value=stamp):
            self.assertEqual(backup.cmd_restore("good", True), 0, self.out)
        self.assertEqual(self.rows_in(self.db), [1, 2])
        kept = sorted(p for p in backup.BACKUPS.iterdir() if p.name.startswith("pre-restore-"))
        self.assertEqual(len(kept), 2)
        self.assertRegex(kept[1].name, f"pre-restore-{stamp}" + r"-\d{4}$")
        self.assertEqual(self.rows_in(kept[1] / "data" / "astrbot" / "data_v4.db"), [7, 8])   # 没有撞名覆盖
        self.assertEqual((logs / "retain.log").read_bytes(), b"existing logs")
        txns = list(backup.DATA.glob(backup.RESTORE_PREFIX + "txn-*"))
        self.assertEqual(len(txns), 1)
        self.assertEqual(self.rows_in(txns[0] / "original" / "astrbot" / "data_v4.db"), [7, 8])

    def test_verify_reports_a_broken_backup(self):
        self.make_backup("bad", corrupt=True)
        with self.assertRaises(SystemExit):
            backup.cmd_verify("bad")
        self.assertTrue(any("未通过完整性检查" in line for line in self.out))

    def test_verify_passes_for_a_good_backup(self):
        self.make_backup("good")
        self.assertEqual(backup.cmd_verify("good"), 0)
        self.assertTrue(any("1 个数据库通过完整性检查" in line for line in self.out), self.out)

    def test_empty_file_is_valid_but_an_extra_file_is_rejected(self):
        folder = self.make_backup("good")
        data = folder / "data"
        (data / "empty.txt").touch()
        backup.write_manifest(folder, data)
        self.assertEqual(backup.cmd_verify("good"), 0)
        self.assertEqual(backup.cmd_restore("good", True), 0)
        self.assertEqual((backup.DATA / "empty.txt").read_bytes(), b"")
        (data / "unregistered.txt").touch()
        with self.assertRaises(SystemExit):
            backup.cmd_restore("good", True)
        self.assertFalse((backup.DATA / "unregistered.txt").exists())

    def test_legacy_is_available_for_check_only(self):
        folder = self.make_backup("old")
        (folder / "manifest.json").unlink()
        self.make_db([9]).close()
        with self.assertRaises(SystemExit):
            backup.cmd_verify("old")
        self.assertEqual(backup.cmd_verify("old", allow_legacy=True), 0)
        with self.assertRaises(SystemExit):
            backup.cmd_restore("old", True)
        self.assertEqual(self.rows_in(self.db), [9])

    def test_hardlinked_data_is_not_followed(self):
        folder = self.make_backup("good")
        sibling = self.root / "not-in-backup.txt"
        sibling.write_bytes(b"unchanged")
        os.link(sibling, folder / "data" / "unregistered.txt")
        with self.assertRaises(SystemExit):
            backup.cmd_verify("good")
        self.assertEqual(sibling.read_bytes(), b"unchanged")

    def test_partial_moves_roll_back_without_removing_unmoved_originals(self):
        self.make_backup("good")
        self.make_db([9]).close()
        (backup.DATA / "z-original.txt").write_bytes(b"old")
        before = backup.inventory(backup.DATA)
        replace = os.replace

        for phase in ("move-old", "move-new"):
            with self.subTest(phase=phase):
                def one_failure(src, dst):
                    if (phase == "move-old" and src == backup.DATA / "z-original.txt"
                            or phase == "move-new" and src.parent.name == "incoming" and src.name == "config"):
                        raise OSError("synthetic move failure")
                    return replace(src, dst)

                with mock.patch.object(backup.os, "replace", side_effect=one_failure), self.assertRaises(SystemExit):
                    backup.cmd_restore("good", True)
                self.assertEqual(backup.inventory(backup.DATA), before)
                self.assertFalse((backup.DATA / backup.MAINTENANCE_DIR / backup.RESTORE_PENDING).exists())

    def test_failed_rollback_keeps_the_original_and_blocks_reentry(self):
        self.make_backup("good")
        self.make_db([9]).close()
        replace = os.replace

        def two_failures(src, dst):
            if src.parent.name == "incoming" or (src.parent.name == "original" and dst.parent == backup.DATA):
                raise OSError("synthetic rename failure")
            return replace(src, dst)

        with mock.patch.object(backup.os, "replace", side_effect=two_failures), self.assertRaises(SystemExit):
            backup.cmd_restore("good", True)
        marker = backup.DATA / backup.MAINTENANCE_DIR / backup.RESTORE_PENDING
        self.assertTrue(marker.is_file())
        txn, = backup.DATA.glob(backup.RESTORE_PREFIX + "txn-*")
        self.assertEqual(self.rows_in(txn / "original" / "astrbot" / "data_v4.db"), [9])
        with self.assertRaises(SystemExit):
            backup.cmd_restore("good", True)


class EncryptedBackupTests(BackupCase):
    """加密备份的创建、校验、恢复；密码不对时不得碰当前数据。"""

    def test_encrypted_backup_roundtrip(self):
        con = self.make_db([1, 2])
        con.close()
        self.assertEqual(backup.cmd_create(0, "pw-123"), 0, self.out)
        items = backup.list_backups()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].suffix, ".vlbak")
        name = items[0].name
        self.assertEqual(backup.cmd_verify(name, "pw-123"), 0, self.out)
        for suffix in ("", "-wal", "-shm"):
            (Path(str(self.db) + suffix)).unlink(missing_ok=True)
        con = self.make_db([9])
        con.close()
        (backup.DATA / "important.txt").write_text("old", encoding="utf-8")
        self.assertEqual(backup.cmd_restore(name, True, "pw-123"), 0, self.out)
        self.assertEqual(self.rows_in(backup.DATA / "astrbot" / "data_v4.db"), [1, 2])
        self.assertFalse((backup.DATA / "important.txt").exists())

    def test_wrong_password_does_not_touch_current_data(self):
        con = self.make_db([1])
        con.close()
        self.assertEqual(backup.cmd_create(0, "pw-123"), 0, self.out)
        name = backup.list_backups()[0].name
        for suffix in ("", "-wal", "-shm"):
            (Path(str(self.db) + suffix)).unlink(missing_ok=True)
        con = self.make_db([9])
        con.close()
        with self.assertRaises(SystemExit):
            backup.cmd_restore(name, True, "wrong")
        self.assertEqual(self.rows_in(self.db), [9])

    def test_tampered_authentication_tag_is_rejected_without_extraction(self):
        self.make_db([1]).close()
        self.assertEqual(backup.cmd_create(0, "synthetic-pw"), 0, self.out)
        archive, = backup.list_backups()
        with archive.open("rb+") as stream:
            stream.seek(-1, os.SEEK_END)
            byte = stream.read(1)
            stream.seek(-1, os.SEEK_END)
            stream.write(bytes([byte[0] ^ 1]))
        with self.assertRaises(SystemExit):
            backup.cmd_restore(archive.name, True, "synthetic-pw")
        self.assertEqual(list(backup.BACKUPS.iterdir()), [archive])
        self.assertEqual(self.rows_in(self.db), [1])


if __name__ == "__main__":
    unittest.main()
