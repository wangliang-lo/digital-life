#!/usr/bin/env python3
"""Cross-runtime Python <-> Node.js parity tests for OpenFish v2 PR kit.

Pure Python standard library (`unittest`). If `node` is unavailable on PATH,
tests gracefully skip so cross-environment CI stays green.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import unittest
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "openfish_v2" / "openfish_v2_pr_kit"
NODE_BIN = shutil.which("node")

_CJK_RE = re.compile(r"[\u4e00-\u9fa5]+")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]{2,}")


def py_lex_tokens(text: str) -> set[str]:
    """Reference implementation matching `bench_rrf_ablation.py:lex_tokens`."""
    s = str(text or "")
    toks: set[str] = set()
    for chunk in _CJK_RE.findall(s):
        if len(chunk) >= 2:
            toks.update(chunk[i : i + 2] for i in range(len(chunk) - 1))
    toks.update(_ALNUM_RE.findall(s.lower()))
    return toks


def py_adaptive_weights(top_coverage: float, alpha: float = 0.20) -> tuple[float, float]:
    cov = max(0.0, min(1.0, float(top_coverage)))
    w_lex = max(0.0, min(0.95, alpha + 0.45 * cov))
    w_dense = 1.0 - w_lex
    return w_lex, w_dense


def py_rrf_fuse(
    fts_rows: list[dict],
    dense_rows: list[dict],
    query: str,
    *,
    alpha: float = 0.20,
    rrf_k: int = 60,
    top_k: int = 5,
) -> tuple[list[tuple[int, float]], float, float, float]:
    qtoks = py_lex_tokens(query)
    if fts_rows and qtoks:
        top = fts_rows[0]
        if "lexicalHitTerms" in top:
            top_cov = min(1.0, top["lexicalHitTerms"] / len(qtoks))
        else:
            doc_toks = py_lex_tokens(top.get("content", ""))
            top_cov = min(1.0, len(qtoks & doc_toks) / len(qtoks))
    else:
        top_cov = 0.0

    w_lex, w_dense = py_adaptive_weights(top_cov, alpha)
    scores: dict[int, float] = {}
    for idx, row in enumerate(fts_rows):
        rid = int(row["id"])
        scores[rid] = scores.get(rid, 0.0) + w_lex / (rrf_k + idx + 1)
    for idx, row in enumerate(dense_rows):
        rid = int(row["id"])
        scores[rid] = scores.get(rid, 0.0) + w_dense / (rrf_k + idx + 1)
    ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:top_k]
    return ranked, top_cov, w_lex, w_dense


@unittest.skipUnless(NODE_BIN is not None, "node executable not found on PATH")
class TestPyJsParity(unittest.TestCase):
    def test_node_unit_suite_passes(self) -> None:
        proc = subprocess.run(
            [NODE_BIN, "--test", "test_openfish_v2_pr.mjs"],
            cwd=str(KIT_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"node --test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_to_bigrams_exact_parity(self) -> None:
        samples = [
            "",
            "单",
            "早上喝咖啡醒脑",
            "OpenVLA-7B LIBERO Spatial 实验v2!",
            "混合中文123与english_token。",
        ]
        script = (
            "import { toBigrams } from './adaptive_rrf.mjs';"
            f"const samples = {json.dumps(samples, ensure_ascii=False)};"
            "console.log(JSON.stringify(samples.map(s => [...toBigrams(s)].sort())));"
        )
        proc = subprocess.run(
            [NODE_BIN, "--input-type=module", "-e", script],
            cwd=str(KIT_DIR),
            capture_output=True,
            text=True,
            check=True,
        )
        js_outputs = json.loads(proc.stdout)
        for text, js_toks in zip(samples, js_outputs):
            self.assertEqual(sorted(py_lex_tokens(text)), js_toks, f"mismatch for {text!r}")

    def test_adaptive_rrf_numeric_parity_under_1e6(self) -> None:
        scenarios = [
            {
                "name": "low_overlap_alpha_020",
                "query": "早晨想喝咖啡醒脑",
                "alpha": 0.20,
                "rrfK": 60,
                "topK": 5,
                "fts": [
                    {"id": 101, "content": "完全无关的噪音记录", "lexicalHitTerms": 0},
                    {"id": 102, "content": "另一条无关记录", "lexicalHitTerms": 0},
                ],
                "dense": [
                    {"id": 202, "content": "每天一杯黑咖提神"},
                    {"id": 101, "content": "完全无关的噪音记录"},
                    {"id": 203, "content": "喜欢上午散步"},
                ],
            },
            {
                "name": "high_overlap_alpha_010",
                "query": "OpenVLA LIBERO Spatial 实验记录",
                "alpha": 0.10,
                "rrfK": 60,
                "topK": 5,
                "fts": [
                    {"id": 301, "content": "OpenVLA LIBERO Spatial 实验记录 汇总"},
                    {"id": 302, "content": "普通笔记"},
                ],
                "dense": [
                    {"id": 302, "content": "普通笔记"},
                    {"id": 301, "content": "OpenVLA LIBERO Spatial 实验记录 汇总"},
                    {"id": 303, "content": "无关"},
                ],
            },
            {
                "name": "mid_overlap_alpha_030",
                "query": "周五图书馆复习数学",
                "alpha": 0.30,
                "rrfK": 60,
                "topK": 5,
                "fts": [
                    {"id": 11, "content": "周五去图书馆看书", "lexicalHitTerms": 3},
                    {"id": 12, "content": "周六复习数学", "lexicalHitTerms": 3},
                ],
                "dense": [
                    {"id": 12, "content": "周六复习数学"},
                    {"id": 11, "content": "周五去图书馆看书"},
                ],
            },
        ]

        script = (
            "import { hybridSearchRrf } from './adaptive_rrf.mjs';"
            f"const scenarios = {json.dumps(scenarios, ensure_ascii=False)};"
            "const out = [];"
            "for (const s of scenarios) {"
            "  const r = await hybridSearchRrf({"
            "    query: s.query,"
            "    ftsCandidates: s.fts,"
            "    denseCandidates: s.dense,"
            "    alpha: s.alpha,"
            "    rrfK: s.rrfK,"
            "    topK: s.topK,"
            "  });"
            "  out.push({ name: s.name, weights: r.weights, results: r.results.map(x => [x.id, x.score]) });"
            "}"
            "console.log(JSON.stringify(out));"
        )
        proc = subprocess.run(
            [NODE_BIN, "--input-type=module", "-e", script],
            cwd=str(KIT_DIR),
            capture_output=True,
            text=True,
            check=True,
        )
        js_results = json.loads(proc.stdout)

        for s, js_r in zip(scenarios, js_results):
            py_ranked, py_cov, py_wlex, py_wdense = py_rrf_fuse(
                s["fts"],
                s["dense"],
                s["query"],
                alpha=s["alpha"],
                rrf_k=s["rrfK"],
                top_k=s["topK"],
            )
            self.assertLess(abs(js_r["weights"]["topCoverage"] - py_cov), 1e-6, s["name"])
            self.assertLess(abs(js_r["weights"]["wLex"] - py_wlex), 1e-6, s["name"])
            self.assertLess(abs(js_r["weights"]["wDense"] - py_wdense), 1e-6, s["name"])
            self.assertEqual(len(js_r["results"]), len(py_ranked), s["name"])
            for (js_id, js_score), (py_id, py_score) in zip(js_r["results"], py_ranked):
                self.assertEqual(int(js_id), py_id, s["name"])
                self.assertTrue(
                    math.isclose(float(js_score), py_score, abs_tol=1e-6),
                    f"{s['name']} id={py_id}: js={js_score} vs py={py_score}",
                )


if __name__ == "__main__":
    unittest.main()
