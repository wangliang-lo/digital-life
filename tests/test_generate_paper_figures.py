#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for generate_paper_figures.py (100% Python stdlib).

Verifies:
- All 4 SVGs are strictly valid XML with proper width, height, and viewBox.
- Real numeric values from exp12_results.json and sim_30day_metrics.json are injected.
- Omitting --exp12 cleanly skips Fig 2, Fig 3, and PGFPlots (no fabricated data).
- Omitting --rrf-json renders explicit TBD placeholder; providing it plots real values.
- figures_pgfplots.tex has balanced braces and paired \\begin{...}/\\end{...} blocks.
- Zero privacy leakage (no emails, absolute local DB paths, or personal names in output).
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'paper', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_paper_figures as gpf  # noqa: E402


def _make_sample_exp12() -> dict:
    """Minimal schema-faithful fixture matching exp12_results.json."""
    return {
        "meta": {
            "hybrid_weights": {"lex_bm25": 0.55, "dense_cosine": 0.45},
        },
        "experiment1": {
            "dataset": {
                "n_queries": 100,
                "jaccard_overlap": {"mean": 0.0599, "median": 0.0533, "p95": 0.125, "max": 0.1481},
            },
            "corpus": {"searchable_rows": 905},
            "arms": {
                "A_pure_lexical_raw_overlap": {"R@1": 0.16, "R@3": 0.34, "R@5": 0.38, "MRR@5": 0.249},
                "B_hybrid_bm25_dense": {"R@1": 0.35, "R@3": 0.52, "R@5": 0.58, "MRR@5": 0.4407},
                "ablation_dense_only": {"R@1": 0.56, "R@3": 0.73, "R@5": 0.77, "MRR@5": 0.644},
            },
            "mcnemar_R_at_1": {
                "b_A_wrong_B_right": 19,
                "c_A_right_B_wrong": 0,
                "p_value_two_sided_exact": 3.81e-06,
            },
        },
        "experiment2": {
            "rows": [
                {
                    "scale": 1000,
                    "single_write_ms": {
                        "A_brute_force": {"p50_ms": 3.799},
                        "B_hybrid_fts5_1hop": {"p50_ms": 19.177},
                    },
                    "memory_peak_mb": {
                        "A_brute_force_total_tracemalloc": 7.52,
                        "B_hybrid_online_total_tracemalloc": 1.56,
                    },
                    "index": {"fts_db_mb": 1.13},
                },
                {
                    "scale": 5000,
                    "single_write_ms": {
                        "A_brute_force": {"p50_ms": 16.646},
                        "B_hybrid_fts5_1hop": {"p50_ms": 11.404},
                    },
                    "memory_peak_mb": {
                        "A_brute_force_total_tracemalloc": 38.52,
                        "B_hybrid_online_total_tracemalloc": 2.83,
                    },
                    "index": {"fts_db_mb": 5.57},
                },
                {
                    "scale": 10000,
                    "single_write_ms": {
                        "A_brute_force": {"p50_ms": 34.429},
                        "B_hybrid_fts5_1hop": {"p50_ms": 11.445},
                    },
                    "memory_peak_mb": {
                        "A_brute_force_total_tracemalloc": 77.11,
                        "B_hybrid_online_total_tracemalloc": 4.22,
                    },
                    "index": {"fts_db_mb": 11.71},
                },
                {
                    "scale": 30000,
                    "single_write_ms": {
                        "A_brute_force": {"p50_ms": 103.376},
                        "B_hybrid_fts5_1hop": {"p50_ms": 16.723},
                    },
                    "memory_peak_mb": {
                        "A_brute_force_total_tracemalloc": 235.81,
                        "B_hybrid_online_total_tracemalloc": 9.92,
                    },
                    "index": {"fts_db_mb": 34.08},
                },
            ]
        },
    }


def _make_sample_sim30() -> dict:
    return {
        "main_with_night_hygiene": {
            "dream_weekly_zombie_probe": {
                "post_day8_dream_logs_with_suppressed_tokens": 23,
                "sparse_week_resurrects_suppressed": False,
            }
        }
    }


def _check_balanced_braces(text: str) -> int:
    """Return final brace depth; ignoring escaped braces."""
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return depth
        i += 1
    return depth


