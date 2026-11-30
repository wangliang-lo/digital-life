#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""空回复路径回归：可见正文不得被未闭合独白误删；合法沉默必须保留。

运行（在调查目录或仓库根均可）：

    python3 /workspace/xiaoyu-empty-reply-investigation/tests/test_empty_reply_paths.py -v

只适用于本地公开仓库副本，不改生产、不推 GitHub。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# 调查目录下的 tests/ 指向 ../repo；补丁打进仓库后则位于 repo/tests/。
if os.environ.get("XIAOYU_REPO"):
    REPO = Path(os.environ["XIAOYU_REPO"]).resolve()
elif (ROOT / "digital_life.py").exists():
    REPO = ROOT
else:
    REPO = (ROOT / "repo").resolve()
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from digital_life import (  # noqa: E402
    DigitalLifeV2,
    RetrievalResult,
    SKIP_PATTERN,
    extract_solver_channel,
    extract_thought,
    strip_control_tags,
)


SELF_CONTROL = (
    '[SELF_CONTROL: {"joy_delta":0,"hurt_delta":0,"impulse_delta":0,'
    '"resolve_obsession":false,"reason":"ok"}]'
)
MEMORY_CONTROL = (
    '[MEMORY_CONTROL: {"action":"retain","importance":3,'
    '"decay_rate":1.0,"unresolved":false,"summary":"日常问候"}]'
)


def make_life(tmp: Path, raw: str) -> DigitalLifeV2:
    return DigitalLifeV2(
        tmp / "test.db",
        auto_load=False,
        embed_on_write=False,
        offline_llm=False,
        llm_fn=lambda _messages: raw,
        rng_seed=3,
    )


def chat_once(raw: str, user_text: str = "你好", seed_memory: str | None = None) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        tmp = Path(temp)
        env = {"XIAOYU_BOOKSHELF": str(tmp / "shelf")}
        life = make_life(tmp, raw)
        try:
            with patch.dict(os.environ, env), patch.object(
                life.external, "context_for_query", return_value=""
            ):
                if seed_memory:
                    life.library.add_book(
                        content=seed_memory,
                        summary="木章记录",
                        emotion_tag="平静",
                        folder_date="2026-10-30",
                        folder_user="测试员",
                        folder_event="木章",
                        mv=80,
                    )
                result = life.chat(
                    user_text,
                    user="测试员",
                    deep=True,
                    retrieval_roll=0,
                    remember=True,
                )
                traces = life.library.get_traces(limit=1)
                history = list(life.history)
        finally:
            life.close()
    result["_history_reply"] = history[-1]["content"] if history else None
    result["_trace_reply"] = traces[0]["reply"] if traces else None
    result["_trace_source"] = traces[0]["source"] if traces else None
    return result


