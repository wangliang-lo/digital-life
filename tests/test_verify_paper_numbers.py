#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Isolated unit tests for verify_paper_numbers.py.
Uses only the Python standard library (unittest + tempfile).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PAPER_DIR = Path(__file__).resolve().parents[1] / "paper"
if str(PAPER_DIR) not in sys.path:
    sys.path.insert(0, str(PAPER_DIR))

import verify_paper_numbers as vpn  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _build_synthetic_repo(root: Path, mock_exp3: bool = False) -> None:
    """Create a minimal, fully consistent synthetic paper repo."""
    exp12 = {
        "experiment1": {
            "arms": {
                "A_pure_lexical_raw_overlap": {"R@1": 0.16},
                "B_hybrid_bm25_dense": {"R@1": 0.35},
                "ablation_dense_only": {"R@1": 0.56},
            }
        },
        "experiment2": {
            "rows": [
                {
                    "scale": 1000,
                    "single_write_ms": {"A_brute_force": {"p50_ms": 3.80}, "B_hybrid_fts5_1hop": {"p50_ms": 19.18}},
                    "memory_peak_mb": {"A_brute_force_total_tracemalloc": 7.52, "B_hybrid_online_total_tracemalloc": 1.56},
                },
                {
                    "scale": 30000,
                    "single_write_ms": {"A_brute_force": {"p50_ms": 103.38}, "B_hybrid_fts5_1hop": {"p50_ms": 16.72}},
                    "memory_peak_mb": {"A_brute_force_total_tracemalloc": 235.81, "B_hybrid_online_total_tracemalloc": 9.92},
                },
            ]
        },
    }
    rrf = {
        "subsets": {
            "low_overlap": {"arms": {"E_adaptive_rrf": {"R@1": 0.53}}},
            "high_overlap": {"arms": {"E_adaptive_rrf": {"R@1": 0.96}}},
            "combined": {"arms": {"E_adaptive_rrf": {"R@1": 0.6800}}},
        }
    }
    exp2b = {
        "provider": "ollama:quentinz/bge-small-zh-v1.5",
        "metrics": {
            "M2_dense_cosine_only": {"fatal_conflict_merge_rate": 0.1333, "dedup_f1": 0.6526},
            "M3_hybrid_with_conflict_guard": {"fatal_conflict_merge_rate": 0.0, "dedup_f1": 0.6813},
        },
    }
    exp3 = {
        "mode": "dry-run-mock" if mock_exp3 else "provider=ollama",
        "results": [
            {"name": "S0_all_cloud_llm", "f1": 0.8837, "trap_fp_rate_pct": 20.0},
            {"name": "S2_cascade_recall", "f1": 0.9286, "llm_call_reduction_pct": 67.5, "trap_fp_rate_pct": 0.0},
        ],
    }
    cp = {
        "aggregate": {
            "all_pass": True,
            "max_soft_forget_resurrection_rate": 0.0,
            "max_short_entity_pollution_rate": 0.0,
            "max_own_echo_false_reject_rate": 0.0,
        }
    }

    _write(root / vpn.JSON_RELPATHS["exp12"], json.dumps(exp12))
    _write(root / vpn.JSON_RELPATHS["rrf"], json.dumps(rrf))
    _write(root / vpn.JSON_RELPATHS["exp2b"], json.dumps(exp2b))
    _write(root / vpn.JSON_RELPATHS["exp3"], json.dumps(exp3))
    _write(root / vpn.JSON_RELPATHS["cross_persona"], json.dumps(cp))

    tex = (
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        "Recall: 0.16, 0.35, 0.56, Adaptive RRF 0.53, 0.96, 0.6800 \\citep{demo2026}.\n"
        "Scaling: 3.80, 103.38, 16.72, 235.81, 9.92.\n"
        "Exp2B: M2 13.33\\% vs M3 0.00\\%, F1 0.6813.\n"
        "\\begin{table}\\label{tab:replay}\\begin{tabular}{l}\n"
        "Arm 0 & [TBD] \\\\\n"
        "\\end{tabular}\\end{table}\n"
        "\\end{document}\n"
    )
    bib = "@article{demo2026,\n  title = {Demo},\n  year = {2026}\n}\n"
    proposal = (
        "Recall: 0.16, 0.35, 0.56, 0.53, 0.96, 0.6800.\n"
        "Scaling: 3.80, 103.38, 16.72, 235.81, 9.92.\n"
        "Exp2B: 13.33% vs 0.00%.\n"
    )
    _write(root / vpn.PAPER_TEX_REL, tex)
    _write(root / vpn.REFS_BIB_REL, bib)
    _write(root / vpn.PROPOSAL_REL, proposal)

    svg_payloads = {
        "fig1_architecture.svg": "<svg xmlns='http://www.w3.org/2000/svg'><text>arch</text></svg>",
        "fig2_openfish_exp1_recall.svg": "<svg xmlns='http://www.w3.org/2000/svg'><text>0.16 0.35 0.56 0.53</text></svg>",
        "fig3_openfish_exp2_scaling.svg": "<svg xmlns='http://www.w3.org/2000/svg'><text>3.80 103.38 16.72 235.81 9.92</text></svg>",
        "fig4_wild_hardening_before_after.svg": "<svg xmlns='http://www.w3.org/2000/svg'><text>hardening</text></svg>",
        "fig5_exp2b_paraphrase_vs_conflict.svg": "<svg xmlns='http://www.w3.org/2000/svg'><text>13.33% 0.00% 0.6813</text></svg>",
        "fig6_exp3_cascade_pareto.svg": "<svg xmlns='http://www.w3.org/2000/svg'><text>0.9286 67.5% 0.0% 0.8837 20.0%</text></svg>",
    }
    for name, content in svg_payloads.items():
        _write(root / vpn.FIGURES_DIR_REL / name, content)


