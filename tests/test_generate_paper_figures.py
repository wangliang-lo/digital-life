#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Comprehensive unit tests for generate_paper_figures.py (v2).
Uses only the Python standard library (unittest + xml.etree.ElementTree).
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

PAPER_DIR = Path(__file__).resolve().parents[1] / "paper"
if str(PAPER_DIR) not in sys.path:
    sys.path.insert(0, str(PAPER_DIR))

import generate_paper_figures as gpf  # noqa: E402


def _make_sample_exp12() -> dict:
    return {
        "meta": {"hybrid_weights": {"lex_bm25": 0.55, "dense_cosine": 0.45}},
        "experiment1": {
            "dataset": {"n_queries": 40, "jaccard_overlap": {"mean": 0.0812}},
            "corpus": {"searchable_rows": 1200},
            "mcnemar_R_at_1": {
                "p_value_two_sided_exact": 0.0005,
                "b_A_wrong_B_right": 14,
                "c_A_right_B_wrong": 1,
            },
            "arms": {
                "A_pure_lexical_raw_overlap": {"R@1": 0.05, "R@3": 0.10, "R@5": 0.15, "MRR@5": 0.08},
                "B_hybrid_bm25_dense": {"R@1": 0.35, "R@3": 0.52, "R@5": 0.60, "MRR@5": 0.44},
                "ablation_dense_only": {"R@1": 0.56, "R@3": 0.72, "R@5": 0.78, "MRR@5": 0.64},
            },
        },
        "experiment2": {
            "rows": [
                {
                    "scale": 1000,
                    "single_write_ms": {"A_brute_force": {"p50_ms": 3.2}, "B_hybrid_fts5_1hop": {"p50_ms": 2.9}},
                    "memory_peak_mb": {"A_brute_force_total_tracemalloc": 8.4, "B_hybrid_online_total_tracemalloc": 3.1},
                    "index": {"fts_db_mb": 1.2},
                },
                {
                    "scale": 5000,
                    "single_write_ms": {"A_brute_force": {"p50_ms": 17.5}, "B_hybrid_fts5_1hop": {"p50_ms": 5.4}},
                    "memory_peak_mb": {"A_brute_force_total_tracemalloc": 40.2, "B_hybrid_online_total_tracemalloc": 4.2},
                    "index": {"fts_db_mb": 5.8},
                },
                {
                    "scale": 10000,
                    "single_write_ms": {"A_brute_force": {"p50_ms": 36.1}, "B_hybrid_fts5_1hop": {"p50_ms": 6.8}},
                    "memory_peak_mb": {"A_brute_force_total_tracemalloc": 81.0, "B_hybrid_online_total_tracemalloc": 5.1},
                    "index": {"fts_db_mb": 11.4},
                },
                {
                    "scale": 30000,
                    "single_write_ms": {"A_brute_force": {"p50_ms": 108.4}, "B_hybrid_fts5_1hop": {"p50_ms": 8.2}},
                    "memory_peak_mb": {"A_brute_force_total_tracemalloc": 241.5, "B_hybrid_online_total_tracemalloc": 7.4},
                    "index": {"fts_db_mb": 34.2},
                },
            ]
        },
    }


def _make_sample_exp2b() -> dict:
    return {
        "experiment": "Exp2B_Paraphrase_Dedup_vs_Polarity_Conflict",
        "provider": "ollama:quentinz/bge-small-zh-v1.5",
        "dataset": "paraphrase_dedup_120.json",
        "n_test_pairs": 120,
        "n_distractors": 1000,
        "corpus_size": 1120,
        "thresholds": {"jaccard_tau": 0.5, "dense_tau": 0.78, "hybrid_tau": 0.72, "fts_top_k": 30},
        "metrics": {
            "M0_jaccard_bruteforce": {
                "dedup_f1": 0.1231,
                "exact_3state_accuracy": 0.2833,
                "fatal_conflict_merge_count": 1,
                "fatal_conflict_merge_rate": 0.0333,
            },
            "M1_fts5_plus_jaccard": {
                "dedup_f1": 0.1231,
                "exact_3state_accuracy": 0.2833,
                "fatal_conflict_merge_count": 1,
                "fatal_conflict_merge_rate": 0.0333,
            },
            "M2_dense_cosine_only": {
                "dedup_f1": 0.6526,
                "exact_3state_accuracy": 0.5083,
                "fatal_conflict_merge_count": 4,
                "fatal_conflict_merge_rate": 0.1333,
            },
            "M3_hybrid_with_conflict_guard": {
                "dedup_f1": 0.6813,
                "exact_3state_accuracy": 0.6083,
                "fatal_conflict_merge_count": 0,
                "fatal_conflict_merge_rate": 0.0,
            },
        },
        "mcnemar": {
            "M3_vs_M2_dense_cosine_only_3state": {
                "m3_only_correct": 15,
                "baseline_only_correct": 3,
                "exact_p_value": 0.00753784,
            },
            "M3_vs_M2_conflict_protection": {
                "m3_only_safe": 4,
                "m2_only_safe": 0,
                "exact_p_value": 0.125,
            },
        },
    }