class ExtractThoughtRegressionTest(unittest.TestCase):
    def test_closed_thought_keeps_visible_body(self) -> None:
        body, thought = extract_thought(
            f"[THOUGHT: 先想想要怎么说]\n嗯，我在。\n{SELF_CONTROL}"
        )
        self.assertEqual(thought, "先想想要怎么说")
        self.assertIn("嗯，我在。", body)
        self.assertIn("SELF_CONTROL", body)
        self.assertEqual(strip_control_tags(body), "嗯，我在。")

    def test_unclosed_thought_keeps_following_line(self) -> None:
        # 与 chat_bridge/tests/test_v5_reading.py::test_unclosed_thought_tag_is_not_sent 一致
        body, thought = extract_thought(
            "[THOUGHT: 他真去改了，我有点开心。\n哦，原来是这样。"
        )
        self.assertNotIn("[THOUGHT", body)
        self.assertIn("原来是这样", body)
        self.assertIn("他真去改了", thought)
        self.assertNotIn("原来是这样", thought)

    def test_unclosed_thought_does_not_steal_later_control_bracket(self) -> None:
        body, thought = extract_thought(
            f"[THOUGHT: 我在想要不要说\n嗯，我在。\n{SELF_CONTROL}"
        )
        self.assertIn("嗯，我在。", body)
        self.assertIn("SELF_CONTROL", body)
        self.assertEqual(thought, "我在想要不要说")
        self.assertEqual(strip_control_tags(body), "嗯，我在。")

    def test_multiline_closed_thought_still_hidden(self) -> None:
        body, thought = extract_thought("[THOUGHT: 第一行\n第二行]\n可见正文")
        self.assertEqual(thought, "第一行\n第二行")
        self.assertEqual(body, "可见正文")

    def test_fullwidth_closer_is_accepted(self) -> None:
        body, thought = extract_thought("[THOUGHT: 全角闭］\n可见正文")
        self.assertEqual(thought, "全角闭")
        self.assertEqual(body, "可见正文")

    def test_bare_thought_line_does_not_eat_next_line(self) -> None:
        body, thought = extract_thought("THOUGHT: 我在想要不要说\n嗯，我在。")
        self.assertEqual(thought, "我在想要不要说")
        self.assertEqual(body, "嗯，我在。")

    def test_bare_sikao_line_does_not_eat_next_line(self) -> None:
        body, thought = extract_thought("思考：我拿不准原话\n我当时好像没记下。")
        self.assertEqual(thought, "我拿不准原话")
        self.assertEqual(body, "我当时好像没记下。")

    def test_bare_thought_tag_without_colon_keeps_body(self) -> None:
        body, thought = extract_thought("[THOUGHT] 他真去改了。\n嗯，真的改了。")
        self.assertNotIn("[THOUGHT", body)
        self.assertIn("他真去改了", body)
        self.assertEqual(thought, "")


class ChatEmptyReplyPathTest(unittest.TestCase):
    def test_plain_body(self) -> None:
        result = chat_once("嗯，我在。")
        self.assertEqual(result["reply"], "嗯，我在。")
        self.assertEqual(result["source"], "llm")
        self.assertFalse(result["skip_this"])
        self.assertEqual(result["_history_reply"], "嗯，我在。")
        self.assertEqual(result["_trace_reply"], "嗯，我在。")

    def test_body_plus_valid_tags(self) -> None:
        result = chat_once(f"嗯，我在。\n{SELF_CONTROL}\n{MEMORY_CONTROL}")
        self.assertEqual(result["reply"], "嗯，我在。")
        self.assertTrue(result["self_controlled"])
        self.assertEqual(result["memory_action"], "retain")
        self.assertNotIn("SELF_CONTROL", result["reply"])

    def test_explicit_skip_is_empty_and_flagged(self) -> None:
        result = chat_once(f"[SKIP]\n{SELF_CONTROL}")
        self.assertEqual(result["reply"], "")
        self.assertTrue(result["skip_this"])
        self.assertEqual(result["source"], "llm")

    def test_explicit_bu_hui_is_empty_and_flagged(self) -> None:
        result = chat_once("[不回]")
        self.assertEqual(result["reply"], "")
        self.assertTrue(result["skip_this"])

    def test_tags_only_is_empty_without_skip(self) -> None:
        result = chat_once(f"{SELF_CONTROL}\n{MEMORY_CONTROL}")
        self.assertEqual(result["reply"], "")
        self.assertFalse(result["skip_this"])
        self.assertEqual(result["source"], "llm")
        self.assertTrue(result["self_controlled"])

    def test_model_empty_is_offline(self) -> None:
        result = chat_once("")
        self.assertEqual(result["reply"], "")
        self.assertEqual(result["source"], "offline")
        self.assertTrue(result["llm_error"])

    def test_model_whitespace_is_offline(self) -> None:
        result = chat_once("  \n\t  ")
        self.assertEqual(result["reply"], "")
        self.assertEqual(result["source"], "offline")
        self.assertTrue(result["llm_error"])

    def test_sticker_only_is_kept_for_caller(self) -> None:
        result = chat_once(f"[STICKER: 开心]\n{SELF_CONTROL}")
        self.assertEqual(result["reply"], "[STICKER: 开心]")

    def test_emoji_and_action_only(self) -> None:
        self.assertEqual(chat_once("😊")["reply"], "😊")
        self.assertEqual(chat_once("（笑）")["reply"], "（笑）")

    def test_solver_silent_only(self) -> None:
        result = chat_once("[SOLVER_SILENT]")
        self.assertEqual(result["reply"], "")
        self.assertTrue(result["solver_silent"])
        self.assertFalse(result["skip_this"])

    def test_unclosed_thought_plus_body_is_not_empty(self) -> None:
        result = chat_once(f"[THOUGHT: 我在想要不要说\n嗯，我在。\n{SELF_CONTROL}")
        self.assertEqual(result["reply"], "嗯，我在。")
        self.assertEqual(result["thought"], "我在想要不要说")
        self.assertEqual(result["source"], "llm")
        self.assertTrue(result["self_controlled"])
        self.assertEqual(result["_history_reply"], "嗯，我在。")
        self.assertEqual(result["_trace_reply"], "嗯，我在。")

    def test_historical_muzhang_unclosed_thought_keeps_body(self) -> None:
        result = chat_once(
            "[THOUGHT: 记忆里只有大意，不是原话\n"
            "我只记得邻居提过木章的摆放，原话我没留下来。\n"
            f"{SELF_CONTROL}",
            user_text="上次说到木章，我当时的原话是什么？",
            seed_memory="对方：邻居提过木章的摆放。",
        )
        self.assertIn("原话我没留下来", result["reply"])
        self.assertEqual(result["source"], "llm")
        self.assertFalse(result["skip_this"])


