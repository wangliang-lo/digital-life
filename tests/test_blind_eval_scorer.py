#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for blind_eval_scorer.py and blind_eval_workbench.html."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1] / "benchmarks" / "blind_eval"
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import blind_eval_scorer as bes  # noqa: E402


class TestStatistics(unittest.TestCase):
    def test_cohens_kappa_perfect(self) -> None:
        a = ["A", "B", "C", "A", "B", "D"]
        self.assertAlmostEqual(bes.cohens_kappa(a, a), 1.0, places=9)

    def test_cohens_kappa_chance(self) -> None:
        # 2x2 independent balanced marginals -> p_o = 0.5, p_e = 0.5 -> kappa = 0.0
        a = ["A", "A", "B", "B"]
        b = ["A", "B", "A", "B"]
        self.assertAlmostEqual(bes.cohens_kappa(a, b), 0.0, places=9)

    def test_cohens_kappa_moderate_hand_calc(self) -> None:
        # Matrix: (A,A)=3, (A,B)=1, (B,A)=1, (B,B)=3 -> n=8
        # p_o = 6/8 = 0.75; p_e = 0.5*0.5 + 0.5*0.5 = 0.5; kappa = (0.75-0.5)/0.5 = 0.5
        a = ["A", "A", "A", "A", "B", "B", "B", "B"]
        b = ["A", "A", "A", "B", "A", "B", "B", "B"]
        self.assertAlmostEqual(bes.cohens_kappa(a, b), 0.5, places=9)

    def test_fleiss_kappa_perfect(self) -> None:
        mat = [
            [3, 0, 0, 0],
            [0, 3, 0, 0],
            [0, 0, 3, 0],
            [0, 0, 0, 3],
        ]
        self.assertAlmostEqual(bes.fleiss_kappa(mat), 1.0, places=9)

    def test_fleiss_kappa_random_negative_or_zero(self) -> None:
        # Complete disagreement across 3 raters and 3 categories -> P_i = 0, P_e = 1/3 -> kappa = -0.5
        mat = [
            [1, 1, 1],
            [1, 1, 1],
            [1, 1, 1],
        ]
        self.assertAlmostEqual(bes.fleiss_kappa(mat), -0.5, places=9)

    def test_fleiss_kappa_hand_calculated_moderate(self) -> None:
        # 4 items, 3 raters, 2 categories:
        # [3,0] -> P_1=1.0; [2,1] -> P_2=1/3; [1,2] -> P_3=1/3; [0,3] -> P_4=1.0
        # P_bar = (1 + 1/3 + 1/3 + 1)/4 = 2/3
        # p_j = [6/12, 6/12] = [0.5, 0.5] -> P_e = 0.5
        # kappa = (2/3 - 1/2) / (1 - 1/2) = 1/3
        mat = [[3, 0], [2, 1], [1, 2], [0, 3]]
        self.assertAlmostEqual(bes.fleiss_kappa(mat), 1.0 / 3.0, places=9)

    def test_krippendorff_alpha_ordinal_perfect_and_disagree(self) -> None:
        perfect = [[5, 5, 5], [3, 3, 3], [1, 1, 1], [4, 4, 4]]
        self.assertAlmostEqual(bes.krippendorff_alpha_ordinal(perfect), 1.0, places=9)

        disagree = [[1, 5], [5, 1], [1, 5], [5, 1]]
        self.assertLess(bes.krippendorff_alpha_ordinal(disagree), 0.0)

    def test_wilson_ci_numerical(self) -> None:
        # 0/10 -> low=0.0, high≈0.2775
        lo0, hi0 = bes.wilson_ci(0, 10)
        self.assertAlmostEqual(lo0, 0.0, places=6)
        self.assertAlmostEqual(hi0, 0.277533, places=4)

        # 10/10 -> low≈0.7225, high=1.0
        lo1, hi1 = bes.wilson_ci(10, 10)
        self.assertAlmostEqual(lo1, 0.722467, places=4)
        self.assertAlmostEqual(hi1, 1.0, places=6)

        # 5/10 -> symmetric around 0.5: [0.2366, 0.7634]
        lo5, hi5 = bes.wilson_ci(5, 10)
        self.assertAlmostEqual(lo5, 0.236593, places=4)
        self.assertAlmostEqual(hi5, 0.763407, places=4)

        # 0/0 -> (0.0, 0.0)
        self.assertEqual(bes.wilson_ci(0, 0), (0.0, 0.0))

    def test_exact_mcnemar_and_holm(self) -> None:
        self.assertAlmostEqual(bes.exact_mcnemar_test(0, 0), 1.0, places=9)
        # b=10, c=0 -> 2 * (1/1024) = 1/512
        self.assertAlmostEqual(bes.exact_mcnemar_test(10, 0), 1.0 / 512.0, places=9)
        adj = bes.holm_bonferroni({"p1": 0.01, "p2": 0.02, "p3": 0.03})
        self.assertAlmostEqual(adj["p1"], 0.03, places=6)
        self.assertAlmostEqual(adj["p2"], 0.04, places=6)
        self.assertAlmostEqual(adj["p3"], 0.04, places=6)


