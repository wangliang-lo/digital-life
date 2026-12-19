#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_biomimetic_sdk.py — 验证可插拔 3 方法仿生记忆引擎 SDK 原型。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from biomimetic_sdk import (
    BiomimeticMemoryEngine,
    to_mcp_tool_schemas,
    to_openai_messages,
)


class TestBiomimeticSDK(unittest.TestCase):
    def test_before_after_sleep_lifecycle(self) -> None:
        now = datetime(2026, 12, 19, 20, 0, tzinfo=timezone(timedelta(hours=8)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = BiomimeticMemoryEngine(root, config={"max_budget_chars": 450, "attention_shadow": True})

            pre = engine.before_reply(
                "father",
                "爸爸",
                "今天外面又下雨了",
                channel="wechat_private",
                is_owner=True,
                now=now,
            )
            self.assertIn("KV Cache", pre.static_prefix_rules)
            self.assertLessEqual(len(pre.dynamic_tail), 450)
            self.assertEqual(pre.attention_decision["effective"], "llm")

            msgs = to_openai_messages(pre, "今天外面又下雨了", system_persona="你是小鱼。")
            self.assertEqual(msgs[0]["role"], "system")
            self.assertIn(pre.static_prefix_rules, msgs[0]["content"])
            self.assertEqual(msgs[-1]["role"], "user")

            # 防污染：2 字纯外部实体「马甲」必须被拦截！
            post_bad = engine.after_reply(
                "father",
                "爸爸",
                "发你一段论坛帖子看看",
                "马甲",
                outside_text="帖子写着马甲在群里吵架了",
                channel="wechat_private",
                now=now,
            )
            self.assertFalse(post_bad.is_grounded)
            self.assertEqual(post_bad.grounding_reason, "short_entity_outside_only")

            # 正常回复应通过防污染 & 人格体检无告警
            post_good = engine.after_reply(
                "father",
                "爸爸",
                "外面又下雨了",
                "嗯，听着雨还挺助眠的。",
                channel="wechat_private",
                now=now,
            )
            self.assertTrue(post_good.is_grounded)
            self.assertFalse(post_good.lint_result["alert"])

            # AI 味回复应触发告警
            post_ai = engine.after_reply(
                "father",
                "爸爸",
                "你在吗",
                "作为一个AI助手，很乐意为您服务！",
                channel="wechat_private",
                now=now,
            )
            self.assertTrue(post_ai.lint_result["alert"])
            self.assertEqual(post_ai.lint_result["verdict"], "FAIL")

            # 夜间巩固（7 步闭环）
            sleep_res = engine.sleep_consolidate(sleep_hours=7.5, use_ollama=False, now=now)
            self.assertTrue(sleep_res["ok"])
            self.assertIn("7_social_impression_refresh", sleep_res["steps"])

    def test_mcp_tool_schemas(self) -> None:
        schemas = to_mcp_tool_schemas()
        names = {s["name"] for s in schemas}
        self.assertEqual(
            names,
            {"biomimetic_before_reply", "biomimetic_after_reply", "biomimetic_sleep_consolidate", "biomimetic_enqueue_redaction"},
        )
        for s in schemas:
            self.assertIn("inputSchema", s)
            self.assertEqual(s["inputSchema"]["type"], "object")


if __name__ == "__main__":
    unittest.main()
