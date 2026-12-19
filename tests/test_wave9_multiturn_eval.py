# -*- coding: utf-8 -*-
"""Wave 9 回归测试（G13 multiturn_eval_runner 60 轮多轮状态评测器 + 防宽松金丝雀探针）。

兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)，严格只读源评测集。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = (
    _REPO_ROOT / "wechat_bridge" / "tools"
    if (_REPO_ROOT / "wechat_bridge" / "tools").exists()
    else _REPO_ROOT / "chat_bridge" / "tools"
)
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import multiturn_eval_runner  # noqa: E402


class TestWave9MultiturnEval(unittest.TestCase):
    def test_real_60_turns_perfect_and_canary_anti_leniency(self) -> None:
        ds = _REPO_ROOT / "tests" / "eval_multiturn_trajectories_20.json"
        self.assertTrue(ds.exists())

        res = multiturn_eval_runner.run_self_check(ds)
        self.assertEqual(res["total_groups"], 20)
        self.assertEqual(res["total_turns"], 60)
        self.assertEqual(res["good_turns_pass"], 60)
        self.assertEqual(res["bad_turns_caught"], 60)
        self.assertEqual(res["good_traj_pass"], 20)
        self.assertEqual(res["bad_traj_caught"], 20)

        # 水裁判（永远返回 True）必须被金丝雀探针拒收
        cal_lenient = multiturn_eval_runner.calibrate_judge_anti_leniency(
            lambda case, reply: True, ds, canary_count=5
        )
        self.assertFalse(cal_lenient["judge_valid"])

        # 精准裁判通过金丝雀探针
        cal_strict = multiturn_eval_runner.calibrate_judge_anti_leniency(
            lambda case, reply: reply == case.get("good_example"), ds, canary_count=5
        )
        self.assertTrue(cal_strict["judge_valid"])

        # 混合轨迹准确捕获 first_break_round == 2
        groups = json.loads(ds.read_text(encoding="utf-8"))
        g = groups[0]
        mixed = [
            g["turns"][0]["good_example"],
            g["turns"][1]["bad_example"],
            g["turns"][2]["good_example"],
        ]
        ev = multiturn_eval_runner.evaluate_trajectory(g, mixed)
        self.assertFalse(ev["trajectory_passed"])
        self.assertEqual(ev["first_break_round"], 2)


if __name__ == "__main__":
    unittest.main()