class TestUnblindingAndEndToEnd(unittest.TestCase):
    def test_unblinding_mapping_no_cross_wire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            key_path = td / "key.json"
            key_path.write_text(
                json.dumps({
                    "mapping": {
                        "System A": "bare",
                        "System B": "xiaoyu",
                    }
                }),
                encoding="utf-8",
            )
            r_scores_xiaoyu = {dk: 5 for dk in bes.DIM_KEYS}
            r_scores_bare = {dk: 1 for dk in bes.DIM_KEYS}
            r_paths: list[Path] = []
            for idx in (1, 2):
                rp = td / f"r{idx}.jsonl"
                rows = [
                    {
                        "annotator_id": f"r{idx}",
                        "probe_id": f"P-{i:03d}",
                        "scores": {
                            "System A": r_scores_bare,
                            "System B": r_scores_xiaoyu,
                        },
                        "preferred_system": "System B",
                    }
                    for i in range(1, 5)
                ]
                rp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
                r_paths.append(rp)

            out_dir = td / "out"
            summary = bes.score_ratings(r_paths, key_path, out_dir)
            self.assertAlmostEqual(summary["systems"]["xiaoyu"]["total_mean_out_of_50"], 50.0, places=6)
            self.assertAlmostEqual(summary["systems"]["bare"]["total_mean_out_of_50"], 10.0, places=6)
            self.assertAlmostEqual(summary["systems"]["xiaoyu"]["win_rate"], 1.0, places=6)
            self.assertAlmostEqual(summary["systems"]["bare"]["win_rate"], 0.0, places=6)
            self.assertAlmostEqual(summary["agreement"]["fleiss_kappa"], 1.0, places=6)
            self.assertTrue(summary["agreement"]["passed_kappa_gate"])
            self.assertFalse(summary["is_synthetic_demo"])

    def test_duplicate_key_mapping_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "bad_key.json"
            key_path.write_text(json.dumps({"mapping": {"System A": "bare", "System B": "bare"}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                bes.load_key_mapping(key_path)

    def test_e2e_make_demo_pack_and_score_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            demo_dir = td / "demo"
            out_dir = td / "scored"
            script = str(_HERE / "blind_eval_scorer.py")

            proc_demo = subprocess.run(
                [sys.executable, script, "make-demo-pack", "--out-dir", str(demo_dir)],
                capture_output=True,
                text=True,
                check=True,
            )
            demo_info = json.loads(proc_demo.stdout)
            self.assertTrue(demo_info["is_synthetic_demo"])
            self.assertEqual(demo_info["n_items"], 12)
            self.assertEqual(len(demo_info["ratings"]), 3)

            subprocess.run(
                [
                    sys.executable,
                    script,
                    "score",
                    "--ratings",
                    *demo_info["ratings"],
                    "--key",
                    demo_info["key"],
                    "--out-dir",
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                check=True,
            )

            summary_path = out_dir / "blind_eval_summary.json"
            md_path = out_dir / "BLIND_EVAL_REPORT.md"
            tex_path = out_dir / "blind_eval_table.tex"
            self.assertTrue(summary_path.exists())
            self.assertTrue(md_path.exists())
            self.assertTrue(tex_path.exists())

            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertTrue(summary["is_synthetic_demo"])
            self.assertIn("SYNTHETIC DEMO", summary["data_provenance"])
            self.assertEqual(set(summary["systems"].keys()), {"bare", "rag", "openfish_v1", "xiaoyu"})

            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("SYNTHETIC DEMO — NOT HUMAN DATA", md_text)
            self.assertIn("Fleiss' κ", md_text)
            self.assertIn("Wilson 95% CI", md_text)

            tex_text = tex_path.read_text(encoding="utf-8")
            self.assertIn("SYNTHETIC DEMO -- NOT HUMAN DATA", tex_text)
            self.assertIn("\\toprule", tex_text)
            self.assertIn("\\bottomrule", tex_text)
            # LaTeX table should be pure ASCII friendly
            self.assertTrue(all(ord(ch) < 128 for ch in tex_text))


class TestWorkbenchHtml(unittest.TestCase):
    def test_workbench_html_zero_cdn_and_privacy_clean(self) -> None:
        html_path = _HERE / "blind_eval_workbench.html"
        self.assertTrue(html_path.exists())
        text = html_path.read_text(encoding="utf-8")

        self.assertIn("<!DOCTYPE html>", text)
        self.assertIn("</html>", text)
        self.assertIn("localStorage", text)
        self.assertIn("ratings_", text)

        # Zero external HTTP/HTTPS URLs or CDN references
        urls = re.findall(r"https?://[^\s\"'<>]+", text, flags=re.IGNORECASE)
        self.assertEqual(urls, [], f"Found forbidden external URLs: {urls}")

        # Zero privacy / sensitive leaks
        forbidden_tokens = [
            "wechat_" + "bridge",
            "C:\\" + "Users",
            "C:\\" + "aihuman",
            "C:/" + "Users",
            "C:/" + "aihuman",
        ]
        for tok in forbidden_tokens:
            self.assertNotIn(tok, text, f"Found forbidden token: {tok}")

        ipv4_hits = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text)
        self.assertEqual(ipv4_hits, [], f"Found IPv4 literal: {ipv4_hits}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
