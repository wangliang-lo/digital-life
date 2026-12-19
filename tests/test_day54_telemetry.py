# -*- coding: utf-8 -*-
"""第 54 天科研埋点回归；数据库与决策日志全部位于临时目录。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
for path in (ROOT, BRIDGE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import dl_api  # noqa: E402
from dl_server import prompt_builder as pb  # noqa: E402

NEW_COLUMNS = {
    "git_commit", "prompt_hash", "static_prefix_chars", "speaker_resolved", "tail_chars",
}
STATIC_END = "问起就直说，别用「作为一个AI助手」的腔。"
BASELINE_SHA256 = "a4c47398ad604453c3383abff1908f4ebb02a7150777dce5773a8503930571a4"


class TelemetryDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "old.db"
        trace_patch = mock.patch.object(dl_api, "TRACE_FILE", Path(self.tmp.name) / "decision.jsonl")
        trace_patch.start()
        self.addCleanup(trace_patch.stop)
        schema_patch = mock.patch.dict(dl_api._TRACE_SCHEMA_READY, {}, clear=True)
        schema_patch.start()
        self.addCleanup(schema_patch.stop)
        with sqlite3.connect(self.db) as conn:
            conn.execute(
                "CREATE TABLE traces ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "user_id TEXT NOT NULL DEFAULT 'default', "
                "created_at TEXT NOT NULL, user_text TEXT NOT NULL, reply TEXT NOT NULL, "
                "source TEXT NOT NULL DEFAULT 'local', legacy_payload TEXT)"
            )

    def _insert_legacy(self, text: str = "历史原话") -> int:
        with sqlite3.connect(self.db) as conn:
            cursor = conn.execute(
                "INSERT INTO traces(user_id, created_at, user_text, reply, source, legacy_payload) "
                "VALUES(?,?,?,?,?,?)",
                ("conv:legacy", "2026-12-01T08:00:00+08:00", text, "历史回复", "llm", "保留我"),
            )
            return int(cursor.lastrowid)

    def _rows(self) -> list[dict]:
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute("SELECT * FROM traces ORDER BY id")]

    def test_old_schema_migration_is_idempotent_and_preserves_history(self) -> None:
        self._insert_legacy()
        before = self._rows()[0]
        real_connect = sqlite3.connect
        with mock.patch.object(dl_api.sqlite3, "connect", wraps=real_connect) as connect:
            self.assertTrue(dl_api._ensure_trace_telemetry_schema(self.db))
            self.assertTrue(dl_api._ensure_trace_telemetry_schema(self.db))
        self.assertEqual(connect.call_count, 1)
        with sqlite3.connect(self.db) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(traces)")}
        self.assertTrue(NEW_COLUMNS <= columns)
        after = self._rows()[0]
        for key, value in before.items():
            self.assertEqual(after[key], value, key)
        for key in NEW_COLUMNS:
            self.assertIsNone(after[key])

    def test_consecutive_new_traces_store_owner_and_guest_telemetry(self) -> None:
        dl_api._trace_turn(
            db_path=self.db, user_id="conv:owner", user_text="主人原话", reply="回复一",
            source="llm", speaker_resolved="主人", git_commit="abc1234",
            prompt_meta={
                "prompt_hash": "111111111111", "static_prefix_chars": 1901,
                "dynamic_tail_chars": 120,
            },
        )
        dl_api._trace_turn(
            db_path=self.db, user_id="conv:guest", user_text="访客原话", reply="回复二",
            source="llm", speaker_resolved="访客", git_commit="abc1234",
            prompt_meta={
                "prompt_hash": "222222222222", "static_prefix_chars": 1901,
                "dynamic_tail_chars": 88,
            },
        )
        owner, guest = self._rows()
        self.assertEqual(owner["speaker_resolved"], "主人")
        self.assertEqual(guest["speaker_resolved"], "访客")
        self.assertEqual(owner["prompt_hash"], "111111111111")
        self.assertEqual(guest["prompt_hash"], "222222222222")
        self.assertEqual(owner["static_prefix_chars"], 1901)
        self.assertEqual(owner["tail_chars"], 120)
        self.assertEqual(guest["tail_chars"], 88)
        self.assertEqual(owner["git_commit"], "abc1234")
        self.assertEqual(guest["git_commit"], "abc1234")

    def test_current_trace_update_does_not_insert_or_touch_history(self) -> None:
        history_id = self._insert_legacy("不能改的历史")
        current_id = self._insert_legacy("本轮原话")
        before = self._rows()
        dl_api._trace_turn(
            db_path=self.db, trace_id=current_id, speaker_resolved="本轮访客",
            git_commit="def5678", prompt_hash="333333333333",
            static_prefix_chars=2000, tail_chars=66,
        )
        after = self._rows()
        self.assertEqual(len(after), 2)
        for key, value in before[0].items():
            self.assertEqual(after[0][key], value, key)
        for key in NEW_COLUMNS:
            self.assertIsNone(after[0][key])
        self.assertNotEqual(history_id, current_id)
        self.assertEqual(after[1]["speaker_resolved"], "本轮访客")
        self.assertEqual(after[1]["prompt_hash"], "333333333333")
        self.assertEqual(after[1]["static_prefix_chars"], 2000)
        self.assertEqual(after[1]["tail_chars"], 66)
        self.assertEqual(after[1]["git_commit"], "def5678")

    def test_legacy_call_without_new_arguments_still_writes_jsonl(self) -> None:
        before = self.db.read_bytes()
        dl_api._trace_turn(user_id="conv:old", decision="SILENT")
        rows = [json.loads(line) for line in dl_api.TRACE_FILE.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[0]["user_id"], "conv:old")
        self.assertEqual(rows[0]["decision"], "SILENT")
        self.assertEqual(self.db.read_bytes(), before)


class PromptMetaTest(unittest.TestCase):
    def setUp(self) -> None:
        self._runtime = (
            pb._get_server_db, pb._get_contact_id, pb._get_speaker,
            pb._get_owner_turn, pb._get_turn_message, pb._get_turn_channel,
        )
        pb.set_runtime(
            current_contact_id=lambda: "",
            current_speaker=lambda: "测试者",
            is_owner_turn=lambda: True,
            turn_message=lambda: "固定问题",
            turn_channel=lambda: "web",
        )

    def tearDown(self) -> None:
        (
            pb._get_server_db, pb._get_contact_id, pb._get_speaker,
            pb._get_owner_turn, pb._get_turn_message, pb._get_turn_channel,
        ) = self._runtime

    @contextmanager
    def _isolated_prompt(self):
        fake_bio = SimpleNamespace(compose_dynamic_memory_tail=lambda **_kwargs: ("", {}))
        with mock.patch.object(pb, "system_notes_block", return_value=""), \
                mock.patch.object(pb, "interface_block", return_value=""), \
                mock.patch.object(pb, "PERSONA_TAIL_BLOCKS", []), \
                mock.patch.object(pb, "melatonin_tick", return_value=0.0), \
                mock.patch.object(pb.HORMONES, "interoception", return_value=""), \
                mock.patch.object(pb.Path, "read_text", side_effect=OSError), \
                mock.patch.dict(sys.modules, {"biomimetic_orchestrator": fake_bio}):
            yield

    def test_prompt_output_is_byte_identical_and_meta_matches_text(self) -> None:
        with self._isolated_prompt():
            text = pb.persona_with_time(
                "基础人格", now=datetime(2026, 12, 19, 9, 0),
                digest="固定记忆", douyin_context="【外部动态】固定内容",
                channel="web", is_owner=True, speaker="测试者",
            )
            meta = pb.get_last_prompt_meta()
        self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest(), BASELINE_SHA256)
        self.assertEqual(meta["prompt_hash"], BASELINE_SHA256[:12])
        static_chars = text.index(STATIC_END) + len(STATIC_END)
        static_hash = hashlib.sha256(text[:static_chars].encode("utf-8")).hexdigest()[:12]
        self.assertEqual(meta["static_prefix_hash"], static_hash)
        self.assertEqual(meta["static_prefix_chars"], static_chars)
        dynamic_start = text.index("\n【外部动态】")
        self.assertEqual(meta["dynamic_tail_chars"], len(text) - dynamic_start)
        meta["prompt_hash"] = "changed"
        self.assertEqual(pb.get_last_prompt_meta()["prompt_hash"], BASELINE_SHA256[:12])

    def test_static_prefix_hash_is_stable_across_dynamic_changes(self) -> None:
        with self._isolated_prompt():
            first = pb.persona_with_time(
                "基础人格", now=datetime(2026, 12, 19, 9, 0),
                digest="第一轮记忆", douyin_context="【外部动态】甲",
                channel="web", is_owner=True, speaker="测试者",
            )
            meta1 = pb.get_last_prompt_meta()
            second = pb.persona_with_time(
                "基础人格", now=datetime(2026, 12, 20, 23, 45),
                digest="第二轮完全不同的记忆", douyin_context="【外部动态】乙",
                channel="web_guest", is_owner=False, speaker="访客",
            )
            meta2 = pb.get_last_prompt_meta()
        self.assertNotEqual(first, second)
        self.assertNotEqual(meta1["prompt_hash"], meta2["prompt_hash"])
        self.assertEqual(meta1["static_prefix_hash"], meta2["static_prefix_hash"])
        self.assertEqual(meta1["static_prefix_chars"], meta2["static_prefix_chars"])
        self.assertGreater(meta1["static_prefix_chars"], 0)


if __name__ == "__main__":
    unittest.main()
