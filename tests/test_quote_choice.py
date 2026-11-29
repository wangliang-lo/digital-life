import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from digital_life import DigitalLifeV2


class QuoteChoiceTest(unittest.TestCase):
    first = "把木章倒扣在灰布下面，露出一角月牙。"
    second = "把木章放进第二只抽屉。"

    def run_pair(self, selection, *, forget=False, speaker="测试员", followups=(), forget_after=False):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            root = Path(temp)
            with patch.dict(os.environ, {"XIAOYU_BOOKSHELF": str(root / "shelf")}), DigitalLifeV2(
                root / "test.db", auto_load=False, embed_on_write=False,
                llm_fn=lambda messages: "普通回复。"
            ) as life, patch.object(life.external, "context_for_query", return_value=""):
                for i, words in enumerate((self.first, self.second)):
                    life.library.add_book(content="对方：" + words, summary="木章记录" + str(i),
                                          emotion_tag="平静", folder_date="2026-10-30",
                                          folder_user="测试员", folder_event="木章", mv=80)
                def chat(text, user):
                    return life.chat(text, user=user, deep=True, retrieval_roll=0, remember=False)["reply"]
                prompt = chat("上次说到木章，我当时的原话是什么？", "测试员")
                self.assertIn("第一句", prompt)
                self.assertIn("灰布", prompt)
                self.assertIn("抽屉", prompt)
                if forget:
                    with life.library.conn:
                        life.library.conn.execute("UPDATE books SET status='summary',content=''")
                reply = chat(selection, speaker)
                if forget_after:
                    with life.library.conn:
                        life.library.conn.execute("UPDATE books SET status='summary',content='' WHERE content LIKE '%灰布%'")
                for text, who in followups:
                    reply = chat(text, who)
                return prompt, reply

    def test_select_by_distinctive_word(self):
        self.assertEqual(self.run_pair("灰布那次")[1], f"「{self.first}」")
        self.assertEqual(self.run_pair("抽屉那句")[1], f"「{self.second}」")

    def test_select_by_visible_order(self):
        prompt, reply = self.run_pair("第二句")
        expected = self.first if "灰布" in prompt.split("还是第二句")[1] else self.second
        self.assertEqual(reply, f"「{expected}」")

    def test_shared_clue_changed_speaker_and_forgotten_text(self):
        prompt, clarification = self.run_pair("木章那句")
        self.assertEqual(clarification, f"两句都提到了「木章」。{prompt}")
        self.assertEqual(self.run_pair("木章那句", forget=True)[1], "普通回复。")
        self.assertEqual(self.run_pair("第二句", forget=True)[1], "普通回复。")
        self.assertEqual(self.run_pair("第二句", speaker="访客")[1], "普通回复。")

    def test_ambiguous_then_distinctive(self):
        self.assertEqual(self.run_pair("木章那句", followups=[("抽屉那次", "测试员")])[1], f"「{self.second}」")

    def test_pending_pair_expires(self):
        for interruption, who in [("换个话题", "测试员"), ("木章那句", "访客"), ("木章那句", "测试员")]:
            with self.subTest(interruption=interruption, who=who):
                turns = [(interruption, who), ("抽屉那次", "测试员")]
                self.assertEqual(self.run_pair("木章那句", followups=turns)[1], "普通回复。")
        self.assertEqual(self.run_pair("木章那句", forget_after=True,
                                       followups=[("抽屉那次", "测试员")])[1], "普通回复。")
