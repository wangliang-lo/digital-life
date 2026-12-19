#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026-12-14 待修清单修复的离线回归测试。"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
if not BRIDGE.exists():
    BRIDGE = ROOT / "wechat_bridge"
TOOLS = BRIDGE / "tools"
for p in (ROOT, BRIDGE, TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import canvas  # noqa: E402
import dl_api  # noqa: E402
from digital_life import DigitalLifeV2, strip_control_tags  # noqa: E402
import her_state  # noqa: E402
import life_loop  # noqa: E402
import backup_memory  # noqa: E402


class Fixes20261214Test(unittest.TestCase):
    # --- #2 画布流程 ---
    def test_paint_and_practice_tags_survive_strip(self) -> None:
        raw = "[DRAW: 蓝鱼][PAINT: 红圆 左边][PAINT_LOOK][PAINT_UNDO][PRACTICE: 鱼][PRACTICE_SAVE][PRACTICE_PICK: 鱼, 1][PAINT_DONE: 蓝鱼] 画好了"
        cleaned = strip_control_tags(raw)
        for tag in ("[DRAW:", "[PAINT:", "[PAINT_LOOK]", "[PAINT_UNDO]", "[PRACTICE:", "[PRACTICE_SAVE]", "[PRACTICE_PICK:", "[PAINT_DONE:"):
            self.assertIn(tag, cleaned)
        self.assertIn("画好了", cleaned)

    def test_canvas_cleanup_stale_empty_and_old_strokes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            state_path = tmp / "canvas.json"
            drawn_dir = tmp / "drawn"
            preview_path = drawn_dir / "canvas-live.png"
            with patch.object(canvas, "DATA", tmp), \
                 patch.object(canvas, "STATE", state_path), \
                 patch.object(canvas, "FINAL_DIR", drawn_dir), \
                 patch.object(canvas, "PREVIEW", preview_path):
                old_empty = (datetime.now().astimezone() - timedelta(hours=7)).isoformat(timespec="seconds")
                state_path.write_text(json.dumps({"strokes": [], "batches": [], "title": "旧空画布", "started_at": old_empty, "updated_at": ""}), encoding="utf-8")
                res1 = canvas.cleanup_stale()
                self.assertEqual(res1["action"], "cleared_empty")
                self.assertFalse(state_path.exists())

                old_work = (datetime.now().astimezone() - timedelta(hours=25)).isoformat(timespec="seconds")
                state_path.write_text(json.dumps({
                    "strokes": [{"shape": "circle", "color": "red", "place": "中", "size": "中"}],
                    "batches": [1],
                    "title": "旧画",
                    "started_at": old_work,
                    "updated_at": old_work,
                }), encoding="utf-8")
                res2 = canvas.cleanup_stale()
                self.assertEqual(res2["action"], "auto_finished")
                self.assertTrue(res2["result"]["ok"])
                self.assertTrue((drawn_dir / res2["result"]["name"]).exists())

    def test_maybe_draw_and_multi_paint(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            state_path = tmp / "canvas.json"
            drawn_dir = tmp / "drawn"
            preview_path = drawn_dir / "canvas-live.png"
            with patch.object(canvas, "DATA", tmp), \
                 patch.object(canvas, "STATE", state_path), \
                 patch.object(canvas, "FINAL_DIR", drawn_dir), \
                 patch.object(canvas, "PREVIEW", preview_path), \
                 patch("doodle.OUT_DIR", drawn_dir), \
                 patch("space.go"), \
                 patch("attention.focus"):
                cleaned, res = dl_api.maybe_draw("[DRAW: 蓝鱼 中] 画条鱼")
                self.assertEqual(cleaned, "画条鱼")
                self.assertIsNotNone(res)
                self.assertTrue(str(res.get("name") or "").startswith("doodle-"))
                self.assertTrue((drawn_dir / res["name"]).exists())

                cleaned2, res2 = dl_api.maybe_draw("[DRAW: 窗外] 起个标题")
                self.assertEqual(cleaned2, "起个标题")
                self.assertTrue(res2 and res2.get("canvas"))

                reply, paint_res = dl_api.maybe_paint("[PAINT: 红圆 左边] [PAINT: 黄太阳 右上] [PAINT_DONE: 风景] 完成")
                self.assertEqual(reply, "完成")
                self.assertTrue(paint_res and paint_res.get("finished"))
                self.assertTrue(str(paint_res.get("name") or "").startswith("her-"))
                self.assertTrue((drawn_dir / paint_res["name"]).exists())

    # --- #1 醒来后上下文边界 ---
    def test_wake_preserves_last_sleep_and_cuts_history(self) -> None:
        import HORMONE  # noqa: PLC0415

        live_body = BRIDGE / "data" / "body_state.json"
        live_body_mtime = live_body.stat().st_mtime if live_body.exists() else None
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            sleep_file = tmp / "sleep_state.json"
            marker = tmp / "asleep.marker"
            since_dt = datetime.now() - timedelta(hours=10)
            until_dt = datetime.now() - timedelta(hours=1)
            sleep_file.write_text(json.dumps({
                "asleep": True,
                "since": since_dt.astimezone().isoformat(timespec="seconds"),
                "until": until_dt.astimezone().isoformat(timespec="seconds"),
                "hours": 9.0,
                "reason": "test",
            }), encoding="utf-8")
            (tmp / "data").mkdir(exist_ok=True)
            with patch.object(dl_api, "ROOT", tmp), \
                 patch.object(dl_api, "SLEEP_STATE", sleep_file), \
                 patch.object(dl_api, "ASLEEP_MARKER", marker), \
                 patch.object(dl_api, "_enter_global_sleep"), \
                 patch.object(dl_api.HORMONES, "on_wake"), \
                 patch.object(HORMONE, "STATE_FILE", tmp / "data" / "hormones.json"), \
                 patch("space.go"):
                dl_api.set_sleep_state(wake=True)
            if live_body_mtime is not None:
                self.assertEqual(live_body.stat().st_mtime, live_body_mtime)
            saved = json.loads(sleep_file.read_text(encoding="utf-8"))
            self.assertFalse(saved["asleep"])
            self.assertIn("last_sleep", saved)
            self.assertTrue(saved["last_sleep"]["woke_at"])

            captured: dict = {}

            def fake_llm(msgs):
                captured["messages"] = msgs
                return "早安。"

            life = DigitalLifeV2(
                tmp / "xiaoyu.db",
                auto_load=False,
                embed_on_write=False,
                offline_llm=False,
                llm_fn=fake_llm,
                rng_seed=1,
            )
            try:
                old_ts = since_dt - timedelta(minutes=20)
                life.history = [
                    {"role": "user", "content": "睡前聊聊"},
                    {"role": "assistant", "content": "嗯，再翻两页就睡。"},
                ]
                life.history_times = [old_ts, old_ts]
                life.last_interaction = old_ts
                with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}), \
                     patch.object(life.external, "context_for_query", return_value=""):
                    life.chat("【自由时间】早", user="solver-channel", remember=False)
                joined = "\n".join(str(m.get("content") or "") for m in captured["messages"])
                self.assertNotIn("再翻两页就睡", joined)
                self.assertIn("时间边界", joined)
            finally:
                life.close()

    def test_gap_over_3h_cuts_history(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            captured: dict = {}
            life = DigitalLifeV2(
                tmp / "test.db",
                auto_load=False,
                embed_on_write=False,
                offline_llm=False,
                llm_fn=lambda msgs: captured.update({"messages": msgs}) or "新话题。",
            )
            try:
                old_ts = datetime.now() - timedelta(hours=4)
                life.history = [
                    {"role": "user", "content": "四小时前的话"},
                    {"role": "assistant", "content": "四小时前的回复"},
                ]
                life.history_times = [old_ts, old_ts]
                life.last_interaction = old_ts
                with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}), \
                     patch.object(life.external, "context_for_query", return_value=""):
                    life.chat("现在怎么样", user="测试", remember=True)
                joined = "\n".join(str(m.get("content") or "") for m in captured["messages"])
                self.assertNotIn("四小时前的回复", joined)
                self.assertIn("超过 3 小时", joined)
            finally:
                life.close()

    # --- #4 空回复区分与重试 ---
    def test_empty_reply_silent_no_retry_and_tags_only_retries_once(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            calls = []

            def silent_llm(msgs):
                calls.append(msgs)
                return "[SOLVER_SILENT]"

            life = DigitalLifeV2(tmp / "s.db", auto_load=False, embed_on_write=False, llm_fn=silent_llm)
            try:
                with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}), \
                     patch.object(life.external, "context_for_query", return_value=""):
                    res = life.chat("自由时间", user="solver-channel", remember=False)
                self.assertEqual(len(calls), 1)
                self.assertEqual(res["empty_reason"], "solver_silent")
            finally:
                life.close()

            calls2 = []

            def tags_then_text(msgs):
                calls2.append(msgs)
                if len(calls2) == 1:
                    return '[SELF_CONTROL: {"joy_delta":0,"hurt_delta":0,"impulse_delta":0,"resolve_obsession":false,"reason":"ok"}]'
                return "刚想了一下，还是说一句。"

            life2 = DigitalLifeV2(tmp / "t.db", auto_load=False, embed_on_write=False, llm_fn=tags_then_text)
            try:
                with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}), \
                     patch.object(life2.external, "context_for_query", return_value=""):
                    res2 = life2.chat("自由时间", user="solver-channel", remember=False)
                self.assertEqual(len(calls2), 2)
                self.assertEqual(res2["reply"], "刚想了一下，还是说一句。")
                self.assertEqual(res2["empty_reason"], "")
            finally:
                life2.close()

            life3 = DigitalLifeV2(tmp / "o.db", auto_load=False, embed_on_write=False, llm_fn=lambda _m: "")
            try:
                with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}), \
                     patch.object(life3.external, "context_for_query", return_value=""):
                    res3 = life3.chat("自由时间", user="solver-channel", remember=False)
                self.assertEqual(res3["empty_reason"], "offline")
                self.assertIsNone(res3["trace_id"])
                self.assertEqual(life3.library.get_traces(limit=5), [])
            finally:
                life3.close()

    # --- #3 读书进度限流与校准 ---
    def test_reading_tick_limits_and_claim_pause(self) -> None:
        if not (TOOLS / "reading_tick.py").exists():
            self.skipTest("reading_tick.py is private")
        import reading_tick  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            db = tmp / "xiaoyu.db"
            life_path = tmp / "life_state.json"
            state_path = tmp / "reading_tick_state.json"
            log_path = tmp / "reading_log.jsonl"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE book_chapters (book_name TEXT, chapter_num INTEGER, summary TEXT, emotion TEXT, content TEXT, read_at TEXT, created_at TEXT)")
            con.execute("CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, reply TEXT)")
            for ch in range(1, 38):
                read_at = "2026-12-10T20:00:00+08:00" if ch <= 36 else ""
                con.execute("INSERT INTO book_chapters VALUES (?,?,?,?,?,?,?)", ("人间草木", ch, f"s{ch}", "", "c", read_at, ""))
            con.execute("INSERT INTO traces (created_at, reply) VALUES (?, ?)",
                        (datetime.now().replace(tzinfo=None).isoformat(timespec="seconds"), "明天把第35章收干净"))
            con.commit()
            con.close()

            life_path.write_text(json.dumps({
                "activity": "reading",
                "since": (datetime.now().astimezone() - timedelta(minutes=20)).isoformat(timespec="seconds"),
            }), encoding="utf-8")

            with patch.object(reading_tick, "DB", db), \
                 patch.object(reading_tick, "LIFE", life_path), \
                 patch.object(reading_tick, "STATE", state_path), \
                 patch.object(reading_tick, "LOG", log_path):
                rc = reading_tick.main()
                self.assertEqual(rc, 0)
                con = sqlite3.connect(db)
                r36 = con.execute("SELECT read_at FROM book_chapters WHERE chapter_num=36").fetchone()[0]
                r37 = con.execute("SELECT read_at FROM book_chapters WHERE chapter_num=37").fetchone()[0]
                con.close()
                self.assertTrue(r36)
                self.assertEqual(r37, "")
                st = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(st["claimed"]["chapter"], 35)
                self.assertIn("暂停", st["paused_reason"])

                now = datetime.now().astimezone()
                log_path.write_text("\n".join(json.dumps({"at": now.isoformat(timespec="seconds"), "book": "俗世奇人", "chapter": i}) for i in (1, 2, 3)) + "\n", encoding="utf-8")
                self.assertEqual(reading_tick._today_count(now), 3)
                self.assertEqual(reading_tick._cn_to_int("三十五"), 35)

    # --- #5 老程陪练快速降级 ---
    def test_laocheng_gemini_timeout_no_retry_loop(self) -> None:
        if not (TOOLS / "laocheng_train.py").exists():
            self.skipTest("laocheng_train.py is private")
        import laocheng_train  # noqa: PLC0415

        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")) as mocked_open, \
             patch.object(laocheng_train, "_log"):
            out = laocheng_train.gemini("k", "sys", [], "")
        self.assertEqual(out, "")
        self.assertEqual(mocked_open.call_count, 1)

    # --- #6 备份守护 ---
    def test_backup_wall_clock_and_timeouts(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            hb = tmp / "backup_heartbeat.json"
            log_path = tmp / "backup_log.jsonl"
            t1 = (datetime.now().astimezone() - timedelta(hours=25)).isoformat(timespec="seconds")
            t2 = (datetime.now().astimezone() - timedelta(hours=2)).isoformat(timespec="seconds")
            log_path.write_text(
                json.dumps({"at": t1, "ok": True}) + "\n" + json.dumps({"at": t2, "ok": False}) + "\n",
                encoding="utf-8",
            )
            with patch.object(backup_memory, "HEARTBEAT", hb), \
                 patch.object(backup_memory, "LOG", log_path):
                last_ok = backup_memory._last_success_at()
                self.assertIsNotNone(last_ok)
                self.assertEqual(last_ok.isoformat(timespec="seconds"), t1)
                backup_memory._write_heartbeat("idle", t2, t1)
                self.assertTrue(hb.exists())
                data = json.loads(hb.read_text(encoding="utf-8"))
                self.assertEqual(data["status"], "idle")

            timeouts = []

            def fake_run(cmd, **kwargs):
                timeouts.append(kwargs.get("timeout"))
                class R:
                    returncode = 0
                    stdout = ""
                    stderr = ""
                return R()

            with patch("subprocess.run", side_effect=fake_run):
                ok = backup_memory.upload(tmp / "a.gz")
            self.assertTrue(ok)
            self.assertEqual(timeouts, [60, 600, 60])

    # --- #7 电脑睡眠后剩余分钟不为负 & 强制结算 ---
    def test_her_state_nonnegative_and_life_loop_gap_settle(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            life_file = tmp / "life_state.json"
            hb_file = tmp / "life_heartbeat.json"
            events_file = tmp / "life_events.jsonl"
            past = (datetime.now().astimezone() - timedelta(minutes=45)).isoformat(timespec="seconds")
            life_file.write_text(json.dumps({
                "activity": "drawing",
                "label": "画画",
                "room": "easel",
                "since": past,
                "ends_at": past,
            }), encoding="utf-8")
            hb_file.write_text(json.dumps({"at": past}), encoding="utf-8")

            with patch.object(her_state, "DATA", tmp), \
                 patch.object(her_state.space, "sync_from_activity", return_value={"room": "easel", "name": "画架"}), \
                 patch.object(her_state.space, "settle", return_value={"room": "easel", "name": "画架"}), \
                 patch.object(her_state.space, "minutes_here", return_value=45.0), \
                 patch.object(her_state.attention, "snapshot", return_value={"mode": "focus", "target": "画画", "calls": []}):
                snap = her_state.snapshot()
                self.assertEqual(snap["activity_remaining_min"], 0.0)
                self.assertTrue(snap["activity_overdue"])
                rendered = her_state.render(snap)
                self.assertIn("已超时", rendered)

            sleep_patch = (
                patch.object(life_loop, "_is_asleep", return_value=False)
                if hasattr(life_loop, "_is_asleep")
                else patch.object(life_loop, "_sleep", return_value={})
            )
            with patch.object(life_loop, "DATA", tmp), \
                 patch.object(life_loop, "STATE", life_file), \
                 patch.object(life_loop, "HEARTBEAT", hb_file), \
                 patch.object(life_loop, "EVENTS", events_file), \
                 sleep_patch, \
                 patch.object(life_loop, "_maybe_fall_asleep", return_value=False), \
                 patch.object(life_loop, "_follow_intent", return_value=None), \
                 patch.object(life_loop.space, "settle"), \
                 patch.object(life_loop.space, "where", return_value={"room": "easel"}), \
                 patch.object(life_loop.space, "go"), \
                 patch.object(life_loop.attention, "idle"), \
                 patch.object(life_loop.attention, "focus"), \
                 patch.object(life_loop.attention, "snapshot", return_value={"mode": "focus", "calls": ["x"]}), \
                 patch.object(canvas, "STATE", tmp / "canvas.json"), \
                 patch.object(canvas, "cleanup_stale", return_value={"action": "none"}):
                new_state = life_loop.tick(json.loads(life_file.read_text(encoding="utf-8")))
            self.assertNotEqual(new_state["ends_at"], past)

    # --- 12-15 复查新项 ---
    def test_solver_channel_woke_note_aware_time(self) -> None:
        import solver_channel  # noqa: PLC0415
        import say_goodnight  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            (tmp / "data").mkdir(exist_ok=True)
            woke_iso = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat(timespec="seconds")
            (tmp / "data" / "sleep_state.json").write_text(json.dumps({
                "asleep": False,
                "last_sleep": {"since": woke_iso, "woke_at": woke_iso},
            }), encoding="utf-8")
            captured: dict = {}

            def fake_api_chat(prompt: str) -> dict:
                captured["prompt"] = prompt
                return {"source": "llm", "solver_silent": True, "reply": ""}

            with patch.object(solver_channel, "ROOT", tmp), \
                 patch.object(solver_channel, "STATE", tmp / "data" / "sc_state.json"), \
                 patch.object(solver_channel, "INBOX", tmp / "data" / "sc.jsonl"), \
                 patch.object(solver_channel, "load_state", return_value={"day": datetime.now().astimezone().date().isoformat(), "count": 0, "last_wake": 0}), \
                 patch.object(solver_channel, "save_state"), \
                 patch.object(solver_channel, "drive_score", return_value=(1.0, "test")), \
                 patch.object(solver_channel, "_log_drive"), \
                 patch.object(solver_channel, "records", return_value=[]), \
                 patch.object(solver_channel, "latest_replies", return_value=[]), \
                 patch.object(solver_channel, "pending_messages", return_value=[]), \
                 patch.object(solver_channel, "api_chat", side_effect=fake_api_chat), \
                 patch.object(say_goodnight, "deliver_pending", return_value={"delivered": False}), \
                 patch.dict(os.environ, {"XIAOYU_DRIVE_GATE": "0"}):
                solver_channel.wake()
            self.assertIn("你刚睡醒不久", captured.get("prompt", ""))

    def test_easel_and_painting_block_reflect_actual_canvas(self) -> None:
        from dl_server import prompt_builder  # noqa: PLC0415

        with patch("space.settle", return_value={"room": "easel"}), \
             patch("canvas.snapshot", return_value={"strokes": 0, "title": "", "updated_at": ""}), \
             patch("gesture.library", return_value=[]):
            room_txt = prompt_builder.room_context_block()
            paint_txt = prompt_builder.painting_block()
        self.assertIn("空的（0 笔）", room_txt)
        self.assertNotIn("上回没画完", room_txt)
        self.assertIn("空的（0 笔）", paint_txt)
        self.assertIn("不会生成图片", paint_txt)

        with patch("space.settle", return_value={"room": "easel"}), \
             patch("canvas.snapshot", return_value={"strokes": 4, "title": "蓝鱼", "updated_at": ""}), \
             patch("gesture.library", return_value=[]):
            room_txt2 = prompt_builder.room_context_block()
            paint_txt2 = prompt_builder.painting_block()
        self.assertIn("已有 4 笔", paint_txt2)
        self.assertIn("蓝鱼", paint_txt2)
        self.assertIn("4 笔", room_txt2)

    def test_life_loop_asleep_beats_follow_intent(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            life_file = tmp / "life_state.json"
            events_file = tmp / "life_events.jsonl"
            hb_file = tmp / "life_heartbeat.json"
            hb_file.write_text(json.dumps({"at": datetime.now().astimezone().isoformat(timespec="seconds")}), encoding="utf-8")
            sleep_patch = (
                patch.object(life_loop, "_is_asleep", return_value=True)
                if hasattr(life_loop, "_is_asleep")
                else patch.object(life_loop, "_sleep", return_value={"asleep": True})
            )
            with patch.object(life_loop, "DATA", tmp), \
                 patch.object(life_loop, "STATE", life_file), \
                 patch.object(life_loop, "HEARTBEAT", hb_file), \
                 patch.object(life_loop, "EVENTS", events_file), \
                 sleep_patch, \
                 patch.object(life_loop, "_maybe_fall_asleep", return_value=False), \
                 patch.object(life_loop, "_follow_intent", side_effect=AssertionError("睡着时不应执行 _follow_intent")), \
                 patch.object(life_loop.space, "settle"), \
                 patch.object(life_loop.attention, "idle"), \
                 patch.object(canvas, "cleanup_stale", return_value={"action": "none"}):
                st = life_loop.tick({"activity": "reading", "room": "desk"})
            self.assertEqual(st["activity"], "sleeping")

    def test_watchdog_laocheng_makeup_and_ollama_service(self) -> None:
        if not (TOOLS / "watchdog.py").exists():
            self.skipTest("watchdog.py is private")
        import watchdog  # noqa: PLC0415

        self.assertIn("ollama", [svc[0] for svc in watchdog.SERVICES])

    # --- 12-15 下午体感优化 ---
    def test_city_override_not_reverted_by_stale_meta(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            db = Path(tmp_dir) / "city.db"
            life1 = DigitalLifeV2(db, auto_load=False, embed_on_write=False, offline_llm=True, city="杭州")
            life1._save_state()
            life1.close()

            life2 = DigitalLifeV2(db, auto_load=True, embed_on_write=False, offline_llm=True, city="上海")
            try:
                self.assertEqual(life2.city, "上海")
                self.assertEqual(life2.external.city, "上海")
            finally:
                life2.close()

    def test_life_loop_describe_empty_canvas_truthful(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            life_file = tmp / "life_state.json"
            future = (datetime.now().astimezone() + timedelta(minutes=15)).isoformat(timespec="seconds")
            life_file.write_text(json.dumps({
                "activity": "drawing",
                "label": "画画",
                "ends_at": future,
            }), encoding="utf-8")
            with patch.object(life_loop, "STATE", life_file), \
                 patch.object(canvas, "snapshot", return_value={"strokes": 0, "title": ""}):
                desc_empty = life_loop.describe()
            self.assertIn("画布是空的（0 笔）", desc_empty)
            self.assertNotIn("大概还有", desc_empty)

            with patch.object(life_loop, "STATE", life_file), \
                 patch.object(canvas, "snapshot", return_value={"strokes": 3, "title": "番茄"}):
                desc_work = life_loop.describe()
            self.assertIn("已有 3 笔", desc_work)

    def test_evaluate_sleep_state_stuck_fix_preserves_new_awake_since(self) -> None:
        import HORMONE  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            (tmp / "data").mkdir(exist_ok=True)
            old_ts = (datetime.now().astimezone() - timedelta(hours=25)).isoformat(timespec="seconds")
            now_ts = datetime.now().astimezone().isoformat(timespec="seconds")
            body_file = tmp / "data" / "body_state.json"
            body_file.write_text(json.dumps({
                "fatigue": 0.9, "drowsy": 0.9, "debt": 8.0, "awake_since": old_ts,
            }), encoding="utf-8")
            act_file = tmp / "data" / "last_activity.json"
            act_file.write_text(json.dumps({"at": now_ts}), encoding="utf-8")
            mel_file = tmp / "data" / "melatonin.json"
            sleep_file = tmp / "data" / "sleep_state.json"
            sleep_file.write_text(json.dumps({"asleep": False}), encoding="utf-8")

            with patch.object(HORMONE, "STATE_FILE", tmp / "data" / "hormones.json"), \
                 patch.object(dl_api, "ACTIVITY_FILE", act_file), \
                 patch.object(dl_api, "MELATONIN_STATE", mel_file), \
                 patch.object(dl_api, "_melatonin_load", return_value={}), \
                 patch.object(dl_api, "SLEEP_STATE", sleep_file):
                dl_api.evaluate_sleep_state()
            saved = json.loads(body_file.read_text(encoding="utf-8"))
            self.assertNotEqual(saved["awake_since"], old_ts)
            self.assertEqual(saved["debt"], 0.0)

    def test_doodle_tomato_and_basket_render(self) -> None:
        import doodle  # noqa: PLC0415

        strokes = doodle.parse("红番茄 中 大；棕篮子 左下；红苹果 右上")
        shapes = [s["shape"] for s in strokes]
        self.assertEqual(shapes, ["tomato", "basket", "apple"])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            res = doodle.render("红番茄 中 大；棕篮子 左下", out_dir=Path(tmp_dir))
            self.assertTrue(res and Path(res["path"]).exists())
            self.assertIn("番茄", res["caption"])
            self.assertIn("篮子", res["caption"])

    # --- 12-16 观察项回归单测 ---
    def test_retry_extracts_thought_and_open_tags(self) -> None:
        from digital_life import DigitalLifeV2  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            responses = iter([
                "[THOUGHT: only]",
                "[THOUGHT: 睡了一觉，梦里的被子还是暖的。]\n睡醒啦，被子里还有点暖和\n[OPEN: book]",
            ])
            life = DigitalLifeV2(
                tmp / "retry_tags.db",
                auto_load=False,
                embed_on_write=False,
                offline_llm=False,
                llm_fn=lambda msgs: next(responses),
            )
            try:
                with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}), \
                     patch.object(life.external, "context_for_query", return_value=""):
                    res = life.chat("自由时间", user="solver-channel", remember=False)
            finally:
                life.close()

        self.assertEqual(res["reply"], "睡醒啦，被子里还有点暖和")
        self.assertNotIn("[THOUGHT", res["reply"])
        self.assertNotIn("[OPEN", res["reply"])
        self.assertEqual(res["thought"], "睡了一觉，梦里的被子还是暖的。")
        self.assertEqual(res["her_open"], "book")

    def test_strip_orphan_brackets_preserves_balanced_tags(self) -> None:
        from dl_server.text_utils import strip_orphan_brackets  # noqa: PLC0415

        self.assertEqual(strip_orphan_brackets("[STICKER: 笑]"), "[STICKER: 笑]")
        self.assertEqual(strip_orphan_brackets("这书读着轻\n[STICKER: 笑]"), "这书读着轻\n[STICKER: 笑]")
        self.assertEqual(strip_orphan_brackets("【通知】"), "【通知】")
        self.assertEqual(strip_orphan_brackets("哈哈]"), "哈哈")
        self.assertEqual(strip_orphan_brackets("]哈哈"), "哈哈")
        self.assertEqual(strip_orphan_brackets("text]]"), "text")

    def test_doodle_mint_droplet_and_skipped_feedback(self) -> None:
        import doodle  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            res = doodle.render("天空 上；灰云 中上；雨 中；绿草 下；薄荷 中 大；雨珠 点 小", out_dir=Path(tmp_dir))
            self.assertTrue(res and Path(res["path"]).exists())
            self.assertIn("薄荷", res["caption"])
            self.assertIn("雨珠", res["caption"])
            self.assertEqual(res["skipped"], [])

            res_skip = doodle.render("绿草 下；未知奇物 中", out_dir=Path(tmp_dir))
            self.assertEqual(res_skip["skipped"], ["未知奇物 中"])

    def test_tic_move_multiline_and_longest_match(self) -> None:
        self.assertEqual(dl_api.infer_tic_move("绿丛也行，那就当它是薄荷了。\n||| 棋我下右边中间，6。"), 6)
        self.assertEqual(dl_api.infer_tic_move("我下下边中间"), 8)
        self.assertEqual(dl_api.infer_tic_move("我下中间"), 5)
        self.assertEqual(dl_api.infer_tic_move_bare("很好。\n左上角"), 1)
        self.assertIsNone(dl_api.infer_tic_move("这篇读后感中间一段写得很好"))

    def test_tic_no_false_start_on_doodle_redraw_and_father_first(self) -> None:
        import tictactoe  # noqa: PLC0415

        tic_live = BRIDGE / "data" / "tictactoe.json"
        body_live = BRIDGE / "data" / "body_state.json"
        tic_mtime = tic_live.stat().st_mtime if tic_live.exists() else None
        body_mtime = body_live.stat().st_mtime if body_live.exists() else None

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp_tic = Path(tmp_dir) / "tictactoe.json"
            with patch.object(tictactoe, "STATE", tmp_tic), \
                 patch.object(dl_api, "TICTAC_FILE", tmp_tic):
                res_doodle: dict = {}
                dl_api.maybe_start_tic_from_words("薄荷真没画进去啊。\n那我换个说法再来。\n[DOODLE: 薄荷 中]", res_doodle)
                self.assertFalse(tmp_tic.exists(), "画画说'再来'误触发了井字棋开局")
                self.assertNotIn("tictac_new", res_doodle)

                state = tictactoe.new_game("father", first="other")
                self.assertEqual(state["opponent"], "father")
                self.assertEqual(state["turn"], "other")
                self.assertIn("等爸爸先落", dl_api.tic_new_note(state))

        self.assertEqual(tic_live.stat().st_mtime if tic_live.exists() else None, tic_mtime)
        self.assertEqual(body_live.stat().st_mtime if body_live.exists() else None, body_mtime)

    # --- 体感优化第一步：只读未完成汇聚与空白时间 ---
    def test_unfinished_state_collect_and_render(self) -> None:
        import unfinished_state  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            d = Path(tmp_dir)
            now = datetime.now().astimezone()
            (d / "life_state.json").write_text(json.dumps({
                "activity": "drawing", "label": "画画", "room": "easel",
            }), encoding="utf-8")
            (d / "tictactoe.json").write_text(json.dumps({
                "board": ["her", "", "", "", "other", "her", "", "other", "other"],
                "turn": "her", "opponent": "father", "result": "",
            }), encoding="utf-8")
            (d / "reading_tick_state.json").write_text(json.dumps({
                "last": {"book": "俗世奇人", "chapter": 29},
                "claimed": {"book": "俗世奇人", "chapter": 28},
            }), encoding="utf-8")
            (d / "finished_books.json").write_text(json.dumps([{"book": "小王子"}]), encoding="utf-8")
            (d / "doodles.jsonl").write_text(
                json.dumps({"at": now.isoformat(timespec="seconds"), "skipped": ["星云"], "spec": "星云 中"}) + "\n",
                encoding="utf-8",
            )
            (d / "wants.json").write_text(json.dumps([{"text": "想画一盆真的薄荷"}]), encoding="utf-8")
            (d / "solver_channel.jsonl").write_text("\n".join([
                json.dumps({"type": "message", "from": "xiaoyu", "text": "第一句自己的话\n（涂鸦画好了：草地）"}),
                json.dumps({"type": "message", "from": "xiaoyu", "text": "第二句：外头天阴着。"}),
                json.dumps({"type": "message", "from": "xiaoyu", "text": "第三句：被窝里再看两页。"}),
            ]) + "\n", encoding="utf-8")

            ctx = unfinished_state.build_free_time_context(data_dir=d, now=now, blank_turn=False)
            self.assertIn("画布上目前 0 笔", ctx)
            self.assertIn("你占 1左上、6右中", ctx)
            self.assertIn("爸爸占 5中间、8下中、9右下", ctx)
            self.assertIn("空着 2、3、4、7", ctx)
            self.assertIn("《俗世奇人》读到第 28 章", ctx)
            self.assertIn("星云", ctx)
            self.assertIn("第一句自己的话", ctx)
            self.assertNotIn("（涂鸦画好了", ctx)
            self.assertEqual(unfinished_state.build_free_time_context(data_dir=d, now=now, blank_turn=True), "")

    def test_solver_channel_wake_includes_context_and_respects_blank_turn(self) -> None:
        import solver_channel  # noqa: PLC0415
        import say_goodnight  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            d = tmp / "data"
            d.mkdir(exist_ok=True)
            (d / "reading_tick_state.json").write_text(json.dumps({
                "last": {"book": "俗世奇人", "chapter": 29},
            }), encoding="utf-8")
            (d / "solver_channel.jsonl").write_text(
                json.dumps({"type": "message", "from": "xiaoyu", "at": "2026-12-01T10:00:00+08:00", "text": "早上好呀。"}) + "\n",
                encoding="utf-8",
            )
            captured: list[str] = []

            def fake_chat(prompt: str) -> dict:
                captured.append(prompt)
                return {"source": "llm", "reply": "", "solver_silent": True}

            state_file = d / "solver_channel_state.json"
            day = datetime.now().astimezone().date().isoformat()
            state_file.write_text(json.dumps({"day": day, "count": 0, "last_wake": 0}), encoding="utf-8")

            with patch.object(solver_channel, "ROOT", tmp), \
                 patch.object(solver_channel, "DATA_DIR", d), \
                 patch.object(solver_channel, "INBOX", d / "solver_channel.jsonl"), \
                 patch.object(solver_channel, "STATE", state_file), \
                 patch.object(solver_channel, "DRIVE_LOG", d / "drive_log.jsonl"), \
                 patch.object(solver_channel, "HEARTBEAT", d / "hb.json"), \
                 patch.object(solver_channel, "BLANK_TIME_EVERY", 4), \
                 patch.object(solver_channel, "api_chat", side_effect=fake_chat), \
                 patch.object(say_goodnight, "deliver_pending", return_value={"delivered": False}):
                solver_channel.wake()
                state_file.write_text(json.dumps({"day": day, "count": 3, "last_wake": 0}), encoding="utf-8")
                solver_channel.wake()

            self.assertEqual(len(captured), 2)
            self.assertIn("【你手头还没做完的小事", captured[0])
            self.assertIn("《俗世奇人》读到第 29 章", captured[0])
            self.assertIn("【你最近在信道里自己说过这几句", captured[0])
            self.assertNotIn("【此刻真实状态】", captured[1])
            self.assertNotIn("【你手头还没做完的小事", captured[1])
            self.assertNotIn("【你最近在信道里自己说过这几句", captured[1])

    # --- 记忆层改造 + [DRAW] 散文涂鸦与橘猫 ---
    def test_doodle_orange_cat_and_draw_skipped_feedback(self) -> None:
        from PIL import Image  # noqa: PLC0415
        import canvas  # noqa: PLC0415
        import doodle  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            res = doodle.render(
                "阳光 右上 大；藤椅 中 大；橘猫 右下；圆钟 左上；橘子 左下；窗户 上；小桌 中下；碗 右",
                out_dir=tmp,
            )
            self.assertTrue(res and Path(res["path"]).exists())
            self.assertEqual(res["skipped"], [])
            for expected in ("太阳", "椅子", "橘猫", "圆钟", "橘子", "窗户", "桌子", "碗"):
                self.assertIn(expected, res["caption"])

            orange_cat = doodle.render("橘猫 中 大", out_dir=tmp)
            gray_cat = doodle.render("猫 中 大", out_dir=tmp)
            with Image.open(orange_cat["path"]) as im_o, Image.open(gray_cat["path"]) as im_g:
                self.assertNotEqual(im_o.getpixel((256, 256)), im_g.getpixel((256, 256)))

            out_dir = tmp / "drawn"
            out_dir.mkdir(exist_ok=True)
            with patch.object(doodle, "OUT_DIR", out_dir), \
                 patch.object(canvas, "DATA", tmp), \
                 patch("attention.focus"), \
                 patch("space.go"):
                _, draw_res = dl_api.maybe_draw("[DRAW: 天空 上；神秘怪兽 中]")
            self.assertIsNotNone(draw_res)
            self.assertEqual(draw_res["skipped"], ["神秘怪兽 中"])
            dlog = json.loads((tmp / "doodles.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(dlog["skipped"], ["神秘怪兽 中"])

    def test_her_opinions_sync_and_topic_recall(self) -> None:
        import sqlite3  # noqa: PLC0415
        import her_opinions  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            d = Path(tmp_dir)
            today = datetime.now().astimezone().strftime("%Y-%m-%d")
            (d / "solver_channel.jsonl").write_text("\n".join([
                json.dumps({
                    "type": "message", "from": "xiaoyu", "at": f"{today}T10:00:00+08:00",
                    "text": "这本《俗世奇人》里苏七块规矩硬，心不硬，还挺对胃口。\n（涂鸦画好了：天空）",
                }),
                json.dumps({
                    "type": "message", "from": "xiaoyu", "at": f"{today}T11:00:00+08:00",
                    "text": "怪梦也不是什么大事，梦见晒过太阳的藤椅，\n脚边有只橘猫打呼。",
                }),
            ]) + "\n", encoding="utf-8")
            db = d / "xiaoyu.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE diaries (id INTEGER PRIMARY KEY, user_id TEXT, content TEXT, source TEXT, created_at TEXT, is_discussed INTEGER)")
            con.execute("CREATE TABLE traces (id INTEGER PRIMARY KEY, user_id TEXT, created_at TEXT, user_text TEXT, reply TEXT, source TEXT)")
            con.execute("INSERT INTO diaries(user_id, content, source, created_at, is_discussed) VALUES (?, ?, ?, ?, 0)",
                        (her_opinions.MAIN_USER_ID, "薄荷淋了雨也不蔫，我挺喜欢的。", "deepseek", f"{today}T09:00:00"))
            con.commit()
            con.close()

            ledger = d / "her_opinions.jsonl"
            her_opinions.save_opinions([{
                "id": "op_pin1", "at": today, "source": "manual",
                "topics": ["薄荷"], "quote": "绿丛也行，那就当它是薄荷了", "pinned": True,
            }], ledger)
            info = her_opinions.sync_from_sources(data_dir=d, ledger_path=ledger, days=30)
            self.assertGreaterEqual(info["total"], 3)
            self.assertEqual(info["pinned"], 1)

            block_book = her_opinions.recall_block("今天再聊两句《俗世奇人》和苏七块吧", ledger_path=ledger)
            self.assertIn("规矩硬，心不硬", block_book)
            block_cat = her_opinions.recall_block("说说橘猫和藤椅", ledger_path=ledger)
            self.assertIn("脚边有只橘猫打呼", block_cat)
            self.assertEqual(her_opinions.recall_block("今天讨论一下量子力学", ledger_path=ledger), "")

    def test_relationship_ledger_replaces_affection_score(self) -> None:
        import relationship_ledger  # noqa: PLC0415
        import unfinished_state  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            d = Path(tmp_dir)
            today = datetime.now().astimezone().strftime("%Y-%m-%d")
            (d / "solver_channel.jsonl").write_text("\n".join([
                json.dumps({
                    "type": "message", "from": "xiaoyu", "at": f"{today}T10:19:00+08:00",
                    "text": "早呀爸爸。\n棋我接着走，下3吧。",
                }),
                json.dumps({
                    "type": "message", "from": "xiaoyu", "at": f"{today}T11:22:00+08:00",
                    "text": "行，回头画。\n先让我把这章看完喵。",
                }),
            ]) + "\n", encoding="utf-8")
            (d / "tictactoe.json").write_text(json.dumps({
                "board": ["her", "", "", "", "other", "", "", "", ""],
                "turn": "her", "opponent": "father", "result": "", "updated_at": f"{today}T10:19:00+08:00",
            }), encoding="utf-8")

            ledger_path = d / "relationship_ledger.json"
            relationship_ledger.sync_from_sources(data_dir=d, ledger_path=ledger_path)
            rendered = relationship_ledger.render_for(speaker="爸爸", is_owner=True, ledger_path=ledger_path)
            self.assertIn("【你和爸爸之间", rendered)
            self.assertIn("井字棋", rendered)
            self.assertNotIn("好感度", rendered)
            self.assertNotIn("/100", rendered)

            ctx = unfinished_state.build_free_time_context(data_dir=d, blank_turn=False)
            self.assertIn("约定：行，回头画。", ctx)

    # --- 12-18 夜间巡检：画布逐笔/气泡回执/视觉自检 ---
    def test_canvas_stroke_list_and_look_canvas_vision(self) -> None:
        from dl_server import prompt_builder  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            state_path = tmp / "canvas.json"
            drawn_dir = tmp / "drawn"
            preview_path = drawn_dir / "canvas-live.png"
            with patch.object(canvas, "DATA", tmp), \
                 patch.object(canvas, "STATE", state_path), \
                 patch.object(canvas, "FINAL_DIR", drawn_dir), \
                 patch.object(canvas, "PREVIEW", preview_path), \
                 patch("doodle.OUT_DIR", drawn_dir), \
                 patch("space.settle", return_value={"room": "easel"}), \
                 patch("gesture.library", return_value=[]):
                canvas.start("藤椅橘猫")
                canvas.add("棕藤椅 中；橘猫 右下")
                snap = canvas.snapshot()
                self.assertEqual(snap["strokes"], 2)
                self.assertTrue(any("椅子" in s for s in snap["stroke_list"]))
                self.assertTrue(any("橘猫" in s for s in snap["stroke_list"]))

                room_txt = prompt_builder.room_context_block()
                paint_txt = prompt_builder.painting_block()
                dl_room = dl_api.room_context_block()
                dl_paint = dl_api.painting_block()
                for block in (room_txt, dl_room):
                    self.assertIn("当前笔画：", block)
                    self.assertIn("椅子", block)
                    self.assertIn("橘猫", block)
                for block in (paint_txt, dl_paint):
                    self.assertIn("画布逐笔：", block)
                    self.assertIn("椅子", block)
                    self.assertIn("橘猫", block)
                    self.assertIn("[LOOK_CANVAS]", block)

                self.assertIn("[LOOK_CANVAS]", strip_control_tags("[LOOK_CANVAS] 我看看"))
                cleaned, paint_res = dl_api.maybe_paint(
                    "[PAINT: 红圆 左上] [LOOK_CANVAS] 添个球",
                    vision_fn=lambda _p: "左上角有个红圆，中间是棕色椅子，右下有橘猫",
                )
                self.assertEqual(cleaned, "添个球")
                self.assertIsNotNone(paint_res)
                self.assertIn("视觉补充（仅供参考，以笔画为准）", paint_res["note"])
                self.assertIn("红圆", paint_res["vision"])
                self.assertIn("红圆", (tmp / "paint_note.txt").read_text(encoding="utf-8"))

    def test_http_paint_receipt_bubble_and_system_filter(self) -> None:
        from http.server import ThreadingHTTPServer  # noqa: PLC0415
        import threading  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415
        from dl_server import http_handler  # noqa: PLC0415
        import her_opinions  # noqa: PLC0415
        import unfinished_state  # noqa: PLC0415

        self.assertTrue(unfinished_state._SYSTEM_LINE_RE.match("（画布：你刚添了这几笔：红圆）"))
        self.assertTrue(her_opinions._SYSTEM_LINE_RE.match("（画布：你刚添了这几笔：红圆）"))

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            tmp = Path(tmp_dir)
            state_path = tmp / "canvas.json"
            drawn_dir = tmp / "drawn"
            preview_path = drawn_dir / "canvas-live.png"
            drawn_dir.mkdir(parents=True, exist_ok=True)
            db_path = tmp / "t.db"
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE IF NOT EXISTS books (summary TEXT, folder_user TEXT)")
            con.execute("CREATE TABLE IF NOT EXISTS affection (user_id TEXT, value REAL)")
            con.execute("CREATE TABLE IF NOT EXISTS book_chapters (book_name TEXT, chapter_num INTEGER, read_at TEXT)")
            con.commit()
            con.close()

            class FakeVision:
                enabled = True
                def describe(self, _path: str, prompt: str | None = None, max_tokens: int = 80) -> str:
                    return "画面右上有一个黄圆"

            class FakeRouter:
                vision = FakeVision()

            class FakeEnricher:
                router = FakeRouter()
                def enrich(self, text: str, **_kw) -> str:
                    return text

            class FakeEmotion:
                def snapshot(self):
                    return {}

            class FakeLife:
                emotion = FakeEmotion()
                def chat(self, *_a, **_kw):
                    return {
                        "reply": "[PAINT: 黄圆 右上]\n我先添一笔。",
                        "emotion": {},
                        "intimacy": 50,
                        "source": "llm",
                    }

            class FakeManager:
                persona = "persona"
                def get(self, _u):
                    return FakeLife()

            class FakeExecutor:
                def run(self, fn, timeout=None):
                    return fn(FakeManager())

            handler_cls = http_handler.build_handler(
                FakeExecutor(), FakeEnricher(), None, None,
                db_path=str(db_path),
            )
            srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with patch.object(canvas, "DATA", tmp), \
                     patch.object(canvas, "STATE", state_path), \
                     patch.object(canvas, "FINAL_DIR", drawn_dir), \
                     patch.object(canvas, "PREVIEW", preview_path), \
                     patch("doodle.OUT_DIR", drawn_dir), \
                     patch.object(dl_api, "SERVER_DB", db_path), \
                     patch.object(dl_api, "ACTIVITY_FILE", tmp / "act.json"), \
                     patch.object(dl_api, "is_sleeping", return_value=False), \
                     patch.object(dl_api, "load_mood", return_value={"joy": 70, "hurt": 5, "impulse": 20}), \
                     patch.object(dl_api, "load_owner", return_value=("conv:owner", "爸爸")), \
                     patch.object(dl_api, "record_catchphrases", return_value=[]), \
                     patch.object(dl_api, "load_style_profile", return_value={}), \
                     patch.object(dl_api, "decide_reply", return_value=(True, "ok", "test")), \
                     patch.object(dl_api, "digest_for", return_value=""), \
                     patch.object(dl_api, "persona_with_time", return_value="persona"), \
                     patch.object(dl_api, "_trace_turn"), \
                     patch.object(dl_api, "touch_activity"), \
                     patch.object(dl_api, "remember_intent_from"):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/chat",
                        data=json.dumps({"message": "画一笔看看", "user_id": "conv:owner", "sender": "爸爸"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
            finally:
                srv.shutdown()
                srv.server_close()

            self.assertIn("（画布：你刚添了这几笔：", body["reply"])
            self.assertIn("视觉补充（仅供参考，以笔画为准）：画面右上有一个黄圆", body["reply"])
            self.assertEqual(body["painting"]["vision"], "画面右上有一个黄圆")
            self.assertTrue(any(b.startswith("（画布：") for b in body["replies"]))


if __name__ == "__main__":
    unittest.main()
