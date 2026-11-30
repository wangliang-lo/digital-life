# -*- coding: utf-8 -*-
"""HTTP contract smoke tests for the documented public endpoints."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "chat_bridge"
if not BRIDGE.exists():
    BRIDGE = ROOT / "wechat_bridge"
sys.path.insert(0, str(BRIDGE))

import dl_api  # noqa: E402


class ApiContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="digital-life-api-contract-")
        handler = dl_api._make_handler(
            executor=object(),
            enricher=object(),
            media_dir=Path(cls.temp_dir.name) / "media",
        )
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://{cls.server.server_address[0]}:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.temp_dir.cleanup()

    def test_health_response_matches_documented_contract(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/health", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("application/json", response.headers["Content-Type"])
            payload = json.loads(response.read())
        self.assertEqual(payload, {"ok": True, "service": "digital-life"})

    def test_chat_rejects_missing_message_without_running_life(self) -> None:
        request = urllib.request.Request(
            f"{self.base_url}/chat",
            data=json.dumps({"message": ""}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)
        payload = json.loads(raised.exception.read())
        self.assertEqual(payload, {"ok": False, "error": "message 不能为空"})


if __name__ == "__main__":
    unittest.main()
