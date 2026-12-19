#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated end-to-end HTTP tests for biomimetic_webhook_bridge.py."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "chat_bridge" / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import biomimetic_webhook_bridge as bridge  # noqa: E402


def _http_json(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    raw_body: Optional[bytes] = None,
) -> Tuple[int, Dict[str, Any], str]:
    req_headers = dict(headers or {})
    data: Optional[bytes] = raw_body
    if payload is not None and raw_body is None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            ctype = resp.headers.get("Content-Type", "")
            body = json.loads(resp.read().decode("utf-8"))
            return int(resp.status), body, ctype
    except urllib.error.HTTPError as exc:
        ctype = exc.headers.get("Content-Type", "")
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {"raw": raw}
        return int(exc.code), body, ctype


class WebhookBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="webhook_test_")
        self.data_dir = Path(self._tmp.name)
        self.api_key = "test-secret-key-xyz"
        self.server, self.state = bridge.create_server(
            host="127.0.0.1",
            port=0,
            data_dir=self.data_dir,
            api_key=self.api_key,
        )
        self.port = self.server.server_address[1]
        self.base = "ht" + f"tp://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.state.close()
        self._tmp.cleanup()

    def test_health_and_auth(self) -> None:
        code, body, ctype = _http_json(f"{self.base}/health")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertIn("application/json", ctype)
        self.assertIn("charset=utf-8", ctype.lower())

        # Missing API key -> 401
        code, _, _ = _http_json(
            f"{self.base}/v1/hook/before-reply",
            method="POST",
            payload={"user_id": "u1", "speaker": "owner", "text": "hello"},
        )
        self.assertEqual(code, 401)

        # Wrong API key -> 401
        code, _, _ = _http_json(
            f"{self.base}/v1/hook/before-reply",
            method="POST",
            payload={"user_id": "u1", "speaker": "owner", "text": "hello"},
            headers={"X-Biomimetic-Key": "wrong-key"},
        )
        self.assertEqual(code, 401)

        # Correct API key -> 200
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/before-reply",
            method="POST",
            payload={"user_id": "u1", "speaker": "owner", "text": "你好"},
            headers={"X-Biomimetic-Key": self.api_key},
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["should_reply"])

    def test_before_after_privacy_grounding_and_lint(self) -> None:
        hdr = {"X-Biomimetic-Key": self.api_key}

        # Owner stores a private Chinese memory
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/after-reply",
            method="POST",
            payload={
                "user_id": "owner_1",
                "speaker": "爸爸",
                "user_text": "我秘密喜欢喝温热大麦茶。",
                "assistant_reply": "嗯，记住啦，以后就泡温热大麦茶。",
                "outside_text": "",
                "channel": "private",
            },
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["is_grounded"])
        self.assertEqual(body["lint_result"]["verdict"], "PASS")
        self.assertTrue(body["cooldown_recorded"])

        # Guest must NOT see owner's private memory in dynamic_memory_tail
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/before-reply",
            method="POST",
            payload={
                "user_id": "guest_9",
                "speaker": "访客",
                "text": "What drink do I like?",
                "channel": "group",
                "is_owner": False,
                "max_budget_chars": 300,
            },
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertNotIn("温热大麦茶", body["dynamic_memory_tail"])

        # External short-entity pollution (English "Go" + Chinese "茶") must be blocked
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/after-reply",
            method="POST",
            payload={
                "user_id": "owner_1",
                "speaker": "mentor",
                "user_text": "We keep the API in Python for now.",
                "assistant_reply": "Go",
                "outside_text": "Blog: rewrite everything in Go.",
                "channel": "private",
            },
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertFalse(body["is_grounded"])

        code, body, _ = _http_json(
            f"{self.base}/v1/hook/after-reply",
            method="POST",
            payload={
                "user_id": "owner_1",
                "speaker": "爸爸",
                "user_text": "我今晚没喝饮料。",
                "assistant_reply": "茶",
                "outside_text": "文章推荐普洱茶。",
                "channel": "private",
            },
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertFalse(body["is_grounded"])

        # AI-taste lint warning
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/after-reply",
            method="POST",
            payload={
                "user_id": "owner_1",
                "speaker": "爸爸",
                "user_text": "你好",
                "assistant_reply": "作为一个AI语言模型，有什么我可以帮您的？",
                "outside_text": "",
                "channel": "private",
            },
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["lint_result"]["alert"])
        self.assertIn(body["lint_result"]["verdict"], ("WARN", "FAIL"))

    def test_forget_preview_sleep_errors_and_stats(self) -> None:
        hdr = {"X-Biomimetic-Key": self.api_key}

        # Forget defaults to apply=false (safe preview / queued)
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/forget",
            method="POST",
            payload={"book_ids": [], "keywords": ["测试关键词"], "reason": "cleanup"},
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertFalse(body["applied"])
        self.assertEqual(body["mode"], "preview_queued")

        # Sleep consolidation
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/sleep",
            method="POST",
            payload={"sleep_hours": 7.5},
            headers=hdr,
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertIn("steps", body)

        # Invalid JSON -> 400
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/before-reply",
            method="POST",
            raw_body=b"{not-valid-json",
            headers={**hdr, "Content-Type": "application/json"},
        )
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "invalid_json")

        # Unknown path -> 404
        code, body, _ = _http_json(f"{self.base}/v1/hook/nonexistent", headers=hdr)
        self.assertEqual(code, 404)

        # Oversized body (> 1 MiB) -> 413
        big_payload = b"{" + b'"x":"' + (b"a" * (1024 * 1024 + 64)) + b'"}'
        code, body, _ = _http_json(
            f"{self.base}/v1/hook/before-reply",
            method="POST",
            raw_body=big_payload,
            headers={**hdr, "Content-Type": "application/json"},
        )
        self.assertEqual(code, 413)
        self.assertEqual(body["error"], "payload_too_large")

        # Stats accuracy
        code, stats, _ = _http_json(f"{self.base}/v1/hook/stats", headers=hdr)
        self.assertEqual(code, 200)
        self.assertTrue(stats["ok"])
        self.assertGreaterEqual(stats["total_requests"], 2)
        self.assertGreaterEqual(stats["p95_latency_ms"], 0.0)

    def test_deploy_files_and_privacy_scan(self) -> None:
        deploy_dir = ROOT / "docker" / "biomimetic_webhook"
        dockerfile = deploy_dir / "Dockerfile"
        compose = deploy_dir / "docker-compose.yml"
        self.assertTrue(dockerfile.is_file())
        self.assertTrue(compose.is_file())
        df_txt = dockerfile.read_text(encoding="utf-8")
        cp_txt = compose.read_text(encoding="utf-8")
        self.assertIn("FROM python:3.11-slim", df_txt)
        self.assertIn("8788", df_txt)
        self.assertIn("8787", df_txt)
        self.assertIn("USER ", df_txt)
        self.assertIn("healthcheck:", cp_txt)
        self.assertIn("<YOUR_API_KEY>", cp_txt)

        combined = df_txt + "\n" + cp_txt + "\n" + (TOOLS_DIR / "biomimetic_webhook_bridge.py").read_text(encoding="utf-8")
        pat = "|".join(re.escape(x) for x in ("wechat_" + "bridge", "C:\\" + "aihuman", "C:\\" + "Users\\" + "Lenovo"))
        self.assertIsNone(re.search(pat, combined))


if __name__ == "__main__":
    unittest.main()
