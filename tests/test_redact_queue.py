# -*- coding: utf-8 -*-
"""延迟抹除队列回归；所有数据库和副产物均位于临时目录。"""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
TOOLS = BRIDGE / "tools"
for path in (ROOT, BRIDGE, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import bitemporal_facts  # noqa: E402
import biomimetic_cli  # noqa: E402
import biomimetic_orchestrator as orchestrator  # noqa: E402
import memory_governance as governance  # noqa: E402

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 19, 23, 0, tzinfo=TZ)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_db(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
            "last_accessed TEXT, rehearsal_count INTEGER, mv REAL, status TEXT)"
        )
        conn.execute(
            "INSERT INTO books VALUES (1, '需要延迟抹除的记忆', '2026-12-19', "
            "'2026-12-19', 1, 20.0, 'detail')"
        )
        conn.execute(
            "INSERT INTO books VALUES (2, '另一条正常记忆', '2026-12-19', "
            "'2026-12-19', 1, 20.0, 'detail')"
        )
        conn.execute(
            "CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT, "
            "message TEXT, reply TEXT, source TEXT, prompt_tokens INTEGER, "
            "cached_tokens INTEGER, completion_tokens INTEGER)"
        )


def _status(db: Path, book_id: int = 1) -> str | None:
    with sqlite3.connect(db) as conn:
        row = conn.execute("SELECT status FROM books WHERE id = ?", (book_id,)).fetchone()
    return str(row[0]) if row else None