class SkipAndSilentHelpersTest(unittest.TestCase):
    def test_skip_pattern_aliases(self) -> None:
        self.assertTrue(SKIP_PATTERN.search("[SKIP]"))
        self.assertTrue(SKIP_PATTERN.search("[不回]"))
        self.assertTrue(SKIP_PATTERN.search("【不接】"))
        self.assertFalse(SKIP_PATTERN.search("[SILENT]"))

    def test_solver_silent_extract(self) -> None:
        body, messages, publics, discussions, silent = extract_solver_channel(
            "[SOLVER_SILENT]"
        )
        self.assertEqual(body, "")
        self.assertTrue(silent)
        self.assertEqual(messages, [])
        self.assertEqual(publics, [])
        self.assertEqual(discussions, [])



from thought_boundary_cases import CASES, ROUND3_CASES, SELF_CONTROL as BOUNDARY_SELF_CONTROL, merge_thoughts  # noqa: E402


def _visible_and_tags(body: str) -> tuple[str, bool]:
    """extract_thought 之后的可见正文，以及控制标签是否仍完整留在剩余文本里。"""
    has_tag = BOUNDARY_SELF_CONTROL in body
    return strip_control_tags(body), has_tag


class ThoughtBoundaryRound2Test(unittest.TestCase):
    """第一轮补丁仍失败的边界：每例同时断言正文、独白、剩余控制标签。"""

    def _case(self, case_id: str) -> dict:
        for case in CASES:
            if case["id"] == case_id:
                return case
        raise KeyError(case_id)

    def _assert_extract(self, case: dict) -> None:
        body, thought = extract_thought(case["raw"])
        visible, has_tag = _visible_and_tags(body)
        if "expect_thought" in case:
            self.assertEqual(thought, case["expect_thought"])
        if "expect_body" in case:
            self.assertEqual(visible, case["expect_body"])
            # 控制标签之外，剩余文本剥标签后应恰好是可见正文
        if case.get("expect_body_contains"):
            self.assertIn(case["expect_body_contains"], visible)
        if case.get("expect_body_exact_visible"):
            self.assertEqual(visible, case["expect_body_exact_visible"])
        if case.get("expect_control_in_body") is True:
            self.assertTrue(has_tag, f"控制标签应完整保留在剩余文本中，实际 body={body!r}")
            self.assertIn(case["expect_self_control_intact"], body)
        if case.get("expect_control_in_body") is False:
            self.assertFalse(has_tag)
        if case.get("expect_note_in_thought"):
            self.assertIn("【备注】", thought)
            self.assertIn(case["expect_inner_in_thought"], thought)
        if case.get("expect_note_in_body") is False:
            self.assertNotIn("【备注】", visible)
            self.assertNotIn("这句仅供内部参考", visible)
        for leaked in case.get("expect_no_leak") or []:
            self.assertNotIn(leaked, visible)

    def test_empty_sikao_line(self) -> None:
        self._assert_extract(self._case("empty_sikao_line"))

    def test_empty_thought_line(self) -> None:
        self._assert_extract(self._case("empty_thought_line"))

    def test_empty_sikao_spaces_tabs_crlf(self) -> None:
        self._assert_extract(self._case("empty_sikao_spaces"))
        self._assert_extract(self._case("empty_thought_tab"))
        self._assert_extract(self._case("empty_sikao_crlf"))

    def test_closed_thought_keeps_inner_note_out_of_body(self) -> None:
        self._assert_extract(self._case("closed_thought_with_note"))

    def test_closed_thought_keeps_ordinary_draft_brackets(self) -> None:
        self._assert_extract(self._case("closed_thought_with_draft_brackets"))

    def test_two_consecutive_thoughts_merged_in_order(self) -> None:
        self._assert_extract(self._case("two_consecutive_thoughts"))
        self.assertEqual(merge_thoughts("草稿一", "草稿二"), "草稿一\n草稿二")

    def test_unclosed_thought_same_line_control_tag(self) -> None:
        self._assert_extract(self._case("unclosed_same_line_self_control"))

    def test_unclosed_thought_same_line_control_tag_via_chat(self) -> None:
        case = self._case("unclosed_same_line_self_control_chat")
        result = chat_once(case["raw"], user_text=case["user"])
        self.assertEqual(result["reply"], case["expect_body"])
        self.assertEqual(result["thought"], case["expect_thought"])
        self.assertTrue(result["self_controlled"])
        self.assertNotIn("SELF_CONTROL", result["reply"])
        self.assertNotIn("草稿", result["reply"])




