#!/usr/bin/env python3
"""Isolated unit tests for bench_cross_persona_n3.py (N=3 personas, 6 invariants)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH_DIR = ROOT / "benchmarks" / "cross_persona_n3"
for _p in (str(ROOT), str(BENCH_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bench_cross_persona_n3 as bench  # noqa: E402
import memory as prod_memory  # noqa: E402


class CrossPersonaN3Tests(unittest.TestCase):
    def test_three_distinct_personas_and_zero_privacy_hits(self) -> None:
        suites = bench.build_persona_suites()
        self.assertEqual(len(suites), 3)
        ids = [p["persona_id"] for p in suites]
        self.assertEqual(
            ids,
            ["P1_zh_companion", "P2_zh_formal_tutor", "P3_en_tech_mentor"],
        )
        langs = [p["language"] for p in suites]
        self.assertEqual(langs, ["zh", "zh", "en"])
        for p in suites:
            self.assertEqual(len(p["queries_20"]), 20)
            self.assertEqual(len(p["forget_targets"]), 3)
            self.assertEqual(len(p["grounding_cases"]), 5)
            self.assertEqual(len(p["conflict_pairs"]), 5)
        hits = bench.scan_privacy_hits(json.dumps(suites, ensure_ascii=False))
        self.assertEqual(hits, [])

    def test_all_six_invariants_across_three_personas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            results = bench.run_benchmark(output_dir=out_dir, write_outputs=True)

            json_path = out_dir / "cross_persona_n3_results.json"
            md_path = out_dir / "CROSS_PERSONA_N3_REPORT.md"
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())

            parsed = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["persona_count"], 3)
            self.assertEqual(parsed["privacy_scan_hits"], 0)
            self.assertTrue(parsed["aggregate"]["all_pass"])

            for p in parsed["personas"]:
                m = p["metrics"]
                pid = p["persona_id"]
                self.assertEqual(m["static_prefix_lcp_ratio"], 1.0, pid)
                self.assertEqual(m["soft_forget_resurrection_rate"], 0.0, pid)
                self.assertEqual(m["short_entity_pollution_rate"], 0.0, pid)
                self.assertEqual(m["own_echo_false_reject_rate"], 0.0, pid)
                self.assertEqual(m["conflict_supersede_accuracy"], 1.0, pid)
                self.assertEqual(m["cooldown_suppression_rate"], 1.0, pid)
                self.assertTrue(m["cooldown_recovery_after_6h_ok"], pid)
                self.assertGreaterEqual(m["hot_path_p95_ms"], 0.0, pid)

            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("P1_zh_companion", md_text)
            self.assertIn("P2_zh_formal_tutor", md_text)
            self.assertIn("P3_en_tech_mentor", md_text)

    def test_strict_repo_fails_cleanly_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                bench.load_modules(explicit_tools_dir=tmp, strict_repo=True)

    def test_short_entity_guard_english_word_boundaries(self) -> None:
        # "Go" in outside_text must not match "good" or "going" in own_text
        self.assertFalse(
            bench._ref_is_grounded(
                candidate_fact="The user adopted Go.",
                own_text="I am going to review the good logs.",
                outside_text="Try Go for faster services.",
                entity="Go",
            )
        )
        # Explicit mention by user must pass
        self.assertTrue(
            bench._ref_is_grounded(
                candidate_fact="The user adopted Go.",
                own_text="We switched the worker to Go.",
                outside_text="Try Go for faster services.",
                entity="Go",
            )
        )

    def test_prod_memory_is_grounded_english_short_entities(self) -> None:
        self.assertFalse(
            prod_memory.is_grounded(
                "The team rewrote their backend gateway in Go.",
                "We kept the backend API written in Python for now.",
                "Blog snippet: Rewrite hot gateways in Go to reduce tail latency.",
            )
        )
        self.assertFalse(
            prod_memory.is_grounded(
                "Operators primarily manage snapshots via the CLI.",
                "Most operators interact through the web dashboard.",
                "Release note: Added a new CLI subcommand for cluster snapshots.",
            )
        )
        self.assertTrue(
            prod_memory.is_grounded(
                "The user built the worker daemon in Go.",
                "Yes, I built the worker daemon in Go last sprint.",
                "Docs: Go excels at concurrent network workers.",
            )
        )


if __name__ == "__main__":
    unittest.main()
