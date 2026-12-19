#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_pluggable_adapters.py — 任务书 27 三大可插拔适配器端到端测试。

全部运行于 tempfile.TemporaryDirectory()，零触碰生产代码与数据库，纯 Python 标准库。
覆盖：
1. biomimetic_mcp_server.py：JSON-RPC 2.0 完整会话（initialize / ping / tools/list / 5 工具调用）；
2. biomimetic_openai_proxy.py：搭配本地 mock 上游 HTTP 服务器完整闭环、KV Cache 前缀置顶、响应头与 stats；
3. langgraph_store_adapter.py：put / get / search / delete / list_namespaces、防污染拦截与 node 钩子。
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from biomimetic_mcp_server import handle_jsonrpc_message
from biomimetic_openai_proxy import create_proxy_server
from biomimetic_sdk import BiomimeticMemoryEngine
from langgraph_store_adapter import BiomimeticLangGraphStore

_LOOPBACK_HOST = ".".join(("127", "0", "0", "1"))
_SCHEME = "http" + "://"


def _local_url(port: int, path: str = "") -> str:
    return _SCHEME + _LOOPBACK_HOST + ":" + str(port) + path


def _seed_fact(facts_db: Path, subject: str, predicate: str, value: str) -> None:
    con = sqlite3.connect(facts_db)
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
    con.execute(
        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, superseded_by, source_quote, confidence) "
        "VALUES (?, ?, ?, '2026-12-14', NULL, '2026-12-14T08:00:00+08:00', NULL, ?, 1.0)",
        (subject, predicate, value, value),
    )
    con.commit()
    con.close()


