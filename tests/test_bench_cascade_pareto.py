#!/usr/bin/env python3
"""Unit tests for OpenFish Exp3 Tiered Cascade Pareto benchmark."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'benchmarks' / 'openfish_v2', _ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import bench_cascade_pareto as bcp

HERE = _ROOT / "benchmarks" / "openfish_v2"
GOLD_PATH = HERE / "cascade_gold_120.json"

REQUIRED_KEYS = {
    "id",
    "category",
    "text",
    "outside_text",
    "speaker",
    "expected_should_write",
    "expected_facts",
    "difficulty",
}
EXPECTED_CATEGORIES = {
    "chitchat": 60,
    "explicit_rule": 20,
    "subtle_llm": 25,
    "trap_negative": 15,
}


class TestCascadeGold120(unittest.TestCase):
    def setUp(self) -> None:
        self.items = json.loads(GOLD_PATH.read_text(encoding="utf-8"))

    def test_count_and_distribution(self) -> None:
        self.assertEqual(len(self.items), 120)
        counts = Counter(x["category"] for x in self.items)
        self.assertEqual(dict(counts), EXPECTED_CATEGORIES)

    def test_schema_and_invariants(self) -> None:
        ids = set()
        for item in self.items:
            self.assertEqual(set(item.keys()), REQUIRED_KEYS)
            self.assertNotIn(item["id"], ids)
            ids.add(item["id"])
            self.assertIsInstance(item["text"], str)
            self.assertTrue(item["text"].strip())
            self.assertIsInstance(item["expected_should_write"], bool)
            self.assertIsInstance(item["expected_facts"], list)
            self.assertIn(item["difficulty"], {"easy", "medium", "hard"})
            if item["expected_should_write"]:
                self.assertGreaterEqual(len(item["expected_facts"]), 1)
                for f in item["expected_facts"]:
                    self.assertEqual(set(f.keys()), {"subject", "predicate", "value"})
                    self.assertTrue(f["value"].strip())
            else:
                self.assertEqual(item["expected_facts"], [])

    def test_privacy_scan_zero_hits(self) -> None:
        raw = json.dumps(self.items, ensure_ascii=False)
        patterns = [
            r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            r"\b1[3-9]\d{9}\b",
            r"[A-Za-z]:\\",
            r"/(?:home|Users|working_dir)/",
        ]
        for pat in patterns:
            self.assertIsNone(re.search(pat, raw), f"Unexpected privacy match for pattern: {pat}")


class TestBenchCascadePareto(unittest.TestCase):
    def test_grounding_guard(self) -> None:
        self.assertTrue(bcp.is_grounded("芒果", "我对芒果过敏"))
        self.assertTrue(bcp.is_grounded("热大麦茶", "我戒冰美式改喝热大麦茶了"))
        self.assertFalse(bcp.is_grounded("榴莲", "我对芒果过敏"))
        self.assertFalse(bcp.is_grounded("", "我对芒果过敏"))

    def test_dry_run_mock_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            payload = bcp.run_benchmark(
                gold_path=GOLD_PATH,
                out_dir=out_dir,
                provider="ollama",
                dry_run_mock=True,
                max_budget_rmb=5.0,
            )
            self.assertTrue((out_dir / "cascade_pareto_results.json").exists())
            self.assertTrue((out_dir / "CASCADE_PARETO_REPORT.md").exists())
            self.assertEqual(payload["mode"], "dry-run-mock")

            results = {r["name"]: r for r in payload["results"]}
            for required in (
                "S0_all_cloud_llm",
                "S1_pure_rules_only",
                "S2_cascade_ultra_strict",
                "S2_cascade_strict",
                "S2_cascade_balanced",
                "S2_cascade_recall",
                "S2_cascade_wide",
                "S3_local_ollama_only",
            ):
                self.assertIn(required, results)

            # Baseline calls every item; pure rules makes 0 LLM calls
            self.assertEqual(results["S0_all_cloud_llm"]["llm_calls"], 120)
            self.assertEqual(results["S1_pure_rules_only"]["llm_calls"], 0)
            self.assertEqual(results["S1_pure_rules_only"]["est_cost_rmb"], 0.0)
            self.assertEqual(results["S3_local_ollama_only"]["est_cost_rmb"], 0.0)

            # Trap FP rate consistency check
            for r in payload["results"]:
                self.assertEqual(r["trap_total"], 15)
                expected_rate = round(r["trap_fp"] / 15 * 100.0, 2)
                self.assertEqual(r["trap_fp_rate_pct"], expected_rate)

            # Report contains ASCII Pareto plot & key headers
            md = (out_dir / "CASCADE_PARETO_REPORT.md").read_text(encoding="utf-8")
            self.assertIn("ASCII Cost-Quality Pareto", md)
            self.assertIn("S2_cascade_balanced", md)

    def test_budget_circuit_breaker_trips(self) -> None:
        items = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
        rule_fn = bcp.load_offline_rule_extractor()
        client = bcp.LLMClient(provider="deepseek", dry_run_mock=True, max_budget_rmb=0.0005)
        res = bcp.evaluate_strategy(
            "S0_budget_test", "S0_all_cloud_llm", "all", items, rule_fn, client
        )
        self.assertTrue(res.budget_tripped)
        self.assertLess(res.llm_calls, len(items))


if __name__ == "__main__":
    unittest.main()
