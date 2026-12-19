# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
TOOLS = BRIDGE / "tools"
for path in (ROOT, BRIDGE, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import dl_api  # noqa: E402
import reading_tick  # noqa: E402
import sleep_cycle  # noqa: E402
import unfinished_state  # noqa: E402


def _reading_db(
    path: Path,
    replies: list[tuple[str, str]],
    total: int = 36,
    done: int = 34,
) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE book_chapters (book_name TEXT, chapter_num INTEGER, "
        "summary TEXT, emotion TEXT, content TEXT, read_at TEXT, created_at TEXT)"
    )
    con.execute("CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, reply TEXT)")
    for chapter in range(1, total + 1):
        read_at = "2026-12-18T20:00:00+08:00" if chapter <= done else ""
        con.execute(
            "INSERT INTO book_chapters VALUES (?,?,?,?,?,?,?)",
            ("Book", chapter, f"summary {chapter}", "", "content", read_at, ""),
        )
    for created_at, reply in replies:
        con.execute(
            "INSERT INTO traces (created_at, reply) VALUES (?, ?)",
            (created_at, reply),
        )
    con.commit()
    return con


class ReadingTickTrackDTest(unittest.TestCase):
    def test_stuck_numbered_chapter_pauses(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            con = _reading_db(
                Path(tmp) / "test.db",
                [("2026-12-19T11:00:00", "35 \u7ae0\u8fd8\u5361\u7740")],
            )
            try:
                held, reason = reading_tick._check_her_reading_hold(
                    con,
                    "Book",
                    35,
                    36,
                    now=datetime.fromisoformat("2026-12-19T12:00:00+08:00"),
                )
            finally:
                con.close()
            self.assertTrue(held)
            self.assertIn("35", reason)

    def test_last_chapter_and_owed_chapter_pause(self) -> None:
        replies = (
            "\u6700\u540e\u4e00\u7ae0\u7b49\u6211\u54ea\u5929\u4e0d\u72af\u61d2\u4e86\u518d\u7ffb",
            "\u6211\u8fd8\u6b20\u7740\u4e00\u7ae0",
        )
        for reply in replies:
            with self.subTest(reply=reply), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                con = _reading_db(
                    Path(tmp) / "test.db",
                    [("2026-12-19T11:00:00", reply)],
                    done=35,
                )
                try:
                    held, _reason = reading_tick._check_her_reading_hold(
                        con,
                        "Book",
                        36,
                        36,
                        now=datetime.fromisoformat("2026-12-19T12:00:00+08:00"),
                    )
                finally:
                    con.close()
                self.assertTrue(held)

    def test_remaining_count_sets_progress_boundary(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            con = _reading_db(
                Path(tmp) / "test.db",
                [("2026-12-19T11:00:00", "\u8fd8\u5269 2 \u7ae0\u6ca1\u770b")],
            )
            try:
                now = datetime.fromisoformat("2026-12-19T12:00:00+08:00")
                held_35, _ = reading_tick._check_her_reading_hold(con, "Book", 35, 36, now=now)
                held_34, _ = reading_tick._check_her_reading_hold(con, "Book", 34, 36, now=now)
            finally:
                con.close()
            self.assertTrue(held_35)
            self.assertFalse(held_34)

    def test_positive_claim_still_advances_normally(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            db = tmp / "test.db"
            now = datetime.now().astimezone()
            con = _reading_db(
                db,
                [(
                    now.replace(tzinfo=None).isoformat(timespec="seconds"),
                    "\u7b2c1\u7ae0\u5df2\u7ecf\u770b\u5b8c\u4e86",
                )],
                total=3,
                done=1,
            )
            con.close()
            life = tmp / "life.json"
            state = tmp / "state.json"
            life.write_text(json.dumps({
                "activity": "reading",
                "since": (now - timedelta(minutes=20)).isoformat(timespec="seconds"),
            }), encoding="utf-8")
            with mock.patch.object(reading_tick, "DB", db), \
                    mock.patch.object(reading_tick, "LIFE", life), \
                    mock.patch.object(reading_tick, "STATE", state), \
                    mock.patch.object(reading_tick, "LOG", tmp / "reading.jsonl"), \
                    redirect_stdout(io.StringIO()):
                rc = reading_tick.main()
            con = sqlite3.connect(db)
            try:
                read_at = con.execute(
                    "SELECT read_at FROM book_chapters WHERE chapter_num=2"
                ).fetchone()[0]
            finally:
                con.close()
            self.assertEqual(rc, 0)
            self.assertTrue(read_at)
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["last"]["chapter"], 2)


class SleepBackfillTrackDTest(unittest.TestCase):
    def test_resume_backfill_settles_once(self) -> None:
        local_tz = datetime.now().astimezone().tzinfo
        now = datetime(2026, 12, 19, 9, 38, 0, tzinfo=local_tz)
        last_at = datetime(2026, 12, 18, 22, 40, 0, tzinfo=local_tz)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz is None else now.astimezone(tz)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            activity = tmp / "activity.json"
            sleep_state = tmp / "sleep.json"
            activity.write_text(json.dumps({"at": last_at.isoformat()}), encoding="utf-8")
            sleep_state.write_text(json.dumps({"asleep": False}), encoding="utf-8")
            old_body = {"awake_since": (now - timedelta(hours=30)).isoformat()}
            with mock.patch.object(dl_api, "ACTIVITY_FILE", activity), \
                    mock.patch.object(dl_api, "SLEEP_STATE", sleep_state), \
                    mock.patch.object(dl_api, "MELATONIN_STATE", tmp / "melatonin.json"), \
                    mock.patch.object(dl_api, "datetime", FrozenDateTime), \
                    mock.patch.object(dl_api, "_melatonin_load", return_value={}), \
                    mock.patch("HORMONE.load_body", return_value=old_body), \
                    mock.patch("HORMONE.save_body"), \
                    mock.patch("HORMONE.on_wake", return_value={"body": {}}) as wake:
                dl_api.evaluate_sleep_state()
                first = sleep_state.read_text(encoding="utf-8")
                dl_api.evaluate_sleep_state()
                second = sleep_state.read_text(encoding="utf-8")
            payload = json.loads(second)
            self.assertEqual(payload["reason"], "resume_backfill")
            self.assertEqual(payload["slept_date"], "2026-12-19")
            self.assertFalse(payload["asleep"])
            self.assertEqual(payload["until"], now.isoformat(timespec="seconds"))
            self.assertEqual(payload["woke_at"], now.isoformat(timespec="seconds"))
            self.assertTrue(4.0 <= payload["hours"] <= 9.0)
            self.assertEqual(first, second)
            self.assertEqual(wake.call_count, 1)
            wake.assert_called_once_with(9.0)

    def test_daemon_runs_resume_cycle_once_without_changing_awake_state(self) -> None:
        class StopDaemon(Exception):
            pass

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            sleep_state = tmp / "sleep.json"
            cycle_state = tmp / "cycle.json"
            today = datetime.now().date().isoformat()
            original = json.dumps({
                "asleep": False,
                "reason": "resume_backfill",
                "slept_date": today,
            })
            sleep_state.write_text(original, encoding="utf-8")
            calls: list[str] = []

            def fake_run(day: str) -> None:
                calls.append(day)
                sleep_cycle._mark_done(day)

            with mock.patch.object(sleep_cycle, "SLEEP_STATE", sleep_state), \
                    mock.patch.object(sleep_cycle, "STATE", cycle_state), \
                    mock.patch.object(sleep_cycle, "run_tonight", side_effect=fake_run), \
                    mock.patch.object(sleep_cycle.time, "sleep", side_effect=StopDaemon), \
                    mock.patch.object(sleep_cycle, "log"):
                with self.assertRaises(StopDaemon):
                    sleep_cycle.daemon()
            self.assertEqual(calls, [today])
            self.assertEqual(sleep_state.read_text(encoding="utf-8"), original)


class UnfinishedStateTrackDTest(unittest.TestCase):
    def test_old_promise_expires_and_fresh_one_remains(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            now = datetime.fromisoformat("2026-12-19T12:00:00+08:00")
            ledger = {
                "people": {
                    "father": {
                        "open_promises": [
                            {"text": "old promise", "at": (now - timedelta(days=30)).isoformat()},
                            {"text": "fresh promise", "at": now.isoformat()},
                        ]
                    },
                    "solver": {"open_promises": []},
                }
            }
            (data / "relationship_ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
            context = unfinished_state.build_free_time_context(data_dir=data, now=now)
            self.assertNotIn("old promise", context)
            self.assertIn("fresh promise", context)

    def test_twice_repeated_topic_is_not_injected_again(self) -> None:
        phrase = "\u9662\u5b50\u662f\u7a7a\u7684\uff0c\u571f\u8fd8\u662f\u65b0\u7684"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            now = datetime.fromisoformat("2026-12-19T12:00:00+08:00")
            (data / "wants.json").write_text(json.dumps([
                {"text": phrase, "at": now.isoformat()},
            ]), encoding="utf-8")
            rows = [
                {"type": "message", "from": "xiaoyu", "at": now.replace(hour=hour).isoformat(), "text": phrase}
                for hour in (9, 10)
            ]
            (data / "solver_channel.jsonl").write_text(
                "\n".join(json.dumps(row) for row in rows) + "\n",
                encoding="utf-8",
            )
            context = unfinished_state.build_free_time_context(data_dir=data, now=now)
            self.assertNotIn("\u5fc3\u613f", context)
            self.assertEqual(context.count(phrase), 1)

    def test_blank_turn_still_returns_empty_context(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            data = Path(tmp_dir)
            (data / "wants.json").write_text(json.dumps(["anything"]), encoding="utf-8")
            self.assertEqual(
                unfinished_state.build_free_time_context(data_dir=data, blank_turn=True),
                "",
            )


if __name__ == "__main__":
    unittest.main()
