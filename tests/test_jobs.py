# -*- coding: utf-8 -*-
"""控制台任务登记表的单元测试。"""
import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("vl_jobs_under_test", ROOT / "src" / "console" / "jobs.py")
jobs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jobs)


class JobRegistryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "jobs.json"
        self.registry = jobs.JobRegistry(self.path)

    def test_create_update_list_and_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.json"
            reg = jobs.JobRegistry(path)
            job_id = reg.create("删除记忆", "id=1")
            reg.update(job_id, status="done", progress=100, detail="ok")
            items = reg.list()
            self.assertEqual(items[0]["id"], job_id)
            self.assertEqual(items[0]["status"], "done")
            again = jobs.JobRegistry(path)
            self.assertEqual(again.list()[0]["progress"], 100)

    def test_no_side_effect_when_registration_cannot_be_persisted(self):
        with patch.object(jobs.os, "replace", side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(jobs.JobStoreError), self.registry.track("资料入库"):
                self.fail("Operation started without a durable job")
        self.assertEqual(self.registry.list(), [])
        self.assertFalse(self.path.exists())

    def test_failed_terminal_write_is_reported_and_recovered_on_restart(self):
        ident = self.registry.create("资料入库")
        with patch.object(jobs.os, "replace", side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(jobs.JobStoreError):
                self.registry.update(ident, status="submitted", progress=100)
        self.assertEqual(self.registry.list()[0]["status"], "interrupted")
        fresh = jobs.JobRegistry(self.path)
        self.assertEqual(fresh.list()[0]["status"], "running")
        fresh.recover()
        self.assertEqual(jobs.JobRegistry(self.path).list()[0]["status"], "interrupted")

    def test_track_records_failure_or_cancellation_without_leaving_running(self):
        with self.assertRaises(ValueError), self.registry.track("上传失败"):
            raise ValueError("synthetic upstream error")
        with self.assertRaises(asyncio.CancelledError), self.registry.track("上传取消"):
            raise asyncio.CancelledError
        self.assertEqual({j["status"] for j in self.registry.list()}, {"failed", "cancelled"})


if __name__ == "__main__":
    unittest.main()
