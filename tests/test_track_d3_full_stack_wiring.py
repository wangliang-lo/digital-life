# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
TOOLS = BRIDGE / "tools"
for path in (ROOT, BRIDGE, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import attention_gate  # noqa: E402
import biomimetic_orchestrator  # noqa: E402
import bitemporal_facts  # noqa: E402
import emotional_residue  # noqa: E402
import sleep_cycle  # noqa: E402
from dl_server import http_handler  # noqa: E402
from dl_server import prompt_builder as pb  # noqa: E402

TZ = timezone(timedelta(hours=8))


def _lcp_len(left: str, right: str) -> int:
    size = 0
    for a, b in zip(left, right):
        if a != b:
            break
        size += 1
    return size


class PromptOrchestratorD3Test(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        )
        self.query = "\u65e9\u4e0a\u996e\u54c1"

    def tearDown(self) -> None:
        (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        ) = self.runtime

    def _set_runtime(self, speaker: str, owner: bool, channel: str) -> None:
        pb.set_runtime(
            current_contact_id=lambda: "",
            current_speaker=lambda: speaker,
            is_owner_turn=lambda: owner,
            turn_message=lambda: self.query,
            turn_channel=lambda: channel,
        )

    def _seed(self, data: Path) -> None:
        facts_db = data / "bitemporal_facts.db"
        subject = "\u7238\u7238"
        predicate = "\u65e9\u4e0a\u996e\u54c1"
        bitemporal_facts.upsert_fact(
            facts_db, subject, predicate, "PRIVATE_OLD_SENTINEL", valid_from="2026-12-01",
        )
        bitemporal_facts.upsert_fact(
            facts_db, subject, predicate, "PRIVATE_CURRENT_SENTINEL", valid_from="2026-12-14",
        )
        emotional_residue.record_event(data, "warm", intensity=0.8, now=datetime.now().astimezone())
        weekly = data / "weekly_milestones"
        weekly.mkdir(parents=True)
        (weekly / "latest.json").write_text(json.dumps({
            "prompt_digest": "WEEKLY_PRIVATE_SENTINEL",
        }), encoding="utf-8")

    def _patches(self, data: Path):
        fake_rel = mock.MagicMock()
        fake_rel.render_for.return_value = ""
        fake_op = mock.MagicMock()
        fake_op.recall_block.return_value = ""
        return (
            mock.patch.object(pb, "_DATA_DIR", data),
            mock.patch.object(pb, "PERSONA_TAIL_BLOCKS", []),
            mock.patch.object(pb, "system_notes_block", return_value=""),
            mock.patch.object(pb, "interface_block", return_value=""),
            mock.patch.object(pb, "melatonin_tick", return_value=0.0),
            mock.patch.object(pb.HORMONES, "interoception", return_value=""),
            mock.patch.dict(sys.modules, {"relationship_ledger": fake_rel, "her_opinions": fake_op}),
        )

    def test_unified_tail_budget_facts_privacy_and_lcp(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            self._seed(data)
            patches = self._patches(data)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                self._set_runtime("owner", True, "wechat_private")
                with mock.patch.object(
                    biomimetic_orchestrator,
                    "compose_dynamic_memory_tail",
                    wraps=biomimetic_orchestrator.compose_dynamic_memory_tail,
                ) as compose:
                    first = pb.persona_with_time(
                        "base",
                        now=datetime(2026, 12, 19, 9, 0),
                        digest="first dynamic digest",
                        douyin_context="first dynamic context",
                        style="stable",
                        channel="wechat_private",
                        is_owner=True,
                        speaker="owner",
                    )
                    second = pb.persona_with_time(
                        "base",
                        now=datetime(2026, 12, 20, 23, 45),
                        digest="second dynamic digest changed",
                        douyin_context="second dynamic context changed",
                        style="stable",
                        channel="wechat_private",
                        is_owner=True,
                        speaker="owner",
                    )
                self._set_runtime("guest", False, "web_guest")
                guest = pb.persona_with_time(
                    "base", is_owner=False, channel="web_guest", speaker="guest",
                )
            tail, telemetry = biomimetic_orchestrator.compose_dynamic_memory_tail(
                query=self.query,
                data_dir=data,
                speaker="owner",
                is_owner=True,
                channel="wechat_private",
                max_budget_chars=450,
            )
            self.assertIn("PRIVATE_CURRENT_SENTINEL", first)
            self.assertIn("WEEKLY_PRIVATE_SENTINEL", first)
            self.assertNotIn("PRIVATE_CURRENT_SENTINEL", guest)
            self.assertNotIn("WEEKLY_PRIVATE_SENTINEL", guest)
            self.assertEqual(compose.call_args_list[0].kwargs["max_budget_chars"], 450)
            self.assertLessEqual(len(tail), 450)
            self.assertEqual(telemetry["total_chars"], len(tail))
            self.assertIn("PRIVATE_CURRENT_SENTINEL", tail)
            self.assertGreaterEqual(_lcp_len(first, second), 1900)


class HttpBiomimeticHooksD3Test(unittest.TestCase):
    def test_shadow_gate_is_observe_only_and_skips_internal(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            with mock.patch.dict(os.environ, {"XIAOYU_ATTENTION_GATE_LIVE": "0"}):
                result = http_handler._shadow_gate_observe(
                    "\u54c8\u54c8\u54c8\u54c8",
                    channel="wechat_group",
                    speaker_id="user-1",
                    mentioned=False,
                    data_dir=data,
                )
                internal = http_handler._shadow_gate_observe(
                    "internal",
                    channel="web",
                    speaker_id="solver",
                    data_dir=data,
                    is_internal=True,
                )
            self.assertEqual(result["decision"], "skip")
            self.assertEqual(result["effective"], "llm")
            self.assertTrue(result["shadow"])
            self.assertEqual(internal["effective"], "llm")
            self.assertTrue(internal["skipped"])
            db = data / "life_events.db"
            self.assertTrue(db.exists())
            self.assertFalse((data / "xiaoyu.db").exists())
            con = sqlite3.connect(db)
            try:
                rows = con.execute("SELECT kind, payload FROM life_events").fetchall()
            finally:
                con.close()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "shadow_gate")
            payload = json.loads(rows[0][1])
            self.assertEqual(payload["effective"], "llm")

    def test_post_reply_records_cooldown_and_emotional_residue(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            message = "\u7b11\u6b7b"
            reply = "\u9662\u5b50\u662f\u7a7a\u7684\uff0c\u571f\u8fd8\u662f\u65b0\u7684\u3002\u7b11\u6b7b"
            http_handler._post_reply_biomimetic_hooks(message, reply, data_dir=data)
            cooldown = json.loads((data / "phrase_cooldown.json").read_text(encoding="utf-8"))
            self.assertIn("\u571f\u8fd8\u662f\u65b0\u7684", cooldown)
            self.assertIn("\u9662\u5b50\u662f\u7a7a\u7684", cooldown)
            residue = json.loads((data / "emotional_residue.json").read_text(encoding="utf-8"))
            self.assertIn("amused", residue["items"])
            self.assertGreaterEqual(residue["items"]["amused"]["intensity"], 0.5)
            self.assertEqual(residue["items"]["amused"]["trigger"], message)


class NightlyOrchestratorD3Test(unittest.TestCase):
    def test_six_step_cycle_facts_report_and_readonly_source(self) -> None:
        fixed_now = datetime(2026, 12, 20, 23, 35, tzinfo=TZ)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            root = Path(tmp_dir)
            data = root / "data"
            data.mkdir()
            db = data / "xiaoyu.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
                "last_accessed TEXT, rehearsal_count INTEGER, mv REAL, status TEXT)"
            )
            con.execute("INSERT INTO books VALUES (1, 'window plant', '2026-11-20', '2026-11-20', 1, 5.0, 'detail')")
            con.execute(
                "CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT, "
                "message TEXT, reply TEXT, source TEXT, prompt_tokens INTEGER, "
                "cached_tokens INTEGER, completion_tokens INTEGER)"
            )
            message = "\u6539\u540d\u53eb\u300cDUN\u300d\u4e86"
            con.execute(
                "INSERT INTO traces VALUES (1, '2026-12-20T10:00:00+08:00', ?, ?, 'ok', 'llm', 5000, 3500, 30)",
                ("\u7238\u7238", message),
            )
            con.commit()
            con.close()
            db_hash = hashlib.sha256(db.read_bytes()).hexdigest()
            captured: dict = {}
            real_cycle = biomimetic_orchestrator.run_nightly_biomimetic_cycle

            def capture_cycle(*args, **kwargs):
                result = real_cycle(*args, **kwargs)
                captured.update(result)
                return result

            with mock.patch.object(sleep_cycle, "ROOT", root), \
                    mock.patch.object(sleep_cycle, "DB", db), \
                    mock.patch.object(sleep_cycle, "log"), \
                    mock.patch.object(
                        biomimetic_orchestrator,
                        "run_nightly_biomimetic_cycle",
                        side_effect=capture_cycle,
                    ):
                sleep_cycle._run_biomimetic_consolidation(sleep_hours=7.5, now=fixed_now)
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), db_hash)
            self.assertEqual(set(captured["steps"]), {
                "1_fact_extractor",
                "2_sleep_hippocampus",
                "3_emotional_residue_reset",
                "4_attention_nightly_forget",
                "5_weekly_rollup",
                "6_daily_health_report",
                "7_social_impression_refresh",
            })
            self.assertTrue(all(step["ok"] for step in captured["steps"].values()), captured)
            self.assertTrue((data / "bitemporal_facts.db").exists(), captured)
            self.assertTrue(bitemporal_facts.query_current_facts(data / "bitemporal_facts.db"))
            self.assertTrue((data / "hippocampus_retention.json").exists())
            self.assertTrue((data / "emotional_residue.json").exists())
            self.assertTrue((data / "weekly_milestones" / "latest.json").exists())
            self.assertTrue((data / "reports" / "biomimetic_daily_2026-12-20.md").exists())


if __name__ == "__main__":
    unittest.main()
