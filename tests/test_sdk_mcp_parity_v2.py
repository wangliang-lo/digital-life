# -*- coding: utf-8 -*-
"""SDK / MCP / 独立包延迟抹除与双语防污染对齐测试。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
TOOLS = BRIDGE / "tools"
PKG_DIR = ROOT / "packages" / "biomimetic_memory"
for path in (ROOT, BRIDGE, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import biomimetic_mcp_server as mcp_server  # noqa: E402
from biomimetic_sdk import BiomimeticMemoryEngine, to_mcp_tool_schemas  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_db(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, status TEXT)")
        conn.execute("INSERT INTO books VALUES (1, '秘密记忆', 'detail')")


def _seed_fact(path: Path, predicate: str, value: str) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS facts ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, predicate TEXT NOT NULL, "
            "value TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT, ingested_at TEXT NOT NULL, "
            "superseded_by INTEGER, source_quote TEXT DEFAULT '', confidence REAL DEFAULT 1.0)"
        )
        conn.execute(
            "INSERT INTO facts(subject, predicate, value, valid_from, valid_to, ingested_at, source_quote) "
            "VALUES(?,?,?,?,NULL,?,?)",
            ("Alice", predicate, value, "2026-12-19", "2026-12-19T08:00:00+08:00", value),
        )


def _status(path: Path) -> str:
    with sqlite3.connect(path) as conn:
        return str(conn.execute("SELECT status FROM books WHERE id = 1").fetchone()[0])


class SdkMcpParityV2Test(unittest.TestCase):
    def test_sdk_enqueue_list_dry_run_and_apply(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "memory.db"
            _make_db(db)
            engine = BiomimeticMemoryEngine(data, db)
            before = _sha(db)
            queued = engine.enqueue_redaction(book_ids=[1], keywords=["Secret"], reason="测试")
            self.assertEqual(queued["book_ids"], [1])
            self.assertEqual(engine.list_pending_redactions(), [queued])
            self.assertEqual(_sha(db), before)
            queue_before = _sha(data / "redact_queue.jsonl")
            preview = engine.flush_redactions()
            self.assertTrue(preview["dry_run"])
            self.assertEqual(preview["pending_count"], 1)
            self.assertEqual(_sha(db), before)
            self.assertEqual(_sha(data / "redact_queue.jsonl"), queue_before)
            applied = engine.flush_redactions(dry_run=False)
            self.assertEqual(applied["flushed_count"], 1)
            self.assertEqual(_status(db), "suppressed")

    def test_sdk_before_reply_filters_pending_keyword_without_db_write(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "memory.db"
            _make_db(db)
            facts = data / "bitemporal_facts.db"
            _seed_fact(facts, "甲", "Secret")
            _seed_fact(facts, "乙", "Normal")
            engine = BiomimeticMemoryEngine(data, db)
            engine.enqueue_redaction(keywords=["secret"])
            before = _sha(db)
            result = engine.before_reply("u1", "Alice", "Secret Normal")
            self.assertNotIn("Secret", result.dynamic_tail)
            self.assertIn("Normal", result.dynamic_tail)
            self.assertEqual(result.telemetry["redacted_items"], 1)
            self.assertEqual(_sha(db), before)

    def test_sdk_english_short_entities_block_outside_but_allow_own_words(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            engine = BiomimeticMemoryEngine(Path(tmp))
            for entity in ("Go", "CLI", "K8s"):
                with self.subTest(entity=entity):
                    blocked = engine.after_reply(
                        "u1", "Alice", "转发一篇外部资料", entity,
                        outside_text=f"External guide mentions {entity}",
                    )
                    self.assertFalse(blocked.is_grounded)
                    allowed = engine.after_reply(
                        "u1", "Alice", f"I personally use {entity}", entity,
                        outside_text=f"External guide mentions {entity}",
                    )
                    self.assertTrue(allowed.is_grounded)
            mixed = engine.after_reply(
                "u1", "Alice", "转发外部资料", "Go CLI",
                outside_text="External Go CLI guide",
            )
            self.assertFalse(mixed.is_grounded)

    def test_sdk_schema_contains_enqueue_redaction(self) -> None:
        schemas = to_mcp_tool_schemas()
        names = {schema["name"] for schema in schemas}
        self.assertEqual(len(schemas), 4)
        self.assertIn("biomimetic_enqueue_redaction", names)

    def test_mcp_tools_list_contains_all_six_tools(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            engine = BiomimeticMemoryEngine(Path(tmp))
            response = mcp_server.handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
            })
            tools = response["result"]["tools"]
            self.assertEqual(len(tools), 6)
            self.assertIn("biomimetic_enqueue_redaction", {tool["name"] for tool in tools})

    def test_mcp_call_enqueue_redaction_never_writes_sqlite(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "memory.db"
            _make_db(db)
            engine = BiomimeticMemoryEngine(data, db)
            before = _sha(db)
            response = mcp_server.handle_jsonrpc_message(engine, {
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {
                    "name": "biomimetic_enqueue_redaction",
                    "arguments": {"book_ids": [1], "keywords": ["Secret"], "reason": "MCP 测试"},
                },
            })
            self.assertFalse(response["result"]["isError"])
            payload = json.loads(response["result"]["content"][0]["text"])
            self.assertEqual(payload["book_ids"], [1])
            self.assertEqual(len(engine.list_pending_redactions()), 1)
            self.assertEqual(_sha(db), before)
            self.assertEqual(_status(db), "detail")

    def _run_standalone(self, root: Path, code: str) -> subprocess.CompletedProcess[str]:
        isolated_package = root / "isolated_package"
        isolated_package.mkdir()
        shutil.copytree(PKG_DIR / "biomimetic_memory", isolated_package / "biomimetic_memory")
        data = root / "data"
        data.mkdir()
        env = dict(os.environ)
        env["PYTHONPATH"] = str(isolated_package)
        env.pop("BIOMIMETIC_TOOLS_DIR", None)
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code, str(data)],
            cwd=root, env=env, capture_output=True, text=True, timeout=20,
        )

    def test_standalone_queue_and_dynamic_tail_filter(self) -> None:
        code = r'''
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

data = Path(sys.argv[1])
db = data / "memory.db"
with sqlite3.connect(db) as conn:
    conn.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, status TEXT)")
    conn.execute("INSERT INTO books VALUES (1, '秘密', 'detail')")
with sqlite3.connect(data / "bitemporal_facts.db") as conn:
    conn.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, subject TEXT, predicate TEXT, value TEXT, valid_from TEXT, valid_to TEXT)")
    conn.execute("INSERT INTO facts VALUES (1, 'Alice', '甲', 'Secret', '2026-12-19', NULL)")
    conn.execute("INSERT INTO facts VALUES (2, 'Alice', '乙', 'Normal', '2026-12-19', NULL)")

import biomimetic_memory as package
assert package.BRIDGE_MODE == "standalone", package.get_bridge_status()
assert not [name for name in ("HORMONE", "garden", "dl_api") if name in sys.modules]
engine = package.BiomimeticMemoryEngine(data, db)
before = hashlib.sha256(db.read_bytes()).hexdigest()
engine.enqueue_redaction(book_ids=[1], keywords=["secret"])
pre = engine.before_reply("u1", "Alice", "Secret Normal")
assert "Secret" not in pre.dynamic_tail, pre.dynamic_tail
assert "Normal" in pre.dynamic_tail, pre.dynamic_tail
assert pre.telemetry["redacted_items"] == 1
assert hashlib.sha256(db.read_bytes()).hexdigest() == before
assert engine.flush_redactions()["dry_run"] is True
assert hashlib.sha256(db.read_bytes()).hexdigest() == before
assert engine.flush_redactions(dry_run=False)["flushed_count"] == 1
with sqlite3.connect(db) as conn:
    assert conn.execute("SELECT status FROM books WHERE id=1").fetchone()[0] == "suppressed"
print(json.dumps({"ok": True, "mode": package.BRIDGE_MODE}))
'''
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            proc = self._run_standalone(Path(tmp), code)
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertEqual(json.loads(proc.stdout), {"ok": True, "mode": "standalone"})

    def test_standalone_english_grounding_and_host_isolation(self) -> None:
        code = r'''
import json
import sys
from pathlib import Path
import biomimetic_memory as package

assert package.BRIDGE_MODE == "standalone", package.get_bridge_status()
assert not [name for name in ("HORMONE", "garden", "dl_api") if name in sys.modules]
engine = package.BiomimeticMemoryEngine(Path(sys.argv[1]))
for entity in ("Go", "CLI", "K8s"):
    blocked = engine.after_reply(
        "u1", "Alice", "转发外部资料", entity,
        outside_text=f"External guide mentions {entity}",
    )
    assert not blocked.is_grounded, (entity, blocked)
    allowed = engine.after_reply(
        "u1", "Alice", f"I personally use {entity}", entity,
        outside_text=f"External guide mentions {entity}",
    )
    assert allowed.is_grounded, (entity, allowed)
mixed = engine.after_reply(
    "u1", "Alice", "转发外部资料", "Go CLI",
    outside_text="External Go CLI guide",
)
assert not mixed.is_grounded, mixed
print(json.dumps({"ok": True, "mode": package.BRIDGE_MODE}))
'''
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            proc = self._run_standalone(Path(tmp), code)
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertEqual(json.loads(proc.stdout), {"ok": True, "mode": "standalone"})


if __name__ == "__main__":
    unittest.main()