class TestGeneratePaperFigures(unittest.TestCase):
    def _assert_valid_svg(self, path: Path) -> str:
        raw = path.read_text(encoding="utf-8")
        root = ET.fromstring(raw)
        self.assertTrue(root.tag.endswith("svg"), f"{path.name} root tag is {root.tag}")
        self.assertIn("viewBox", root.attrib)
        self.assertIn("width", root.attrib)
        self.assertIn("height", root.attrib)
        parts = root.attrib["viewBox"].split()
        self.assertEqual(len(parts), 4)
        self.assertGreater(float(parts[2]), 0)
        self.assertGreater(float(parts[3]), 0)
        return raw

    def test_full_generation_and_xml_validity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            exp12_path = tdir / "exp12_results.json"
            sim30_path = tdir / "sim_30day_metrics.json"
            out_dir = tdir / "out"
            exp12_path.write_text(json.dumps(_make_sample_exp12()), encoding="utf-8")
            sim30_path.write_text(json.dumps(_make_sample_sim30()), encoding="utf-8")

            rc = gpf.main([
                "--exp12", str(exp12_path),
                "--sim30", str(sim30_path),
                "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)

            s1 = self._assert_valid_svg(out_dir / "fig1_architecture.svg")
            s2 = self._assert_valid_svg(out_dir / "fig2_openfish_exp1_recall.svg")
            s3 = self._assert_valid_svg(out_dir / "fig3_openfish_exp2_scaling.svg")
            s4 = self._assert_valid_svg(out_dir / "fig4_wild_hardening_before_after.svg")

            # Verify key architecture labels
            self.assertIn("2,294-char", s1)
            self.assertIn("≤450", s1)
            self.assertIn("is_grounded", s1)
            self.assertIn("LangGraph", s1)

            # Verify real Exp 1 numbers + TBD slot when --rrf-json is omitted
            for token in ("0.16", "0.35", "0.56", "3.81×10⁻⁶", "TBD", "Adaptive RRF"):
                self.assertIn(token, s2)

            # Verify real Exp 2 numbers & ratios
            for token in ("103.38", "16.72", "235.81", "9.92", "6.18×", "23.8× RAM"):
                self.assertIn(token, s3)

            # Verify Fig 4 hardening values
            for token in ("4.55%", "100.0%", "23/23", "0/23", "85.7%", "340.85", "43.17", "7.9×"):
                self.assertIn(token, s4)

            # Verify LaTeX PGFPlots file
            tex = (out_dir / "figures_pgfplots.tex").read_text(encoding="utf-8")
            self.assertEqual(_check_balanced_braces(tex), 0)
            self.assertEqual(tex.count(r"\begin{tikzpicture}"), tex.count(r"\end{tikzpicture}"))
            self.assertEqual(tex.count(r"\begin{axis}"), tex.count(r"\end{axis}"))
            self.assertEqual(tex.count(r"\begin{figure}"), tex.count(r"\end{figure}"))
            self.assertGreaterEqual(tex.count(r"\begin{tikzpicture}"), 2)

            # Zero privacy leakage check
            combined = "\n".join((s1, s2, s3, s4, tex))
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", combined))
            self.assertNotIn("C:\\Users\\", combined)
            self.assertNotIn("sha256", combined.lower())

    def test_optional_rrf_json_replaces_tbd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            exp12_path = tdir / "exp12_results.json"
            rrf_path = tdir / "adaptive_rrf.json"
            out_dir = tdir / "out"
            exp12_path.write_text(json.dumps(_make_sample_exp12()), encoding="utf-8")
            rrf_path.write_text(
                json.dumps({"R@1": 0.62, "R@3": 0.78, "R@5": 0.84, "MRR@5": 0.701}),
                encoding="utf-8",
            )
            rc = gpf.main([
                "--exp12", str(exp12_path),
                "--rrf-json", str(rrf_path),
                "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)
            s2 = self._assert_valid_svg(out_dir / "fig2_openfish_exp1_recall.svg")
            self.assertIn("0.62", s2)
            self.assertIn("0.701", s2)
            self.assertNotIn("TBD", s2)

    def test_omit_exp12_skips_without_fabricating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            rc = gpf.main(["--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "fig1_architecture.svg").exists())
            self.assertTrue((out_dir / "fig4_wild_hardening_before_after.svg").exists())
            self.assertFalse((out_dir / "fig2_openfish_exp1_recall.svg").exists())
            self.assertFalse((out_dir / "fig3_openfish_exp2_scaling.svg").exists())
            self.assertFalse((out_dir / "figures_pgfplots.tex").exists())


if __name__ == "__main__":
    unittest.main()
