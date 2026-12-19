#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for prepare_release_bundle.py (100% isolated with TemporaryDirectory)."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import prepare_release_bundle as prb  # noqa: E402


def _create_minimal_repo(root: Path) -> None:
    # 1. Zero-dependency pyproject.toml
    pyproj = root / "packages" / "biomimetic_memory" / "pyproject.toml"
    pyproj.parent.mkdir(parents=True, exist_ok=True)
    pyproj.write_text(
        '[project]\nname = "biomimetic-memory"\nversion = "0.1.0"\ndependencies = []\n',
        encoding="utf-8",
    )

    # 2. Core paper files (pure ASCII, no control chars)
    paper_dir = root / "paper"
    fig_dir = paper_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    (paper_dir / "paper_arxiv.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\nHello benchmark.\n\\end{document}\n",
        encoding="utf-8",
    )
    (paper_dir / "appendix_arxiv.tex").write_text(
        "\\section{Appendix}\nDetails here.\n",
        encoding="utf-8",
    )
    (paper_dir / "references.bib").write_text(
        "@article{demo2026,\n  title={Demo},\n  year={2026}\n}\n",
        encoding="utf-8",
    )
    (fig_dir / "fig1_architecture.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="40"><rect width="100" height="40"/></svg>\n',
        encoding="utf-8",
    )
    (fig_dir / "figures_pgfplots.tex").write_text(
        "% PGFPlots placeholder\n\\begin{tikzpicture}\\end{tikzpicture}\n",
        encoding="utf-8",
    )

    # 3. 5 clean benchmark JSON files (no mock markers)
    for key, rel in prb.BENCHMARK_JSON_RELPATHS.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if key == "exp3":
            payload = {
                "provider": "ollama",
                "results": [
                    {
                        "name": "S2_cascade_recall",
                        "f1": 0.929,
                        "llm_call_reduction_pct": 67.5,
                        "trap_fp_rate_pct": 0.0,
                    }
                ],
            }
        else:
            payload = {"provider": "ollama", "ok": True}
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")


class TestPrepareReleaseBundle(unittest.TestCase):
    def test_valid_bundle_zip_manifest_and_notes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repo = tmp / "repo"
            out_dir = tmp / "dist"
            _create_minimal_repo(repo)

            rc, summary = prb.create_bundle(
                repo_root=repo,
                out_dir=out_dir,
                version="v0.2.0",
                dry_run=False,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(summary["ok"])

            zip_path = out_dir / "overleaf_submission_bundle.zip"
            manifest_path = out_dir / "RELEASE_MANIFEST.json"
            notes_path = out_dir / "GITHUB_RELEASE_NOTES.md"
            self.assertTrue(zip_path.is_file())
            self.assertTrue(manifest_path.is_file())
            self.assertTrue(notes_path.is_file())

            # ZIP integrity
            with zipfile.ZipFile(zip_path, "r") as zf:
                self.assertIsNone(zf.testzip())
                names = set(zf.namelist())
                self.assertIn("paper_arxiv.tex", names)
                self.assertIn("references.bib", names)
                self.assertIn("appendix_arxiv.tex", names)
                self.assertIn("figures/fig1_architecture.svg", names)
                self.assertIn("figures/figures_pgfplots.tex", names)
                self.assertIn("OVERLEAF_README.txt", names)

                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                self.assertEqual(manifest["version"], "v0.2.0")
                actual_zip_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
                self.assertEqual(manifest["bundle_zip"]["sha256"], actual_zip_sha)
                for item in manifest["files"]:
                    entry_bytes = zf.read(item["arcname"])
                    self.assertEqual(len(entry_bytes), item["bytes"])
                    self.assertEqual(hashlib.sha256(entry_bytes).hexdigest(), item["sha256"])

            notes_text = notes_path.read_text(encoding="utf-8")
            self.assertIn("v0.2.0", notes_text)
            self.assertIn("pip install", notes_text)
            self.assertIn("S2_cascade_recall", notes_text)

    def test_dry_run_writes_no_zip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repo = tmp / "repo"
            out_dir = tmp / "dist"
            _create_minimal_repo(repo)

            rc, summary = prb.create_bundle(
                repo_root=repo,
                out_dir=out_dir,
                version="v0.2.0",
                dry_run=True,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(summary["ok"])
            self.assertTrue(summary["dry_run"])
            self.assertFalse((out_dir / "overleaf_submission_bundle.zip").exists())

    def test_rejects_privacy_leak_and_control_char(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repo = tmp / "repo"
            out_dir = tmp / "dist"
            _create_minimal_repo(repo)

            # Construct synthetic privacy path & control char via concatenation
            bad_path = "C:" + "\\Users\\" + "someone\\secret.txt"
            tex = repo / "paper" / "paper_arxiv.tex"
            tex.write_text(
                "\\documentclass{article}\n\\begin{document}\n"
                + bad_path
                + "\n"
                + chr(0x08)
                + "\n\\end{document}\n",
                encoding="utf-8",
            )

            rc, summary = prb.create_bundle(
                repo_root=repo,
                out_dir=out_dir,
                version="v0.2.0",
                dry_run=False,
            )
            self.assertNotEqual(rc, 0)
            self.assertFalse(summary["ok"])
            self.assertFalse((out_dir / "overleaf_submission_bundle.zip").exists())

    def test_rejects_mock_marker_in_benchmark_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            repo = tmp / "repo"
            out_dir = tmp / "dist"
            _create_minimal_repo(repo)

            bad_json = repo / prb.BENCHMARK_JSON_RELPATHS["exp3"]
            bad_json.write_text(
                json.dumps({"mode": "dry-run-mock", "results": []}),
                encoding="utf-8",
            )

            rc, summary = prb.create_bundle(
                repo_root=repo,
                out_dir=out_dir,
                version="v0.2.0",
                dry_run=False,
            )
            self.assertNotEqual(rc, 0)
            self.assertFalse(summary["ok"])
            self.assertFalse((out_dir / "overleaf_submission_bundle.zip").exists())

    def test_real_public_repo_dry_run_if_available(self) -> None:
        # Optional check when invoked against the real public repo layout
        candidate = Path(__file__).resolve().parents[3] / "_publish" / "xiaoyu"
        if not candidate.is_dir():
            self.skipTest("Real public repo root not adjacent to test runner")
        with tempfile.TemporaryDirectory() as td:
            rc, summary = prb.create_bundle(
                repo_root=candidate,
                out_dir=Path(td) / "dist",
                version="v0.2.0",
                dry_run=True,
            )
            self.assertIsInstance(summary["checks"], list)
            self.assertEqual(len(summary["checks"]), 4)
            # Only verify dry-run never emits a zip regardless of findings
            self.assertFalse((Path(td) / "dist" / "overleaf_submission_bundle.zip").exists())
            self.assertIn(rc, (0, 1))


if __name__ == "__main__":
    unittest.main()
