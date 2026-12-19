# -*- coding: utf-8 -*-
"""Wave 6 回归测试（G9 fact_extractor_offline + G10 biomimetic_health_report）。

全量跑在临时目录/临时 SQLite，绝不触碰生产数据。兼容生产仓 (wechat_bridge) 与公开仓 (chat_bridge)。
"""
from __future__ import annotations

import sqlite3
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

import bitemporal_facts  # noqa: E402
import biomimetic_health_report  # noqa: E402
import fact_extractor_offline  # noqa: E402

TZ = timezone(timedelta(hours=8))


class TestWave6ExtractorAndDashboard(unittest.TestCase):
    def test_extractor_cr_cases_grounding_and_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "traces.db"
            facts_db = root / "bitemporal_facts.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT, message TEXT, reply TEXT, source TEXT)")
            con.executemany(
                "INSERT INTO traces VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (1, "2026-12-01T08:00:00+08:00", "爸爸", "最近冰美式戒了，改喝热大麦茶。", "好嘞", "llm"),
                    (2, "2026-12-10T12:00:00+08:00", "爸爸", "顺手改名叫「墩墩」了。", "行", "llm"),
                ],
            )
            con.commit()
            con.close()

            s1 = fact_extractor_offline.sync_from_traces_readonly(db, root, facts_db)
            self.assertGreaterEqual(s1["inserted"] + s1["superseded"], 1)
            s2 = fact_extractor_offline.sync_from_traces_readonly(db, root, facts_db)
            self.assertEqual(s2["scanned"], 0)

            cur = bitemporal_facts.query_current_facts(facts_db)
            self.assertTrue(any("热大麦茶" in c["value"] or "墩墩" in c["value"] for c in cur))

            # 防外部文章污染
            polluted = fact_extractor_offline.extract_facts_from_text(
                "爸爸",
                "刚看到一篇公众号文章发你看看。",
                at="2026-12-15",
                outside_text="作者自述：我戒了咖啡，改喝手冲黑茶，对花生严重过敏。",
            )
            self.assertEqual(polluted, [])

    def test_health_report_7_dims_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "xiaoyu.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE traces (id INTEGER PRIMARY KEY, created_at TEXT, source TEXT, "
                "prompt_tokens INTEGER, cached_tokens INTEGER, completion_tokens INTEGER, reply TEXT)"
            )
            con.execute(
                "INSERT INTO traces VALUES (1, '2026-12-19T10:00:00+08:00', 'llm', 5000, 3500, 40, '早翻完啦。')"
            )
            con.commit()
            con.close()

            metrics = biomimetic_health_report.collect_experiment_metrics(db, root)
            md = biomimetic_health_report.render_daily_markdown(metrics)
            self.assertIn("成本", md)
            self.assertIn("人格", md)
            out_dir = root / "reports"
            biomimetic_health_report.write_daily_report(db, root, out_dir=out_dir, dry_run=True)
            self.assertFalse(out_dir.exists())


if __name__ == "__main__":
    unittest.main()
