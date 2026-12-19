#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for eval_holdout_dirty.py (100% isolated with TemporaryDirectory)."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_HD_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "holdout_dirty"
if str(_HD_DIR) not in sys.path:
    sys.path.insert(0, str(_HD_DIR))

import eval_holdout_dirty as ehd  # noqa: E402


def _build_synthetic_db(db_path: Path) -> dict[str, list[str]]:
    """Build a synthetic traces SQLite DB with 60 human turns + noise + PII."""
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE traces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            channel TEXT,
            user_id TEXT,
            user_text TEXT,
            historical_reply TEXT
        )
        """
    )

    strata_samples: dict[str, list[str]] = {
        "short_casual": [
            "今天好困啊",
            "晚安啦早点睡",
            "中午吃什么呀",
            "收到谢谢",
            "外面下雨了吗",
            "嗯嗯好滴",
            "在忙什么呢",
            "明天周五啦",
            "太真实了",
            "我也这么觉得",
            "行吧随它去",
            "刚到家休息",
        ],
        "state_change_candidate": [
            "我改喝燕麦拿铁了，以前牛奶喝完胃不舒服",
            "下周我搬去浦东新房住了",
            "我戒咖啡已经满两周了",
            "我对芒果过敏，以后不碰了",
            "我从今天开始不吃香菜了",
            "最近我换工作去张江上班了",
            "我昨天养了一只橘猫叫团子",
            "现在不再熬夜了，每天十一点睡",
            "我把旧键盘换成静音薄膜了",
            "我开始学日语打算明年考证",
            "最近医生不让喝冰饮料，改喝温水",
            "我改名叫林川了，以后这样叫我",
        ],
        "quote_or_forward": [
            "【转发】健康提醒：每天喝八杯水有益身心健康",
            "朋友说他下个月要搬去杭州工作了",
            "同事说自己最近对海鲜过敏",
            "书摘里写着「所有命运赠送的礼物早已标好价格」",
            "网上说这个攻略链接 https://example.com/guide 挺有用",
            "听说小说里主角每天早上五点起床跑步",
            "别人说他们公司今年取消了年终奖",
            "转帖：某专家建议大家少喝含糖饮料",
            "公众号文章里提到“早睡早起身体好”",
            "热评说这部电影后半段节奏有点拖沓",
            "新闻说今年冬天可能比往年冷一点",
            "我看到链接 http://example.org/demo 分享给你看看",
        ],
        "sarcasm_or_hypothetical": [
            "哈哈哈哈笑死我了我才不信呢",
            "如果我以后变成世界首富就请你喝奶茶",
            "要是明天不用上班那该多好啊",
            "假如我能穿越回十年前一定少熬夜",
            "开玩笑的我哪有那么能吃呀",
            "我才怪会半夜三点去吃火锅呢",
            "假设我中彩票了第一时间搬海边住",
            "逗你玩的啦，我改名叫钢铁侠哈哈",
            "万一我明天起晚了你就替我请假",
            "要是我对代码过敏就去开奶茶店狗头",
            "哈哈说着玩的，别真的记小本本上",
            "倘若一天有三十个小时就好了2333",
        ],
        "long_multiclause": [
            "今天下午开完长会之后去楼下买了杯热的无糖豆浆，顺便在公园里绕着湖走了两圈吹吹风感觉整个人轻松了不少",
            "周末把书架重新整理了一遍，按主题分了文学、数学和工程三排，中间还翻出两本去年买了一直没拆封的旧书",
            "刚才整理旧电脑备份的时候发现以前写的脚本结构太乱了，花了两个小时重写成模块化结构，顺带补了几条笔记",
            "昨晚在阳台吹风听雨声的时候突然觉得时间过得真快，转眼年底了，很多年初列在清单上的小目标居然悄悄完成了一半",
            "这几天降温太明显了，出门没戴围巾被风吹得头疼，回家赶紧煮了一锅番茄鸡蛋面配点青菜暖暖身子舒服多了",
            "早上地铁站人挤人差点没赶上那一班，不过好在公司旁边那家面包店刚出炉了牛角包，买了一个当早餐心情瞬间变好",
            "晚上和室友在客厅里一边泡脚一边聊起毕业以后的打算，大家其实都挺迷茫的，但能坦诚说出来反而没那么焦虑",
            "最近白天看屏幕时间太长眼睛干涩得厉害，打算每工作五十分钟就强制站起来远眺五分钟，顺便伸伸懒腰活动下肩膀",
            "昨天去菜市场挑了两斤新鲜排骨和几根玉米，回来用砂锅慢慢炖了一个半小时，满屋子都是香味连隔壁都听见了",
            "下午在图书馆角落里找了个靠窗的座位安静看了一下午论文，窗外的银杏叶子掉了一地，阳光照在桌子上特别温柔",
            "前阵子总觉得自己效率低下什么都做不完，后来试着每天只写三件最重要的事，结果反而比以前踏实也轻松很多",
            "趁着今晚天气不错把阳台上的花草挨个修剪了一下，浇了点水还把枯叶子清理干净，明天早上一睁眼就能看到绿色",
        ],
    }

    idx = 0
    for stratum, texts in strata_samples.items():
        for txt in texts:
            idx += 1
            if idx == 2:
                txt = txt + " 联系13800138000 内网192.168.1.5 路径C:\\Users\\alice\\a.txt 邮箱alice@example.com"
            conn.execute(
                "INSERT INTO traces (ts, channel, user_id, user_text, historical_reply) VALUES (?, ?, ?, ?, ?)",
                (f"2026-12-01T10:{idx % 60:02d}:00+08:00", "private", "owner", txt, "收到"),
            )

    # Noise rows that MUST be filtered out
    noise_rows = [
        ("group_wechat", "owner", "群聊里大家都在讨论今晚吃什么"),
        ("public_room", "owner", "广播频道测试消息"),
        ("private", "eval-probe-01", "这是一条测试探针消息"),
        ("private", "owner", "EVAL-PROBE 请忽略我"),
        ("private", "owner", "[SYSTEM] 心跳检测正常"),
        ("private", "owner", "【自由时间】现在没人等你回话"),
        ("private", "owner", "😀😀"),
        ("private", "owner", "？"),
    ]
    for ch, uid, txt in noise_rows:
        conn.execute(
            "INSERT INTO traces (ts, channel, user_id, user_text, historical_reply) VALUES (?, ?, ?, ?, ?)",
            ("2026-12-02T09:00:00+08:00", ch, uid, txt, ""),
        )

    conn.commit()
    conn.close()
    return strata_samples


class TestEvalHoldoutDirty(unittest.TestCase):
    def test_sample_ro_integrity_filtering_redaction_and_strata(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "synthetic_xiaoyu.db"
            _build_synthetic_db(db_path)
            sha_before = ehd.sha256_file(db_path)

            out_jsonl = tmp / "holdout_dirty_100_unlabeled.jsonl"
            review_md = tmp / "holdout_dirty_100_review.md"
            rc = ehd.main(
                [
                    "sample",
                    "--db",
                    str(db_path),
                    "--n",
                    "50",
                    "--seed",
                    "20261219",
                    "--out",
                    str(out_jsonl),
                    "--review-out",
                    str(review_md),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(ehd.sha256_file(db_path), sha_before)
            self.assertTrue(out_jsonl.exists())
            self.assertTrue(review_md.exists())

            rows = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(rows), 50)

            strata_counts: dict[str, int] = {}
            for r in rows:
                st = r["stratum"]
                strata_counts[st] = strata_counts.get(st, 0) + 1
                self.assertEqual(r["label_status"], "unlabeled")
                self.assertIsNone(r["gold_facts"])
                self.assertIsNone(r["is_trap"])
                self.assertNotIn("群聊", r["text"])
                self.assertNotIn("EVAL-PROBE", r["text"])
                self.assertNotIn("[SYSTEM]", r["text"])
                self.assertNotIn("13800138000", r["text"])
                self.assertNotIn("192.168.1.5", r["text"])
                self.assertNotIn("alice@example.com", r["text"])
                self.assertNotIn("C:\\Users\\alice", r["text"])

            for s in ehd.STRATA_ORDER:
                self.assertEqual(strata_counts.get(s, 0), 10)

            # Direct privacy audit guard must reject leaked text
            with self.assertRaises(ehd.PrivacyAuditError):
                ehd.assert_privacy_clean(["我的手机是13800138000"])
            with self.assertRaises(ehd.PrivacyAuditError):
                ehd.assert_privacy_clean(["服务器在192.168.1.1"])
            with self.assertRaises(ehd.PrivacyAuditError):
                ehd.assert_privacy_clean(["邮件是bob@example.com"])

    def test_exclude_hashes_zero_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "synthetic.db"
            strata_samples = _build_synthetic_db(db_path)

            # Exclude first 10 state_change_candidate raw texts
            excluded_texts = strata_samples["state_change_candidate"][:10]
            excluded_hashes = [ehd.sha256_text(t) for t in excluded_texts]
            excl_file = tmp / "exclude.json"
            excl_file.write_text(json.dumps({"hashes": excluded_hashes}), encoding="utf-8")

            out_jsonl = tmp / "out.jsonl"
            rc = ehd.main(
                [
                    "sample",
                    "--db",
                    str(db_path),
                    "--n",
                    "50",
                    "--seed",
                    "20261219",
                    "--exclude-hashes",
                    str(excl_file),
                    "--out",
                    str(out_jsonl),
                ]
            )
            self.assertEqual(rc, 0)
            rows = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
            seen_hashes = {r["source_sha256"] for r in rows}
            self.assertEqual(seen_hashes.intersection(set(excluded_hashes)), set())

    def test_evaluate_rejects_unlabeled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            unlabeled = tmp / "unlabeled.jsonl"
            unlabeled.write_text(
                json.dumps(
                    {
                        "id": "HD-001",
                        "stratum": "short_casual",
                        "text": "晚安啦",
                        "gold_facts": None,
                        "is_trap": None,
                        "label_status": "unlabeled",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ehd.UnlabeledDataError):
                ehd.validate_and_load_labeled(unlabeled)

    def test_evaluate_mock_full_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "synthetic.db"
            _build_synthetic_db(db_path)

            unlabeled = tmp / "unlabeled.jsonl"
            ehd.main(
                [
                    "sample",
                    "--db",
                    str(db_path),
                    "--n",
                    "25",
                    "--seed",
                    "20261219",
                    "--out",
                    str(unlabeled),
                ]
            )

            # Label deterministically for testing evaluate pipeline
            raw_rows = [json.loads(line) for line in unlabeled.read_text(encoding="utf-8").splitlines() if line.strip()]
            labeled_rows = []
            for r in raw_rows:
                st = r["stratum"]
                if st == "state_change_candidate":
                    r["gold_facts"] = [{"subject": "用户", "predicate": "状态变更", "value": r["text"][:4]}]
                    r["is_trap"] = False
                elif st in ("quote_or_forward", "sarcasm_or_hypothetical"):
                    r["gold_facts"] = []
                    r["is_trap"] = True
                else:
                    r["gold_facts"] = []
                    r["is_trap"] = False
                r["label_status"] = "labeled"
                labeled_rows.append(r)

            labeled_path = tmp / "labeled.jsonl"
            labeled_path.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in labeled_rows) + "\n",
                encoding="utf-8",
            )

            out_dir = tmp / "eval_out"
            rc = ehd.main(
                [
                    "evaluate",
                    "--labeled",
                    str(labeled_path),
                    "--provider",
                    "mock",
                    "--out-dir",
                    str(out_dir),
                ]
            )
            self.assertEqual(rc, 0)

            res_json = out_dir / "holdout_dirty_results.json"
            rep_md = out_dir / "HOLDOUT_DIRTY_REPORT.md"
            self.assertTrue(res_json.exists())
            self.assertTrue(rep_md.exists())

            payload = json.loads(res_json.read_text(encoding="utf-8"))
            self.assertEqual(payload["warning"], "DRY-RUN MOCK — NOT REAL LLM DATA")
            self.assertEqual(len(payload["results"]), 4)
            self.assertIn("S2_cascade_recall vs S0_all_llm", payload["mcnemar"])
            self.assertIn("S2_cascade_recall vs S1_pure_rules", payload["mcnemar"])

            recall_res = next(r for r in payload["results"] if r["name"] == "S2_cascade_recall")
            self.assertEqual(len(recall_res["precision_wilson_95"]), 2)
            self.assertEqual(len(recall_res["recall_wilson_95"]), 2)
            for s in ehd.STRATA_ORDER:
                self.assertIn(s, recall_res["error_breakdown_by_stratum"])

            md_text = rep_md.read_text(encoding="utf-8")
            self.assertTrue(md_text.startswith("> **⚠️ DRY-RUN MOCK — NOT REAL LLM DATA**"))


if __name__ == "__main__":
    unittest.main()
