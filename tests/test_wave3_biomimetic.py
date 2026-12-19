# -*- coding: utf-8 -*-
"""Wave 3 高阶仿生模块回归测试（G4 emotional_residue + G5 social_impression）。

全量跑在临时目录，绝不触碰生产数据。兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)。
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = (
    _REPO_ROOT / "wechat_bridge" / "tools"
    if (_REPO_ROOT / "wechat_bridge" / "tools").exists()
    else _REPO_ROOT / "chat_bridge" / "tools"
)
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import emotional_residue  # noqa: E402
import social_impression  # noqa: E402

TZ = timezone(timedelta(hours=8))


class TestWave3EmotionalResidue(unittest.TestCase):
    def test_decay_sleep_reset_and_numberless_render(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            t0 = datetime(2026, 12, 19, 20, 0, tzinfo=TZ)
            emotional_residue.record_event(d, "hurt", intensity=0.8, trigger="被呛了一下", now=t0)
            r_half = emotional_residue.current_residues(d, now=t0 + timedelta(minutes=150))
            self.assertAlmostEqual(r_half.get("hurt", 0.0), 0.4, delta=0.05)

            block = emotional_residue.render_residue_block(d, now=t0 + timedelta(minutes=10))
            self.assertTrue(bool(block))
            self.assertIsNone(re.search(r"[0-9%％]|情绪值|伤心值|愤怒值", block))

            emotional_residue.apply_sleep_reset(d, sleep_hours=7.5, now=t0 + timedelta(hours=8))
            after = emotional_residue.current_residues(d, now=t0 + timedelta(hours=8))
            self.assertLess(after.get("hurt", 0.0), 0.15)
            self.assertGreater(after.get("groggy", 0.0), 0.2)

            # 极低强度返回空串（0 token 浪费）
            quiet = emotional_residue.render_residue_block(d, now=t0 + timedelta(hours=20))
            self.assertEqual(quiet, "")


class TestWave3SocialImpression(unittest.TestCase):
    def test_check_blocks_cliche_and_rule_savings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            t0 = datetime(2026, 12, 19, 18, 0, tzinfo=TZ)
            turns = [
                {"at": (t0 - timedelta(minutes=30 - i)).isoformat(), "speaker": "老程" if i % 2 == 0 else "小鱼",
                 "text": f"刚跳去张江写全栈，服务器显存和井字棋今天又聊了第{i}回，嘴硬心软。"}
                for i in range(15)
            ]

            calls = {"n": 0}

            def bad_then_good(messages: list[dict[str, str]]) -> str:
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps({
                        "impression": "这是一个友善的用户，好感度 85/100，双方建立了良好关系。",
                        "open_topics": ["服务器显存"],
                        "style_note": "友好",
                    }, ensure_ascii=False)
                return json.dumps({
                    "impression": "老程刚跳去张江写全栈，嘴硬心软，爱拿井字棋损人。",
                    "open_topics": ["服务器显存", "张江全栈"],
                    "style_note": "可互怼",
                }, ensure_ascii=False)

            rec = social_impression.update_impression(
                d, "wx_laocheng", "老程", turns, ollama_fn=bad_then_good, now=t0
            )
            self.assertEqual(calls["n"], 2)
            self.assertLessEqual(len(rec["impression"]), 90)
            block = social_impression.render_impression_block(d, "wx_laocheng", max_chars=110)
            self.assertTrue(bool(block))
            self.assertLessEqual(len(block), 110)
            savings = social_impression.estimate_token_savings(turns, block)
            self.assertGreater(savings["raw_chars"], savings["compressed_chars"])


if __name__ == "__main__":
    unittest.main()