class TestVerifyPaperNumbers(unittest.TestCase):
    def test_consistent_repo_passes_strict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_synthetic_repo(root, mock_exp3=False)
            report = vpn.run_audit(root, strict=True)
            self.assertTrue(report["ok"], msg=json.dumps(report, indent=2))
            self.assertEqual(report["summary"]["fail"], 0)
            self.assertEqual(report["summary"]["warn"], 0)
            self.assertEqual(vpn.main(["--repo-root", str(root), "--strict"]), 0)

    def test_tampered_latex_number_and_mock_marker_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_synthetic_repo(root, mock_exp3=True)
            tex_path = root / vpn.PAPER_TEX_REL
            tex_path.write_text(
                tex_path.read_text(encoding="utf-8").replace("0.6813", "0.9999"),
                encoding="utf-8",
            )
            rc = vpn.main(["--repo-root", str(root), "--strict"])
            self.assertEqual(rc, 1)
            report = vpn.run_audit(root, strict=True)
            ids = {f["check_id"] for f in report["findings"] if f["severity"] in ("FAIL", "WARN")}
            self.assertIn("C1_ANTI_MOCK", ids)
            self.assertIn("C3_DRIFT", ids)

    def test_missing_cite_and_broken_svg_xml_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_synthetic_repo(root, mock_exp3=False)
            tex_path = root / vpn.PAPER_TEX_REL
            tex_path.write_text(
                tex_path.read_text(encoding="utf-8").replace("demo2026", "missing_ref_2099"),
                encoding="utf-8",
            )
            svg_path = root / vpn.FIGURES_DIR_REL / "fig2_openfish_exp1_recall.svg"
            svg_path.write_text("<svg><unclosed></svg>", encoding="utf-8")

            report = vpn.run_audit(root, strict=False)
            self.assertFalse(report["ok"])
            ids = {f["check_id"] for f in report["findings"] if f["severity"] in ("FAIL", "WARN")}
            self.assertIn("C2_CITE", ids)
            self.assertIn("C4_SVG", ids)

    def test_privacy_guard_catches_sensitive_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _build_synthetic_repo(root, mock_exp3=False)
            fake_path = "C:\\" + "Users\\alice_example\\secret.txt"
            svg_path = root / vpn.FIGURES_DIR_REL / "fig1_architecture.svg"
            svg_path.write_text(
                f"<svg xmlns='http://www.w3.org/2000/svg'><text>{fake_path}</text></svg>",
                encoding="utf-8",
            )
            report = vpn.run_audit(root, strict=False)
            self.assertFalse(report["ok"])
            ids = {f["check_id"] for f in report["findings"] if f["severity"] in ("FAIL", "WARN")}
            self.assertIn("C5_PRIVACY", ids)

    def test_optional_real_repo_readonly_does_not_crash(self) -> None:
        candidate = Path(__file__).resolve().parents[3] / "_publish" / "xiaoyu"
        if not candidate.exists():
            self.skipTest("Optional real repo path not present in this environment.")
        report = vpn.run_audit(candidate, strict=False)
        self.assertIn("ok", report)
        self.assertIn("summary", report)


if __name__ == "__main__":
    unittest.main()
