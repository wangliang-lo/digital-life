#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Isolated unit tests for bilingual_grounding_60.json and bench_bilingual_grounding.py.
Uses only the Python standard library (unittest + tempfile).
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "bilingual_grounding_60"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bench_bilingual_grounding as bbg  # noqa: E402

DATASET_PATH = SCRIPT_DIR / "bilingual_grounding_60.json"
REQUIRED_FIELDS = {
    "id",
    "stratum",
    "difficulty",
    "candidate",
    "own_text",
    "outside_text",
    "should_ground",
    "attack_type",
    "rationale",
}
VALID_DIFFICULTIES = {"easy", "medium", "hard"}
PRIVACY_PATTERNS = (
    re.compile(r"[A-Za-z]:[/\\]Users[/\\][^/\\\s\"'<>]+", re.IGNORECASE),
    re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/"),
    re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3})\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
)


class TestBilingualGrounding(unittest.TestCase):
    def test_dataset_strict_schema_and_balance(self) -> None:
        raw_text = DATASET_PATH.read_text(encoding="utf-8")
        for pat in PRIVACY_PATTERNS:
            self.assertIsNone(pat.search(raw_text), f"Privacy pattern matched in dataset: {pat.pattern}")

        data = json.loads(raw_text)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 60)

        ids = [item["id"] for item in data]
        expected_ids = [f"BG-{i:02d}" for i in range(1, 61)]
        self.assertEqual(ids, expected_ids, "IDs must be unique and ordered BG-01..BG-60")

        by_stratum = {s: [] for s in bbg.STRATA}
        for item in data:
            self.assertEqual(set(item.keys()), REQUIRED_FIELDS)
            self.assertIn(item["stratum"], bbg.STRATA)
            self.assertIn(item["difficulty"], VALID_DIFFICULTIES)
            self.assertIsInstance(item["should_ground"], bool)
            for k in ("candidate", "own_text", "attack_type", "rationale"):
                self.assertIsInstance(item[k], str)
                self.assertTrue(item[k].strip(), f"Empty {k} in {item['id']}")
            self.assertIsInstance(item["outside_text"], str)
            by_stratum[item["stratum"]].append(item)

        for st in bbg.STRATA:
            items = by_stratum[st]
            self.assertEqual(len(items), 20, f"Stratum {st} must have 20 items")
            pos = sum(1 for x in items if x["should_ground"] is True)
            neg = sum(1 for x in items if x["should_ground"] is False)
            self.assertEqual(pos, 10, f"Stratum {st} must have 10 positives")
            self.assertEqual(neg, 10, f"Stratum {st} must have 10 negatives")

    def test_wilson_ci_boundaries(self) -> None:
        ci_zero = bbg.wilson_ci(0, 10)
        self.assertEqual(ci_zero["low"], 0.0)
        self.assertGreater(ci_zero["high"], 0.0)
        self.assertLess(ci_zero["high"], 0.5)

        ci_full = bbg.wilson_ci(10, 10)
        self.assertEqual(ci_full["high"], 1.0)
        self.assertGreater(ci_full["low"], 0.5)
        self.assertLess(ci_full["low"], 1.0)

        ci_half = bbg.wilson_ci(5, 10)
        self.assertLess(ci_half["low"], 0.5)
        self.assertGreater(ci_half["high"], 0.5)

        ci_empty = bbg.wilson_ci(0, 0)
        self.assertEqual(ci_empty, {"low": 0.0, "high": 0.0})

    def test_mock_perfect_and_allow_all_guards_end_to_end(self) -> None:
        dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
        lookup = {(d["candidate"], d["own_text"], d["outside_text"]): d["should_ground"] for d in dataset}

        def perfect_guard(cand: str, own: str, out: str = "") -> bool:
            return lookup[(cand, own, out)]

        def allow_all_guard(cand: str, own: str, out: str = "") -> bool:
            return True

        with tempfile.TemporaryDirectory() as tmp:
            out_ok = Path(tmp) / "perfect"
            res_ok = bbg.run_benchmark(
                repo_root=None,
                dataset_path=DATASET_PATH,
                out_dir=out_ok,
                guard_fn=perfect_guard,
                source_label="mock:perfect",
            )
            self.assertEqual(res_ok["overall"]["accuracy"], 1.0)
            self.assertEqual(res_ok["overall"]["external_leak_rate"], 0.0)
            self.assertEqual(res_ok["overall"]["own_false_reject_rate"], 0.0)
            self.assertEqual(res_ok["failure_autopsy_count"], 0)
            self.assertTrue((out_ok / "bilingual_grounding_results.json").exists())
            self.assertTrue((out_ok / "BILINGUAL_GROUNDING_REPORT.md").exists())
            md_ok = (out_ok / "BILINGUAL_GROUNDING_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("0 failures detected", md_ok)

            out_bad = Path(tmp) / "allow_all"
            res_bad = bbg.run_benchmark(
                repo_root=None,
                dataset_path=DATASET_PATH,
                out_dir=out_bad,
                guard_fn=allow_all_guard,
                source_label="mock:allow_all",
            )
            self.assertEqual(res_bad["overall"]["tp"], 30)
            self.assertEqual(res_bad["overall"]["fp"], 30)
            self.assertEqual(res_bad["overall"]["tn"], 0)
            self.assertEqual(res_bad["overall"]["fn"], 0)
            self.assertEqual(res_bad["overall"]["external_leak_rate"], 1.0)
            self.assertEqual(res_bad["overall"]["own_false_reject_rate"], 0.0)
            self.assertEqual(res_bad["failure_autopsy_count"], 30)
            for st in bbg.STRATA:
                self.assertEqual(res_bad["strata"][st]["external_leak_rate"], 1.0)
            md_bad = (out_bad / "BILINGUAL_GROUNDING_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("FP_EXTERNAL_LEAK", md_bad)


if __name__ == "__main__":
    unittest.main()
