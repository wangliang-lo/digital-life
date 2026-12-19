# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import re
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

import attention  # noqa: E402
import emotional_residue  # noqa: E402
import garden  # noqa: E402
import life_loop  # noqa: E402
import sleep_cycle  # noqa: E402
import sleep_hippocampus  # noqa: E402
import weekly_rollup  # noqa: E402
from dl_server import prompt_builder as pb  # noqa: E402

TZ = timezone(timedelta(hours=8))


def _lcp_len(left: str, right: str) -> int:
    size = 0
    for a, b in zip(left, right):
        if a != b:
            break
        size += 1
    return size


class StateDescriptionD2Test(unittest.TestCase):
    def test_empty_garden_is_factual_not_lyrical(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            with mock.patch.object(garden, "STATE", tmp / "garden.json"), \
                    mock.patch.object(garden, "LOG", tmp / "garden.jsonl"):
                result = garden.look()
            self.assertTrue(result["ok"])
            self.assertNotIn("\u571f\u8fd8\u662f\u65b0\u7684", result["line"])
            self.assertIn("\u7a7a\u5730", result["line"])
            self.assertIn("\u8fd8\u6ca1\u79cd", result["line"])

    def test_life_loop_describe_has_no_numeric_minutes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            state = Path(tmp_dir) / "life.json"
            state.write_text(json.dumps({
                "activity": "reading",
                "ends_at": (datetime.now().astimezone() + timedelta(minutes=3)).isoformat(),
            }), encoding="utf-8")
            with mock.patch.object(life_loop, "STATE", state):
                text = life_loop.describe()
            self.assertIn("\u5feb\u6536\u5c3e\u4e86", text)
            self.assertNotIn("\u5927\u6982\u8fd8\u6709", text)
            self.assertIsNone(re.search(r"\d+\s*\u5206\u949f", text))

    def test_attention_describe_has_no_minutes_or_scripted_choice(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            state = Path(tmp_dir) / "attention.json"
            now = 1_800_000_000.0
            state.write_text(json.dumps({
                "mode": "focus",
                "target": "drawing",
                "kind": "draw",
                "since": now - 20 * 60,
                "calls": [
                    {"from": "caller", "text": "hello", "at": "2026-12-19T10:00:00+08:00"},
                    {"from": "caller", "text": "again", "at": "2026-12-19T10:01:00+08:00"},
                ],
                "residue": "",
            }), encoding="utf-8")
            with mock.patch.object(attention, "STATE", state), \
                    mock.patch.object(attention, "_now", return_value=now):
                text = attention.describe()
            self.assertIn("\u4e13\u6ce8\u4e86\u4e00\u9635", text)
            self.assertIn("caller", text)
            self.assertNotIn("\u53ef\u4ee5\u7ee7\u7eed", text)
            self.assertNotIn("\u653e\u4e0b\u753b\u7b14", text)
            self.assertIsNone(re.search(r"\d+\s*\u5206\u949f|\u5171\s*\d+\s*\u6b21", text))


class BiomimeticConsolidationD2Test(unittest.TestCase):
    def test_consolidation_generates_real_outputs_on_sunday_once(self) -> None:
        fixed_now = datetime(2026, 12, 20, 23, 30, tzinfo=TZ)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now if tz is None else fixed_now.astimezone(tz)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            root = Path(tmp_dir)
            data = root / "data"
            data.mkdir()
            db = data / "test.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
                "last_accessed TEXT, rehearsal_count INTEGER, mv REAL)"
            )
            con.execute("INSERT INTO books VALUES (1, 'rain old note', '2026-12-14', '2026-12-14', 0, 0.5)")
            con.execute("INSERT INTO books VALUES (2, 'rain new note', '2026-12-18', '2026-12-18', 1, 0.8)")
            con.commit()
            con.close()
            db_hash = hashlib.sha256(db.read_bytes()).hexdigest()
            old_quote = "\u4e0b\u96e8\u5929\u6f6e\u5527\u5527\u7684\uff0c\u8ba8\u538c\u6b7b\u4e86\u3002"
            new_quote = "\u665a\u4e0a\u542c\u7740\u7a97\u5916\u4e0b\u96e8\u5199\u65e5\u8bb0\uff0c\u5c45\u7136\u633a\u52a9\u7720\u7684\u3002"
            (data / "her_opinions.jsonl").write_text("\n".join([
                json.dumps({"id": "old", "at": "2026-12-15", "topics": ["rain"], "quote": old_quote}),
                json.dumps({"id": "new", "at": "2026-12-18", "topics": ["rain"], "quote": new_quote}),
            ]) + "\n", encoding="utf-8")
            emotional_residue.record_event(data, "hurt", intensity=0.8, now=fixed_now)
            with mock.patch.object(sleep_cycle, "ROOT", root), \
                    mock.patch.object(sleep_cycle, "DB", db), \
                    mock.patch.object(sleep_cycle, "datetime", FrozenDateTime), \
                    mock.patch.object(sleep_cycle, "log"), \
                    mock.patch.object(weekly_rollup, "_default_ollama_chat", side_effect=OSError("offline")), \
                    mock.patch.object(
                        weekly_rollup,
                        "generate_weekly_rollup",
                        wraps=weekly_rollup.generate_weekly_rollup,
                    ) as generate:
                sleep_cycle._run_biomimetic_consolidation(sleep_hours=7.5)
                sleep_cycle._run_biomimetic_consolidation(sleep_hours=7.5)
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), db_hash)
            for name in ("hippocampus_retention.json", "memory_links.jsonl", "opinion_drift.jsonl"):
                self.assertTrue((data / name).exists(), name)
            drifts = [json.loads(line) for line in (data / "opinion_drift.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(drifts), 1)
            residue = json.loads((data / "emotional_residue.json").read_text(encoding="utf-8"))
            self.assertNotIn("hurt", residue["items"])
            self.assertIn("groggy", residue["items"])
            self.assertTrue((data / "weekly_milestones" / "2026-W51.json").exists())
            self.assertTrue((data / "weekly_milestones" / "latest.json").exists())
            self.assertEqual(generate.call_count, 1)

    def test_run_tonight_passes_normal_and_resume_sleep_hours(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            sleep_state = tmp / "sleep.json"
            sleep_state.write_text(json.dumps({"hours": 9.0}), encoding="utf-8")
            with mock.patch.object(sleep_cycle, "SLEEP_STATE", sleep_state), \
                    mock.patch.object(sleep_cycle, "_already_done", return_value=False), \
                    mock.patch.object(sleep_cycle, "_mark_done"), \
                    mock.patch.object(sleep_cycle, "_restore_sleep_state"), \
                    mock.patch.object(sleep_cycle, "log"), \
                    mock.patch.object(sleep_cycle, "run_dreams", return_value="dream.md") as dreams:
                sleep_cycle.run_tonight("2026-12-19", {"hours": 8.25})
                sleep_cycle.run_tonight("2026-12-20")
            self.assertEqual(dreams.call_args_list, [
                mock.call(sleep_hours=8.25),
                mock.call(sleep_hours=9.0),
            ])

    def test_one_module_failure_does_not_block_the_next(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            root = Path(tmp_dir)
            with mock.patch.object(sleep_cycle, "ROOT", root), \
                    mock.patch.object(sleep_cycle, "DB", root / "data" / "test.db"), \
                    mock.patch.object(sleep_cycle, "log"), \
                    mock.patch.object(sleep_hippocampus, "run_sleep_consolidation", side_effect=RuntimeError("boom")), \
                    mock.patch.object(emotional_residue, "apply_sleep_reset", return_value={"items": {}}) as reset:
                sleep_cycle._run_biomimetic_consolidation(sleep_hours=6.0)
            reset.assert_called_once_with(root / "data", sleep_hours=6.0)


class PromptWiringD2Test(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        )

    def tearDown(self) -> None:
        (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        ) = self.runtime

    def _set_runtime(self, speaker: str, owner: bool, channel: str, message: str = "topic") -> None:
        pb.set_runtime(
            current_contact_id=lambda: "",
            current_speaker=lambda: speaker,
            is_owner_turn=lambda: owner,
            turn_message=lambda: message,
            turn_channel=lambda: channel,
        )

    def _seed_prompt_data(self, data: Path) -> None:
        emotional_residue.record_event(data, "warm", intensity=0.8, now=datetime.now().astimezone())
        weekly = data / "weekly_milestones"
        weekly.mkdir(parents=True)
        (weekly / "latest.json").write_text(json.dumps({
            "prompt_digest": "WEEKLY_PRIVATE_SENTINEL",
        }), encoding="utf-8")
        (data / "opinion_drift.jsonl").write_text(json.dumps({
            "topic_anchors": ["topic"],
            "old": {"at": "2026-12-01", "quote": "OLD_DRIFT_SENTINEL"},
            "new": {"at": "2026-12-18", "quote": "NEW_DRIFT_SENTINEL"},
        }) + "\n", encoding="utf-8")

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

    def test_owner_blocks_guest_privacy_and_solver_drift_skip(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            self._seed_prompt_data(data)
            patches = self._patches(data)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                self._set_runtime("owner", True, "web")
                owner = pb.persona_with_time("base", is_owner=True, channel="web", speaker="owner")
                self._set_runtime("guest", False, "web_guest")
                guest = pb.persona_with_time("base", is_owner=False, channel="web_guest", speaker="guest")
                self._set_runtime("solver-channel", True, "web")
                solver = pb.persona_with_time("base", is_owner=True, channel="web", speaker="solver-channel")
            self.assertIn("WEEKLY_PRIVATE_SENTINEL", owner)
            self.assertIn("OLD_DRIFT_SENTINEL", owner)
            self.assertIn("NEW_DRIFT_SENTINEL", owner)
            self.assertNotIn("WEEKLY_PRIVATE_SENTINEL", guest)
            self.assertNotIn("OLD_DRIFT_SENTINEL", solver)
            self.assertNotIn("NEW_DRIFT_SENTINEL", solver)

    def test_static_prefix_lcp_stays_above_1900(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            self._seed_prompt_data(data)
            patches = self._patches(data)
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
                self._set_runtime("owner", True, "wechat_private", "topic")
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
            common = _lcp_len(first, second)
            self.assertGreaterEqual(common, 1900, common)
            self.assertGreater(first.index("WEEKLY_PRIVATE_SENTINEL"), first.index("first dynamic digest"))


if __name__ == "__main__":
    unittest.main()
