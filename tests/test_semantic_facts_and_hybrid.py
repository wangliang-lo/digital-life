# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from digital_life import DigitalLifeV2, RetrievalResult  # noqa: E402
from memory import LibraryMemory  # noqa: E402


class SemanticFactsAndHybridTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.now = datetime(2026, 12, 6, 10, 0, 0)
        self.lib = LibraryMemory(self.root / "facts.db", user_id="conv:semantic-test")

    def tearDown(self) -> None:
        self.lib.close()
        self.tmp.cleanup()

    def add_book(self, content: str, summary: str, *, origin: str = "chat") -> dict:
        return self.lib.add_book(
            content=content,
            summary=summary,
            emotion_tag="平静",
            folder_date="2026-12-06",
            folder_user="测试员",
            folder_event="日常",
            mv=40.0,
            now=self.now,
            origin=origin,
        )

    def test_upsert_fact_is_idempotent_and_keeps_replacement_chain(self) -> None:
        first = self.lib.upsert_fact(
            "owner", "饮品偏好", "桂花乌龙", category="preference", confidence=0.6, now=self.now
        )
        same = self.lib.upsert_fact(
            "owner", "饮品偏好", "桂花乌龙",
            category="preference", confidence=0.9, now=self.now + timedelta(minutes=1),
        )
        self.assertEqual(same["id"], first["id"])
        self.assertIsNone(same["replaced_id"])
        self.assertEqual(len(self.lib.get_fact_history("owner", "饮品偏好")), 1)
        self.assertEqual(same["confidence"], 0.9)

        second = self.lib.upsert_fact(
            "owner", "饮品偏好", "美式咖啡", category="preference", now=self.now + timedelta(minutes=2)
        )
        third = self.lib.upsert_fact(
            "owner", "饮品偏好", "温水", category="preference", now=self.now + timedelta(minutes=3)
        )
        self.assertEqual(second["replaced_id"], first["id"])
        self.assertEqual(second["previous_value"], "桂花乌龙")
        self.assertEqual(third["replaced_id"], second["id"])

        history = self.lib.get_fact_history("owner", "饮品偏好")
        self.assertEqual([row["fact_value"] for row in history], ["桂花乌龙", "美式咖啡", "温水"])
        self.assertEqual([row["status"] for row in history], ["superseded", "superseded", "active"])
        self.assertEqual(history[0]["superseded_by"], second["id"])
        self.assertEqual(history[1]["superseded_by"], third["id"])
        self.assertEqual([row["id"] for row in self.lib.get_active_facts("owner")], [third["id"]])

    def test_retract_fact_retires_active_version_without_erasing_history(self) -> None:
        row = self.lib.upsert_fact("owner", "居住城市", "杭州", now=self.now)
        self.assertEqual(self.lib.retract_fact("owner", "居住城市", now=self.now), 1)
        self.assertEqual(self.lib.retract_fact("owner", "居住城市", now=self.now), 0)
        self.assertEqual(self.lib.get_active_facts("owner"), [])
        history = self.lib.get_fact_history("owner", "居住城市")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["id"], row["id"])
        self.assertEqual(history[0]["status"], "retracted")

    def test_active_facts_hide_owner_details_from_guests(self) -> None:
        self.lib.upsert_fact("主人", "地址", "林小满住在银杏路", now=self.now)
        self.lib.upsert_fact("访客", "饮品偏好", "访客喜欢温水", now=self.now)
        self.lib.hide_owner_users = {"主人"}
        self.lib.hide_owner_names = {"林小满"}
        visible = self.lib.get_active_facts()
        self.assertEqual([row["subject"] for row in visible], ["访客"])
        self.assertNotIn("银杏路", self.lib.prompt_facts_block())
        # P1-4: get_fact_history and casefold names must also be hidden from guests
        self.lib.upsert_fact("Owner", "AliasNote", "MixedCaseTag for lin", now=self.now)
        self.lib.hide_owner_names = {"林小满", "mixedcasetag"}
        self.assertEqual(self.lib.get_fact_history("主人", "地址"), [])
        self.assertEqual(self.lib.get_fact_history("Owner", "AliasNote"), [])

        self.lib.hide_owner_users = None
        self.lib.hide_owner_names = None
        self.assertEqual(len(self.lib.get_active_facts()), 3)
        self.assertEqual(len(self.lib.get_fact_history("主人", "地址")), 1)

    def test_unique_active_fact_constraint_and_supersede_same_summary_restart(self) -> None:
        # P1-5: partial unique index blocks two simultaneous active rows for same key
        self.lib.upsert_fact("owner", "城市", "上海", now=self.now)
        stamp = self.now.isoformat(timespec="seconds")
        with self.assertRaises(sqlite3.IntegrityError):
            self.lib.conn.execute(
                "INSERT INTO facts(user_id, subject, fact_key, fact_value, status, created_at, updated_at) "
                "VALUES(?,?,?,?, 'active', ?, ?)",
                ("conv:semantic-test", "owner", "城市", "北京", stamp, stamp),
            )

        # P0-1: supersede_book(old_high_mv) then re-inserting same (date, event, summary)
        # must insert a new active detail row and survive DB reopen/_dedupe_books_for_unique_index
        db_file = self.root / "facts.db"
        old = self.lib.add_book(
            content="旧版本周末去图书馆", summary="周末去向", emotion_tag="平静",
            folder_date="2026-12-06", folder_user="测试员", folder_event="日程",
            mv=99.0, now=self.now,
        )
        other = self.add_book("中间记录", "中间锚点")
        self.assertTrue(self.lib.supersede_book(old["id"], other["id"], now=self.now))

        reborn = self.lib.add_book(
            content="新版本周末去海边吹风", summary="周末去向", emotion_tag="开心",
            folder_date="2026-12-06", folder_user="测试员", folder_event="日程",
            mv=40.0, now=self.now + timedelta(minutes=5),
        )
        self.assertNotEqual(reborn["id"], old["id"])
        self.assertEqual(reborn["status"], "detail")
        self.assertEqual(self.lib.get_book(old["id"])["status"], "superseded")

        self.lib.close()
        self.lib = LibraryMemory(db_file, user_id="conv:semantic-test")
        kept_new = self.lib.get_book(reborn["id"])
        kept_old = self.lib.get_book(old["id"])
        self.assertIsNotNone(kept_new)
        self.assertEqual(kept_new["status"], "detail")
        self.assertIsNotNone(kept_old)
        self.assertEqual(kept_old["status"], "superseded")

    def test_superseded_book_leaves_normal_retrieval(self) -> None:
        old = self.add_book("周末安排是周六去图书馆", "周末安排旧版")
        new = self.add_book("周末安排改成周日去海边", "周末安排新版")
        self.assertTrue(self.lib.supersede_book(old["id"], new["id"], now=self.now))
        old_row = self.lib.get_book(old["id"])
        self.assertEqual(old_row["status"], "superseded")
        self.assertEqual(old_row["superseded_by"], new["id"])

        result = self.lib.retrieve(
            "周末安排", impulse=0.0, now=self.now, deep=True, roll=0.0, read_only=True
        )
        hit_ids = {hit.book_id for hit in result.hits}
        self.assertIn(new["id"], hit_ids)
        self.assertNotIn(old["id"], hit_ids)

    def test_diary_and_long_content_receive_length_norm_penalty(self) -> None:
        short = self.add_book("银杏叶落在长椅上，风很轻。", "银杏叶")
        long_content = "银杏叶落在长椅上。" + "那天的风很轻，我们慢慢走着。" * 120
        long_book = self.add_book(long_content, "长正文银杏")
        diary = self.add_book(long_content, "日记银杏", origin="diary")

        # Summary token hits remain unpenalized (P1-1), while content-only hits are normalized
        short_summary = self.lib._score_book(short, "银杏", True, False)[1]
        long_summary = self.lib._score_book(long_book, "银杏", True, False)[1]
        self.assertEqual(short_summary["keyword_score"], long_summary["keyword_score"])

        short_body = self.lib._score_book(short, "风很轻", True, False)[1]
        long_body = self.lib._score_book(long_book, "风很轻", True, False)[1]
        diary_body = self.lib._score_book(diary, "风很轻", True, False)[1]
        self.assertEqual(short_body["length_norm"], 1.0)
        self.assertLess(long_body["length_norm"], 1.0)
        self.assertLess(diary_body["length_norm"], long_body["length_norm"])
        self.assertLess(diary_body["keyword_score"], long_body["keyword_score"])

    def test_large_library_vector_candidates_recall_zero_overlap_paraphrase(self) -> None:
        self.lib.close()

        def embedding(text: str) -> list[float]:
            related = ("恶劣天气", "航班", "暴雨", "飞机", "停飞")
            return [1.0, 0.0] if any(word in text for word in related) else [0.0, 1.0]

        self.lib = LibraryMemory(
            self.root / "facts.db", user_id="conv:semantic-test", embedding_fn=embedding
        )
        target_text = "恶劣天气导致航班取消"
        query = "暴雨令飞机全部停飞"
        self.assertTrue(set(query).isdisjoint(set(target_text)))
        target = self.add_book(target_text, target_text)

        stamp = self.now.isoformat(timespec="seconds")
        fillers = [
            (
                "conv:semantic-test", f"普通填充正文{i}", f"普通填充记录{i}", "平静",
                "2026-12-06", "路人", "日常", 20.0, 1.0, 0, "[0.0, 1.0]", "detail",
                0, "", "test", "", 1, stamp, stamp,
            )
            for i in range(1250)
        ]
        with self.lib.conn:
            self.lib.conn.executemany(
                "INSERT INTO books(user_id, content, summary, emotion_tag, folder_date, "
                "folder_user, folder_event, mv, decay_rate, ghost_hits, embedding, status, "
                "unresolved, last_mentioned, origin, source_id, version, created_at, last_accessed) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                fillers,
            )
        count = self.lib.conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        self.assertGreater(count, 1200)

        with patch.dict(os.environ, {"XIAOYU_COARSE_TOP": "40"}, clear=False):
            os.environ.pop("XIAOYU_NO_COARSE", None)
            os.environ.pop("XIAOYU_COARSE_NO_LIKE", None)
            result = self.lib.retrieve(
                query, impulse=0.0, now=self.now, deep=True, roll=0.0, read_only=True
            )
        self.assertTrue(result.hits)
        self.assertEqual(result.hits[0].book_id, target["id"])
        self.assertGreater(result.hits[0].score_breakdown["semantic_score"], 1.0)

    def test_build_messages_automatically_injects_active_facts_before_memories(self) -> None:
        with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(self.root / "shelf")}, clear=False):
            life = DigitalLifeV2(
                self.root / "prompt.db", auto_load=False, embed_on_write=False,
                offline_llm=True, clock=lambda: self.now,
            )
        try:
            life.library.upsert_fact(
                "owner", "饮品偏好", "桂花乌龙", category="preference", now=self.now
            )
            empty = RetrievalResult([], False, 30.0, 0.5, 0.0, "")
            prompt = life._build_messages("我喜欢喝什么", empty, None)[0]["content"]
            self.assertIn("【记得的稳定事实（以最新为准）】", prompt)
            self.assertIn("owner：桂花乌龙", prompt)
            self.assertLess(prompt.index("【记得的稳定事实"), prompt.index("想起的事："))
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
