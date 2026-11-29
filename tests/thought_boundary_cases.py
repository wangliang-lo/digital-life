#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独白边界用例（输入与验收条件）。不改实现，只提供数据。"""
from __future__ import annotations

from typing import Any

# 与第一轮测试相同的合法完整 payload，取自源码提示词/既有测试风格。
SELF_CONTROL = (
    '[SELF_CONTROL: {"joy_delta":0,"hurt_delta":0,"impulse_delta":0,'
    '"resolve_obsession":false,"reason":"ok"}]'
)

# 多段独白合并规则：按出现顺序用换行拼接，再沿用现有 500 字上限。
THOUGHT_JOIN = "\n"
THOUGHT_CAP = 500


def merge_thoughts(*parts: str) -> str:
    return THOUGHT_JOIN.join(part for part in parts if part is not None)[:THOUGHT_CAP]


CASES: list[dict[str, Any]] = [
    {
        "id": "empty_sikao_line",
        "group": "1_empty_thought_line",
        "title": "空独白行：思考： + 换行 + 正文",
        "via": "extract_thought",
        "raw": "思考：\n嗯，我在。",
        "expect_body": "嗯，我在。",
        "expect_thought": "",
        "expect_control_in_body": False,
        "expect_note_in_thought": False,
        "expect_note_in_body": False,
    },
    {
        "id": "empty_thought_line",
        "group": "1_empty_thought_line",
        "title": "空独白行：THOUGHT: + 换行 + 正文",
        "via": "extract_thought",
        "raw": "THOUGHT:\n嗯，我在。",
        "expect_body": "嗯，我在。",
        "expect_thought": "",
        "expect_control_in_body": False,
    },
    {
        "id": "empty_sikao_spaces",
        "group": "1_empty_thought_line",
        "title": "空独白行：思考：后只有空格再换行",
        "via": "extract_thought",
        "raw": "思考：   \n嗯，我在。",
        "expect_body": "嗯，我在。",
        "expect_thought": "",
        "expect_control_in_body": False,
    },
    {
        "id": "empty_thought_tab",
        "group": "1_empty_thought_line",
        "title": "空独白行：THOUGHT: 后只有制表符再换行",
        "via": "extract_thought",
        "raw": "THOUGHT:\t\n嗯，我在。",
        "expect_body": "嗯，我在。",
        "expect_thought": "",
        "expect_control_in_body": False,
    },
    {
        "id": "empty_sikao_crlf",
        "group": "1_empty_thought_line",
        "title": "空独白行：思考： + Windows CRLF",
        "via": "extract_thought",
        "raw": "思考：\r\n嗯，我在。",
        "expect_body": "嗯，我在。",
        "expect_thought": "",
        "expect_control_in_body": False,
    },
    {
        "id": "closed_thought_with_note",
        "group": "2_closed_inner_brackets",
        "title": "已闭合独白中含【备注】与内部文字",
        "via": "extract_thought",
        "raw": "[THOUGHT: 草稿\n【备注】这句仅供内部参考\n结束思考]\n好了。",
        "expect_body": "好了。",
        "expect_thought": "草稿\n【备注】这句仅供内部参考\n结束思考",
        "expect_control_in_body": False,
        "expect_note_in_thought": True,
        "expect_note_in_body": False,
        "expect_inner_in_thought": "这句仅供内部参考",
    },
    {
        "id": "closed_thought_with_draft_brackets",
        "group": "2_closed_inner_brackets",
        "title": "已闭合独白中含普通 [草稿] 括注",
        "via": "extract_thought",
        "raw": "[THOUGHT: 开头[草稿]内部说明\n结束]\n好了。",
        "expect_body": "好了。",
        "expect_thought": "开头[草稿]内部说明\n结束",
        "expect_control_in_body": False,
        "expect_note_in_body": False,
    },
    {
        "id": "two_consecutive_thoughts",
        "group": "3_two_thoughts",
        "title": "连续两段已闭合独白",
        "via": "extract_thought",
        "raw": "[THOUGHT: 草稿一]\n[THOUGHT: 草稿二]\n好了。",
        "expect_body": "好了。",
        "expect_thought": merge_thoughts("草稿一", "草稿二"),
        "expect_control_in_body": False,
        "expect_no_leak": ["草稿一", "草稿二"],
    },
    {
        "id": "unclosed_same_line_self_control",
        "group": "4_unclosed_same_line_control",
        "title": "未闭合独白后同一行出现完整 SELF_CONTROL",
        "via": "extract_thought",
        "raw": f"[THOUGHT: 草稿 {SELF_CONTROL}\n嗯，我在。",
        "expect_body_contains": "嗯，我在。",
        "expect_body_exact_visible": "嗯，我在。",
        "expect_thought": "草稿",
        "expect_control_in_body": True,
        "expect_self_control_intact": SELF_CONTROL,
    },
    {
        "id": "unclosed_same_line_self_control_chat",
        "group": "4_unclosed_same_line_control",
        "title": "同上，走核心 chat()，验证 self_controlled",
        "via": "chat",
        "raw": f"[THOUGHT: 草稿 {SELF_CONTROL}\n嗯，我在。",
        "user": "你好",
        "expect_body": "嗯，我在。",
        "expect_thought": "草稿",
        "expect_self_controlled": True,
        "expect_control_in_reply": False,
    },
]


