"""HTTP and console tests for the versioned Office boundary, with synthetic files only."""
import json
import sys
import threading
from pathlib import Path
from unittest.mock import patch

import httpx
from test_console_security import TOKEN, ConsoleCase, _load, server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "dsh"))
bridge = _load("vl_office_bridge_under_test", "src/dsh/bridge.py")
READ_TOKEN, WRITE_TOKEN = "r" * 43, "w" * 43


class LocalOffice:
    def __init__(self, root, settings, marker):
        self.httpd = bridge.OfficeServer(("127.0.0.1", 0), bridge.make_handler(root, settings, marker))
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class OfficeBridgeTests(ConsoleCase):
    def setUp(self):
        super().setUp()
        self.root = self.data / "office"
        self.out = self.root / "_virtual_lover_out"
        self.out.mkdir(parents=True)
        self.settings = self.data / "config/office/settings.json"
        self.settings.parent.mkdir()
        self.marker = self.data / ".vl-restore-in-progress"
        self.csv = self.root / "ledger.csv"
        self.original = b"item,value\nA,2\nB,3\n"
        self.csv.write_bytes(self.original)
        self.save_settings()
        self.bridge = self.register_stub("office", LocalOffice(self.root, self.settings, self.marker))
        self.enterContext(patch.object(server, "OFFICE_URL", self.bridge.base))

    def save_settings(self, *, qq_enabled=False):
        doc = {"protocol": bridge.PROTOCOL, "read_token": READ_TOKEN, "write_token": WRITE_TOKEN, "qq_enabled": qq_enabled}
        self.settings.write_text(json.dumps(doc), encoding="utf-8")

    def direct(self, op, token, payload=None, *, protocol=bridge.PROTOCOL):
        return httpx.request("GET" if payload is None else "POST", self.bridge.base + "/v1/" + op,
                             json=payload, headers={"X-VL-Office-Token": token, "X-VL-Office-Protocol": protocol},
                             trust_env=False, follow_redirects=False, timeout=5)

    def scope(self, **changes):
        return self.client.put("/api/console/dsh/config", json={"current_token": TOKEN, **changes})

    def office(self, op, **payload):
        return self.client.post("/api/console/dsh/office", json={"op": op, **payload})

    def test_protocol_default_deny_and_restore_marker(self):
        self.assertEqual(self.direct("health", "").status_code, 403)
        self.assertEqual(self.direct("health", WRITE_TOKEN, protocol="old").status_code, 403)
        self.assertEqual(self.direct("health", WRITE_TOKEN).json(), {"ok": True, "protocol": bridge.PROTOCOL})
        self.assertEqual(self.direct("read", READ_TOKEN, {"path": self.csv.name}).status_code, 403)
        self.marker.touch()
        self.assertEqual(self.direct("health", WRITE_TOKEN).status_code, 503)
        self.assertEqual(self.direct("read", WRITE_TOKEN, {"path": self.csv.name}).status_code, 503)

    def test_console_can_read_but_saving_a_copy_requires_current_token(self):
        r = self.office("calc", path=self.csv.name, column="value")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["result"]["value"], "5")
        self.assertEqual(self.office("export", path=self.csv.name).status_code, 403)
        self.assertEqual(list(self.out.iterdir()), [])
        r = self.office("export", path=self.csv.name, current_token=TOKEN)
        self.assertEqual(r.status_code, 200, r.text)
        path = self.root / r.json()["data"]["result"]["path"]
        self.assertEqual(path.parent, self.out)
        self.assertTrue(path.is_file())
        self.assertEqual(self.csv.read_bytes(), self.original)

    def test_qq_revocation_is_checked_on_every_read_and_qq_cannot_save(self):
        self.save_settings(qq_enabled=True)
        self.assertEqual(self.direct("read", READ_TOKEN, {"path": self.csv.name}).status_code, 200)
        for op in bridge.WRITE:
            self.assertEqual(self.direct(op, READ_TOKEN, {"path": self.csv.name}).status_code, 403)
        result = self.scope(qq_enabled=False)
        self.assertEqual(result.status_code, 200, result.text)
        cfg = json.loads(self.settings.read_bytes())
        self.assertFalse(cfg["qq_enabled"])
        self.assertNotEqual(cfg["read_token"], READ_TOKEN)
        self.assertEqual(self.direct("read", READ_TOKEN, {"path": self.csv.name}).status_code, 403)
        self.assertEqual(self.direct("read", cfg["read_token"], {"path": self.csv.name}).status_code, 403)
        self.assertEqual(self.office("read", path=self.csv.name).status_code, 200)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_qq_grant_stays_disabled_after_upstream_refusal(self):
        path = "/api/v1/plugins/vl_dsh/enabled"
        stub = self.use_stub_upstream("astrbot", replies={("PATCH", path): [(500, {"status": "error"})]})
        r = self.scope(qq_enabled=True)
        self.assertEqual(r.status_code, 502, r.text)
        cfg = json.loads(self.settings.read_bytes())
        self.assertFalse(cfg["qq_enabled"])
        self.assertNotIn(cfg["read_token"], r.text)
        self.assertIn(("PUT", "/api/v1/plugins/vl_dsh/config", {"office_read_token": cfg["read_token"]}), stub.payloads)
        self.assertEqual(self.direct("read", cfg["read_token"], {"path": self.csv.name}).status_code, 403)

    def test_qq_grant_uses_only_the_read_token_and_hides_it_from_browser(self):
        stub = self.use_stub_upstream("astrbot")
        r = self.scope(qq_enabled=True)
        self.assertEqual(r.status_code, 200, r.text)
        cfg = json.loads(self.settings.read_bytes())
        self.assertTrue(cfg["qq_enabled"])
        self.assertNotIn(cfg["read_token"], r.text)
        self.assertNotIn(WRITE_TOKEN, str(stub.payloads))
        self.assertEqual(self.direct("read", cfg["read_token"], {"path": self.csv.name}).status_code, 200)

    def test_retired_apis_do_not_reach_bridge(self):
        count = len(self.entire_http_log)
        for path in ("/api/console/voice/status", "/api/console/dsh/chat", "/api/console/dsh/files/read"):
            r = self.client.post(path, json={"text": "synthetic", "current_token": TOKEN})
            self.assertIn(r.status_code, (404, 405))
        self.assertEqual(len(self.entire_http_log), count)
