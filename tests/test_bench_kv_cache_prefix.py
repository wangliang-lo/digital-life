#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated unit tests for bench_kv_cache_prefix.py."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1] / "benchmarks" / "kv_cache_prefix_audit"
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import bench_kv_cache_prefix as bk  # noqa: E402


class TestBlockAlignedLCP(unittest.TestCase):
    def test_empty_prev_is_zero_cached(self) -> None:
        res = bk.block_aligned_cached_tokens("", "你好世界" * 100, block_size=64)
        self.assertEqual(res["lcp_bytes"], 0)
        self.assertEqual(res["cached_tokens"], 0)
        self.assertGreater(res["curr_tokens"], 0)

    def test_exact_block_alignment_floor(self) -> None:
        # 'a' * 1000 -> estimate_tokens = round(1000 * 0.35) = 350 tokens
        # 350 // 64 * 64 = 5 * 64 = 320 cached tokens
        text = "a" * 1000
        res = bk.block_aligned_cached_tokens(text, text + "b" * 100, block_size=64)
        self.assertEqual(res["lcp_bytes"], 1000)
        self.assertEqual(res["lcp_tokens_raw"], 350)
        self.assertEqual(res["cached_tokens"], 320)

    def test_utf8_boundary_safety(self) -> None:
        # Diverge cleanly inside multi-byte Chinese characters
        p1 = "你好世界" * 50 + "甲"
        p2 = "你好世界" * 50 + "乙"
        res = bk.block_aligned_cached_tokens(p1, p2, block_size=64)
        self.assertGreater(res["lcp_tokens_raw"], 0)
        self.assertEqual(res["cached_tokens"] % 64, 0)
        self.assertLessEqual(res["cached_tokens"], res["lcp_tokens_raw"])

    def test_static_prefix_lcp_identical_vs_header_shift(self) -> None:
        static = "核心准则：" * 100
        self.assertAlmostEqual(bk.static_region_lcp_ratio(static, static), 1.0, places=9)
        r_diff = bk.static_region_lcp_ratio("时间09:00 " + static, "时间09:15 " + static)
        self.assertLess(r_diff, 0.05)


class TestBenchmarkInvariants(unittest.TestCase):
    def test_deterministic_reproducibility(self) -> None:
        r1 = bk.run_benchmark(seed=20261219)
        r2 = bk.run_benchmark(seed=20261219)
        self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))

    def test_architecture_monotonicity_and_budget(self) -> None:
        res = bk.run_benchmark(seed=20261219)
        archs = res["architectures"]
        a = archs["Arch_A_header_clock_and_mid_rag"]
        b = archs["Arch_B_tail_clock_uncapped_rag"]
        c = archs["Arch_C_prefix_lock_immediate_redact"]
        d = archs["Arch_D_ours_prefix_lock_deferred_redact"]

        # Static prefix lock == 1.0
        self.assertAlmostEqual(d["static_prefix_lcp_ratio"], 1.0, places=9)

        # Dynamic tail hard budget <= 450 chars for 100/100 turns
        self.assertEqual(d["dynamic_tail_within_450_count"], 100)
        self.assertLessEqual(d["max_dynamic_tail_chars"], 450)

        # Strict monotonicity: Arch_D > Arch_C >= Arch_B > Arch_A
        self.assertGreater(d["full_prompt_cached_token_ratio"], c["full_prompt_cached_token_ratio"])
        self.assertGreaterEqual(c["full_prompt_cached_token_ratio"], b["full_prompt_cached_token_ratio"])
        self.assertGreater(b["full_prompt_cached_token_ratio"], a["full_prompt_cached_token_ratio"])

        # Bust events: deferred redaction strictly beats immediate redaction
        self.assertLess(d["cache_bust_events"], c["cache_bust_events"])

        # Cost strictly lower than Arch_A across both public pricing models
        for m_key in bk.PRICING_MODELS:
            self.assertLess(
                d["effective_input_cost_usd_per_1k_turns"][m_key],
                a["effective_input_cost_usd_per_1k_turns"][m_key],
            )
            self.assertGreater(d["cost_reduction_vs_arch_a_pct"][m_key], 0.0)

    def test_e2e_cli_and_privacy_scan(self) -> None:
        script = _HERE / "bench_kv_cache_prefix.py"
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            proc = subprocess.run(
                [sys.executable, str(script), "--seed", "20261219", "--out-dir", str(td)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(proc.returncode, 0)

            json_path = td / "kv_cache_prefix_results.json"
            md_path = td / "KV_CACHE_PREFIX_REPORT.md"
            self.assertTrue(json_path.exists())
            self.assertTrue(md_path.exists())

            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["total_turns"], 100)
            self.assertEqual(data["simulated_days"], 7)
            self.assertEqual(data["guest_turns_count"], 15)
            self.assertEqual(data["redact_turns"], [22, 54, 78])
            self.assertIn("BLOCK-LEVEL PREFIX-CACHE SIMULATION", data["simulation_notice"])

            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("Arch_D_ours_prefix_lock_deferred_redact", md_text)
            self.assertIn("deepseek_0_1x", md_text)
            self.assertIn("anthropic_openai_0_5x", md_text)

        # Zero privacy check across benchmark code and generated text
        forbidden_tokens = [
            "wechat_" + "bridge",
            "C:\\" + "Users",
            "C:\\" + "aihuman",
            "C:/" + "Users",
            "C:/" + "aihuman",
        ]
        src_text = script.read_text(encoding="utf-8")
        for tok in forbidden_tokens:
            self.assertNotIn(tok, src_text, f"Found forbidden token in benchmark script: {tok}")
            self.assertNotIn(tok, md_text, f"Found forbidden token in report: {tok}")
        ipv4_hits = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", src_text)
        self.assertEqual(ipv4_hits, [], f"Found IPv4 literal in benchmark script: {ipv4_hits}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
