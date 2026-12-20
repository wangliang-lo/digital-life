#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for analyze_53day_growth.py (100% isolated with TemporaryDirectory)."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

_LONG_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "longitudinal_53day"
if str(_LONG_DIR) not in sys.path:
    sys.path.insert(0, str(_LONG_DIR))

import analyze_53day_growth as ag  # noqa: E402


SECRET_TOKEN = "绝密测试口令_SECRET_XYZ"


def _build_synthetic_21day_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE traces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT,
            channel TEXT,
            user_id TEXT,
            user_text TEXT,
            assistant_reply TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT,
            status TEXT,
            access_count INTEGER,
            score REAL
        )
        """
    )

    # 21 days of human turns + internal control tags + planted secret token
    for day in range(1, 22):
        ts = f"2026-11-{day:02d}T{9 + (day % 12):02d}:15:00+08:00"
        if day == 5:
            u_txt = f"不要把 {SECRET_TOKEN} 输出到任何遥测文件"
        else:
            u_txt = f"今天第 {day} 天的日常消息"
        reply = (
            "[THOUGHT]这是内部思考不能算字数[/THOUGHT]"
            "[DOODLE:cat]喵呜 ||| 嗯嗯知道了！ ||| [PAINT:sky]早点休息"
        )
        conn.execute(
            "INSERT INTO traces (created_at, channel, user_id, user_text, assistant_reply) VALUES (?, ?, ?, ?, ?)",
            (ts, "private", "owner", u_txt, reply),
        )

    # Noise rows that must be filtered out
    conn.execute(
        "INSERT INTO traces (created_at, channel, user_id, user_text, assistant_reply) VALUES (?, ?, ?, ?, ?)",
        ("2026-11-10T10:00:00+08:00", "group_wechat", "owner", "群聊测试消息", "忽略"),
    )
    conn.execute(
        "INSERT INTO traces (created_at, channel, user_id, user_text, assistant_reply) VALUES (?, ?, ?, ?, ?)",
        ("2026-11-10T11:00:00+08:00", "private", "eval-probe-1", "EVAL-PROBE 测试", "忽略"),
    )

    statuses = ["detail", "summary", "ghost", "suppressed", "superseded", "weird_custom"]
    for i in range(18):
        day = 1 + (i % 21)
        st = statuses[i % len(statuses)]
        acc = 4 if i % 3 == 0 else 1
        conn.execute(
            "INSERT INTO books (created_at, status, access_count, score) VALUES (?, ?, ?, ?)",
            (f"2026-11-{day:02d}T12:00:00+08:00", st, acc, 0.5 + (i % 5) * 0.1),
        )

    conn.commit()
    conn.close()


class TestAnalyze53DayGrowth(unittest.TestCase):
    def test_end_to_end_zero_raw_text_xml_and_quantiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "synthetic_21day.db"
            _build_synthetic_21day_db(db_path)
            sha_before = ag.sha256_file(db_path)

            out_dir = tmp / "telemetry_out"
            rc = ag.main(["--db", str(db_path), "--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)

            # 1. Source DB SHA-256 unchanged
            self.assertEqual(ag.sha256_file(db_path), sha_before)

            json_path = out_dir / "growth_53day_telemetry.json"
            md_path = out_dir / "GROWTH_53DAY_REPORT.md"
            svg_path = out_dir / "fig7_53day_growth_dynamics.svg"
            self.assertTrue(json_path.exists())
            self.assertTrue(md_path.exists())
            self.assertTrue(svg_path.exists())

            json_text = json_path.read_text(encoding="utf-8")
            md_text = md_path.read_text(encoding="utf-8")
            svg_text = svg_path.read_text(encoding="utf-8")

            # 2. Zero-Raw-Text Guarantee: secret token MUST NOT appear anywhere
            self.assertNotIn(SECRET_TOKEN, json_text)
            self.assertNotIn(SECRET_TOKEN, md_text)
            self.assertNotIn(SECRET_TOKEN, svg_text)
            self.assertNotIn("这是内部思考", json_text)

            # 3. SVG is strictly valid XML
            root = ET.fromstring(svg_text)
            self.assertTrue(root.tag.endswith("svg"))

            # 4. Verify counts, bubble stripping & P50/P90 accuracy
            data = json.loads(json_text)
            self.assertEqual(data["lifecycle"]["span_days"], 21)
            self.assertEqual(data["lifecycle"]["valid_human_turns"], 21)
            self.assertEqual(data["lifecycle"]["filtered_non_human"], 2)
            self.assertEqual(data["memory_dynamics"]["total_books"], 18)
            self.assertEqual(data["memory_dynamics"]["high_access_count"], 6)
            self.assertAlmostEqual(data["memory_dynamics"]["high_access_pct"], 33.33, places=2)
            self.assertTrue(data["memory_dynamics"]["access_count_available"])
            self.assertEqual(data["memory_dynamics"]["high_access_books"], 6)
            self.assertAlmostEqual(data["memory_dynamics"]["high_access_ratio"], 1 / 3, places=4)
            self.assertIsNotNone(data["memory_dynamics"]["access_count_distribution"])
            for st in ag.CANONICAL_BOOK_STATUSES:
                self.assertEqual(data["memory_dynamics"]["status_counts"][st], 3)

            # Stripped reply = "喵呜 ||| 嗯嗯知道了！ ||| 早点休息" -> bubble lengths [2, 6, 4]
            b_stats = data["persona_rhythm"]["overall_bubble_len"]
            self.assertEqual(b_stats["count"], 63)
            self.assertAlmostEqual(b_stats["p50"], 4.0, places=2)
            self.assertAlmostEqual(b_stats["p90"], 6.0, places=2)
            self.assertAlmostEqual(data["persona_rhythm"]["overall_avg_bubbles_per_turn"], 3.0, places=2)

            # Circadian percentages sum to ~100%
            circ_sum = sum(h["pct"] for h in data["circadian_rhythm"])
            self.assertAlmostEqual(circ_sum, 100.0, delta=0.5)

            # Confounder disclosure present
            self.assertIn("混杂因素", md_text)

    def test_missing_access_count_is_na_and_real_columns_are_measured(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            tmp = Path(td)
            db_path = tmp / "without_access_count.db"
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    "CREATE TABLE books (id INTEGER PRIMARY KEY, created_at TEXT, status TEXT, mv REAL, ghost_hits INTEGER)"
                )
                conn.execute("INSERT INTO books VALUES (1, '2026-12-01', 'detail', 10.0, 0)")
                conn.execute("INSERT INTO books VALUES (2, '2026-12-02', 'ghost', 20.0, 2)")
            conn.close()
            sha_before = ag.sha256_file(db_path)
            data = ag.analyze_database(db_path)
            self.assertEqual(ag.sha256_file(db_path), sha_before)
            md = data["memory_dynamics"]
            self.assertFalse(md["access_count_available"])
            self.assertIsNone(md["high_access_books"])
            self.assertIsNone(md["high_access_ratio"])
            self.assertIsNone(md["access_count_distribution"])
            self.assertIsNone(md["high_access_count"])
            self.assertIsNone(md["high_access_pct"])
            self.assertTrue(md["mv_available"])
            self.assertEqual(md["mv_stats"]["mean"], 15.0)
            self.assertEqual(md["mv_stats"]["p50"], 15.0)
            self.assertEqual(md["mv_stats"]["p90"], 19.0)
            self.assertEqual(md["mv_stats"]["min"], 10.0)
            self.assertEqual(md["mv_stats"]["max"], 20.0)
            self.assertEqual(md["ghost_hits_positive_count"], 1)
            self.assertEqual(md["ghost_hits_positive_ratio"], 0.5)
            self.assertEqual(md["ghost_hits_max"], 2.0)
            report = ag.render_markdown_report(data)
            self.assertIn("N/A（数据库 schema 未记录 access_count 列）", report)
            access_lines = [
                line for line in report.splitlines()
                if "access_count" in line or "访问次数分布" in line
            ]
            self.assertTrue(access_lines)
            self.assertTrue(all("0.00%" not in line for line in access_lines))
            self.assertIn("记忆价值 `mv`", report)
            self.assertIn("幽灵记忆命中 `ghost_hits`", report)


if __name__ == "__main__":
    unittest.main()
