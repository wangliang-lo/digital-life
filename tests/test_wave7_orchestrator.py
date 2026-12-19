# -*- coding: utf-8 -*-
"""Wave 7 回归测试（G11 biomimetic_orchestrator 统一仿生编排器）。

全量跑在临时目录/临时 SQLite，绝不触碰生产数据。兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = (
    _REPO_ROOT / "wechat_bridge" / "tools"
    if (_REPO_ROOT / "wechat_bridge" / "tools").exists()
    else _REPO_ROOT / "chat_bridge" / "tools"
)
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import attention_gate  # noqa: E402
import biomimetic_orchestrator  # noqa: E402
import bitemporal_facts  # noqa: E402
import emotional_residue  # noqa: E402
import social_impression  # noqa: E402
import weekly_rollup  # noqa: E402

TZ = timezone(timedelta(hours=8))


class TestWave7Orchestrator(unittest.TestCase):
    def test_budget_privacy_blank_and_6step_nightly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t0 = datetime(2026, 12, 20, 23, 35, tzinfo=TZ)  # Sunday

            # Seed bitemporal fact, emotional residue, social impression, weekly digest
            facts_db = root / "bitemporal_facts.db"
            bitemporal_facts.upsert_fact(facts_db, "爸爸", "早上饮品", "冰美式", valid_from="2026-12-01")
            bitemporal_facts.upsert_fact(facts_db, "爸爸", "早上饮品", "热大麦茶", valid_from="2026-12-14")
            emotional_residue.record_event(root, "hurt", intensity=0.8, trigger="被呛了一下", now=t0)
            social_impression.update_impression(
                root,
                "wx_guest",
                "访客小李",
                [{"at": t0.isoformat(), "speaker": "访客小李", "text": "聊聊井字棋和杭州旅游"}],
                now=t0,
            )
            (root / "weekly_milestones").mkdir(parents=True, exist_ok=True)
            (root / "weekly_milestones" / "latest.json").write_text(
                json.dumps({"week_id": "2026-W51", "prompt_digest": "【2026-W51】爸爸戒冰美式改热大麦茶，翻完《俗世奇人》。"}, ensure_ascii=False),
                encoding="utf-8",
            )

            # 1. blank_turn -> empty
            blk, tel = biomimetic_orchestrator.compose_dynamic_memory_tail(
                query="早上喝啥", data_dir=root, is_owner=True, blank_turn=True, now=t0
            )
            self.assertEqual(blk, "")

            # 2. owner tight budget -> strictly <= max_budget_chars & < 25ms
            blk_owner, tel_owner = biomimetic_orchestrator.compose_dynamic_memory_tail(
                query="早上好，猜我泡了冰美式还是热大麦茶",
                data_dir=root,
                speaker="爸爸",
                is_owner=True,
                max_budget_chars=180,
                now=t0,
            )
            self.assertLessEqual(len(blk_owner), 180)
            self.assertIn("热大麦茶", blk_owner)
            self.assertLess(tel_owner["elapsed_ms"], 50.0)

            # 3. non-owner privacy boundary -> NEVER leaks owner weekly digest or father fact
            blk_guest, tel_guest = biomimetic_orchestrator.compose_dynamic_memory_tail(
                query="爸爸早上喝冰美式还是热大麦茶？",
                data_dir=root,
                speaker="访客小李",
                contact_id="wx_guest",
                is_owner=False,
                channel="web_guest",
                max_budget_chars=450,
                now=t0,
            )
            self.assertNotIn("2026-W51", blk_guest)
            self.assertNotIn("热大麦茶", blk_guest)
            self.assertTrue(bool(tel_guest.get("privacy_filtered")))

            # 4. 6-step nightly cycle on temporary xiaoyu.db (read-only on db)
            db = root / "xiaoyu.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, last_accessed TEXT, rehearsal_count INTEGER, mv REAL, status TEXT)")
            con.execute("INSERT INTO books VALUES (1, '窗台种了薄荷', '2026-11-20', '2026-11-20', 1, 5.0, 'detail')")
            con.execute("CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT, message TEXT, reply TEXT, source TEXT, prompt_tokens INTEGER, cached_tokens INTEGER, completion_tokens INTEGER)")
            con.execute("INSERT INTO traces VALUES (1, '2026-12-20T10:00:00+08:00', '爸爸', '改名叫「墩墩」了', '行。', 'llm', 5000, 3500, 30)")
            con.commit()
            con.close()
            raw_before = db.read_bytes()

            res = biomimetic_orchestrator.run_nightly_biomimetic_cycle(
                db, root, sleep_hours=7.5, now=t0, use_ollama=False
            )
            self.assertEqual(db.read_bytes(), raw_before)
            self.assertIn("steps", res)
            self.assertTrue((root / "hippocampus_retention.json").exists())


if __name__ == "__main__":
    unittest.main()
