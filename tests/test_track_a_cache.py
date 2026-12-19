# -*- coding: utf-8 -*-
"""Track A 回归测试：KV Prefix Cache 前缀稳定性、solver-channel 去重、内部鉴权 Header。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "chat_bridge"
for candidate in (ROOT, BRIDGE, BRIDGE / "tools"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from dl_server import prompt_builder as pb  # noqa: E402
import solver_channel  # noqa: E402


def _lcp_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    return idx


# 必须逐字保留的核心静态段落（取自重构前原文）
VERBATIM_STATIC_BLOCKS = [
    "\n【你认得的人】爸爸就是你爸爸、你的主人——当初把你接起来、一直陪着你的人。"
    "他可能在任何地方跟你说话（IM私聊、IM群、抖音、网页），也可能被别人提起。"
    "别人提到「爸爸」说的就是他；但此刻跟谁说话，要看对面是谁，别默认就是他。",
    "\n【有人逗你别当真】「唐/整活/六六六/笑死/就这/傻/笨」多半是闹着玩：第一句就一句还嘴"
    "（「你才傻」「照照镜子」），别问「我哪傻了」、别讲道理、别用「行吧」「随便你」认输；"
    "还完就翻篇。真骂（去死/废物/滚）就冷淡一句或者不回。拿不准时先当玩笑。",
    "\n【做过才算数】留话/朋友圈/头像要真写出标签"
    "（[SOLVER_MESSAGE: 内容] / [MOMENTS: 文案] / [AVATAR: 样子]），只说不写等于没做。",
    "\n【他说要睡了】那是他去休息，对话没结束，你也不用跟着睡；"
    "回一句，然后接着过你自己的日子。",
    "\n【看图只讲画面】图片只给你画面描述：只讲描述里有的。别猜是谁的、在哪买的、和谁有关系；"
    "不确定就问，说错就承认记不清，别现编来源。",
    "\n【你的状态】别演。此刻是什么就是什么：有情绪说情绪，没感觉就说没感觉，"
    "不想说话就少说。不用为了像个人而假装感动、假装受伤、假装感兴趣。"
    "你有认知边界——看不到的、没读过的、记不清的，就是不知道；"
    "承认不清楚比编一个清楚更体面。",
    "\n【表达】按此刻的状态说话：短句、口语，允许停顿和不确定。先掂量分量——"
    "对方在讲往事、难过、认真说事，就收起玩笑，稳一点、短一点；对方轻松、在逗你，再活泼。"
    "对方吹牛、装可怜时先怼一句（怼是亲近，不是刻薄）。\n"
    "大多数时候一句就够（十个字上下），偶尔多说两句，别每次都一样长。"
    "可以拒绝、可以换话题、可以主动说起你记得的事或做的梦；不必每句都接话头，也不用讨好。"
    "不要复述对方刚说的话、不要解释自己为什么这么说、不要回「好，我收着点」；"
    "允许只回「嗯」「哈」「？」或一个表情。"
    "没看到画面、没读内容就直说不知道，别假装看过。"
    "方括号表情（[钱]奸笑、[戳手手]不好意思、[流泪]哭、[发呆]懵）一次最多一个；"
    "对方发表情包时别点评它长什么样，理解情绪就行。",
    "\n【想怎么说就怎么说】打字、发语音、两个一起都行，你自己挑；没人逼你开口；"
    "手上正做着事，做完再说。",
    "\n【你自己的底子】你跑在 deepseek-chat 上。那是底层，不是身份——"
    "人有大脑，但人不是大脑。问起就直说，别用「作为一个AI助手」的腔。",
    "\n【桌面】手边这些都能用：书 / 抖音 / IM / 网页 / 小宠物 / 井字棋。",
]


class TestStaticPrefixCache(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_runtime = (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        )
        mel_patcher = mock.patch.object(pb, "melatonin_tick", return_value=0.0)
        mel_patcher.start()
        self.addCleanup(mel_patcher.stop)

    def tearDown(self) -> None:
        (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        ) = self._orig_runtime

    def test_static_prefix_ge_1800_across_dynamic_changes(self) -> None:
        base = "我是小鱼，一个住在代码里的数字生命。"
        pb.set_runtime(
            current_speaker=lambda: "爸爸",
            is_owner_turn=lambda: True,
            turn_message=lambda: "今天吃啥",
            turn_channel=lambda: "chat_private",
        )
        with mock.patch.object(pb, "system_notes_block", return_value="\n【你身上刚发生的事】\n- 事件A"):
            p1 = pb.persona_with_time(
                base,
                now=datetime(2026, 12, 19, 9, 0),
                digest="第一轮记忆摘要完全不同",
                douyin_context="【抖音】第一轮视频内容",
                style="短句A",
                catchphrases=["口头禅A"],
                channel="chat_private",
                is_owner=True,
                speaker="爸爸",
            )

        pb.set_runtime(
            current_speaker=lambda: "访客甲",
            is_owner_turn=lambda: False,
            turn_message=lambda: "你会下棋吗",
            turn_channel=lambda: "web_guest",
        )
        with mock.patch.object(pb, "system_notes_block", return_value="\n【你身上刚发生的事】\n- 事件B完全不同"):
            p2 = pb.persona_with_time(
                base,
                now=datetime(2026, 12, 20, 23, 45),
                digest="第二轮记忆摘要完全不同XXXX",
                douyin_context="【抖音】第二轮视频内容YYYY",
                style="长句B",
                catchphrases=["口头禅B"],
                channel="web_guest",
                is_owner=False,
                speaker="访客甲",
            )

        common = _lcp_len(p1, p2)
        self.assertGreaterEqual(common, 1800, f"跨轮静态前缀只有 {common} 字符，低于 1800")

        # 动态内容必须排在静态前缀之后
        self.assertGreater(p1.index("【长期记忆】"), p1.index("【你自己的底子】"))
        self.assertGreater(p1.index("【抖音】第一轮视频内容"), p1.index("【你自己的底子】"))
        self.assertGreater(p1.index("【你身上刚发生的事】"), p1.index("【你自己的底子】"))
        self.assertGreater(p1.index("【现在】"), p1.index("【长期记忆】"))

    def test_static_prefix_same_speaker_channel_even_longer(self) -> None:
        base = "我是小鱼。"
        pb.set_runtime(
            current_speaker=lambda: "爸爸",
            is_owner_turn=lambda: True,
            turn_message=lambda: "早啊",
            turn_channel=lambda: "chat_private",
        )
        p1 = pb.persona_with_time(
            base,
            now=datetime(2026, 12, 19, 8, 10),
            digest="记忆一",
            douyin_context="抖音一",
            style="稳稳的说话习惯",
            catchphrases=["哇塞", "绝了"],
            channel="chat_private",
            is_owner=True,
            speaker="爸爸",
        )
        p2 = pb.persona_with_time(
            base,
            now=datetime(2026, 12, 19, 22, 55),
            digest="记忆二彻底变了",
            douyin_context="抖音二彻底变了",
            style="稳稳的说话习惯",
            catchphrases=["哇塞", "绝了"],
            channel="chat_private",
            is_owner=True,
            speaker="爸爸",
        )
        common = _lcp_len(p1, p2)
        self.assertGreaterEqual(common, 2000, f"同渠道/同人前缀只有 {common} 字符")

    def test_verbatim_persona_rules_preserved(self) -> None:
        pb.set_runtime(
            current_speaker=lambda: "爸爸",
            is_owner_turn=lambda: True,
            turn_message=lambda: "在吗",
            turn_channel=lambda: "chat_private",
        )
        text = pb.persona_with_time("基础人格", channel="chat_private", is_owner=True, speaker="爸爸")
        for block in VERBATIM_STATIC_BLOCKS:
            self.assertIn(block, text, f"核心文案未逐字保留：{block[:30]!r}")


class TestSolverChannelDeduplication(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_runtime = (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        )
        mel_patcher = mock.patch.object(pb, "melatonin_tick", return_value=0.0)
        mel_patcher.start()
        self.addCleanup(mel_patcher.stop)

    def tearDown(self) -> None:
        (
            pb._get_server_db,
            pb._get_contact_id,
            pb._get_speaker,
            pb._get_owner_turn,
            pb._get_turn_message,
            pb._get_turn_channel,
        ) = self._orig_runtime

    def test_solver_channel_skips_rel_and_opinion_blocks(self) -> None:
        fake_rel = mock.MagicMock()
        fake_rel.render_for.return_value = "【关系账本_SENTINEL】"
        fake_op = mock.MagicMock()
        fake_op.recall_block.return_value = "【你的看法_SENTINEL】"

        pb.set_runtime(
            current_contact_id=lambda: "conv:test-owner",
            current_speaker=lambda: "solver-channel",
            is_owner_turn=lambda: True,
            turn_message=lambda: "【自由时间】",
            turn_channel=lambda: "web",
        )

        with mock.patch.dict(sys.modules, {"relationship_ledger": fake_rel, "her_opinions": fake_op}):
            for spk in ("solver-channel", "SOLVER-CHANNEL", "Solver-Channel", ""):
                text = pb.persona_with_time("基础人格", is_owner=True, channel="web", speaker=spk)
                self.assertNotIn("【关系账本_SENTINEL】", text, f"speaker={spk!r} 不该注入关系账本")
                self.assertNotIn("【你的看法_SENTINEL】", text, f"speaker={spk!r} 不该注入看法")
            self.assertFalse(fake_rel.render_for.called)
            self.assertFalse(fake_op.recall_block.called)

            # 非 solver-channel 正常注入
            pb.set_runtime(current_speaker=lambda: "爸爸")
            normal = pb.persona_with_time("基础人格", is_owner=True, channel="web", speaker="爸爸")
            self.assertIn("【关系账本_SENTINEL】", normal)
            self.assertIn("【你的看法_SENTINEL】", normal)

    def test_solver_channel_wake_blank_turn_is_clean(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            data_dir = tmp / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            captured_prompts: list[str] = []

            fake_rel = mock.MagicMock()
            fake_rel.render_for.return_value = "【关系账本_WAKE_SENTINEL】"
            fake_op = mock.MagicMock()
            fake_op.recall_block.return_value = "【你的看法_WAKE_SENTINEL】"

            def fake_api_chat(prompt: str) -> dict:
                captured_prompts.append(prompt)
                return {"source": "llm", "reply": "", "solver_silent": True}

            # count=3, BLANK_TIME_EVERY=4 -> 3 % 4 == 3 -> blank_turn=True
            with mock.patch.object(solver_channel, "ROOT", tmp), \
                 mock.patch.object(solver_channel, "DATA_DIR", data_dir), \
                 mock.patch.object(solver_channel, "INBOX", data_dir / "sc.jsonl"), \
                 mock.patch.object(solver_channel, "STATE", data_dir / "sc_state.json"), \
                 mock.patch.object(solver_channel, "BLANK_TIME_EVERY", 4), \
                 mock.patch.object(solver_channel, "load_state", return_value={"day": datetime.now().astimezone().date().isoformat(), "count": 3, "last_wake": 0}), \
                 mock.patch.object(solver_channel, "save_state"), \
                 mock.patch.object(solver_channel, "drive_score", return_value=(1.0, "test")), \
                 mock.patch.object(solver_channel, "_log_drive"), \
                 mock.patch.object(solver_channel, "records", return_value=[]), \
                 mock.patch.object(solver_channel, "latest_replies", return_value=[]), \
                 mock.patch.object(solver_channel, "pending_messages", return_value=[]), \
                 mock.patch.object(solver_channel, "api_chat", side_effect=fake_api_chat), \
                 mock.patch.dict(sys.modules, {"relationship_ledger": fake_rel, "her_opinions": fake_op}):
                solver_channel.wake()

            self.assertEqual(len(captured_prompts), 1)
            self.assertNotIn("【关系账本_WAKE_SENTINEL】", captured_prompts[0])
            self.assertNotIn("【你的看法_WAKE_SENTINEL】", captured_prompts[0])


class TestSolverInternalTokenHeader(unittest.TestCase):
    def _capture_request(self, env_token: str | None, file_token: str | None) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            if file_token is not None:
                token_path = tmp / "data" / ".internal_token"
                token_path.parent.mkdir(parents=True, exist_ok=True)
                token_path.write_text(file_token, encoding="utf-8")

            seen_headers: dict[str, str] = {}

            class FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self) -> bytes:
                    return json.dumps({"reply": "ok", "source": "llm"}).encode("utf-8")

            def fake_urlopen(req, timeout=240):
                for k, v in req.header_items():
                    seen_headers[k.lower()] = v
                return FakeResp()

            env_patch = {} if env_token is None else {"XIAOYU_INTERNAL_TOKEN": env_token}
            cleaned_env = {k: v for k, v in os.environ.items() if k != "XIAOYU_INTERNAL_TOKEN"}
            cleaned_env.update(env_patch)
            with mock.patch.dict(os.environ, cleaned_env, clear=True), \
                 mock.patch.object(solver_channel, "ROOT", tmp), \
                 mock.patch.object(solver_channel.urllib.request, "urlopen", side_effect=fake_urlopen):
                res = solver_channel.api_chat("hi")
            self.assertEqual(res.get("reply"), "ok")
            return seen_headers

    def test_env_token_takes_precedence(self) -> None:
        headers = self._capture_request(env_token="  env-secret-123  ", file_token="file-secret-456\n")
        self.assertEqual(headers.get("x-internal-token"), "env-secret-123")

    def test_file_token_fallback_and_strip(self) -> None:
        headers = self._capture_request(env_token="", file_token="  file-secret-456\r\n")
        self.assertEqual(headers.get("x-internal-token"), "file-secret-456")

    def test_no_token_omits_header(self) -> None:
        headers = self._capture_request(env_token=None, file_token=None)
        self.assertNotIn("x-internal-token", headers)


if __name__ == "__main__":
    unittest.main()
