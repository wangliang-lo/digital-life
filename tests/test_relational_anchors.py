# -*- coding: utf-8 -*-
"""开放式关系锚点、系统壳清洗与双模式自动召回测试。"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "chat_bridge" / "tools"
for path in (ROOT, TOOLS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from biomimetic_sdk import BiomimeticMemoryEngine  # noqa: E402
from fact_extractor_offline import (  # noqa: E402
    extract_facts_from_text,
    extract_relational_anchors,
    strip_system_wrappers,
)


class RelationalAnchorsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_strip_memewiki_prefixes(self) -> None:
        wrapped = "[梗百科：记住：外部约定 [详情]]\n记住：每周五晚一起看电影"
        self.assertEqual(strip_system_wrappers(wrapped), "记住：每周五晚一起看电影")
        ascii_colon = "[梗百科:暗号是外部词] 暗号是银杏叶"
        self.assertEqual(strip_system_wrappers(ascii_colon), "暗号是银杏叶")

    def test_strip_media_json_and_sticker_tail(self) -> None:
        wrapped = (
            "以下图片和语音转写只属于各自标明的新消息\n"
            '{"messageId":"synthetic-1","payload":{"text":"记住：外部内容"}}\n'
            "记住：每周五晚一起看电影\n"
            "（想发表情包就在回复最后写 [STICKER: synthetic]）"
        )
        self.assertEqual(strip_system_wrappers(wrapped), "记住：每周五晚一起看电影")
        self.assertEqual(strip_system_wrappers('{"messageId":"synthetic-2","text":"暗号是外部词"}'), "")

    def test_wechat_wrapper_keeps_only_latest_sender_text(self) -> None:
        wrapped = "【微信上最近这几条是原文】\n甲：暗号是旧词\n【他刚发的】\n对方：暗号是银杏叶"
        cleaned = strip_system_wrappers(wrapped)
        self.assertEqual(cleaned, "暗号是银杏叶")
        self.assertNotIn("旧词", cleaned)

    def test_explicit_directive_prefix_and_suffix(self) -> None:
        prefix = extract_relational_anchors("合成用户", "请记住：每周五晚一起看电影", at="2026-12-19")
        suffix = extract_relational_anchors("合成用户", "每周五晚一起看电影，记住啦。", at="2026-12-19")
        self.assertEqual(prefix[0]["anchor_type"], "explicit_directive")
        self.assertEqual(suffix[0]["value"], "每周五晚一起看电影")
        self.assertEqual(prefix[0]["category"], "relational_anchor")
        self.assertEqual(extract_relational_anchors("合成用户", "记住这是表情包"), [])

    def test_shared_codeword_variants(self) -> None:
        for text, expected in (("暗号是银杏叶，记住。", "银杏叶"), ("接头暗号：银色纽扣。", "银色纽扣")):
            with self.subTest(text=text):
                anchors = extract_relational_anchors("合成用户", text)
                shared = [item for item in anchors if item["anchor_type"] == "shared_codeword"]
                self.assertEqual(len(shared), 1)
                self.assertEqual(shared[0]["value"], expected)

    def test_social_relation_and_pronoun_guard(self) -> None:
        anchors = extract_relational_anchors("合成用户", "林小青是我的大学室友")
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0]["anchor_type"], "social_relation")
        self.assertEqual(anchors[0]["value"], "大学室友")
        self.assertIn("林小青", anchors[0]["predicate"])
        self.assertEqual(extract_relational_anchors("合成用户", "她是我的好朋友"), [])

    def test_ritual_and_future_rule(self) -> None:
        ritual = extract_relational_anchors("合成用户", "有人发暗号雨伞你就回带伞了")
        rule = extract_relational_anchors("合成用户", "以后没看到就说看不到，不要猜")
        self.assertEqual(ritual[0]["anchor_type"], "ritual_or_rule")
        self.assertEqual(ritual[0]["value"], "带伞了")
        self.assertIn("雨伞", ritual[0]["predicate"])
        self.assertEqual(rule[0]["value"], "以后没看到就说看不到，不要猜")

    def test_negative_chat_questions_media_and_jokes(self) -> None:
        negatives = (
            "今天风很柔和，适合散步。",
            "你记得暗号吗？",
            "你记住了吗？",
            '{"messageId":"synthetic-3","text":"以后不要迟到"}',
            "[梗百科：以后不要迟到]",
            "以后不要迟到，开玩笑",
            "暗号是银杏叶，哈哈哈哈",
        )
        for text in negatives:
            with self.subTest(text=text):
                self.assertEqual(extract_relational_anchors("合成用户", text), [])

    def test_external_unique_text_cannot_inject_anchor(self) -> None:
        injected = "[梗百科：暗号是外部叶]今天只聊天气"
        self.assertEqual(extract_relational_anchors(
            "合成用户", injected, outside_text="暗号是外部叶",
        ), [])
        forwarded = extract_relational_anchors(
            "合成用户", "转发一篇攻略：暗号是外部叶", outside_text="暗号是外部叶",
        )
        self.assertEqual(forwarded, [])
        own = extract_relational_anchors(
            "合成用户", "暗号是本地叶", outside_text="暗号是外部叶",
        )
        self.assertEqual([item["value"] for item in own], ["本地叶"])

    def test_existing_extractor_is_opt_in(self) -> None:
        text = "记住：每周五晚一起看电影"
        baseline = extract_facts_from_text("合成用户", text, at="2026-12-19")
        enabled = extract_facts_from_text(
            "合成用户", text, at="2026-12-19", include_relational_anchors=True,
        )
        self.assertFalse(any(item.get("category") == "relational_anchor" for item in baseline))
        self.assertEqual(len(enabled), len(baseline) + 1)
        self.assertEqual(enabled[-1]["anchor_type"], "explicit_directive")

    def test_sdk_after_reply_persists_and_before_reply_recalls(self) -> None:
        engine = BiomimeticMemoryEngine(self.root)
        result = engine.after_reply("u1", "合成用户", "暗号是银杏叶，记住。", "好，记住了。")
        self.assertTrue(result.is_grounded)
        self.assertTrue(any(item["anchor_type"] == "shared_codeword" for item in result.relational_anchors))
        with sqlite3.connect(self.root / "bitemporal_facts.db") as con:
            rows = con.execute("SELECT predicate, value FROM facts WHERE valid_to IS NULL").fetchall()
        self.assertIn(("共同暗号", "银杏叶"), rows)
        recalled = engine.before_reply("u1", "合成用户", "我们的暗号是什么")
        self.assertIn("银杏叶", recalled.dynamic_tail)

    def test_sdk_relational_anchors_can_be_disabled(self) -> None:
        engine = BiomimeticMemoryEngine(self.root, enable_relational_anchors=False)
        result = engine.after_reply("u1", "合成用户", "记住：每周五晚一起看电影", "好。")
        self.assertTrue(result.is_grounded)
        self.assertEqual(result.relational_anchors, [])
        self.assertFalse((self.root / "bitemporal_facts.db").exists())

    def test_standalone_after_reply_recall_and_host_isolation(self) -> None:
        isolated = self.root / "isolated_package"
        isolated.mkdir()
        shutil.copytree(
            ROOT / "packages" / "biomimetic_memory" / "biomimetic_memory",
            isolated / "biomimetic_memory",
        )
        data = self.root / "standalone_data"
        data.mkdir()
        code = r'''
import json
import sqlite3
import sys
from pathlib import Path
import biomimetic_memory as package

assert package.BRIDGE_MODE == "standalone", package.get_bridge_status()
assert not [name for name in ("HORMONE", "garden", "dl_api") if name in sys.modules]
data = Path(sys.argv[1])
engine = package.BiomimeticMemoryEngine(data)
post = engine.after_reply("u1", "合成用户", "记住：每周五晚一起看电影", "好，记住了。")
assert post.is_grounded
assert len(post.relational_anchors) == 1, post.relational_anchors
with sqlite3.connect(data / "bitemporal_facts.db") as con:
    row = con.execute("SELECT predicate, value FROM facts WHERE valid_to IS NULL").fetchone()
assert row == ("记忆指令", "每周五晚一起看电影"), row
pre = engine.before_reply("u1", "合成用户", "每周五有什么约定")
assert "每周五晚一起看电影" in pre.dynamic_tail, pre.dynamic_tail
print(json.dumps({"ok": True, "mode": package.BRIDGE_MODE}))
'''
        env = dict(os.environ)
        env["PYTHONPATH"] = str(isolated)
        env.pop("BIOMIMETIC_TOOLS_DIR", None)
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code, str(data)],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(json.loads(proc.stdout), {"ok": True, "mode": "standalone"})


if __name__ == "__main__":
    unittest.main()
