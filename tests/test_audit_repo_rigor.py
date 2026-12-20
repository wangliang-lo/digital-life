#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated unit tests for audit_repo_rigor.py using tempfile.TemporaryDirectory()."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
SCRIPT_DIR = _HERE if (_HERE / "audit_repo_rigor.py").exists() else _HERE.parent / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import audit_repo_rigor as audit  # noqa: E402


def build_clean_repo(root: Path) -> None:
    """Populate a minimal synthetic repository that passes all R1-R5 checks."""
    (root / "paper").mkdir(parents=True, exist_ok=True)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "benchmarks" / "longitudinal_53day").mkdir(parents=True, exist_ok=True)
    (root / "benchmarks" / "holdout_dirty").mkdir(parents=True, exist_ok=True)

    (root / "paper" / "paper_arxiv.tex").write_text(
        "% Comment mentioning [TBD] is allowed\n"
        "\\section{Results}\n"
        "All metrics are verified from benchmark JSON artifacts.\n",
        encoding="utf-8",
    )
    (root / "paper" / "appendix_arxiv.tex").write_text(
        "\\section{Appendix}\nClean appendix without placeholders.\n",
        encoding="utf-8",
    )

    (root / "benchmarks" / "longitudinal_53day" / "growth_53day_telemetry.json").write_text(
        json.dumps(
            {
                "memory_dynamics": {
                    "total_books": 100,
                    "access_count_available": False,
                    "high_access_count": 0,
                    "access_count_stats": {"count": 0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "p99": 0.0},
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (root / "benchmarks" / "longitudinal_53day" / "GROWTH_53DAY_REPORT.md").write_text(
        "# Telemetry Report\n\n"
        "- **高访问记忆（`access_count >= 3`）**：N/A（数据库缺少 `access_count` 列）\n",
        encoding="utf-8",
    )

    (root / "benchmarks" / "holdout_dirty" / "holdout_dirty_dual_track_results.json").write_text(
        json.dumps(
            {
                "mcnemar": {
                    "S2_cascade_balanced vs S0_all_llm": {"p_value_two_tailed": 0.04},
                    "S2_cascade_balanced vs S1_pure_rules": {"p_value_two_tailed": 0.25},
                    "S1_pure_rules vs S0_all_llm": {"p_value_two_tailed": 0.001},
                },
                "results": [
                    {"name": "S0_all_llm", "accuracy": 0.68, "tp": 6, "fp": 28, "fn": 4, "tn": 62},
                    {"name": "S1_pure_rules", "accuracy": 0.92, "tp": 2, "fp": 0, "fn": 8, "tn": 90},
                    {"name": "S2_cascade_balanced", "accuracy": 0.89, "tp": 4, "fp": 5, "fn": 6, "tn": 85},
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (root / "benchmarks" / "holdout_dirty" / "HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md").write_text(
        "# Holdout Report\n\n"
        "| 策略 | Acc | Precision | Recall | F1 |\n"
        "|---|---:|---:|---:|---:|\n"
        "| `S0_all_llm` | 0.680 | 0.176 | 0.600 | 0.273 |\n",
        encoding="utf-8",
    )

    (root / "docs" / "guide.md").write_text("# Guide\n\nSee [README](../README.md).\n", encoding="utf-8")
    ext_url = "ht" + "tps://example.org/docs"
    (root / "README.md").write_text(
        f"# Demo Repo\n\n"
        f"- [Guide](docs/guide.md)\n"
        f"- [External]({ext_url})\n"
        f"- [Anchor](#overview)\n",
        encoding="utf-8",
    )


def _run_cli(repo_root: Path, *extra: str) -> tuple[int, dict]:
    script_path = SCRIPT_DIR / "audit_repo_rigor.py"
    proc = subprocess.run(
        [sys.executable, str(script_path), "--repo-root", str(repo_root), "--json", *extra],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


def _failed_ids(report: dict) -> set[str]:
    return {f["check_id"] for f in report["findings"] if f["severity"] == "FAIL"}


class TestAuditRepoRigor(unittest.TestCase):
    def test_clean_repo_passes_exit_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_clean_repo(root)
            rc, report = _run_cli(root, "--strict")
            self.assertEqual(rc, 0, msg=json.dumps(report, ensure_ascii=False, indent=2))
            self.assertTrue(report["ok"])
            self.assertEqual(report["summary"]["fail"], 0)
            self.assertEqual(report["summary"]["warn"], 0)

    def test_r1_catches_tbd_in_paper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_clean_repo(root)
            p = root / "paper" / "paper_arxiv.tex"
            p.write_text(p.read_text(encoding="utf-8") + "\nLatency speedup is [TBD].\n", encoding="utf-8")
            rc, report = _run_cli(root)
            self.assertEqual(rc, 1)
            self.assertIn("R1_ZERO_TBD", _failed_ids(report))

    def test_r2_catches_silent_zero_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_clean_repo(root)
            p = root / "benchmarks" / "longitudinal_53day" / "GROWTH_53DAY_REPORT.md"
            p.write_text(
                "# Telemetry Report\n\n"
                "- **高访问记忆（`access_count >= 3`）**：`0`（占比 `0.00%`）\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(root)
            self.assertEqual(rc, 1)
            self.assertIn("R2_SILENT_ZERO", _failed_ids(report))

    def test_r3_catches_missing_mcnemar_and_acc_column(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_clean_repo(root)
            jpath = root / "benchmarks" / "holdout_dirty" / "holdout_dirty_dual_track_results.json"
            data = json.loads(jpath.read_text(encoding="utf-8"))
            del data["mcnemar"]["S2_cascade_balanced vs S1_pure_rules"]
            jpath.write_text(json.dumps(data), encoding="utf-8")

            mpath = root / "benchmarks" / "holdout_dirty" / "HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md"
            mpath.write_text(
                "# Holdout Report\n\n"
                "| 策略 | Precision | Recall | F1 |\n"
                "|---|---:|---:|---:|\n"
                "| `S0_all_llm` | 0.176 | 0.600 | 0.273 |\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(root)
            self.assertEqual(rc, 1)
            r3_fails = [f for f in report["findings"] if f["check_id"] == "R3_HOLDOUT_STATS" and f["severity"] == "FAIL"]
            self.assertEqual(len(r3_fails), 2)

    def test_r4_catches_broken_relative_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_clean_repo(root)
            readme = root / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\n- [Missing](docs/does_not_exist.md)\n", encoding="utf-8")
            rc, report = _run_cli(root)
            self.assertEqual(rc, 1)
            self.assertIn("R4_LINKS", _failed_ids(report))

    def test_r5_catches_legacy_hype_claim_and_privacy_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_clean_repo(root)
            readme = root / "README.md"
            fake_path = "C:\\" + "Users\\Alice\\secret"
            readme.write_text(
                readme.read_text(encoding="utf-8")
                + f"\nAchieves 27.6× faster lookup on local files under {fake_path}.\n",
                encoding="utf-8",
            )
            rc, report = _run_cli(root)
            self.assertEqual(rc, 1)
            failed = _failed_ids(report)
            self.assertIn("R5_ANTI_HYPE", failed)
            self.assertIn("R5_PRIVACY", failed)


if __name__ == "__main__":
    unittest.main()
