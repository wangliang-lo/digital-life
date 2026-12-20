# -*- coding: utf-8 -*-
"""2026-12-21 夜间巡检修复隔离单测（涂鸦雪/烟词库与漏画回执、待办执念不外泄到信道）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "chat_bridge"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(BRIDGE) not in sys.path:
    sys.path.insert(0, str(BRIDGE))
if str(BRIDGE / "tools") not in sys.path:
    sys.path.insert(0, str(BRIDGE / "tools"))

import digital_life  # noqa: E402
import doodle  # noqa: E402
import unfinished_state  # noqa: E402


class TestDoodleSnowSmokeAndNotice(unittest.TestCase):
    def test_snow_smoke_chimney_parse_and_render_isolated(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            out_dir = Path(tmp_dir)
            strokes, skipped = doodle.parse_with_skipped(
                "雪 下；雪 下 大；雪 地上；烟 右下 小；烟囱冒烟；灰烟 烟囱 上 小"
            )
            self.assertEqual(skipped, [])
            self.assertEqual(
                [s["shape"] for s in strokes],
                ["snow", "snow", "snow", "smoke", "chimney", "smoke"],
            )
            self.assertEqual(strokes[2]["place"], "地上")
            res = doodle.render("天空 上；雪 下 大；房子 右下 小；烟囱冒烟", out_dir=out_dir)
            self.assertTrue(res)
            self.assertEqual(res["skipped"], [])
            self.assertTrue(Path(res["path"]).exists())

    def test_unfinished_state_strips_doodle_alert_line(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            d = Path(tmp_dir)
            (d / "solver_channel.jsonl").write_text(
                json.dumps({
                    "type": "message",
                    "from": "xiaoyu",
                    "text": "画好了\n（涂鸦画好了：房子）\n（⚠️ 涂鸦漏画：没认出「星云」，这几笔实际没画上去）",
                }) + "\n",
                encoding="utf-8",
            )
            msgs = unfinished_state.recent_her_messages(data_dir=d, limit=3)
            self.assertEqual(msgs, ["画好了"])


class TestObsessionLedgerLeakGuard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self._tmp.name) / "test.db"
        self.life = digital_life.DigitalLifeV2(
            db_path=self.db_path, auto_load=False, embed_on_write=False, rng_seed=7
        )
        self.base = datetime(2026, 12, 20, 22, 10, 0).astimezone()

    def tearDown(self) -> None:
        self.life.close()
        self._tmp.cleanup()

    def test_todo_obsession_never_leaks_raw_summary_on_llm_failure(self) -> None:
        self.life.remember(
            "用户说：画好了发我看看",
            event="日常",
            summary="待办｜给你看|||歪没歪",
            base_mv=80.0,
            unresolved=True,
            now=self.base - timedelta(days=9),
        )
        with mock.patch.object(digital_life, "chat_with_llm", side_effect=RuntimeError("offline")):
            out = self.life.proactive_chat(self.base)
        self.assertIsNone(out)

    def test_todo_obsession_strips_prefix_before_and_after_llm(self) -> None:
        self.life.remember(
            "好，尾尖停了我认|||最后几笔，成了给你看|||歪没歪",
            event="日常",
            summary="待办｜给你看|||歪没歪",
            base_mv=80.0,
            unresolved=True,
            now=self.base - timedelta(days=9),
        )
        captured: list[str] = []

        def fake_llm(messages, **_kwargs):
            captured.append(messages[0]["content"])
            return "待办｜那幅画我快画完啦|||你待会看"

        with mock.patch.object(digital_life, "chat_with_llm", side_effect=fake_llm):
            out = self.life.proactive_chat(self.base)
        self.assertIsNotNone(out)
        self.assertTrue(out.startswith("[OBSESSION] "))
        self.assertNotIn("待办｜", out)
        self.assertNotIn("|||", out)
        self.assertTrue(captured)
        self.assertNotIn("待办｜", captured[0])
        self.assertNotIn("|||", captured[0])


class TestHttpHandlerGuards(unittest.TestCase):
    def test_proactive_blocks_internal_todo_and_pipe_from_solver_channel(self) -> None:
        import dl_api  # noqa: F401, PLC0415
        from dl_server import http_handler  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            inbox = Path(tmp_dir) / "solver_channel.jsonl"
            fake_life = mock.MagicMock()
            fake_life.proactive_chat.return_value = "[OBSESSION] 待办｜给你看|||歪没歪"
            fake_manager = mock.MagicMock()
            fake_manager.get.return_value = fake_life
            fake_manager.persona = ""

            class FakeExecutor:
                busy = False

                def run(self, fn, timeout=None):
                    return fn(fake_manager)

            class FakeEnricher:
                def status(self):
                    return {}

            HandlerCls = http_handler.build_handler(
                FakeExecutor(),
                FakeEnricher(),
                media_dir=Path(tmp_dir) / "media",
                delay_fn=lambda: 0,
            )
            handler = HandlerCls.__new__(HandlerCls)
            responses: list[tuple[int, dict]] = []
            handler._send = lambda code, data: responses.append((code, data))
            handler.server = mock.MagicMock()

            with (
                mock.patch.object(http_handler, "_solver_inbox", return_value=inbox),
                mock.patch.object(http_handler, "_server_db", return_value=Path(tmp_dir) / "test.db"),
                mock.patch.object(http_handler, "_heartbeat_file", return_value=Path(tmp_dir) / "hb.json"),
                mock.patch.dict(http_handler._NS, {
                    "proactive_throttled": lambda: False,
                    "persona_with_time": lambda base, digest="": base,
                    "digest_for": lambda life, msg, limit: "",
                    "split_bubbles": lambda text, limit: [text],
                }),
            ):
                handler._handle_proactive({"user_id": "u1"})

            self.assertEqual(len(responses), 1)
            self.assertEqual(responses[0][0], 200)
            self.assertEqual(responses[0][1]["routed"], "blocked_internal")
            self.assertFalse(inbox.exists())

    def test_doodle_skipped_alert_preserved_under_chat_truncation(self) -> None:
        import dl_api  # noqa: F401, PLC0415
        from dl_server import http_handler  # noqa: PLC0415

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            fake_life = mock.MagicMock()
            fake_life.history = [{"role": "user", "content": "画雪"}, {"role": "assistant", "content": "我画好了"}]
            fake_life.knobs = {}
            fake_life.chat.return_value = {
                "reply": "第一句。第二句。第三句。[DOODLE: 星云 中；绿草 下]",
                "source": "deepseek",
                "emotion": {"joy": 70.0, "hurt": 10.0},
            }
            fake_manager = mock.MagicMock()
            fake_manager.get.return_value = fake_life
            fake_manager.persona = ""
            fake_manager.status.return_value = {}

            class FakeExecutor:
                busy = False

                def run(self, fn, timeout=None):
                    return fn(fake_manager)

            class FakeEnricher:
                def status(self):
                    return {}

                def enrich(self, body):
                    return str(body.get("message") or ""), ""

            HandlerCls = http_handler.build_handler(
                FakeExecutor(),
                FakeEnricher(),
                media_dir=Path(tmp_dir) / "media",
                delay_fn=lambda: 0,
            )
            handler = HandlerCls.__new__(HandlerCls)
            responses: list[tuple[int, dict]] = []
            handler._send = lambda code, data: responses.append((code, data))
            handler.server = mock.MagicMock()
            handler._refresh_status = lambda _m: None

            with (
                mock.patch.object(http_handler, "_server_db", return_value=Path(tmp_dir) / "test.db"),
                mock.patch.object(http_handler, "_shadow_gate_observe", return_value={"effective": "llm", "decision": "llm"}),
                mock.patch.object(http_handler, "_post_reply_biomimetic_hooks", return_value=None),
                mock.patch.object(http_handler, "_trace_turn", return_value=None),
                mock.patch.object(http_handler, "_feed_hormones", return_value=None),
                mock.patch.object(http_handler, "_record_skill", return_value=None),
                mock.patch.dict(http_handler._NS, {
                    "is_sleeping": lambda: False,
                    "load_owner": lambda: ("owner1", "主人"),
                    "contact_names": lambda: {},
                    "canonical_sender": lambda s: s,
                    "remember_alias": lambda m, s: "",
                    "contact_id_for_sender": lambda s: "u1",
                    "load_mood": lambda *a: {},
                    "record_catchphrases": lambda *a: [],
                    "should_ignore": lambda *a, **kw: (False, ""),
                    "decide_reply": lambda *a, **kw: (True, "ok", "test"),
                    "attention_now": lambda: "chat",
                    "group_skip_reason": lambda *a, **kw: "",
                    "repeat_reason": lambda *a, **kw: None,
                    "_reply_all": lambda: True,
                    "_owner_mood_decision": lambda *a, **kw: "",
                    "is_quiet_mode": lambda: False,
                    "is_owner_sender": lambda *a, **kw: False,
                    "sender_weight": lambda *a, **kw: (1.0, "default"),
                    "meme_note": lambda *a, **kw: "",
                    "douyin_search_note": lambda: "",
                    "persona_with_time": lambda base, *a, **kw: base,
                    "digest_for": lambda *a, **kw: "",
                    "split_bubbles": lambda *a, **kw: ["第一句", "第二句", "第三句"],
                    "maybe_doodle": lambda text: (
                        text.replace("[DOODLE: 星云 中；绿草 下]", "").strip(),
                        {
                            "path": str(Path(tmp_dir) / "d.png"),
                            "name": "d.png",
                            "caption": "绿草（下）",
                            "strokes": [{"shape": "grass"}],
                            "skipped": ["星云 中"],
                        },
                    ),
                    "maybe_draw": lambda text, origin="her": (text, None),
                    "maybe_paint": lambda text: (text, None),
                    "maybe_look": lambda text: (text, None),
                    "maybe_look_canvas": lambda text: (text, None),
                    "attach_drawing_data": lambda result: None,
                    "record_solver_channel": lambda result, sender="": None,
                    "record_pc_requests": lambda result: None,
                    "record_quiet_request": lambda result: None,
                    "record_her_tictac": lambda result: None,
                    "record_her_gomoku": lambda result: None,
                    "maybe_move_from_words": lambda text, result: None,
                    "maybe_reset_from_words": lambda text, result: None,
                    "apply_garden": lambda actions: [],
                    "apply_minigames": lambda actions: [],
                    "record_book_wishes": lambda wishes, sender="": [],
                    "route_her_intent": lambda msg, sink: None,
                    "mark_agent_state": lambda online, src, err="": None,
                    "set_attention": lambda mode, minutes=0: None,
                    "touch_activity": lambda: None,
                    "clear_quiet_mode": lambda: None,
                    "save_owner_identity": lambda *a, **kw: None,
                    "owner_sender_names": lambda: set(),
                    "relation_label": lambda *a, **kw: "",
                    "user_context": lambda *a, **kw: "",
                    "gomoku_block": lambda: "",
                }),
                mock.patch("random.random", return_value=0.0),
            ):
                handler._handle_chat({
                    "user_id": "u_chat",
                    "message": "画个雪景",
                    "channel": "chat_group",
                    "sender": "tester",
                })

            self.assertEqual(len(responses), 1)
            code, payload = responses[0]
            self.assertEqual(code, 200)
            self.assertFalse(payload.get("ignored"), f"请求被意外忽略：{payload}")
            replies = payload.get("replies") or []
            self.assertTrue(
                any("⚠️ 涂鸦漏画" in line and "星云 中" in line for line in replies),
                f"IM 截断后漏画警告丢失：{replies}",
            )
            self.assertIn("没认出「星云 中」", fake_life.history[-1]["content"])


if __name__ == "__main__":
    unittest.main()
