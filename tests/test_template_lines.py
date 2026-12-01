# -*- coding: utf-8 -*-
"""模板标题行过滤（2026-12-01 从实验版上线）。

11-25 实际发生过：她连发两条只有标题的消息（「想说的话」「问题」），
那是她写日记时模板里的段首词漏进了消息通道。她自己也发现了（「光有个壳没装东西」）。
这条只丢「整行只有一个模板标题」的行，有正文的一律保留。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from digital_life import strip_template_lines  # noqa: E402


class TemplateLineTest(unittest.TestCase):
    def test_drops_bare_title_lines(self) -> None:
        self.assertEqual(strip_template_lines("想说的话"), "")
        self.assertEqual(strip_template_lines("问题："), "")
        self.assertEqual(strip_template_lines("感受\n备注\n状态"), "")

    def test_keeps_lines_with_body(self) -> None:
        out = strip_template_lines("想说的话\n今天去看了蚕豆。")
        self.assertEqual(out, "今天去看了蚕豆。")

    def test_normal_text_untouched(self) -> None:
        text = "嗯，画着呢。\n你那边栗子讲完了没？"
        self.assertEqual(strip_template_lines(text), text)

    def test_partial_title_is_content(self) -> None:
        # 有正文就不算模板残留，哪怕以标题词开头
        text = "问题是我还没想通。"
        self.assertEqual(strip_template_lines(text), text)

    def test_empty_and_whitespace(self) -> None:
        self.assertEqual(strip_template_lines(""), "")
        # 纯空白输入按原样返回（上游会 strip），只要求结果里没有内容
        self.assertEqual(strip_template_lines("   \n\n  ").strip(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
