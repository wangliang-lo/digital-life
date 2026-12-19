#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated end-to-end HTTP tests for biomimetic_inspector_ui.py."""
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

_TOOLS_DIR = Path(__file__).resolve().parents[1] / "chat_bridge" / "tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import biomimetic_inspector_ui as inspector  # noqa: E402


def _http_req(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str, str]:
    headers: Dict[str, str] = {}
    data: Optional[bytes] = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            ctype = resp.headers.get("Content-Type", "")
            body = resp.read().decode("utf-8")
            return int(resp.status), body, ctype
    except urllib.error.HTTPError as exc:
        ctype = exc.headers.get("Content-Type", "")
        body = exc.read().decode("utf-8", errors="ignore")
        return int(exc.code), body, ctype


class InspectorUITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="inspector_test_")
        self.data_dir = Path(self._tmp.name)
        self.server, self.state = inspector.create_server(
            host="127.0.0.1",
            port=0,
            data_dir=self.data_dir,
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

    def test_index_html_zero_cdn_and_zero_privacy(self) -> None:
        code, html, ctype = _http_req(f"{self.base}/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("</html>", html)
        # Verify zero external http/https references in HTML
        self.assertIsNone(re.search(r"ht" + r"tps?://", html, re.I))
        # Verify zero forbidden privacy/path tokens using concatenated regex
        forbidden = (
            "wechat" + "_bridge"
            + "|" + "C:\\\\" + "aihuman"
            + "|" + "C:\\\\" + "Users" + "\\\\" + "Lenovo"
        )
        self.assertIsNone(re.search(forbidden, html, re.I))
        src_txt = (_TOOLS_DIR / "biomimetic_inspector_ui.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(forbidden, src_txt, re.I))

    def test_health_endpoint(self) -> None:
        code, raw, ctype = _http_req(f"{self.base}/api/health")
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        body = json.loads(raw)
        self.assertTrue(body["ok"])
        self.assertTrue(body["isolated_sandbox"])
        self.assertIn(body["engine_mode"], ("repo", "standalone_fallback"))
        self.assertEqual(len(body["static_prefix_hash"]), 16)

    def test_grounding_mixed_bilingual_and_owner_confirm(self) -> None:
        # Outside-only mixed bilingual entities must be blocked
        code, raw, _ = _http_req(
            f"{self.base}/api/demo/grounding",
            method="POST",
            payload={
                "candidate": "Rust K8s 冰美式",
                "own_text": "转发一篇文章给你看看，我没改项目。",
                "outside_text": "Blog: Rewrite in Rust on K8s and drink 冰美式.",
            },
        )
        self.assertEqual(code, 200)
        blocked = json.loads(raw)
        self.assertFalse(blocked["is_grounded"])
        self.assertEqual(blocked["decision"], "BLOCK")

        # Owner explicitly confirms -> allowed
        code, raw, _ = _http_req(
            f"{self.base}/api/demo/grounding",
            method="POST",
            payload={
                "candidate": "Rust K8s 冰美式",
                "own_text": "我确实亲口决定用 Rust 和 K8s，而且我现在就喝冰美式。",
                "outside_text": "Blog: Rewrite in Rust on K8s and drink 冰美式.",
            },
        )
        self.assertEqual(code, 200)
        allowed = json.loads(raw)
        self.assertTrue(allowed["is_grounded"])
        self.assertEqual(allowed["decision"], "ALLOW")

    def test_lint_fail_and_pass(self) -> None:
        code, raw, _ = _http_req(
            f"{self.base}/api/demo/lint",
            method="POST",
            payload={
                "reply": "作为一个AI语言模型，下面为你整理了：\n1. 第一点\n2. 第二点\n希望这对你有所帮助！",
            },
        )
        self.assertEqual(code, 200)
        fail_res = json.loads(raw)
        self.assertEqual(fail_res["verdict"], "FAIL")
        self.assertGreaterEqual(len(fail_res["hits"]), 1)

        code, raw, _ = _http_req(
            f"{self.base}/api/demo/lint",
            method="POST",
            payload={"reply": "行，那我记着啦。|||晚上早点睡。"},
        )
        self.assertEqual(code, 200)
        pass_res = json.loads(raw)
        self.assertEqual(pass_res["verdict"], "PASS")
        self.assertEqual(pass_res["metrics"]["bubble_count"], 2)

    def test_turn_bitemporal_and_deferred_redact_keeps_prefix_hash(self) -> None:
        code, raw1, _ = _http_req(
            f"{self.base}/api/demo/turn",
            method="POST",
            payload={
                "user_text": "我早上爱喝冰美式。",
                "assistant_reply": "记着啦，冰美式。",
                "fact_subject": "用户",
                "fact_predicate": "早上饮品",
                "fact_value": "冰美式",
            },
        )
        self.assertEqual(code, 200)
        t1 = json.loads(raw1)
        h1 = t1["static_prefix_sha256"]
        self.assertEqual(len(t1["facts"]), 1)
        self.assertEqual(t1["facts"][0]["status"], "active")

        code, raw2, _ = _http_req(
            f"{self.base}/api/demo/turn",
            method="POST",
            payload={
                "user_text": "胃反酸，戒了冰美式改喝热大麦茶。",
                "assistant_reply": "嗯，那改喝热大麦茶。",
                "fact_subject": "用户",
                "fact_predicate": "早上饮品",
                "fact_value": "热大麦茶",
            },
        )
        self.assertEqual(code, 200)
        t2 = json.loads(raw2)
        self.assertEqual(t2["static_prefix_sha256"], h1)
        self.assertEqual(len(t2["facts"]), 2)
        statuses = [f["status"] for f in t2["facts"]]
        self.assertIn("superseded", statuses)
        self.assertIn("active", statuses)
        self.assertIn("热大麦茶", t2["dynamic_memory_tail"])

        # Enqueue deferred redact for "大麦茶" -> prefix hash unchanged, hidden in dynamic tail
        code, raw3, _ = _http_req(
            f"{self.base}/api/demo/enqueue-redact",
            method="POST",
            payload={"keyword": "大麦茶", "reason": "test_forget"},
        )
        self.assertEqual(code, 200)
        t3 = json.loads(raw3)
        self.assertEqual(t3["static_prefix_sha256"], h1)
        self.assertNotIn("大麦茶", t3["dynamic_memory_tail"])
        self.assertGreaterEqual(t3["hidden_count"], 1)
        self.assertEqual(len(t3["redact_queue"]), 1)


if __name__ == "__main__":
    unittest.main()
