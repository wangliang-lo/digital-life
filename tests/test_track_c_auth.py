# -*- coding: utf-8 -*-
"""Track C 验收测试：内部鉴权加固 + start_all.ps1 UTF-8 BOM + 死文件归档。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "chat_bridge"
TOOLS = BRIDGE / "tools"
for _p in (str(ROOT), str(BRIDGE), str(TOOLS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dl_api  # noqa: E402
from dl_server import http_handler, internal_auth  # noqa: E402
import pending_replay  # noqa: E402


class _FakeLife:
    def __init__(self, reply: str = "好的[FIX_REQUEST: 查日志]") -> None:
        self.persona = ""
        self.emotion = types.SimpleNamespace(snapshot=lambda: {})
        self.last_chat_kwargs: dict = {}
        self._reply = reply

    def _note_action(self, note: str) -> None:
        pass

    def chat(self, message: str, **kwargs) -> dict:
        self.last_chat_kwargs = dict(kwargs)
        return {"reply": self._reply, "replies": [self._reply], "emotion": {}}


class _FakeManager:
    def __init__(self, life: _FakeLife) -> None:
        self._life = life
        self.persona = "你是小鱼"

    def get(self, user_id: str) -> _FakeLife:
        return self._life

    def status(self) -> dict:
        return {"users": [], "user_count": 0}


class _FakeExecutor:
    def __init__(self, life: _FakeLife) -> None:
        self._mgr = _FakeManager(life)
        self.busy = False

    def run(self, job, timeout=None):
        return job(self._mgr)


class _FakeEnricher:
    def enrich(self, message: str, **_kwargs) -> str:
        return message

    def status(self) -> dict:
        return {}


class TestInternalAuthUnit(unittest.TestCase):
    def test_load_token_create_reuse_and_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                self.assertEqual(internal_auth.load_internal_token(td, create=False), "")
                t1 = internal_auth.load_internal_token(td, create=True)
                self.assertTrue(len(t1) >= 20)
                self.assertTrue((td / ".internal_token").exists())
                t2 = internal_auth.load_internal_token(td, create=True)
                self.assertEqual(t1, t2)
                with mock.patch.dict(os.environ, {internal_auth.ENV_VAR: "env-secret-token"}):
                    self.assertEqual(internal_auth.load_internal_token(td, create=True), "env-secret-token")

    def test_is_loopback_variants(self) -> None:
        for ip in ("127.0.0.1", "::1", "localhost", "LOCALHOST", "::ffff:127.0.0.1", "[::1]"):
            self.assertTrue(internal_auth.is_loopback(ip), f"expected loopback: {ip}")
        for ip in ("203.0.113.10", "8.8.8.8", "192.168.1.20", "", None, "not-an-ip"):
            self.assertFalse(internal_auth.is_loopback(ip), f"expected non-loopback: {ip}")

    def test_is_internal_request_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                tok = internal_auth.load_internal_token(td, create=True)

                self.assertFalse(internal_auth.is_internal_request("SOLVER-evil", {}, "203.0.113.10", data_dir=td))
                self.assertFalse(
                    internal_auth.is_internal_request(
                        "SOLVER-evil", {"X-Internal-Token": "wrong-token"}, "203.0.113.10", data_dir=td
                    )
                )
                self.assertTrue(
                    internal_auth.is_internal_request(
                        "SOLVER-evil", {"x-internal-token": tok}, "203.0.113.10", data_dir=td
                    )
                )
                self.assertTrue(
                    internal_auth.is_internal_request(
                        "bot", {"X-Internal-Token": tok}, "203.0.113.10", data_dir=td
                    )
                )
                self.assertTrue(internal_auth.is_internal_request("SOLVER-GAME", {}, "127.0.0.1", data_dir=td))
                self.assertTrue(internal_auth.is_internal_request("solver-channel", {}, "::1", data_dir=td))
                self.assertTrue(internal_auth.is_internal_request("SOLVER-REPLAY", {}, "::ffff:127.0.0.1", data_dir=td))
                self.assertFalse(internal_auth.is_internal_request("张三", {}, "127.0.0.1", data_dir=td))
                self.assertEqual(internal_auth.internal_headers(td), {"X-Internal-Token": tok})
            with tempfile.TemporaryDirectory() as empty_dir:
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop(internal_auth.ENV_VAR, None)
                    self.assertEqual(internal_auth.internal_headers(empty_dir), {})


class TestHttpHandlerInternalAuth(unittest.TestCase):
    def _invoke_chat(
        self,
        *,
        client_ip: str,
        headers: dict[str, str],
        body: dict,
        data_dir: Path,
    ) -> dict:
        life = _FakeLife(reply="好呀[FIX_REQUEST: 修一下]")
        meme_calls: list[str] = []
        propose_calls: list[dict] = []

        fake_ops = types.SimpleNamespace(
            propose=lambda **kw: propose_calls.append(kw)
        )
        fake_attn = types.SimpleNamespace(
            snapshot=lambda: {"mode": "idle"},
            incoming=lambda *_a, **_kw: None,
            clear_calls=lambda: None,
            interrupted=lambda *_a: None,
        )
        fake_space = types.SimpleNamespace(
            settle=lambda: None,
            where=lambda: {"room": "living"},
            go=lambda *_a: None,
        )

        cls = http_handler.build_handler(
            executor=_FakeExecutor(life),
            enricher=_FakeEnricher(),
            style_path=data_dir / "style.md",
            db_path=data_dir / "xiaoyu.db",
        )
        h = object.__new__(cls)
        h.client_address = (client_ip, 54321)
        h.headers = headers
        sent: list[tuple[int, dict]] = []
        h._send = lambda code, payload: sent.append((code, payload))  # type: ignore[method-assign]
        h.server = types.SimpleNamespace()

        fake_db = data_dir / "xiaoyu.db"
        patches = [
            mock.patch.object(http_handler, "_server_db", lambda: fake_db),
            mock.patch.object(dl_api, "is_sleeping", lambda: False),
            mock.patch.object(dl_api, "load_owner", lambda: ("owner-1", "主人")),
            mock.patch.object(dl_api, "note_preference", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "decide_reply", lambda *_a, **_kw: (True, "ok", "test")),
            mock.patch.object(dl_api, "meme_note", lambda msg, **_kw: (meme_calls.append(msg) or "")),
            mock.patch.object(dl_api, "douyin_search_note", lambda: ""),
            mock.patch.object(dl_api, "digest_for", lambda *_a, **_kw: ""),
            mock.patch.object(dl_api, "load_style_profile", lambda *_a, **_kw: ""),
            mock.patch.object(dl_api, "load_mood", lambda *_a, **_kw: {}),
            mock.patch.object(dl_api, "douyin_contacts_block", lambda *_a, **_kw: ""),
            mock.patch.object(dl_api, "persona_with_time", lambda base, **_kw: base),
            mock.patch.object(dl_api, "speak_weight", lambda *_a, **_kw: (1.0, "test")),
            mock.patch.object(dl_api, "gomoku_block", lambda: ""),
            mock.patch.object(dl_api, "route_her_intent", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_solver_channel", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_pc_requests", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_quiet_request", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_her_tictac", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_her_gomoku", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "maybe_move_from_words", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "maybe_reset_from_words", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "maybe_start_gomoku_from_words", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "handle_agency_tags", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_book_wishes", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_catchphrases", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "record_douyin_watch", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "set_attention", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "touch_activity", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "_trace_turn", lambda *_a, **_kw: None),
            mock.patch.object(dl_api, "_feed_hormones", lambda *_a, **_kw: None),
            mock.patch.dict(sys.modules, {"ops_brain": fake_ops, "attention": fake_attn, "space": fake_space}),
        ]
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(internal_auth.ENV_VAR, None)
            for p in patches:
                p.start()
            try:
                h._handle_chat(body)
            finally:
                for p in reversed(patches):
                    p.stop()
        return {
            "sent": sent,
            "meme_calls": meme_calls,
            "propose_calls": propose_calls,
            "remember": life.last_chat_kwargs.get("remember"),
            "is_internal_turn": dl_api._IS_INTERNAL_TURN,
        }

    def test_public_ip_spoofed_solver_without_token_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                internal_auth.load_internal_token(td, create=True)
            res = self._invoke_chat(
                client_ip="203.0.113.10",
                headers={},
                body={"message": "你好", "sender": "SOLVER-evil", "user_id": "guest-1", "internal": True},
                data_dir=td,
            )
            self.assertEqual(len(res["meme_calls"]), 1)
            self.assertEqual(res["propose_calls"][0]["source"], "her")
            self.assertTrue(res["remember"])
            self.assertFalse(res["is_internal_turn"])

    def test_public_ip_with_valid_token_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                tok = internal_auth.load_internal_token(td, create=True)
            res = self._invoke_chat(
                client_ip="203.0.113.10",
                headers={"X-Internal-Token": tok},
                body={"message": "唤醒", "sender": "SOLVER-REMOTE", "user_id": "guest-1"},
                data_dir=td,
            )
            self.assertEqual(res["meme_calls"], [])
            self.assertEqual(res["propose_calls"][0]["source"], "solver")
            self.assertFalse(res["remember"])
            self.assertTrue(res["is_internal_turn"])

    def test_public_ip_with_wrong_token_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                internal_auth.load_internal_token(td, create=True)
            res = self._invoke_chat(
                client_ip="203.0.113.10",
                headers={"X-Internal-Token": "bad-token"},
                body={"message": "你好", "sender": "SOLVER-evil", "user_id": "guest-1"},
                data_dir=td,
            )
            self.assertEqual(len(res["meme_calls"]), 1)
            self.assertEqual(res["propose_calls"][0]["source"], "her")
            self.assertTrue(res["remember"])

    def test_loopback_solver_game_compat_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                internal_auth.load_internal_token(td, create=True)
            res = self._invoke_chat(
                client_ip="127.0.0.1",
                headers={},
                body={"message": "下棋", "sender": "SOLVER-GAME", "user_id": "guest-1"},
                data_dir=td,
            )
            self.assertEqual(res["meme_calls"], [])
            self.assertEqual(res["propose_calls"][0]["source"], "solver")
            self.assertFalse(res["remember"])
            self.assertTrue(res["is_internal_turn"])


class TestDlApiAndPendingReplay(unittest.TestCase):
    def test_guest_identity_block_requires_internal_flag(self) -> None:
        old_owner = dl_api._IS_OWNER_TURN
        old_speaker = dl_api._CURRENT_SPEAKER
        old_internal = dl_api._IS_INTERNAL_TURN
        try:
            dl_api._set_owner_turn(False)
            dl_api._set_current_speaker("SOLVER-evil")
            dl_api._set_internal_turn(False)
            self.assertIn("SOLVER-evil", dl_api.guest_identity_block())

            dl_api._set_internal_turn(True)
            self.assertEqual(dl_api.guest_identity_block(), "")
        finally:
            dl_api._set_owner_turn(old_owner)
            dl_api._set_current_speaker(old_speaker)
            dl_api._set_internal_turn(old_internal)

    def test_maybe_start_gomoku_requires_is_internal_for_solver_alias(self) -> None:
        recorded: list[str] = []
        fake_gomoku = types.SimpleNamespace(
            load=lambda: {"board": [], "result": ""},
            new_game=lambda who: recorded.append(who),
        )
        with mock.patch.dict(sys.modules, {"gomoku": fake_gomoku}):
            dl_api.maybe_start_gomoku_from_words("来下五子棋", "好啊", {}, speaker="SOLVER-evil", is_internal=False)
            dl_api.maybe_start_gomoku_from_words("来下五子棋", "好啊", {}, speaker="SOLVER-GAME", is_internal=True)
        self.assertEqual(recorded, ["SOLVER-evil", "小玩具"])

    def test_pending_replay_sends_internal_token_header(self) -> None:
        captured: dict = {}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def read(self):
                return json.dumps({"ok": True, "reply": "嗯"}).encode("utf-8")

        def _fake_urlopen(req, timeout=300):
            captured["headers"] = dict(req.header_items())
            return _Resp()

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(internal_auth.ENV_VAR, None)
                tok = internal_auth.load_internal_token(td, create=True)
                with mock.patch.object(pending_replay, "DATA", td), \
                     mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                    reply = pending_replay.chat("补回测试")
        self.assertEqual(reply, "嗯")
        lower_headers = {k.lower(): v for k, v in captured["headers"].items()}
        self.assertEqual(lower_headers.get("x-internal-token"), tok)


class TestStartAllAndRetired(unittest.TestCase):
    def test_start_all_utf8_bom_and_disabled_daemons(self) -> None:
        ps1 = BRIDGE / "start_all.ps1"
        if not ps1.exists():
            self.skipTest("start_all.ps1 not present in this tree")
        raw = ps1.read_bytes()
        self.assertEqual(raw[:3], b"\xef\xbb\xbf", "start_all.ps1 必须保持 UTF-8 with BOM (EF BB BF)")
        if (ROOT / "_publish").exists():
            text = raw.decode("utf-8-sig")
            active_lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            self.assertFalse(any("draw_server.py" in ln for ln in active_lines), "draw_server.py 应已注释停用")
            self.assertFalse(any("affection.py" in ln for ln in active_lines), "affection.py 应已注释停用")
            self.assertIn("2026-12-19 停用", text)


if __name__ == "__main__":
    unittest.main()
