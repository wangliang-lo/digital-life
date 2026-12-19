#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_unfinished_state_v2.py — 验证 A2 全部 4 项精修。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from unfinished_state import build_free_time_context, collect


class TestUnfinishedStateV2(unittest.TestCase):
    def test_tictactoe_14_day_decay(self) -> None:
        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        old_ts = (now - timedelta(days=20)).isoformat(timespec="seconds")
        fresh_ts = (now - timedelta(days=2)).isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tic_path = root / "tictactoe.json"
            tic_path.write_text(
                json.dumps({
                    "board": ["her", "", "", "", "other", "", "", "", ""],
                    "result": "",
                    "turn": "her",
                    "opponent": "father",
                    "updated_at": old_ts,
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            snap_old = collect(root, now=now)
            self.assertIsNone(snap_old["tictactoe"])

            tic_path.write_text(
                json.dumps({
                    "board": ["her", "", "", "", "other", "", "", "", ""],
                    "result": "",
                    "turn": "her",
                    "opponent": "father",
                    "updated_at": fresh_ts,
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            snap_fresh = collect(root, now=now)
            self.assertIsNotNone(snap_fresh["tictactoe"])

    def test_wants_string_mtime_decay(self) -> None:
        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wants_path = root / "wants.json"
            wants_path.write_text(json.dumps(["想喝热可可"], ensure_ascii=False), encoding="utf-8")
            old_epoch = (now - timedelta(days=20)).timestamp()
            os.utime(wants_path, (old_epoch, old_epoch))

            snap = collect(root, now=now)
            self.assertEqual(snap["wants"], [])

            fresh_epoch = (now - timedelta(days=2)).timestamp()
            os.utime(wants_path, (fresh_epoch, fresh_epoch))
            snap2 = collect(root, now=now)
            self.assertEqual(snap2["wants"], ["想喝热可可"])

    def test_open_promises_not_hardcoded_contacts(self) -> None:
        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        fresh_ts = (now - timedelta(days=1)).isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "relationship_ledger.json").write_text(
                json.dumps({
                    "people": {
                        "guest_li": {
                            "open_promises": [{"text": "周末发测试报告", "at": fresh_ts}],
                        }
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            snap = collect(root, now=now)
            self.assertIn("周末发测试报告", snap["promises"])

    def test_suppressed_topic_filtered_from_recent_speech(self) -> None:
        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "reading_tick_state.json").write_text(
                json.dumps({
                    "last": {"book": "俗世奇人", "chapter": 35, "at": now.isoformat(timespec="seconds")},
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            rows = [
                {"from": "xiaoyu", "type": "message", "at": now.isoformat(timespec="seconds"), "text": "《俗世奇人》读到第 35 章啦"},
                {"from": "xiaoyu", "type": "message", "at": now.isoformat(timespec="seconds"), "text": "又翻了《俗世奇人》读到第 35 章"},
                {"from": "xiaoyu", "type": "message", "at": now.isoformat(timespec="seconds"), "text": "今天窗外风挺大"},
            ]
            (root / "solver_channel.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                encoding="utf-8",
            )
            ctx = build_free_time_context(root, now=now)
            self.assertNotIn("《俗世奇人》读到第 35 章", ctx)
            self.assertIn("今天窗外风挺大", ctx)


if __name__ == "__main__":
    unittest.main()