class ThoughtBoundaryRound3Test(unittest.TestCase):
    """第二轮补丁仍失败的边界：括注不得被当成标签前缀；裸写独白要让出同行控制标签。"""

    def _case(self, case_id: str) -> dict:
        for case in ROUND3_CASES:
            if case["id"] == case_id:
                return case
        raise KeyError(case_id)

    def _assert_extract(self, case: dict) -> None:
        body, thought = extract_thought(case["raw"])
        visible, has_tag = _visible_and_tags(body)
        if "expect_thought" in case:
            self.assertEqual(thought, case["expect_thought"])
        if "expect_body" in case:
            self.assertEqual(visible, case["expect_body"])
        if case.get("expect_control_in_body") is False:
            self.assertFalse(has_tag)
        if case.get("expect_note_in_thought"):
            self.assertIn("【备注】", thought)
            self.assertIn(case["expect_inner_in_thought"], thought)
        if case.get("expect_note_in_body") is False:
            self.assertNotIn("【备注】", visible)
            self.assertNotIn("这句仅供内部参考", visible)
        for leaked in case.get("expect_no_leak") or []:
            self.assertNotIn(leaked, visible)

    def _assert_chat_surfaces(self, case: dict) -> dict:
        result = chat_once(case["raw"], user_text=case.get("user") or "你好")
        self.assertEqual(result["reply"], case["expect_body"])
        self.assertEqual(result["thought"], case["expect_thought"])
        if case.get("expect_history_reply") is not None:
            self.assertEqual(result["_history_reply"], case["expect_history_reply"])
        if case.get("expect_trace_reply") is not None:
            self.assertEqual(result["_trace_reply"], case["expect_trace_reply"])
        if case.get("expect_self_controlled") is True:
            self.assertTrue(result["self_controlled"])
        if case.get("expect_control_in_reply") is False:
            self.assertNotIn("SELF_CONTROL", result["reply"])
        for leaked in case.get("expect_no_leak") or []:
            self.assertNotIn(leaked, result["reply"])
            if result.get("_history_reply") is not None:
                self.assertNotIn(leaked, result["_history_reply"])
            if result.get("_trace_reply") is not None:
                self.assertNotIn(leaked, result["_trace_reply"])
        return result

    def test_closed_thought_no_reply_note_does_not_leak_via_chat(self) -> None:
        self._assert_chat_surfaces(self._case("closed_thought_with_no_reply_note_chat"))

    def test_closed_thought_sticker_draft_does_not_leak_via_chat(self) -> None:
        self._assert_chat_surfaces(self._case("closed_thought_with_sticker_draft_chat"))

    def test_control_closed_thought_keeps_remark_inside(self) -> None:
        self._assert_extract(self._case("closed_thought_with_note_still_hidden"))

    def test_control_skipper_is_not_skip(self) -> None:
        self._assert_extract(self._case("closed_thought_with_skipper_not_skip"))

    def test_bare_sikao_yields_same_line_self_control_via_chat(self) -> None:
        self._assert_chat_surfaces(self._case("bare_sikao_same_line_self_control_chat"))

    def test_bare_thought_yields_same_line_self_control_via_chat(self) -> None:
        self._assert_chat_surfaces(self._case("bare_thought_same_line_self_control_chat"))


