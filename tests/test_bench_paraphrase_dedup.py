#!/usr/bin/env python3
"""Isolated unit tests for Exp 2B paraphrase deduplication & polarity-conflict benchmark."""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'benchmarks' / 'openfish_v2', _ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = (_Path(__file__).resolve().parents[1] / 'benchmarks' / 'openfish_v2')
sys.path.insert(0, str(HERE))

import bench_paraphrase_dedup as bench  # noqa: E402


PRIVACY_PATTERNS = (
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # email
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),  # CN mobile phone
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),  # CN ID number
    re.compile(r"sk-[A-Za-z0-9]{16,}"),  # API key
    re.compile(r"[A-Za-z]:\\Users\\"),  # Windows user path
    re.compile(r"/Users/[^/\s]+"),  # macOS user path
    re.compile(r"/home/[^/\s]+"),  # Linux user path
)


class TestParaphraseDedupBenchmark(unittest.TestCase):
    def setUp(self) -> None:
        self.dataset_path = HERE / "paraphrase_dedup_120.json"
        self.records = json.loads(self.dataset_path.read_text(encoding="utf-8"))

    def test_dataset_schema_and_distribution(self) -> None:
        self.assertEqual(len(self.records), 120)
        required_keys = {"pair_id", "label", "mem_a", "mem_b", "expected_action", "jaccard_2gram"}

        counts_label: dict[str, int] = {}
        counts_subtype: dict[str, int] = {}
        seen_ids: set[str] = set()

        for rec in self.records:
            self.assertTrue(required_keys.issubset(rec.keys()), f"Missing keys in {rec}")
            self.assertNotIn(rec["pair_id"], seen_ids)
            seen_ids.add(rec["pair_id"])
            self.assertEqual(rec["label"], rec["expected_action"])

            recomputed = round(bench.jaccard_2gram(rec["mem_a"], rec["mem_b"]), 4)
            self.assertAlmostEqual(
                rec["jaccard_2gram"],
                recomputed,
                places=4,
                msg=f"Jaccard mismatch for {rec['pair_id']}",
            )

            counts_label[rec["label"]] = counts_label.get(rec["label"], 0) + 1
            subtype = rec.get("subtype", "")
            counts_subtype[subtype] = counts_subtype.get(subtype, 0) + 1

            if subtype == "low_overlap":
                self.assertLess(recomputed, 0.25, f"{rec['pair_id']} should be < 0.25")
            elif subtype == "mid_overlap":
                self.assertGreaterEqual(recomputed, 0.25, f"{rec['pair_id']} should be >= 0.25")
                self.assertLessEqual(recomputed, 0.55, f"{rec['pair_id']} should be <= 0.55")

        self.assertEqual(counts_label["merge_duplicate"], 60)
        self.assertEqual(counts_label["conflict_supersede"], 30)
        self.assertEqual(counts_label["distinct_keep_both"], 30)
        self.assertEqual(counts_subtype["low_overlap"], 30)
        self.assertEqual(counts_subtype["mid_overlap"], 30)
        self.assertEqual(counts_subtype["polarity_flip"], 30)
        self.assertEqual(counts_subtype["same_topic_distinct"], 30)

    def test_zero_privacy_scan(self) -> None:
        raw_text = self.dataset_path.read_text(encoding="utf-8")
        for pat in PRIVACY_PATTERNS:
            match = pat.search(raw_text)
            self.assertIsNone(match, f"Potential PII detected ({pat.pattern}): {match}")

    def test_conflict_guard_unit_examples(self) -> None:
        conflict_cases = [
            ("早起必须喝一杯冰美式才能醒神", "胃反酸早就戒掉冰美式改喝热大麦茶了"),
            ("阳台上种的薄荷长得可旺了", "阳台上种的薄荷昨晚冻枯死全倒掉了"),
            ("目前在南山科技园做前端开发", "已经离开南山去张江做全栈开发了"),
        ]
        for a, b in conflict_cases:
            hit, reasons = bench.detect_polarity_or_state_conflict(a, b)
            self.assertTrue(hit, f"Expected conflict for: {a} vs {b}")
            self.assertGreater(len(reasons), 0)

        safe_paraphrase = (
            "最近老失眠半夜两三点才合眼",
            "这阵子熬夜睡不着，凌晨两三点还醒着",
        )
        hit, _ = bench.detect_polarity_or_state_conflict(*safe_paraphrase)
        self.assertFalse(hit)

    def test_exact_mcnemar_pvalue_bounds(self) -> None:
        self.assertAlmostEqual(bench.exact_mcnemar_pvalue(0, 0), 1.0)
        self.assertAlmostEqual(bench.exact_mcnemar_pvalue(5, 5), 1.0)
        p_sig = bench.exact_mcnemar_pvalue(20, 0)
        self.assertGreaterEqual(p_sig, 0.0)
        self.assertLess(p_sig, 1e-5)

    def test_offline_sim_end_to_end_isolated_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tmp_dataset = tmp / "paraphrase_dedup_120.json"
            shutil.copy2(self.dataset_path, tmp_dataset)
            out_json = tmp / "exp2b_paraphrase_results.json"
            out_md = tmp / "EXP2B_PARAPHRASE_DEDUP_REPORT.md"

            cmd = [
                sys.executable,
                str(HERE / "bench_paraphrase_dedup.py"),
                "--dataset",
                str(tmp_dataset),
                "--scale",
                "1000",
                "--offline-sim",
                "--out-json",
                str(out_json),
                "--out-md",
                str(out_md),
            ]
            proc = subprocess.run(cmd, cwd=str(tmp), capture_output=True, text=True, check=True)
            self.assertIn("provider=offline-sim", proc.stdout)

            self.assertTrue(out_json.exists())
            self.assertTrue(out_md.exists())
            report_text = out_md.read_text(encoding="utf-8")
            self.assertIn("M3_hybrid_with_conflict_guard", report_text)
            self.assertIn("Exact McNemar", report_text)

            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["corpus_size"], 1120)
            metrics = data["metrics"]
            for m_name in (
                "M0_jaccard_bruteforce",
                "M1_fts5_plus_jaccard",
                "M2_dense_cosine_only",
                "M3_hybrid_with_conflict_guard",
            ):
                self.assertIn(m_name, metrics)
                self.assertGreaterEqual(metrics[m_name]["latency_p95_ms"], metrics[m_name]["latency_p50_ms"])

            m2 = metrics["M2_dense_cosine_only"]
            m3 = metrics["M3_hybrid_with_conflict_guard"]

            self.assertGreater(m2["fatal_conflict_merge_rate"], 0.5)
            self.assertEqual(m3["fatal_conflict_merge_rate"], 0.0)
            self.assertGreater(m3["conflict_detect_recall"], 0.90)
            self.assertGreater(m3["exact_3state_accuracy"], m2["exact_3state_accuracy"])
            self.assertGreater(m3["low_overlap_recall"], metrics["M0_jaccard_bruteforce"]["low_overlap_recall"])

            for key, test_res in data["mcnemar"].items():
                p = test_res["exact_p_value"]
                self.assertGreaterEqual(p, 0.0, msg=key)
                self.assertLessEqual(p, 1.0, msg=key)


if __name__ == "__main__":
    unittest.main()
