# -*- coding: utf-8 -*-
"""Wave 5 回归测试（G7 memory_governance + G8 bitemporal_facts）。

全量跑在临时目录/临时 SQLite，绝不触碰生产数据。兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)。
"""
from __future__ import annotations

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

import bitemporal_facts  # noqa: E402
import memory_governance  # noqa: E402

TZ = timezone(timedelta(hours=8))


class TestWave5GovernanceAndBitemporal(unittest.TestCase):
    def test_memory_governance_soft_forget_restore_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "mem.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, status TEXT, source TEXT, mv REAL)"
            )
            con.executemany(
                "INSERT INTO books VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (1, "今天在窗台种了薄荷苗", "2026-12-10", "active", "user", 5.0),
                    (2, "一段不想再保留的私密吐槽", "2026-12-15", "active", "user", 3.0),
                ],
            )
            con.commit()
            con.close()

            rows = memory_governance.inspect_memory_timeline(db, keyword="薄荷")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], 1)

            dry = memory_governance.soft_forget(db, root, [2], dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(len(memory_governance.inspect_memory_timeline(db)), 2)

            applied = memory_governance.soft_forget(db, root, [2], reason="user_requested", dry_run=False)
            self.assertFalse(applied["dry_run"])
            self.assertEqual(len(memory_governance.inspect_memory_timeline(db)), 1)

            memory_governance.restore_forgotten(db, root, [2])
            self.assertEqual(len(memory_governance.inspect_memory_timeline(db)), 2)

            info, md = memory_governance.build_transparency_report(db, root)
            self.assertGreaterEqual(info["books_total"], 2)
            self.assertIn("记忆透明度", md)

    def test_bitemporal_facts_supersede_as_of_and_conflict_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "facts.db"
            r1 = bitemporal_facts.upsert_fact(
                db, "爸爸", "早上饮品", "冰美式", valid_from="2026-12-01", source_quote="早上必须冰美式"
            )
            self.assertEqual(r1["action"], "inserted")
            r_dup = bitemporal_facts.upsert_fact(
                db, "爸爸", "早上饮品", "冰美式", valid_from="2026-12-02", source_quote="还是冰美式"
            )
            self.assertEqual(r_dup["action"], "unchanged")
            r2 = bitemporal_facts.upsert_fact(
                db, "爸爸", "早上饮品", "热大麦茶", valid_from="2026-12-14", source_quote="胃反酸改喝热大麦茶"
            )
            self.assertEqual(r2["action"], "superseded")

            cur = bitemporal_facts.query_current_facts(db, subject="爸爸")
            self.assertEqual(len(cur), 1)
            self.assertEqual(cur[0]["value"], "热大麦茶")

            hist = bitemporal_facts.query_fact_history(db, "爸爸", "早上饮品")
            self.assertEqual([h["value"] for h in hist], ["冰美式", "热大麦茶"])

            as_old = bitemporal_facts.query_as_of(db, "2026-12-05", subject="爸爸")
            self.assertEqual(as_old[0]["value"], "冰美式")
            as_new = bitemporal_facts.query_as_of(db, "2026-12-18", subject="爸爸")
            self.assertEqual(as_new[0]["value"], "热大麦茶")

            block = bitemporal_facts.render_conflict_aware_block(db, "早上好，猜我刚泡了啥？冰美式还是茶", subject_hint="爸爸")
            self.assertIn("热大麦茶", block)
            self.assertIn("冰美式", block)


if __name__ == "__main__":
    unittest.main()