def _make_sample_exp3(mode: str = "dry-run-mock", provider: str = "", model: str = "") -> dict:
    payload = {
        "mode": mode,
        "gold_path": "cascade_gold_120.json",
        "results": [
            {"name": "S0_all_cloud_llm", "total_items": 120, "llm_calls": 120, "llm_call_reduction_pct": 0.0, "f1": 0.9773, "trap_fp_rate_pct": 0.0, "stage0_filtered": 0},
            {"name": "S1_pure_rules_only", "total_items": 120, "llm_calls": 0, "llm_call_reduction_pct": 100.0, "f1": 0.6154, "trap_fp_rate_pct": 0.0, "stage0_filtered": 0},
            {"name": "S2_cascade_ultra_strict", "total_items": 120, "llm_calls": 9, "llm_call_reduction_pct": 92.5, "f1": 0.6154, "trap_fp_rate_pct": 0.0, "stage0_filtered": 99},
            {"name": "S2_cascade_strict", "total_items": 120, "llm_calls": 9, "llm_call_reduction_pct": 92.5, "f1": 0.7671, "trap_fp_rate_pct": 0.0, "stage0_filtered": 91},
            {"name": "S2_cascade_balanced", "total_items": 120, "llm_calls": 25, "llm_call_reduction_pct": 79.17, "f1": 0.9773, "trap_fp_rate_pct": 0.0, "stage0_filtered": 75},
            {"name": "S2_cascade_recall", "total_items": 120, "llm_calls": 34, "llm_call_reduction_pct": 71.67, "f1": 0.9773, "trap_fp_rate_pct": 0.0, "stage0_filtered": 66},
            {"name": "S2_cascade_wide", "total_items": 120, "llm_calls": 72, "llm_call_reduction_pct": 40.0, "f1": 0.9773, "trap_fp_rate_pct": 0.0, "stage0_filtered": 28},
            {"name": "S3_local_ollama_only", "total_items": 120, "llm_calls": 47, "llm_call_reduction_pct": 60.83, "f1": 0.9024, "trap_fp_rate_pct": 0.0, "stage0_filtered": 73},
        ],
    }
    if provider:
        payload["provider"] = provider
    if model:
        payload["model"] = model
    return payload


def _check_brace_balance(text: str) -> int:
    """Count unmatched '{' - '}' ignoring TeX comment lines and escaped braces."""
    balance = 0
    for line in text.splitlines():
        # Strip unescaped % comments
        cleaned = re.sub(r"(?<!\\)%.*$", "", line)
        cleaned = cleaned.replace(r"\{", "").replace(r"\}", "")
        balance += cleaned.count("{") - cleaned.count("}")
    return balance


def _assert_valid_svg(testcase: unittest.TestCase, path: Path) -> str:
    testcase.assertTrue(path.exists(), f"Missing SVG: {path}")
    content = path.read_text(encoding="utf-8")
    root = ET.fromstring(content)
    testcase.assertTrue(root.tag.endswith("svg"), f"Root tag is not svg: {root.tag}")
    return content