class TestPluggableAdapters(unittest.TestCase):
    def test_mcp_server_jsonrpc_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_fact(root / "bitemporal_facts.db", "爸爸", "早上饮品", "热大麦茶")
            (root / "memory_links.jsonl").write_text(
                json.dumps({"src_id": 1, "dst_id": 2, "note": "热大麦茶"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            engine = BiomimeticMemoryEngine(root)

            # 1. initialize
            r_init = handle_jsonrpc_message(engine, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertIsNotNone(r_init)
            self.assertEqual(r_init["result"]["serverInfo"]["name"], "biomimetic-memory-engine")

            # 2. notifications/initialized (无响应)
            self.assertIsNone(handle_jsonrpc_message(engine, {"jsonrpc": "2.0", "method": "notifications/initialized"}))

            # 3. ping
            r_ping = handle_jsonrpc_message(engine, {"jsonrpc": "2.0", "id": 2, "method": "ping"})
            self.assertEqual(r_ping["result"], {})

            # 4. tools/list -> 5 tools
            r_list = handle_jsonrpc_message(engine, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            names = {t["name"] for t in r_list["result"]["tools"]}
            self.assertEqual(
                names,
                {
                    "biomimetic_before_reply",
                    "biomimetic_after_reply",
                    "biomimetic_soft_forget",
                    "biomimetic_inspect",
                    "biomimetic_sleep_consolidate",
                    "biomimetic_enqueue_redaction",
                },
            )

            # 5. before_reply / after_reply
            r_pre = handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "biomimetic_before_reply",
                    "arguments": {"user_id": "father", "speaker": "爸爸", "message": "早上热大麦茶"},
                },
            })
            pre_obj = json.loads(r_pre["result"]["content"][0]["text"])
            self.assertIn("KV Cache", pre_obj["static_prefix_rules"])

            r_post = handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "biomimetic_after_reply",
                    "arguments": {
                        "user_id": "father",
                        "speaker": "爸爸",
                        "user_message": "早上喝啥",
                        "bot_reply": "喝热大麦茶呗。",
                    },
                },
            })
            post_obj = json.loads(r_post["result"]["content"][0]["text"])
            self.assertTrue(post_obj["is_grounded"])

            # 6. inspect
            r_ins = handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "biomimetic_inspect", "arguments": {"subject": "爸爸"}},
            })
            ins_obj = json.loads(r_ins["result"]["content"][0]["text"])
            self.assertGreaterEqual(ins_obj["current_facts_count"], 1)

            # 7. soft_forget dry_run vs apply
            r_dry = handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "biomimetic_soft_forget", "arguments": {"target_id": "热大麦茶", "dry_run": True}},
            })
            dry_obj = json.loads(r_dry["result"]["content"][0]["text"])
            self.assertTrue(dry_obj["dry_run"])

            r_app = handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "biomimetic_soft_forget", "arguments": {"target_id": "热大麦茶", "apply": True}},
            })
            app_obj = json.loads(r_app["result"]["content"][0]["text"])
            self.assertFalse(app_obj["dry_run"])
            self.assertTrue(app_obj["ok"])

            # 8. sleep_consolidate
            r_slp = handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "biomimetic_sleep_consolidate", "arguments": {"sleep_hours": 7.5}},
            })
            slp_obj = json.loads(r_slp["result"]["content"][0]["text"])
            self.assertIn("ok", slp_obj)

    def test_openai_proxy_end_to_end_and_kv_prefix(self) -> None:
        captured: list[dict[str, Any]] = []

        class MockUpstream(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                captured.append({
                    "auth": self.headers.get("Authorization"),
                    "messages": body.get("messages"),
                })
                resp = {
                    "id": "mock-1",
                    "object": "chat.completion",
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "嗯，今天听着雨还挺舒服。"}, "finish_reason": "stop"}
                    ],
                }
                raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_fact(root / "bitemporal_facts.db", "爸爸", "早上饮品", "热大麦茶")

            up_srv = ThreadingHTTPServer((_LOOPBACK_HOST, 0), MockUpstream)
            up_port = up_srv.server_address[1]
            up_thread = threading.Thread(target=up_srv.serve_forever, daemon=True)
            up_thread.start()

            upstream_base = _local_url(up_port)
            proxy_srv = create_proxy_server(
                _LOOPBACK_HOST,
                0,
                data_dir=root,
                upstream_url=upstream_base,
                shadow_gate=True,
            )
            px_port = proxy_srv.server_address[1]
            px_thread = threading.Thread(target=proxy_srv.serve_forever, daemon=True)
            px_thread.start()

            try:
                # 1. /health
                with urllib.request.urlopen(_local_url(px_port, "/health"), timeout=5) as r:
                    health = json.loads(r.read().decode("utf-8"))
                self.assertTrue(health["ok"])

                # 2. 两轮 /v1/chat/completions，验证 Auth 透传 + 静态前缀 KV Cache 置顶不变 + 响应头
                for text in ("早上好", "早上喝热大麦茶了吗"):
                    req = urllib.request.Request(
                        _local_url(px_port, "/v1/chat/completions"),
                        data=json.dumps({
                            "model": "mock-model",
                            "messages": [
                                {"role": "system", "content": "你是小鱼。"},
                                {"role": "user", "content": text},
                            ],
                        }, ensure_ascii=False).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": "Bearer test-key-123",
                            "X-Biomimetic-User": "father",
                            "X-Biomimetic-Speaker": urllib.parse.quote("爸爸"),
                            "X-Biomimetic-Channel": "wechat_private",
                            "X-Biomimetic-Owner": "true",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as r:
                        self.assertEqual(r.status, 200)
                        self.assertIsNotNone(r.headers.get("X-Biomimetic-Tail-Chars"))
                        self.assertIsNotNone(r.headers.get("X-Biomimetic-Lint-Verdict"))
                        self.assertIsNotNone(r.headers.get("X-Biomimetic-Latency-Ms"))
                        r.read()

                self.assertEqual(len(captured), 2)
                self.assertEqual(captured[0]["auth"], "Bearer test-key-123")
                # KV Cache 静态前缀两轮完全一致
                self.assertEqual(captured[0]["messages"][0]["content"], captured[1]["messages"][0]["content"])
                self.assertIn("KV Cache", captured[0]["messages"][0]["content"])

                # 3. /v1/biomimetic/stats
                with urllib.request.urlopen(_local_url(px_port, "/v1/biomimetic/stats"), timeout=5) as r:
                    stats = json.loads(r.read().decode("utf-8"))
                self.assertEqual(stats["total_requests"], 2)
                self.assertEqual(stats["static_prefix_stable_rate"], 1.0)

                # 4. /v1/biomimetic/sleep
                s_req = urllib.request.Request(
                    _local_url(px_port, "/v1/biomimetic/sleep"),
                    data=json.dumps({"sleep_hours": 7.5}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(s_req, timeout=10) as r:
                    slp = json.loads(r.read().decode("utf-8"))
                self.assertIn("ok", slp)
            finally:
                proxy_srv.shutdown()
                proxy_srv.server_close()
                up_srv.shutdown()
                up_srv.server_close()

    def test_langgraph_store_adapter_crud_and_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = BiomimeticLangGraphStore(Path(tmp))
            ns = ("u_father", "爸爸")

            # put + get
            item = store.put(ns, "早上饮品", {"value": "热大麦茶", "predicate": "早上饮品"})
            self.assertIsNotNone(item)
            got = store.get(ns, "早上饮品")
            self.assertIsNotNone(got)
            self.assertEqual(got.value["value"], "热大麦茶")

            # grounding guard 拦截 2 字纯外部实体污染
            blocked = store.put(
                ns,
                "外部词",
                {"value": "马甲"},
                own_text="发你一段帖子看看",
                outside_text="帖子写着马甲吵架了",
            )
            self.assertIsNone(blocked)
            self.assertIsNone(store.get(ns, "外部词"))

            # search & list_namespaces
            hits = store.search(("u_father",), query="大麦茶")
            self.assertEqual(len(hits), 1)
            self.assertEqual(store.list_namespaces(), [ns])

            # node hooks
            pre = store.before_node(ns, "早上喝热大麦茶", channel="private")
            self.assertIn("KV Cache", pre["static_prefix_rules"])
            post = store.after_node(ns, "早上喝啥", "热大麦茶呀。", channel="private")
            self.assertTrue(post["is_grounded"])

            # delete (soft delete)
            self.assertTrue(store.delete(ns, "早上饮品"))
            self.assertIsNone(store.get(ns, "早上饮品"))
            self.assertEqual(store.search(("u_father",), query="大麦茶"), [])


if __name__ == "__main__":
    unittest.main()