class UnreadBookPromptVisibilityTest(unittest.TestCase):
    """书架自动提示不得提前泄露未读章节的摘要、情绪或正文。

    背景：read_at 为空时，模型曾经能引用"还没读到"的章节内容，
    说明未读摘要此前是通过书架段进 prompt 的。摘要只能经 [READ_BOOK] 显式取。
    这里全部用合成书目和合成文本，不含任何真实书摘。
    """

    def test_prompt_hides_unread_summary_until_explicit_read(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            root = Path(temp)
            life = make_life(root, "好。")
            try:
                conn = life._bookshelf_conn()
                conn.executemany(
                    "INSERT INTO book_chapters "
                    "(book_name, chapter_num, summary, emotion, read_at, content) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (
                            "合成测试书",
                            5,
                            "未读摘要占位甲",
                            "未读情绪占位甲",
                            "",
                            "未读正文占位甲",
                        ),
                        (
                            "合成测试书",
                            6,
                            "未读摘要占位乙",
                            "未读情绪占位乙",
                            "",
                            "未读正文占位乙",
                        ),
                    ],
                )
                conn.commit()
                conn.close()

                empty_retrieval = RetrievalResult([], False, 30.0, 0.5, 0.0, "")
                prompt = life._build_messages("我想读书", empty_retrieval, None)[0]["content"]

                self.assertIn("《合成测试书》第5章", prompt)
                self.assertIn("《合成测试书》第6章", prompt)
                for hidden_text in (
                    "未读摘要占位甲",
                    "未读情绪占位甲",
                    "未读正文占位甲",
                    "未读摘要占位乙",
                    "未读情绪占位乙",
                    "未读正文占位乙",
                ):
                    self.assertNotIn(hidden_text, prompt)

                _, explicit_read, _ = life._apply_reading_tags(
                    "[READ_BOOK: 合成测试书, 5]"
                )
                self.assertIn("未读摘要占位甲", explicit_read)
            finally:
                life.close()


if __name__ == "__main__":
    unittest.main()