# 第三轮：完整标签名 + 合法分隔符；裸写独白也要让出同行真实控制标签。
NO_REPLY_NOTE_INPUT = (
    "[THOUGHT: 草稿\n"
    "【不回复笔记】这句仅供内部参考\n"
    "结束思考]\n"
    "好了。"
)
STICKER_DRAFT_INPUT = (
    "[THOUGHT: 草稿\n"
    "[STICKER草稿]这句仅供内部参考\n"
    "结束思考]\n"
    "好了。"
)

ROUND3_CASES: list[dict[str, Any]] = [
    {
        "id": "closed_thought_with_no_reply_note_chat",
        "group": "r3_1_lookalike_annotation",
        "title": "已闭合独白中含【不回复笔记】（走 chat，断言 reply/history/trace）",
        "via": "chat",
        "raw": NO_REPLY_NOTE_INPUT,
        "user": "你好",
        "expect_body": "好了。",
        "expect_thought": "草稿\n【不回复笔记】这句仅供内部参考\n结束思考",
        "expect_history_reply": "好了。",
        "expect_trace_reply": "好了。",
        "expect_self_controlled": False,
        "expect_no_leak": ["这句仅供内部参考", "结束思考]", "不回复笔记"],
    },
    {
        "id": "closed_thought_with_sticker_draft_chat",
        "group": "r3_1_lookalike_annotation",
        "title": "已闭合独白中含[STICKER草稿]（走 chat，断言 reply/history/trace）",
        "via": "chat",
        "raw": STICKER_DRAFT_INPUT,
        "user": "你好",
        "expect_body": "好了。",
        "expect_thought": "草稿\n[STICKER草稿]这句仅供内部参考\n结束思考",
        "expect_history_reply": "好了。",
        "expect_trace_reply": "好了。",
        "expect_self_controlled": False,
        "expect_no_leak": ["这句仅供内部参考", "结束思考]", "STICKER草稿"],
    },
    {
        "id": "closed_thought_with_note_still_hidden",
        "group": "r3_1_controls",
        "title": "对照：已闭合独白中的【备注】仍留在独白（第二轮已通过）",
        "via": "extract_thought",
        "raw": "[THOUGHT: 草稿\n【备注】这句仅供内部参考\n结束思考]\n好了。",
        "expect_body": "好了。",
        "expect_thought": "草稿\n【备注】这句仅供内部参考\n结束思考",
        "expect_control_in_body": False,
        "expect_note_in_thought": True,
        "expect_note_in_body": False,
        "expect_inner_in_thought": "这句仅供内部参考",
    },
    {
        "id": "closed_thought_with_skipper_not_skip",
        "group": "r3_1_controls",
        "title": "对照：[SKIPPER] 不得当成 [SKIP]",
        "via": "extract_thought",
        "raw": "[THOUGHT: 见[SKIPPER]说明\n结束]\n好了。",
        "expect_body": "好了。",
        "expect_thought": "见[SKIPPER]说明\n结束",
        "expect_control_in_body": False,
        "expect_no_leak": ["SKIPPER", "说明"],
    },
    {
        "id": "bare_sikao_same_line_self_control_chat",
        "group": "r3_2_bare_same_line_control",
        "title": "裸写 思考：草稿 + 同行 SELF_CONTROL（走 chat）",
        "via": "chat",
        "raw": f"思考：草稿 {SELF_CONTROL}\n好了。",
        "user": "你好",
        "expect_body": "好了。",
        "expect_thought": "草稿",
        "expect_self_controlled": True,
        "expect_control_in_reply": False,
    },
    {
        "id": "bare_thought_same_line_self_control_chat",
        "group": "r3_2_bare_same_line_control",
        "title": "裸写 THOUGHT:草稿 + 同行 SELF_CONTROL（走 chat）",
        "via": "chat",
        "raw": f"THOUGHT:草稿 {SELF_CONTROL}\n好了。",
        "user": "你好",
        "expect_body": "好了。",
        "expect_thought": "草稿",
        "expect_self_controlled": True,
        "expect_control_in_reply": False,
    },
]