class TestGeneratePaperFiguresV2(unittest.TestCase):
    def test_full_run_generates_valid_fig1_to_fig6_and_balanced_pgfplots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_exp12 = tdir / "exp12.json"
            p_exp2b = tdir / "exp2b.json"
            p_exp3 = tdir / "exp3.json"
            out_dir = tdir / "out"

            p_exp12.write_text(json.dumps(_make_sample_exp12()), encoding="utf-8")
            p_exp2b.write_text(json.dumps(_make_sample_exp2b()), encoding="utf-8")
            p_exp3.write_text(json.dumps(_make_sample_exp3(mode="dry-run-mock")), encoding="utf-8")

            rc = gpf.main([
                "--exp12", str(p_exp12),
                "--exp2b", str(p_exp2b),
                "--exp3", str(p_exp3),
                "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)

            expected_svgs = [
                "fig1_architecture.svg",
                "fig2_openfish_exp1_recall.svg",
                "fig3_openfish_exp2_scaling.svg",
                "fig4_wild_hardening_before_after.svg",
                "fig5_exp2b_paraphrase_vs_conflict.svg",
                "fig6_exp3_cascade_pareto.svg",
            ]
            for name in expected_svgs:
                svg_text = _assert_valid_svg(self, out_dir / name)
                # Zero privacy leaks
                self.assertNotIn("C:\\Users\\", svg_text)
                self.assertNotRegex(svg_text, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

            # Verify Fig 5 key metrics & McNemar annotation
            f5_text = (out_dir / "fig5_exp2b_paraphrase_vs_conflict.svg").read_text(encoding="utf-8")
            self.assertIn("13.3%", f5_text)
            self.assertIn("(4/30)", f5_text)
            self.assertIn("0.0%", f5_text)
            self.assertIn("(0/30)", f5_text)
            self.assertIn("0.0075", f5_text)

            # Verify Fig 6 mock subtitle warning & balanced highlight
            f6_text = (out_dir / "fig6_exp3_cascade_pareto.svg").read_text(encoding="utf-8")
            self.assertIn("(dry-run-mock)", f6_text)
            self.assertIn("S2_cascade_balanced", f6_text)
            self.assertIn("79.2%", f6_text)
            self.assertIn("Trap FP: 0.0%", f6_text)

            # Verify PGFPlots output contains Fig 2, 3, 5, 6 and balanced braces
            ftex = out_dir / "figures_pgfplots.tex"
            self.assertTrue(ftex.exists())
            tex_text = ftex.read_text(encoding="utf-8")
            for label in (
                "fig:openfish-exp1",
                "fig:openfish-exp2",
                "fig:exp2b-paraphrase",
                "fig:exp3-cascade-pareto",
            ):
                self.assertIn(label, tex_text)
            self.assertEqual(_check_brace_balance(tex_text), 0, "Unbalanced braces in figures_pgfplots.tex")
            self.assertNotIn("C:\\Users\\", tex_text)
            self.assertIn("(dry-run-mock)", tex_text)

    def test_omitted_args_skip_without_fabrication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            rc = gpf.main(["--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)

            _assert_valid_svg(self, out_dir / "fig1_architecture.svg")
            _assert_valid_svg(self, out_dir / "fig4_wild_hardening_before_after.svg")

            for skipped in (
                "fig2_openfish_exp1_recall.svg",
                "fig3_openfish_exp2_scaling.svg",
                "fig5_exp2b_paraphrase_vs_conflict.svg",
                "fig6_exp3_cascade_pareto.svg",
                "figures_pgfplots.tex",
            ):
                self.assertFalse((out_dir / skipped).exists(), f"Should have skipped {skipped}")

    def test_exp3_live_model_label_replaces_mock_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_exp3 = tdir / "exp3_live.json"
            out_dir = tdir / "out"
            p_exp3.write_text(
                json.dumps(_make_sample_exp3(mode="live", provider="ollama", model="qwen2.5:14b")),
                encoding="utf-8",
            )
            rc = gpf.main(["--exp3", str(p_exp3), "--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)

            f6_text = _assert_valid_svg(self, out_dir / "fig6_exp3_cascade_pareto.svg")
            self.assertNotIn("(dry-run-mock)", f6_text)
            self.assertIn("qwen2.5:14b", f6_text)
            self.assertIn("ollama", f6_text)

            tex_text = (out_dir / "figures_pgfplots.tex").read_text(encoding="utf-8")
            self.assertNotIn("(dry-run-mock)", tex_text)
            self.assertIn("qwen2.5:14b", tex_text)
            self.assertEqual(_check_brace_balance(tex_text), 0)

    def test_exp2b_only_still_generates_fig5_and_pgfplots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_exp2b = tdir / "exp2b.json"
            out_dir = tdir / "out"
            p_exp2b.write_text(json.dumps(_make_sample_exp2b()), encoding="utf-8")

            rc = gpf.main(["--exp2b", str(p_exp2b), "--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)

            _assert_valid_svg(self, out_dir / "fig5_exp2b_paraphrase_vs_conflict.svg")
            self.assertFalse((out_dir / "fig2_openfish_exp1_recall.svg").exists())
            self.assertFalse((out_dir / "fig6_exp3_cascade_pareto.svg").exists())

            tex_text = (out_dir / "figures_pgfplots.tex").read_text(encoding="utf-8")
            self.assertIn("fig:exp2b-paraphrase", tex_text)
            self.assertNotIn("fig:openfish-exp1", tex_text)
            self.assertEqual(_check_brace_balance(tex_text), 0)


if __name__ == "__main__":
    unittest.main()
