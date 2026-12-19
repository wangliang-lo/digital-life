# -*- coding: utf-8 -*-
"""memory.py P0/P1 精准修复回归；全部使用临时 SQLite。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import REINFORCE_MV_BOOST  # noqa: E402
from memory import LibraryMemory, RetrievalHit, is_grounded  # noqa: E402

USER = "conv:memory-p0-test"
T0 = datetime(2026, 12, 1, 12, 0, 0)
LATER = datetime(2026, 12, 19, 23, 30, 0)


class MemoryP0TestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.lib = LibraryMemory(
            Path(self.tmp.name) / "test.db",
            user_id=USER,
            embed_on_write=False,
        )
        self.addCleanup(self.lib.close)

    def _book(self, status: str, mv: float, when: datetime = T0) -> int:
        book = self.lib.add_book(
            content=f"正文 {status} {mv} {when.isoformat()}",
            summary=f"摘要 {status} {mv} {when.isoformat()}",
            emotion_tag="平静",
            folder_date=when.date().isoformat(),
            folder_user="测试者",
            folder_event="回归测试",
            mv=mv,
            now=when,
        )
        book_id = int(book["id"])
        with self.lib.conn:
            self.lib.conn.execute(
                "UPDATE books SET status = ?, mv = ? WHERE id = ?",
                (status, mv, book_id),
            )
        return book_id

    def _row(self, book_id: int) -> dict:
        row = self.lib.conn.execute(
            "SELECT * FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        self.assertIsNotNone(row)
        return dict(row)


class TestDreamSamplingP0(MemoryP0TestCase):
    def test_suppressed_memory_never_enters_dreams(self) -> None:
        suppressed = self._book("suppressed", 0.0)
        active = self._book("summary", 10.0)
        sampled = self.lib.sample_dream_books(limit=10)
        self.assertEqual([int(row["id"]) for row in sampled], [active])
        self.assertNotIn(suppressed, [int(row["id"]) for row in sampled])

    def test_superseded_memory_never_enters_dreams(self) -> None:
        superseded = self._book("superseded", 0.0)
        active = self._book("detail", 10.0)
        sampled = self.lib.sample_dream_books(limit=10)
        self.assertEqual([int(row["id"]) for row in sampled], [active])
        self.assertNotIn(superseded, [int(row["id"]) for row in sampled])

    def test_only_natural_low_mv_statuses_are_eligible(self) -> None:
        eligible = {
            self._book("detail", 20.0),
            self._book("summary", 21.0),
            self._book("ghost", 5.0),
        }
        self._book("archived", 0.0)
        self._book("detail", 80.0)
        sampled = self.lib.sample_dream_books(limit=10)
        self.assertEqual({int(row["id"]) for row in sampled}, eligible)
        self.assertEqual(
            {str(row["status"]) for row in sampled},
            {"detail", "summary", "ghost"},
        )

    def test_lower_mv_still_has_sampling_priority(self) -> None:
        faded = self._book("detail", 5.0)
        self._book("detail", 35.0, T0 + timedelta(days=1))
        sampled = self.lib.sample_dream_books(limit=1)
        self.assertEqual(int(sampled[0]["id"]), faded)


class TestReinforceP1(MemoryP0TestCase):
    def test_retrieval_hit_book_id_really_reinforces(self) -> None:
        book_id = self._book("detail", 40.0)
        before = self._row(book_id)
        hit = RetrievalHit(
            book_id=book_id,
            summary=before["summary"],
            content=before["content"],
            emotion_tag=before["emotion_tag"],
            status=before["status"],
            mv=before["mv"],
            score=1.0,
            folder_date=before["folder_date"],
            folder_user=before["folder_user"],
            folder_event=before["folder_event"],
        )
        self.lib._reinforce([hit], LATER)
        after = self._row(book_id)
        self.assertEqual(float(after["mv"]), 40.0 + REINFORCE_MV_BOOST)
        self.assertEqual(datetime.fromisoformat(after["last_accessed"]), LATER)

    def test_legacy_id_fallback_still_reinforces(self) -> None:
        book_id = self._book("detail", 20.0)
        self.lib._reinforce([SimpleNamespace(id=book_id)], LATER)
        after = self._row(book_id)
        self.assertEqual(float(after["mv"]), 20.0 + REINFORCE_MV_BOOST)
        self.assertEqual(datetime.fromisoformat(after["last_accessed"]), LATER)


class TestDegradeTimestampP1(MemoryP0TestCase):
    def test_detail_to_summary_preserves_last_accessed(self) -> None:
        book_id = self._book("detail", 20.0)
        before = self._row(book_id)
        change = self.lib._degrade_row(before, LATER)
        after = self._row(book_id)
        self.assertEqual(change["to"], "summary")
        self.assertEqual(after["status"], "summary")
        self.assertEqual(after["content"], "")
        self.assertEqual(after["last_accessed"], before["last_accessed"])

    def test_summary_to_ghost_preserves_last_accessed(self) -> None:
        book_id = self._book("summary", 5.0)
        before = self._row(book_id)
        change = self.lib._degrade_row(before, LATER)
        after = self._row(book_id)
        self.assertEqual(change["to"], "ghost")
        self.assertEqual(after["status"], "ghost")
        self.assertEqual(after["content"], "")
        self.assertEqual(after["summary"], "")
        self.assertEqual(after["last_accessed"], before["last_accessed"])

    def test_healthy_detail_is_not_degraded_or_touched(self) -> None:
        book_id = self._book("detail", 80.0)
        before = self._row(book_id)
        self.assertIsNone(self.lib._degrade_row(before, LATER))
        self.assertEqual(self._row(book_id), before)


class TestShortEntityGroundingP0(unittest.TestCase):
    def test_one_and_two_character_outside_entities_are_rejected(self) -> None:
        for entity in ("枫", "凤凰", "马甲", "彦神", "龙神", "论坛", "薄荷"):
            with self.subTest(entity=entity):
                self.assertFalse(
                    is_grounded(entity, "今天只是随便聊聊", f"外部资料提到{entity}")
                )

    def test_short_entity_explicitly_present_in_own_text_passes(self) -> None:
        for entity in ("枫", "凤凰", "马甲"):
            with self.subTest(entity=entity):
                self.assertTrue(
                    is_grounded(entity, f"我自己见过{entity}", f"网页也在讲{entity}")
                )

    def test_short_entity_absent_from_outside_text_passes(self) -> None:
        self.assertTrue(is_grounded("凤凰", "今天只是随便聊聊", "外部资料只讲天气"))
        self.assertTrue(is_grounded("枫", "今天只是随便聊聊", ""))


if __name__ == "__main__":
    unittest.main()
