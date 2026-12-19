#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""53 天回放基准管线全隔离端到端单测（test_replay_53day_harness.py）。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'benchmarks' / 'replay_53day', _ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import build_53day_dataset as ds
import replay_53day_benchmark as rb


def _create_synthetic_db(db_path: Path) -> None:
    """在临时目录构造包含私聊、第三方群聊、系统探针与跨天记录的合成 SQLite。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                channel TEXT,
                speaker_id TEXT,
                user_text TEXT,
                historical_reply TEXT
            )
            """
        )
        base = datetime(2026, 10, 28, 22, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        rows = []
        for i in range(28):
            dt = base + timedelta(hours=i * 12)
            rows.append(
                (
                    dt.isoformat(),
                    "wechat_private",
                    "owner",
                    f"第{i}轮我跟张伟说今天累死了，为什么又下雨？",
                    f"收到第{i}轮啦，早点休息。",
                )
            )
        # 必须被硬剔除的第三方群聊与系统探针
        rows.append(((base + timedelta(hours=5)).isoformat(), "wechat_group_123", "stranger", "群里无关发言", "忽略"))
        rows.append(((base + timedelta(hours=6)).isoformat(), "wechat_private", "owner", "[probe] ping check", "pong"))
        conn.executemany(
            "INSERT INTO messages (ts, channel, speaker_id, user_text, historical_reply) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


class TestReplay53DayHarness(unittest.TestCase):
    def test_01_pseudonymizer_and_dataset_builder(self) -> None:
        p = ds.EqualLengthPseudonymizer(seed=20261219)
        fake_2 = p.register_entity("张伟")
        fake_3 = p.register_entity("王小明")
        self.assertEqual(len(fake_2), 2)
        self.assertEqual(len(fake_3), 3)
        self.assertNotEqual(fake_2, "张伟")
        self.assertNotEqual(fake_3, "王小明")
        self.assertEqual(p.register_entity("张伟"), fake_2)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "synth.db"
            out_dir = root / "data"
            cfg_path = root / "redact.json"
            map_path = root / ".private_map.json"

            _create_synthetic_db(db_path)
            cfg_path.write_text(json.dumps({"entities": ["张伟"]}, ensure_ascii=False), encoding="utf-8")

            summary = ds.build_dataset(
                db_path=db_path,
                out_dir=out_dir,
                private_map_path=map_path,
                redact_config_path=cfg_path,
                seed=20261219,
                inject_soft_forgets=2,
            )
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["chat_count"], 28)
            self.assertEqual(summary["soft_forget_count"], 2)
            self.assertEqual(summary["probes_count"], 80)
            self.assertGreater(summary["windows_count"], 0)
            self.assertEqual(summary["privacy_hits"], [])

            tl_text = (out_dir / "timeline_write_1865.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("wechat_group_123", tl_text)
            self.assertNotIn("[probe]", tl_text)
            self.assertNotIn("张伟", tl_text)
            self.assertTrue(map_path.exists())

    def test_02_four_arms_dry_run_mock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "synth.db"
            data_dir = root / "data"
            run_dir = root / "run_mock"
            _create_synthetic_db(db_path)

            ds.build_dataset(
                db_path=db_path,
                out_dir=data_dir,
                private_map_path=root / ".private_map.json",
                seed=20261219,
                inject_soft_forgets=2,
            )

            metrics = rb.run_benchmark(
                timeline_path=data_dir / "timeline_write_1865.jsonl",
                probes_path=data_dir / "probes_80.jsonl",
                windows_path=data_dir / "micro_windows_20.jsonl",
                out_dir=run_dir,
                arms=["bare", "rag", "openfish_v1", "xiaoyu"],
                smoke=1.0,
                max_budget_rmb=80.0,
                dry_run_mock=True,
                seed=20261219,
            )
            self.assertTrue(metrics["ok"])
            self.assertFalse(metrics["budget_tripped"])
            self.assertEqual(set(metrics["arms"].keys()), {"bare", "rag", "openfish_v1", "xiaoyu"})
            self.assertGreater(metrics["arms"]["xiaoyu"]["overnight_triggers"], 0)
            self.assertTrue((run_dir / "REPLAY_53DAY_REPORT.md").exists())
            self.assertTrue((run_dir / "replay_metrics.json").exists())

            # 盲测包匿名性断言
            blind_txt = (run_dir / "blind_eval_packet.json").read_text(encoding="utf-8")
            for leaked in ('"xiaoyu"', '"openfish_v1"', '"bare"', '"rag"'):
                self.assertNotIn(leaked, blind_txt)
            self.assertIn("System A", blind_txt)

    def test_03_micro_window_snapshot_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            arm_dir = root / "arm_state"
            snap_dir = root / "snap_state"
            arm_dir.mkdir(parents=True)
            base_file = arm_dir / "state.txt"
            base_file.write_text("clean_before_window", encoding="utf-8")

            rb._snapshot_dir(arm_dir, snap_dir)
            try:
                canary = arm_dir / "canary_drift.tmp"
                canary.write_text("polluted", encoding="utf-8")
                base_file.write_text("mutated_inside_window", encoding="utf-8")
                self.assertTrue(canary.exists())
            finally:
                rb._restore_dir(snap_dir, arm_dir)
                shutil.rmtree(snap_dir, ignore_errors=True)

            self.assertFalse((arm_dir / "canary_drift.tmp").exists())
            self.assertEqual((arm_dir / "state.txt").read_text(encoding="utf-8"), "clean_before_window")

    def test_04_budget_circuit_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "synth.db"
            data_dir = root / "data"
            run_dir = root / "run_cap"
            _create_synthetic_db(db_path)

            ds.build_dataset(
                db_path=db_path,
                out_dir=data_dir,
                private_map_path=root / ".private_map.json",
                seed=20261219,
            )

            metrics = rb.run_benchmark(
                timeline_path=data_dir / "timeline_write_1865.jsonl",
                probes_path=data_dir / "probes_80.jsonl",
                windows_path=data_dir / "micro_windows_20.jsonl",
                out_dir=run_dir,
                arms=["bare", "rag", "openfish_v1", "xiaoyu"],
                max_budget_rmb=0.001,
                dry_run_mock=True,
                model="deepseek-v4-pro",
                seed=20261219,
            )
            self.assertTrue(metrics["budget_tripped"])
            ckpt = run_dir / "checkpoint.json"
            self.assertTrue(ckpt.exists())
            payload = json.loads(ckpt.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "budget_exceeded")

    def test_05_statistics_engine(self) -> None:
        # Exact McNemar: b=10, c=0 -> 2 * (1/2)^10 = 2/1024 ≈ 0.001953125
        p_sig = rb.exact_mcnemar_test(10, 0)
        self.assertAlmostEqual(p_sig, 2.0 / 1024.0, places=6)
        self.assertEqual(rb.exact_mcnemar_test(5, 5), 1.0)
        self.assertEqual(rb.exact_mcnemar_test(0, 0), 1.0)

        # Holm-Bonferroni
        adj = rb.holm_bonferroni({"a": 0.01, "b": 0.04, "c": 0.03})
        self.assertAlmostEqual(adj["a"], 0.03, places=6)
        self.assertAlmostEqual(adj["c"], 0.06, places=6)
        self.assertAlmostEqual(adj["b"], 0.06, places=6)

        # Paired Bootstrap CI
        x = [1.0] * 20
        y = [0.0] * 10 + [1.0] * 10
        ci = rb.paired_bootstrap_ci(x, y, n_resamples=2000, seed=42)
        self.assertAlmostEqual(ci["mean_diff"], 0.5, places=6)
        self.assertGreater(ci["ci_low"], 0.1)
        self.assertLessEqual(ci["ci_high"], 1.0)


if __name__ == "__main__":
    unittest.main()
