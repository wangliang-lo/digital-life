# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
TOOLS = BRIDGE / "tools"
for path in (ROOT, BRIDGE, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import bitemporal_facts  # noqa: E402
import biomimetic_cli  # noqa: E402


def _make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
        "last_accessed TEXT, rehearsal_count INTEGER, mv REAL, status TEXT, source TEXT)"
    )
    con.execute(
        "INSERT INTO books VALUES (1, 'cli memory', '2026-12-19', '2026-12-19', 1, 1.0, 'active', 'test')"
    )
    con.execute(
        "CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, speaker TEXT, "
        "message TEXT, reply TEXT, source TEXT, prompt_tokens INTEGER, "
        "cached_tokens INTEGER, completion_tokens INTEGER)"
    )
    con.execute(
        "INSERT INTO traces VALUES (1, '2026-12-19T10:00:00+08:00', 'owner', "
        "'hello', 'hello back', 'llm', 1000, 600, 50)"
    )
    con.commit()
    con.close()


class BiomimeticCliTest(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            rc = biomimetic_cli.main(argv)
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_cost_is_readonly_markdown(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            db = data / "test.db"
            _make_db(db)
            before = hashlib.sha256(db.read_bytes()).hexdigest()
            rc, out, err = self._run(["cost", "--db", str(db), "--data-dir", str(data)])
            self.assertEqual(rc, 0, err)
            self.assertIn("KV", out)
            self.assertIn("2026-12-19", out)
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)

    def test_report_defaults_to_dry_run(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            db = data / "test.db"
            _make_db(db)
            rc, out, err = self._run(["report", "--db", str(db), "--data-dir", str(data)])
            self.assertEqual(rc, 0, err)
            self.assertIn("\u6210\u672c", out)
            self.assertIn("\u4eba\u683c", out)
            self.assertFalse((data / "reports").exists())

    def test_lint_calib_outputs_readonly_distribution(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            db = data / "test.db"
            _make_db(db)
            rc, out, err = self._run(["lint-calib", "--db", str(db), "--limit", "5"])
            self.assertEqual(rc, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["mode"], "ro")
            self.assertEqual(payload["rows_scanned"], 1)
            self.assertIn("verdicts", payload)

    def test_inspect_returns_timeline_and_transparency(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            db = data / "test.db"
            _make_db(db)
            rc, out, err = self._run(["inspect", "--db", str(db), "--data-dir", str(data)])
            self.assertEqual(rc, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["timeline"][0]["id"], 1)
            self.assertEqual(payload["report"]["books_total"], 1)
            self.assertIn("markdown", payload)

    def test_forget_and_restore_default_preview_do_not_write(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            db = data / "test.db"
            _make_db(db)
            before = hashlib.sha256(db.read_bytes()).hexdigest()
            rc_forget, out_forget, err_forget = self._run([
                "forget", "1", "--db", str(db), "--data-dir", str(data),
            ])
            rc_restore, out_restore, err_restore = self._run([
                "restore", "1", "--db", str(db), "--data-dir", str(data),
            ])
            self.assertEqual(rc_forget, 0, err_forget)
            self.assertEqual(rc_restore, 0, err_restore)
            self.assertTrue(json.loads(out_forget)["dry_run"])
            self.assertTrue(json.loads(out_restore)["dry_run"])
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)
            self.assertFalse((data / "governance_audit.jsonl").exists())

    def test_facts_defaults_to_bitemporal_db(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            facts_db = data / "bitemporal_facts.db"
            bitemporal_facts.upsert_fact(
                facts_db, "owner", "preference", "CURRENT_VALUE", valid_from="2026-12-19",
            )
            rc, out, err = self._run([
                "facts", "--data-dir", str(data), "--subject", "owner",
            ])
            self.assertEqual(rc, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload[0]["value"], "CURRENT_VALUE")

    def test_nightly_dry_run_and_real_cycle(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            db = data / "test.db"
            _make_db(db)
            before = hashlib.sha256(db.read_bytes()).hexdigest()
            rc_dry, out_dry, err_dry = self._run([
                "nightly", "--db", str(db), "--data-dir", str(data), "--dry-run",
            ])
            self.assertEqual(rc_dry, 0, err_dry)
            self.assertTrue(json.loads(out_dry)["dry_run"])
            self.assertFalse((data / "hippocampus_retention.json").exists())
            rc, out, err = self._run([
                "nightly", "--db", str(db), "--data-dir", str(data),
            ])
            self.assertEqual(rc, 0, err)
            payload = json.loads(out)
            self.assertIn("1_fact_extractor", payload["steps"])
            self.assertIn("6_daily_health_report", payload["steps"])
            self.assertTrue((data / "hippocampus_retention.json").exists())
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
