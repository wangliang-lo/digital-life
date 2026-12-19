# -*- coding: utf-8 -*-
"""Wave 2 仿生记忆模块综合回归测试（G1 weekly_rollup + G2 eval_runner + G3 sleep_hippocampus）。

全量跑在临时目录/临时 SQLite，绝不触碰生产数据。自动兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = (
    _REPO_ROOT / "wechat_bridge" / "tools"
    if (_REPO_ROOT / "wechat_bridge" / "tools").exists()
    else _REPO_ROOT / "chat_bridge" / "tools"
)
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import eval_runner  # noqa: E402
import sleep_hippocampus  # noqa: E402
import weekly_rollup  # noqa: E402

TZ = timezone(timedelta(hours=8))


class TestWave2WeeklyRollup(unittest.TestCase):
    def _seed(self, d: Path) -> None:
        (d / "dream_logs").mkdir(parents=True, exist_ok=True)
        (d / "dream_logs" / "2026-12-16.md").write_text(
            "# 2026-12-16\n听着雨声翻完《俗世奇人》，刷子李不错。\n", encoding="utf-8"
        )
        (d / "her_opinions.jsonl").write_text(
            json.dumps({
                "id": "op_1",
                "at": "2026-12-16T21:00:00+08:00",
                "quote": "听着窗外下雨写日记，居然挺助眠的。",
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (d / "reading_log.jsonl").write_text(
            json.dumps({
                "at": "2026-12-16T20:00:00+08:00",
                "book": "俗世奇人",
                "chapter": 36,
                "summary": "刷子李",
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (d / "drawings.jsonl").write_text(
            "\n".join([
                json.dumps({"at": "2026-12-16T18:00:00+08:00", "caption": "蓝鲸与雨线"}, ensure_ascii=False),
                json.dumps({"at": "2026-12-17T18:00:00+08:00", "caption": "蓝鲸与雨线"}, ensure_ascii=False),
            ]) + "\n",
            encoding="utf-8",
        )

    def test_retry_and_fallback_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self._seed(d)
            calls = {"n": 0}

            def fake_ollama(messages: list[dict[str, str]]) -> str:
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps({
                        "milestones": [{"date": "2026-12-16", "domain": "reading", "anchor": "读俗世奇人", "source_ref": "reading_log.jsonl"}],
                        "state_updates": [],
                        "preserved_quotes": [{"opinion_id": "op_1", "quote": "被篡改的句子"}],
                        "open_threads": [],
                        "prompt_digest": "这周过得很充实，好感度 90/100。",
                    }, ensure_ascii=False)
                return json.dumps({
                    "milestones": [{"date": "2026-12-16", "domain": "reading", "anchor": "翻完俗世奇人", "source_ref": "reading_log.jsonl"}],
                    "state_updates": [],
                    "preserved_quotes": [{"opinion_id": "op_1", "quote": "听着窗外下雨写日记，居然挺助眠的。"}],
                    "open_threads": [],
                    "prompt_digest": "【2026-W51】翻完《俗世奇人》，画了蓝鲸与雨线，说过“听着窗外下雨写日记，居然挺助眠的。”",
                }, ensure_ascii=False)

            rec = weekly_rollup.generate_weekly_rollup(d, week_id="2026-W51", ollama_fn=fake_ollama)
            self.assertEqual(calls["n"], 2)
            self.assertTrue(rec["check_report"]["passed"])
            self.assertTrue((d / "weekly_milestones" / "2026-W51.json").exists())
            self.assertTrue((d / "weekly_milestones" / "latest.json").exists())
            block = weekly_rollup.render_latest_weekly_block(d, max_chars=220)
            self.assertIn("2026-W51", block)

            # 无 Ollama 纯规则降级且去重重复画作
            rec_fb = weekly_rollup.generate_weekly_rollup(d, week_id="2026-W51", use_ollama=False, dry_run=True)
            self.assertEqual(rec_fb["mode"], "rule_fallback")
            self.assertEqual(rec_fb["prompt_digest"].count("画「蓝鲸与雨线」"), 1)
            self.assertLessEqual(len(rec_fb["prompt_digest"]), 220)


class TestWave2EvalRunner(unittest.TestCase):
    def test_real_50_dataset_and_grounding_and_cost_report(self) -> None:
        ds = _REPO_ROOT / "tests" / "eval_biomimetic_50.json"
        cases = eval_runner.load_datasets(ds)
        self.assertEqual(len(cases), 50)
        sc = eval_runner.run_self_check(cases)
        self.assertEqual(sc["evaluated"], 50)
        self.assertGreaterEqual(sc["bad_catch_rate"], 0.90)

        gg = eval_runner.run_grounding_eval(cases)
        self.assertEqual(gg["total"], 10)
        self.assertEqual(gg["accuracy"], 1.0)

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "traces.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, source TEXT, "
                "prompt_tokens INTEGER, cached_tokens INTEGER, completion_tokens INTEGER)"
            )
            con.executemany(
                "INSERT INTO traces (created_at, source, prompt_tokens, cached_tokens, completion_tokens) VALUES (?, ?, ?, ?, ?)",
                [
                    ("2026-12-18T10:00:00", "llm", 10000, 500, 100),
                    ("2026-12-19T10:00:00", "llm", 10000, 7000, 100),
                ],
            )
            con.commit()
            con.close()
            rep = eval_runner.run_cost_report(db)
            rows = rep["rows"]
            self.assertEqual(len(rows), 2)
            self.assertAlmostEqual(rows[0]["cache_hit_rate"], 0.05, places=3)
            self.assertAlmostEqual(rows[1]["cache_hit_rate"], 0.70, places=3)
            self.assertLess(rows[1]["est_cost_usd"], rows[0]["est_cost_usd"])
            md = eval_runner.format_cost_report_md(rep)
            self.assertIn("KV 命中率", md)


class TestWave2SleepHippocampus(unittest.TestCase):
    def test_ebbinghaus_links_drift_and_speed(self) -> None:
        now = datetime(2026, 12, 19, 23, 30, tzinfo=TZ)
        self.assertGreater(
            sleep_hippocampus.compute_retention(1.0, 0, 0.5),
            sleep_hippocampus.compute_retention(30.0, 0, 0.5),
        )
        memories = [
            {"id": 1, "text": "窗台角落种了一盆薄荷苗，浇了点水。", "created_at": "2026-11-20"},
            {"id": 2, "text": "窗台薄荷没扛住降温枯了，改埋了几颗小番茄苗。", "created_at": "2026-12-15"},
            {"id": 3, "text": "窗台薄荷没扛住降温枯了，改埋了几颗小番茄苗。", "created_at": "2026-12-15"},
            {"id": 4, "text": "今天和老程聊了服务器显存配置。", "created_at": "2026-11-10"},
        ]
        links = sleep_hippocampus.build_memory_links(memories, now=now, window_days=7, top_k=3, min_score=0.10)
        pairs = {(min(l["src_id"], l["dst_id"]), max(l["src_id"], l["dst_id"])) for l in links}
        self.assertIn((1, 2), pairs)
        self.assertNotIn((2, 3), pairs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "mem.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
                "last_accessed TEXT, rehearsal_count INTEGER, mv REAL)"
            )
            for i in range(1, 201):
                day = (date(2026, 11, 1) + timedelta(days=i % 48)).isoformat()
                con.execute(
                    "INSERT INTO books VALUES (?, ?, ?, ?, ?, ?)",
                    (i, f"第{i}条记录：窗台薄荷与俗世奇人井字棋日记", day, day, i % 4, float(i % 10)),
                )
            con.commit()
            con.close()
            old_q = "下雨天潮叽叽的，讨厌死了，一点不想醒。"
            new_q = "晚上听着窗外下雨写日记，居然挺助眠的，没以前那么烦雨天了。"
            (root / "her_opinions.jsonl").write_text(
                "\n".join([
                    json.dumps({"id": "op_1", "at": "2026-11-04", "topics": ["下雨"], "quote": old_q}, ensure_ascii=False),
                    json.dumps({"id": "op_2", "at": "2026-12-16", "topics": ["下雨"], "quote": new_q}, ensure_ascii=False),
                ]) + "\n",
                encoding="utf-8",
            )
            t0 = time.perf_counter()
            summary = sleep_hippocampus.run_sleep_consolidation(db, root, now=now)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 1.5)
            self.assertEqual(summary["memories_scanned"], 200)
            self.assertEqual(summary["drifts_total"], 1)
            block = sleep_hippocampus.recall_drift_block("下雨天你怎么看", root / "opinion_drift.jsonl")
            self.assertIn(old_q, block)
            self.assertIn(new_q, block)


if __name__ == "__main__":
    unittest.main()
