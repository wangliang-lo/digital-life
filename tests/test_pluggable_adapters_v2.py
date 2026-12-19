#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated pure-stdlib unit tests for pluggable adapters v2."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path

DELIVERABLES_DIR = Path(__file__).resolve().parents[1] / "packages" / "biomimetic_memory" / "biomimetic_memory"
if str(DELIVERABLES_DIR) not in sys.path:
    sys.path.insert(0, str(DELIVERABLES_DIR))

from adapters.asgi_middleware import BiomimeticASGIMiddleware
from adapters.openai_client_wrapper import BiomimeticOpenAIWrapper
from adapters.universal_bot_plugin import BiomimeticBotPlugin, demo_chat_once


def _seed_facts_db(data_dir: Path, subject: str, facts: list[tuple[str, str]]) -> None:
    db_path = data_dir / "bitemporal_facts.db"
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                predicate TEXT NOT NULL,
                value TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                ingested_at TEXT NOT NULL,
                superseded_by INTEGER,
                source_quote TEXT DEFAULT '',
                confidence REAL DEFAULT 1.0
            )
            """
        )
        for idx, (pred, val) in enumerate(facts):
            con.execute(
                "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at) "
                "VALUES (?, ?, ?, ?, NULL, ?)",
                (subject, pred, val, f"2026-12-{10 + idx:02d}", f"2026-12-{10 + idx:02d}T10:00:00+09:00"),
            )
        con.commit()
    finally:
        con.close()


class _MockOpenAIClient:
    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self.calls: list[dict] = []
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        text = self._replies.pop(0) if self._replies else "ok"
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=text))]
        )


class TestPluggableAdaptersV2(unittest.TestCase):
    def test_openai_wrapper_kv_prefix_budget_grounding_and_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            # Seed long facts to verify <=450 dynamic tail truncation.
            long_facts = [(f"偏好{i}", "喜欢喝热大麦茶而且晚上不喝咖啡" * 3) for i in range(12)]
            _seed_facts_db(data_dir, "Alice", long_facts)

            mock_client = _MockOpenAIClient(["收到，晚上不喝咖啡。", "Go"])
            wrapper = BiomimeticOpenAIWrapper(mock_client, data_dir=data_dir, max_budget_chars=450)

            wrapper.chat.completions.create(
                model="mock-llm",
                messages=[
                    {"role": "system", "content": "你是简洁的助手。"},
                    {"role": "user", "content": "今天喝点什么？"},
                ],
                biomimetic_user="u1",
                biomimetic_speaker="Alice",
            )
            tel1 = dict(wrapper.last_telemetry)
            prefix1 = mock_client.calls[0]["messages"][0]["content"]
            self.assertLessEqual(tel1["dynamic_tail_chars"], 450)
            self.assertTrue(tel1["is_grounded"])
            self.assertIn("static_prefix_sha256", tel1)
            self.assertIn("lint_result", tel1)
            self.assertIn("elapsed_ms", tel1)

            # Second turn with English short-entity outside contamination.
            wrapper.chat.completions.create(
                model="mock-llm",
                messages=[
                    {"role": "system", "content": "你是简洁的助手。"},
                    {"role": "user", "content": "What should I learn next?"},
                ],
                biomimetic_user="u1",
                biomimetic_speaker="Alice",
                outside_text="Forwarded article mentions Go language adoption.",
            )
            tel2 = dict(wrapper.last_telemetry)
            prefix2 = mock_client.calls[1]["messages"][0]["content"]

            self.assertEqual(prefix1, prefix2)
            self.assertEqual(tel1["static_prefix_sha256"], tel2["static_prefix_sha256"])
            self.assertLessEqual(tel2["dynamic_tail_chars"], 450)
            self.assertFalse(tel2["is_grounded"])
            self.assertEqual(tel2["grounding_reason"], "short_entity_outside_only")

    def test_universal_bot_plugin_full_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            _seed_facts_db(
                data_dir,
                "Bob",
                [("饮料", "只喝热美式"), ("宠物", "养了一只橘猫")],
            )
            plugin = BiomimeticBotPlugin(data_dir, system_persona="自然口语回复。")

            pre1 = plugin.on_incoming("u2", "Bob", "早上喝什么饮料？")
            self.assertFalse(pre1["should_skip"])
            self.assertIn("热美式", pre1["dynamic_tail"])
            pre_pet = plugin.on_incoming("u2", "Bob", "你的宠物橘猫怎么样？")
            self.assertIn("橘猫", pre_pet["dynamic_tail"])

            post_ok = plugin.on_outgoing("u2", "Bob", "早上好", "早啊，今天喝热美式吗？")
            self.assertTrue(post_ok["is_grounded"])
            self.assertEqual(post_ok["recommended_action"], "allow")

            post_ai = plugin.on_outgoing("u2", "Bob", "你好", "作为一个AI，有什么我可以帮您的？")
            self.assertTrue(post_ai["ai_smell_alert"])
            self.assertEqual(post_ai["recommended_action"], "rewrite_ai_smell")

            forget = plugin.on_forget_command("别再提 热美式", apply=False)
            self.assertEqual(forget["keywords"], ["热美式"])
            self.assertFalse(forget["apply"])
            self.assertIsNone(forget["flushed"])
            self.assertTrue((data_dir / "redact_queue.jsonl").exists())

            pre2 = plugin.on_incoming("u2", "Bob", "下午喝什么饮料？")
            self.assertNotIn("热美式", pre2["dynamic_tail"])
            pre3 = plugin.on_incoming("u2", "Bob", "你的宠物橘猫还好吗？")
            self.assertIn("橘猫", pre3["dynamic_tail"])

            cron_res = plugin.on_nightly_cron()
            self.assertIn("ok", cron_res)

            demo = demo_chat_once(data_dir, "u2", "Bob", "晚上好")
            self.assertFalse(demo["skipped"])
            self.assertTrue(demo["reply"])

    def test_asgi_middleware_injection_headers_and_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            _seed_facts_db(data_dir, "Carol", [("城市", "住在京都")])
            captured: dict[str, object] = {}

            async def dummy_app(scope, receive, send):
                chunks = []
                while True:
                    msg = await receive()
                    if msg.get("body"):
                        chunks.append(msg["body"])
                    if not msg.get("more_body", False):
                        break
                captured["path"] = scope["path"]
                captured["method"] = scope["method"]
                captured["body"] = b"".join(chunks)
                await send({
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"application/json")],
                })
                await send({"type": "http.response.body", "body": b'{"ok":true}'})

            middleware = BiomimeticASGIMiddleware(dummy_app, data_dir=data_dir)

            async def run_case(method: str, path: str, body: bytes, headers: list[tuple[bytes, bytes]]):
                sent: list[dict] = []
                sent_flag = False

                async def receive():
                    nonlocal sent_flag
                    if not sent_flag:
                        sent_flag = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return {"type": "http.disconnect"}

                async def send(event):
                    sent.append(event)

                scope = {
                    "type": "http",
                    "method": method,
                    "path": path,
                    "headers": headers,
                }
                await middleware(scope, receive, send)
                return sent

            # 1. Target POST route gets memory injection + response headers.
            req_bytes = json.dumps(
                {"model": "demo", "messages": [{"role": "user", "content": "我在哪座城市？"}]},
                ensure_ascii=False,
            ).encode("utf-8")
            events = asyncio.run(
                run_case(
                    "POST",
                    "/v1/chat/completions",
                    req_bytes,
                    [
                        (b"content-type", b"application/json"),
                        (b"x-biomimetic-user", b"u3"),
                        (b"x-biomimetic-speaker", b"Carol"),
                    ],
                )
            )
            injected = json.loads(bytes(captured["body"]).decode("utf-8"))
            self.assertEqual(injected["messages"][0]["role"], "system")
            self.assertTrue(any("京都" in m.get("content", "") for m in injected["messages"] if m["role"] == "system"))
            resp_headers = {k.lower(): v for k, v in events[0]["headers"]}
            self.assertIn(b"x-biomimetic-tail-chars", resp_headers)
            self.assertGreater(int(resp_headers[b"x-biomimetic-tail-chars"]), 0)
            self.assertIn(b"x-biomimetic-latency-ms", resp_headers)

            # 2. Non-target route passes through untouched without injected headers.
            events_get = asyncio.run(run_case("GET", "/health", b"", []))
            self.assertEqual(captured["path"], "/health")
            self.assertEqual(captured["body"], b"")
            get_headers = {k.lower(): v for k, v in events_get[0]["headers"]}
            self.assertNotIn(b"x-biomimetic-tail-chars", get_headers)
            self.assertNotIn(b"x-biomimetic-latency-ms", get_headers)

    def test_no_privacy_leaks_or_third_party_imports(self) -> None:
        banned_tokens = [
            "C:\\" + "aihuman",
            "sk-" + "proj-",
            "wang" + "liang-lo",
            "xiao" + "yu.db",
        ]
        target_files = [
            DELIVERABLES_DIR / "adapters" / "openai_client_wrapper.py",
            DELIVERABLES_DIR / "adapters" / "universal_bot_plugin.py",
            DELIVERABLES_DIR / "adapters" / "asgi_middleware.py",
            DELIVERABLES_DIR / "adapters" / "INTEGRATION_RECIPES.md",
        ]
        for fpath in target_files:
            self.assertTrue(fpath.exists(), f"missing {fpath}")
            content = fpath.read_text(encoding="utf-8")
            for token in banned_tokens:
                self.assertNotIn(token, content, f"banned token found in {fpath.name}")
            if fpath.suffix == ".py":
                self.assertNotIn("import openai", content)
                self.assertNotIn("from openai", content)
                self.assertNotIn("import fastapi", content)
                self.assertNotIn("from fastapi", content)


if __name__ == "__main__":
    unittest.main()
