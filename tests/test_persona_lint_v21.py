#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_persona_lint_v21.py — 验证 A3 全部 4 项误报止血与泄漏拦截。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import unittest

from persona_lint import lint_reply, strip_internal_markup


class TestPersonaLintV21(unittest.TestCase):
    def test_s09_word_boundary_no_false_positive(self) -> None:
        r_good = lint_reply("两块钱就想认亲，这表爸当得也太便宜了")
        self.assertFalse(any(h["rule"] == "S09" for h in r_good.hits))
        r_good2 = lint_reply("他周末去相亲，结果聊崩了")
        self.assertFalse(any(h["rule"] == "S09" for h in r_good2.hits))

        r_bad = lint_reply("亲，这边帮您核实一下订单哦")
        self.assertTrue(any(h["rule"] == "S09" for h in r_bad.hits))

    def test_double_newline_bubble_split_and_ellipsis(self) -> None:
        text = "这事儿我得想想……\n\n刚看窗外好像又要下雨了。\n\n你伞带了没。"
        bubbles = strip_internal_markup(text)
        self.assertEqual(len(bubbles), 3)

        r = lint_reply(text)
        self.assertFalse(any(h["rule"] in ("Q03", "Q04") for h in r.hits))
        self.assertEqual(r.verdict, "PASS")

    def test_q05_excludes_single_char_interjection(self) -> None:
        r = lint_reply("啊？发过去了？")
        self.assertEqual(r.metrics.get("questions"), 1)
        self.assertFalse(any(h["rule"] == "Q05" for h in r.hits))

        r2 = lint_reply("你刚吃啥了？晚点还要加班吗？")
        self.assertEqual(r2.metrics.get("questions"), 2)
        self.assertTrue(any(h["rule"] == "Q05" for h in r2.hits))

    def test_bare_thought_leak_fails(self) -> None:
        r = lint_reply("THOUGHT: 用户在试探我，我应该简短回答。\n行啊，我知道了。")
        self.assertEqual(r.verdict, "FAIL")
        self.assertTrue(any(h["rule"] == "S23" for h in r.hits))

        r2 = lint_reply("思考：先装作不知道。\n没印象啊。")
        self.assertEqual(r2.verdict, "FAIL")
        self.assertTrue(any(h["rule"] == "S23" for h in r2.hits))


if __name__ == "__main__":
    unittest.main()
