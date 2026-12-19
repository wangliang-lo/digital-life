#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Isolated unit tests for holdout_label_workbench.html and validate_holdout_labels.py.
Uses only the Python standard library (unittest + tempfile).
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "holdout_dirty"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import validate_holdout_labels as vhl  # noqa: E402

HTML_PATH = SCRIPT_DIR / "holdout_label_workbench.html"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _sample_labeled_rows() -> list[dict]:
    return [
        {
            "id": "HD-001", "stratum": "short_casual", "text": "午安，我先眯一会儿。",
            "ts": "2026-12-01T12:00:00", "channel": "private", "speaker_id": "owner",
            "text_len": 10, "source_sha256": "a1",
            "gold_facts": [], "is_trap": False, "label_status": "labeled", "notes": "",
        },
        {
            "id": "HD-002", "stratum": "state_change_candidate", "text": "我改喝无糖乌龙了。",
            "ts": "2026-12-02T09:00:00", "channel": "private", "speaker_id": "owner",
            "text_len": 9, "source_sha256": "a2",
            "gold_facts": [{"subject": "用户", "predicate": "饮品偏好", "value": "改喝无糖乌龙"}],
            "is_trap": False, "label_status": "labeled", "notes": "",
        },
        {
            "id": "HD-003", "stratum": "quote_or_forward", "text": "转发：「每天喝盐水」。",
            "ts": "2026-12-03T10:00:00", "channel": "private", "speaker_id": "owner",
            "text_len": 12, "source_sha256": "a3",
            "gold_facts": [], "is_trap": True, "label_status": "labeled", "notes": "",
        },
        {
            "id": "HD-004", "stratum": "sarcasm_or_hypothetical", "text": "要是中奖我就不上班了。",
            "ts": "2026-12-04T19:00:00", "channel": "private", "speaker_id": "owner",
            "text_len": 11, "source_sha256": "a4",
            "gold_facts": [], "is_trap": True, "label_status": "labeled", "notes": "",
        },
        {
            "id": "HD-005", "stratum": "long_multiclause", "text": "换了新键盘，打字舒服不少。",
            "ts": "2026-12-05T20:00:00", "channel": "private", "speaker_id": "owner",
            "text_len": 13, "source_sha256": "a5",
            "gold_facts": [{"subject": "用户", "predicate": "外设", "value": "换了新键盘"}],
            "is_trap": False, "label_status": "labeled", "notes": "",
        },
    ]


class TestHoldoutLabelWorkbench(unittest.TestCase):
    def test_html_offline_zero_cdn_shortcuts_and_privacy(self) -> None:
        html_text = HTML_PATH.read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn("</html>", html_text)
        # Zero external HTTP/HTTPS URLs or CDNs
        self.assertIsNone(re.search(r"https?://", html_text, re.IGNORECASE), "HTML must have zero external URLs")
        # Keyboard shortcuts & localStorage
        self.assertIn("localStorage", html_text)
        self.assertIn('ev.key === "0"', html_text)
        self.assertIn('ev.key === "t"', html_text)
        self.assertIn('ev.key === "1"', html_text)
        self.assertIn("ArrowLeft", html_text)
        self.assertIn("ArrowRight", html_text)
        self.assertIn("holdout_dirty_100_labeled.jsonl", html_text)
        # Split-string privacy checks
        banned_win = "C:\\" + "Users\\"
        banned_ai = "C:\\" + "aihuman\\"
        self.assertNotIn(banned_win, html_text)
        self.assertNotIn(banned_ai, html_text)

    def test_validator_passes_valid_and_catches_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_ok = tdir / "ok.jsonl"
            _write_jsonl(p_ok, _sample_labeled_rows())
            res_ok = vhl.validate_file(p_ok, strict=True)
            self.assertTrue(res_ok["ok"], msg=json.dumps(res_ok, ensure_ascii=False))
            self.assertEqual(vhl.main(["--input", str(p_ok)]), 0)

            # Unlabeled + missing field + contradiction
            bad_rows = _sample_labeled_rows()
            bad_rows[0]["label_status"] = "unlabeled"
            del bad_rows[1]["stratum"]
            bad_rows[2]["gold_facts"] = [{"predicate": "饮品", "value": "盐水"}]  # contradicts is_trap=True
            p_bad = tdir / "bad.jsonl"
            _write_jsonl(p_bad, bad_rows)
            res_bad = vhl.validate_file(p_bad, strict=False)
            self.assertFalse(res_bad["ok"])
            self.assertGreaterEqual(len(res_bad["errors"]), 2)
            self.assertTrue(any("contradiction" in w for w in res_bad["warnings"]))
            self.assertEqual(vhl.main(["--input", str(p_bad)]), 1)

            # Privacy leak caught
            leak_rows = _sample_labeled_rows()
            leak_rows[0]["text"] = "test " + ("C:\\" + "Users\\demo_user\\file.txt")
            p_leak = tdir / "leak.jsonl"
            _write_jsonl(p_leak, leak_rows)
            res_leak = vhl.validate_file(p_leak)
            self.assertFalse(res_leak["ok"])
            self.assertGreaterEqual(res_leak["privacy_hits"], 1)

    def test_end_to_end_eval_holdout_dirty_schema_compat(self) -> None:
        ehd_path = SCRIPT_DIR
        if not (ehd_path / "eval_holdout_dirty.py").exists():
            self.skipTest("eval_holdout_dirty.py not present in this environment.")
        sys.path.insert(0, str(ehd_path))
        import eval_holdout_dirty as ehd  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_ok = tdir / "holdout_dirty_100_labeled.jsonl"
            _write_jsonl(p_ok, _sample_labeled_rows())
            loaded = ehd.validate_and_load_labeled(p_ok)
            self.assertEqual(len(loaded), 5)
            # Also verify mock evaluate CLI works end-to-end
            out_dir = tdir / "eval_out"
            rc = ehd.main([
                "evaluate",
                "--labeled", str(p_ok),
                "--provider", "mock",
                "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
