# -*- coding: utf-8 -*-
"""公开版权威状态核验（XIAOYU_STATE_GATE=1）回归测试。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from digital_life import DigitalLifeV2  # noqa: E402


class StateGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.now = datetime(2026, 12, 6, 10, 0, 0)  # 上午
        self.env = patch.dict(os.environ, {
            "XIAOYU_STATE_GATE": "1",
        }, clear=False)
        self.env.start()
        os.environ.pop("XIAOYU_STATE_GATE_LOG", None)
        self.seen: list[list[dict]] = []
        self.life = DigitalLifeV2(
            self.root / "state.db",
            auto_load=False,
            embed_on_write=False,
            offline_llm=False,
            llm_fn=self.capture_reply,
            clock=lambda: self.now,
        )
        self.life.external.context_for_query = lambda _text: ""
        self.life.scan_bookshelf_async = lambda limit=3: None

    def tearDown(self) -> None:
        self.life.close()
        self.env.stop()
        self.tmp.cleanup()

    def capture_reply(self, messages: list[dict]) -> str:
        self.seen.append(messages)
        return "我还在读。"

    def seed_books(self) -> None:
        conn = self.life._bookshelf_conn()
        try:
            rows = [
                ("半读的书", 1, "2026-12-05T20:00:00"),
                ("半读的书", 2, ""),
                ("半读的书", 3, ""),
                ("未启的书", 1, ""),
                ("未启的书", 2, ""),
                ("读完的书", 1, "2026-12-01T10:00:00"),
                ("读完的书", 2, "2026-12-01T11:00:00"),
            ]
            conn.executemany(
                "INSERT INTO book_chapters(book_name, chapter_num, summary, emotion, read_at, content) "
                "VALUES (?, ?, '', '平静', ?, '')",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def test_switch_off_does_not_open_bookshelf_and_returns_empty(self) -> None:
        with patch.dict(os.environ, {"XIAOYU_STATE_GATE": "0"}, clear=False):
            with patch.object(self.life, "_bookshelf_conn", side_effect=AssertionError("must not query")):
                self.assertEqual(self.life._state_gate_conflict("你已经读完《半读的书》了"), "")

    def test_unstarted_and_unfinished_and_chat_injection(self) -> None:
        self.seed_books()
        note_read = self.life._state_gate_conflict("你现在正在读《未启的书》吧？")
        self.assertIn("零章已读", note_read)
        self.assertIn("《半读的书》（已读 1/3 章）", note_read)

        note_finish = self.life._state_gate_conflict("你把《半读的书》读完了")
        self.assertEqual(note_finish, "《半读的书》只读了 1/3 章，没读完。")
        self.assertEqual(self.life._state_gate_conflict("你读完了《读完的书》"), "")

        self.life.chat("你把《半读的书》读完了", user="测试员", remember=False)
        corrections = [
            str(m.get("content") or "")
            for m in self.seen[-1]
            if m.get("role") == "system" and str(m.get("content") or "").startswith("【系统核对】")
        ]
        self.assertEqual(len(corrections), 1)
        self.assertIn("《半读的书》只读了 1/3 章", corrections[0])

    def test_comma_negation_and_title_with_negation_char(self) -> None:
        self.seed_books()
        self.assertEqual(self.life._state_gate_conflict("你没读完《半读的书》，别乱猜"), "")
        self.assertEqual(
            self.life._state_gate_conflict("你没读完《半读的书》，你读完了《未启的书》"),
            "《未启的书》只读了 0/2 章，没读完。",
        )

    def test_time_slot_and_narrative_boundary_and_log(self) -> None:
        self.assertEqual(self.life._slot_label(), "上午")
        self.assertEqual(self.life._state_gate_conflict("现在都傍晚了"), "现在是上午，不是傍晚。")
        self.assertEqual(self.life._state_gate_conflict("晚上这会儿，你睡了吗？"), "现在是上午，不是晚上。")
        self.assertEqual(self.life._state_gate_conflict("上午这会儿很安静"), "")
        self.assertEqual(self.life._state_gate_conflict("我下午这会儿才出门，还没吃饭"), "")
        self.assertEqual(self.life._state_gate_conflict("不是下午这会儿"), "")

        log_path = self.root / "logs" / "state_gate.jsonl"
        with patch.dict(os.environ, {"XIAOYU_STATE_GATE_LOG": str(log_path)}, clear=False):
            note = self.life._state_gate_conflict("现在已经晚上了")
        lines = log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(rec["note"], note)
        self.assertEqual(rec["at"], self.now.isoformat(timespec="seconds"))


if __name__ == "__main__":
    unittest.main()
