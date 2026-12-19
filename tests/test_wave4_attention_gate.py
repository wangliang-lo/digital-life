# -*- coding: utf-8 -*-
"""Wave 4 回归测试（G6 attention_gate + LifeEventLog + 6h phrase_cooldown）。

全量跑在临时目录，绝不触碰生产数据。兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)。
"""
from __future__ import annotations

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

import attention_gate  # noqa: E402

TZ = timezone(timedelta(hours=8))


class TestWave4AttentionGate(unittest.TestCase):
    def test_gate_shadow_and_life_events_and_phrase_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            t0 = datetime(2026, 12, 19, 14, 0, tzinfo=TZ)

            res_shadow = attention_gate.evaluate_attention_gate(
                "哈哈哈哈", channel="wechat_group", mentioned=False, shadow=True
            )
            self.assertEqual(res_shadow["decision"], "skip")
            self.assertEqual(res_shadow["effective"], "llm")

            res_live = attention_gate.evaluate_attention_gate(
                "在吗", channel="wechat_private", hour=2, sleepy=True, shadow=False
            )
            self.assertEqual(res_live["decision"], "skip")
            self.assertEqual(res_live["effective"], "skip")

            res_focus = attention_gate.evaluate_attention_gate(
                "哦", channel="wechat_private", focus_mode="focus", focus_minutes=3.0, shadow=False
            )
            self.assertEqual(res_focus["decision"], "minimal")

            log = attention_gate.LifeEventLog(d / "life_events.db")
            seq = log.append("skip", "wechat_group", "wx_wang", {"decision": "skip", "reason": "group_unmentioned_low_info", "shadow": True}, ts=t0)
            self.assertGreater(seq, 0)
            self.assertEqual(log.count_recent_skips(hours=24, now=t0), 1)
            rep = log.export_shadow_report(hours=72, now=t0)
            self.assertGreaterEqual(rep.get("total_evaluated", 0), 1)

            hit = attention_gate.record_spoken_phrases(d, "院子是空的，土还是新的。", now=t0)
            self.assertTrue(len(hit) >= 1)
            self.assertEqual(attention_gate.phrase_gate(d, "土还是新的", now=t0 + timedelta(hours=2)), "suppress")
            attention_gate.record_spoken_phrases(d, "土还是新的", now=t0 + timedelta(hours=7))
            self.assertEqual(
                attention_gate.phrase_gate(d, "土还是新的", now=t0 + timedelta(hours=14)),
                "inject_with_hint",
            )
            pruned = attention_gate.nightly_forget(d, keep_days=7, now=t0 + timedelta(days=10))
            self.assertGreaterEqual(pruned, 1)


if __name__ == "__main__":
    unittest.main()
