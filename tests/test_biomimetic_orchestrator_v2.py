#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_biomimetic_orchestrator_v2.py — 验证 A1 全部 4 项 P1 精修。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from biomimetic_orchestrator import (
    clear_runtime_caches,
    compose_dynamic_memory_tail,
    run_nightly_biomimetic_cycle,
)


def _create_facts_db(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    con.execute(
        """
        CREATE TABLE facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            predicate TEXT NOT NULL,
            value TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            ingested_at TEXT NOT NULL,
            superseded_by INTEGER,
            source_quote TEXT DEFAULT '',
            confidence REAL DEFAULT 1.0
        )
        """
    )
    con.execute(
        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, superseded_by, source_quote, confidence) "
        "VALUES ('爸爸', '早上饮品', '冰美式', '2026-12-01', '2026-12-14', '2026-12-01T08:00:00+08:00', 2, '喝冰美式', 1.0)"
    )
    con.execute(
        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, superseded_by, source_quote, confidence) "
        "VALUES ('爸爸', '早上饮品', '热大麦茶', '2026-12-14', NULL, '2026-12-14T08:00:00+08:00', NULL, '改喝热大麦茶', 1.0)"
    )
    con.execute(
        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, superseded_by, source_quote, confidence) "
        "VALUES ('院子', '窗台植物', '小番茄苗', '2026-12-12', NULL, '2026-12-12T10:00:00+08:00', NULL, '窗台种小番茄苗', 1.0)"
    )
    con.commit()
    con.close()


class TestBiomimeticOrchestratorV2(unittest.TestCase):
    def setUp(self) -> None:
        clear_runtime_caches()

    def test_missing_facts_db_does_not_create_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tail, tel = compose_dynamic_memory_tail(query="早上喝啥", data_dir=root)
            self.assertEqual(tail, "")
            self.assertFalse((root / "bitemporal_facts.db").exists())
            self.assertEqual(tel["total_chars"], 0)

    def test_line_level_suppress_and_inject_with_hint(self) -> None:
        now = datetime(2026, 12, 19, 21, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_facts_db(root / "bitemporal_facts.db")

            # 1) 热大麦茶 2 小时前说过（suppress），但同块「小番茄苗」不应被连坐砍掉！
            cd_suppress = {
                "热大麦茶": [(now - timedelta(hours=2)).isoformat(timespec="seconds")],
            }
            (root / "phrase_cooldown.json").write_text(json.dumps(cd_suppress, ensure_ascii=False), encoding="utf-8")
            tail, tel = compose_dynamic_memory_tail(
                query="早上热大麦茶和窗台小番茄苗咋样",
                data_dir=root,
                speaker="爸爸",
                now=now,
            )
            self.assertNotIn("热大麦茶", tail)
            self.assertIn("小番茄苗", tail)
            self.assertTrue(any("cooldown_suppress:热大麦茶" in str(x.get("reason", "")) for x in tel["suppressed_blocks"]))

            # 2) 热大麦茶 08:00 与 14:30 说满 2 次（>6h 且 24h 内 >=2），应走 inject_with_hint 附加软提示
            cd_hint = {
                "热大麦茶": [
                    datetime(2026, 12, 19, 8, 0, tzinfo=timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                    datetime(2026, 12, 19, 14, 30, tzinfo=timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                ],
            }
            (root / "phrase_cooldown.json").write_text(json.dumps(cd_hint, ensure_ascii=False), encoding="utf-8")
            clear_runtime_caches()
            tail2, tel2 = compose_dynamic_memory_tail(
                query="早上喝什么热大麦茶",
                data_dir=root,
                speaker="爸爸",
                now=now,
            )
            self.assertIn("热大麦茶", tail2)
            self.assertIn("今天已提过", tail2)
            self.assertTrue(any(x.get("phrase") == "热大麦茶" for x in tel2["hinted_items"]))

    def test_prior_memory_dedup(self) -> None:
        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_facts_db(root / "bitemporal_facts.db")
            prior = ["【最新状态（含变更）】爸爸·早上饮品：现在是「热大麦茶」（2026-12-14 起；此前是「冰美式」）。"]
            tail, tel = compose_dynamic_memory_tail(
                query="早上喝什么热大麦茶",
                data_dir=root,
                speaker="爸爸",
                prior_memory_texts=prior,
                now=now,
            )
            self.assertNotIn("热大麦茶", tail)
            self.assertGreaterEqual(len(tel["deduped_items"]), 1)

    def test_hot_path_cached_fast_and_privacy_isolated(self) -> None:
        now = datetime(2026, 12, 19, 20, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_facts_db(root / "bitemporal_facts.db")
            wm = root / "weekly_milestones"
            wm.mkdir()
            (wm / "latest.json").write_text(
                json.dumps({"week_id": "2026-W51", "prompt_digest": "【2026-W51】私密周报摘要。"}, ensure_ascii=False),
                encoding="utf-8",
            )
            # 热身 + 二次命中缓存
            compose_dynamic_memory_tail(query="早上热大麦茶", data_dir=root, is_owner=True, now=now)
            _, tel_owner = compose_dynamic_memory_tail(query="早上热大麦茶", data_dir=root, is_owner=True, now=now)
            self.assertLess(tel_owner["elapsed_ms"], 50.0)

            tail_guest, tel_guest = compose_dynamic_memory_tail(
                query="早上热大麦茶",
                data_dir=root,
                is_owner=False,
                speaker="访客",
                now=now,
            )
            self.assertNotIn("2026-W51", tail_guest)
            self.assertNotIn("爸爸·", tail_guest)
            self.assertIn("p5_weekly_milestone_non_owner", tel_guest["privacy_filtered"])

    def test_nightly_7_step_cycle_keys(self) -> None:
        now = datetime(2026, 12, 19, 23, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "temp.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE traces (id INTEGER PRIMARY KEY, user_id TEXT, created_at TEXT, user_text TEXT)")
            con.execute("INSERT INTO traces VALUES (1, 'laocheng', '2026-12-19', '周末复盘井字棋')")
            con.commit()
            con.close()

            report = run_nightly_biomimetic_cycle(db, root, sleep_hours=7.5, now=now, use_ollama=False)
            self.assertTrue(report["ok"])
            expected_keys = {
                "1_fact_extractor",
                "2_sleep_hippocampus",
                "3_emotional_residue_reset",
                "4_attention_nightly_forget",
                "5_weekly_rollup",
                "6_daily_health_report",
                "7_social_impression_refresh",
            }
            self.assertTrue(expected_keys.issubset(set(report["steps"].keys())))


if __name__ == "__main__":
    unittest.main()