def _queue_rows(data: Path) -> list[dict]:
    path = data / "redact_queue.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class RedactQueueTest(unittest.TestCase):
    def setUp(self) -> None:
        orchestrator.clear_runtime_caches()

    def test_enqueue_normalizes_and_never_touches_sqlite(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            before = _sha(db)
            row = governance.enqueue_redaction(
                data, book_ids=[2, 1, 2, 0, -3], keywords=["Secret", "Secret", "", " 秘密 "],
                reason="测试", now=NOW,
            )
            self.assertEqual(row["book_ids"], [1, 2])
            self.assertEqual(row["keywords"], ["Secret", "秘密"])
            self.assertEqual(row["status"], "pending")
            self.assertTrue(row["queue_id"])
            pending = governance.list_pending_redactions(data)
            self.assertEqual(pending, [row])
            self.assertEqual(_sha(db), before)

    def test_list_missing_and_malformed_rows_are_safe(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            self.assertEqual(governance.list_pending_redactions(data), [])
            row = governance.enqueue_redaction(data, book_ids=[1], now=NOW)
            with (data / "redact_queue.jsonl").open("a", encoding="utf-8") as handle:
                handle.write("{broken json\n")
                handle.write(json.dumps({"status": "flushed", "book_ids": [2]}) + "\n")
            self.assertEqual(governance.list_pending_redactions(data), [row])

    def test_hot_path_filters_keyword_case_insensitively_without_db_writes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "source.db"
            _make_db(db)
            facts = data / "bitemporal_facts.db"
            bitemporal_facts.upsert_fact(
                facts, "测试者", "饮品甲", "SecretValue", valid_from="2026-12-19",
            )
            bitemporal_facts.upsert_fact(
                facts, "测试者", "饮品乙", "普通饮品", valid_from="2026-12-19",
            )
            governance.enqueue_redaction(data, keywords=["secretvalue"], now=NOW)
            before = _sha(db)
            tail, telemetry = orchestrator.compose_dynamic_memory_tail(
                query="SecretValue 普通饮品", data_dir=data, speaker="测试者",
                is_owner=True, now=NOW,
            )
            self.assertNotIn("SecretValue", tail)
            self.assertIn("普通饮品", tail)
            self.assertEqual(telemetry["redacted_items"], 1)
            self.assertEqual(_sha(db), before)

    def test_flush_dry_run_changes_neither_db_nor_queue(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            governance.enqueue_redaction(data, book_ids=[1], now=NOW)
            queue = data / "redact_queue.jsonl"
            before_db = _sha(db)
            before_queue = _sha(queue)
            result = governance.flush_redaction_queue(db, data, now=NOW)
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["pending_count"], 1)
            self.assertEqual(result["flushed_count"], 0)
            self.assertEqual(_sha(db), before_db)
            self.assertEqual(_sha(queue), before_queue)
            self.assertFalse((data / "governance_audit.jsonl").exists())
            self.assertEqual(_status(db), "detail")

    def test_flush_apply_soft_forgets_audits_and_restores_exactly(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            governance.enqueue_redaction(data, book_ids=[1], reason="测试", now=NOW)
            result = governance.flush_redaction_queue(db, data, dry_run=False, now=NOW)
            self.assertEqual(result["flushed_count"], 1)
            self.assertEqual(result["updated_count"], 1)
            self.assertEqual(_status(db), "suppressed")
            with sqlite3.connect(db) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM books WHERE id = 1").fetchone()[0], 1)
            rows = _queue_rows(data)
            self.assertEqual(rows[0]["status"], "flushed")
            self.assertTrue(rows[0]["flushed_at"])
            audit = (data / "governance_audit.jsonl").read_text(encoding="utf-8")
            self.assertIn('"action": "soft_forget"', audit)
            self.assertIn('"action": "redact_queue_flush"', audit)
            restored = governance.restore_forgotten(db, data, [1], now=NOW)
            self.assertEqual(restored["restored"], 1)
            self.assertEqual(_status(db), "detail")

    def test_second_real_flush_is_idempotent_and_write_free(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            governance.enqueue_redaction(data, book_ids=[1], now=NOW)
            governance.flush_redaction_queue(db, data, dry_run=False, now=NOW)
            before_db = _sha(db)
            before_queue = _sha(data / "redact_queue.jsonl")
            second = governance.flush_redaction_queue(db, data, dry_run=False, now=NOW)
            self.assertEqual(second["pending_count"], 0)
            self.assertEqual(second["flushed_count"], 0)
            self.assertEqual(_sha(db), before_db)
            self.assertEqual(_sha(data / "redact_queue.jsonl"), before_queue)

    def test_keyword_only_flush_writes_audit_without_touching_db(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            before = _sha(db)
            governance.enqueue_redaction(data, keywords=["仅关键词"], now=NOW)
            result = governance.flush_redaction_queue(db, data, dry_run=False, now=NOW)
            self.assertEqual(result["flushed_count"], 1)
            self.assertEqual(result["keyword_only_count"], 1)
            self.assertEqual(_queue_rows(data)[0]["status"], "flushed_keyword_only")
            self.assertIn("redact_keyword_only", (data / "governance_audit.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(_sha(db), before)

    def test_nightly_default_preview_preserves_source_db(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            governance.enqueue_redaction(data, book_ids=[1], now=NOW)
            before = _sha(db)
            result = orchestrator.run_nightly_biomimetic_cycle(
                db, data, now=NOW, use_ollama=False, flush_redactions=False,
            )
            step = result["steps"]["8_redact_queue_flush"]
            self.assertTrue(step["ok"])
            self.assertTrue(step["detail"]["dry_run"])
            self.assertEqual(step["detail"]["pending_count"], 1)
            self.assertEqual(_status(db), "detail")
            self.assertEqual(_sha(db), before)

    def test_nightly_explicit_flush_applies_step_eight(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)
            governance.enqueue_redaction(data, book_ids=[1], now=NOW)
            result = orchestrator.run_nightly_biomimetic_cycle(
                db, data, now=NOW, use_ollama=False, flush_redactions=True,
            )
            step = result["steps"]["8_redact_queue_flush"]
            self.assertTrue(step["ok"])
            self.assertFalse(step["detail"]["dry_run"])
            self.assertEqual(step["detail"]["flushed_count"], 1)
            self.assertEqual(_status(db), "suppressed")

    def test_cli_enqueue_list_flush_preview_and_apply(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data = Path(tmp)
            db = data / "test.db"
            _make_db(db)

            def run(argv: list[str]) -> tuple[int, str, str]:
                stdout = io.StringIO()
                stderr = io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    rc = biomimetic_cli.main(argv)
                return rc, stdout.getvalue(), stderr.getvalue()

            before = _sha(db)
            rc, out, err = run([
                "redact-queue", "--data-dir", str(data), "--enqueue",
                "--ids", "1", "--keywords", "CliSecret", "--reason", "测试",
            ])
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out)["book_ids"], [1])
            self.assertEqual(_sha(db), before)
            for flags in ([], ["--list"]):
                rc, out, err = run(["redact-queue", "--data-dir", str(data), *flags])
                self.assertEqual(rc, 0, err)
                self.assertEqual(len(json.loads(out)), 1)
            queue_before = _sha(data / "redact_queue.jsonl")
            rc, out, err = run([
                "redact-queue", "--data-dir", str(data), "--db", str(db), "--flush",
            ])
            self.assertEqual(rc, 0, err)
            self.assertTrue(json.loads(out)["dry_run"])
            self.assertEqual(_sha(db), before)
            self.assertEqual(_sha(data / "redact_queue.jsonl"), queue_before)
            rc, out, err = run([
                "redact-queue", "--data-dir", str(data), "--db", str(db), "--flush", "--apply",
            ])
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out)["flushed_count"], 1)
            self.assertEqual(_status(db), "suppressed")


if __name__ == "__main__":
    unittest.main()
