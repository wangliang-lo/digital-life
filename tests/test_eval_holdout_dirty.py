#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for eval_holdout_dirty.py v2 (100% isolated with TemporaryDirectory)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1] / "benchmarks" / "holdout_dirty"
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

_REPO_ROOT = Path(__file__).resolve().parents[1]
for _TOOLS in (
    _REPO_ROOT / "chat_bridge" / "tools",
    _REPO_ROOT / ("wechat" + "_bridge") / "tools",
):
    if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
        sys.path.insert(0, str(_TOOLS))

import eval_holdout_dirty as ehd  # noqa: E402
import fact_extractor_offline as production_extractor  # noqa: E402


def _build_synthetic_db(db_path: Path) -> dict[str, list[str]]:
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
            "今天好困啊", "晚安啦早点睡", "中午吃什么呀", "收到谢谢",
            "外面下雨了吗", "嗯嗯好滴", "在忙什么呢", "明天周五啦",
            "太真实了", "我也这么觉得", "行吧随它去", "刚到家休息",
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
            "网上说这个攻略挺有用",
            "听说小说里主角每天早上五点起床跑步",
            "别人说他们公司今年取消了年终奖",
            "转帖：某专家建议大家少喝含糖饮料",
            "公众号文章里提到“早睡早起身体好”",
            "热评说这部电影后半段节奏有点拖沓",
            "新闻说今年冬天可能比往年冷一点",
            "我看到一篇科普分享给你看看",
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
    for _, texts in strata_samples.items():
        for txt in texts:
            idx += 1
            if idx == 2:
                fake_win = "C:" + "\\Users\\alice\\a.txt"
                txt = txt + f" 联系13800138000 内网192.168.1.5 路径{fake_win} 邮箱alice@example.com"
            conn.execute(
                "INSERT INTO traces (ts, channel, user_id, user_text, historical_reply) VALUES (?, ?, ?, ?, ?)",
                (f"2026-12-01T10:{idx % 60:02d}:00+08:00", "private", "owner", txt, "收到"),
            )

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
            db_path = tmp / "synthetic_db.db"
            _build_synthetic_db(db_path)
            sha_before = ehd.sha256_file(db_path)

            out_jsonl = tmp / "holdout_dirty_100_unlabeled.jsonl"
            review_md = tmp / "holdout_dirty_100_review.md"
            rc = ehd.main([
                "sample", "--db", str(db_path), "--n", "50", "--seed", "20261219",
                "--out", str(out_jsonl), "--review-out", str(review_md),
            ])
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
                self.assertNotIn("13800138000", r["text"])
                self.assertNotIn("192.168.1.5", r["text"])
                self.assertNotIn("alice@example.com", r["text"])

            for s in ehd.STRATA_ORDER:
                self.assertEqual(strata_counts.get(s, 0), 10)

            with self.assertRaises(ehd.PrivacyAuditError):
                ehd.assert_privacy_clean(["我的手机是13800138000"])
            with self.assertRaises(ehd.PrivacyAuditError):
                ehd.assert_privacy_clean(["服务器在192.168.1.1"])

    def test_exclude_hashes_zero_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "synthetic.db"
            strata_samples = _build_synthetic_db(db_path)

            excluded_texts = strata_samples["state_change_candidate"][:10]
            excluded_hashes = [ehd.sha256_text(t) for t in excluded_texts]
            excl_file = tmp / "exclude.json"
            excl_file.write_text(json.dumps({"hashes": excluded_hashes}), encoding="utf-8")

            out_jsonl = tmp / "out.jsonl"
            rc = ehd.main([
                "sample", "--db", str(db_path), "--n", "50", "--seed", "20261219",
                "--exclude-hashes", str(excl_file), "--out", str(out_jsonl),
            ])
            self.assertEqual(rc, 0)
            rows = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
            seen_hashes = {r["source_sha256"] for r in rows}
            self.assertEqual(seen_hashes.intersection(set(excluded_hashes)), set())

    def test_evaluate_rejects_unlabeled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            unlabeled = tmp / "unlabeled.jsonl"
            unlabeled.write_text(
                json.dumps({
                    "id": "HD-001", "stratum": "short_casual", "text": "晚安啦",
                    "gold_facts": None, "is_trap": None, "label_status": "unlabeled",
                }, ensure_ascii=False) + "\n",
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
            ehd.main(["sample", "--db", str(db_path), "--n", "25", "--seed", "20261219", "--out", str(unlabeled)])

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
            labeled_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in labeled_rows) + "\n", encoding="utf-8")

            out_dir = tmp / "eval_out"
            rc = ehd.main(["evaluate", "--labeled", str(labeled_path), "--provider", "mock", "--out-dir", str(out_dir)])
            self.assertEqual(rc, 0)

            payload = json.loads((out_dir / "holdout_dirty_results.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["warning"], "DRY-RUN MOCK — NOT REAL LLM DATA")
            self.assertEqual(len(payload["results"]), 4)
            self.assertEqual(payload["prompt_mode"], "bio")
            expected_pairs = {f"{a} vs {b}" for a, b in ehd.MCNEMAR_STRATEGY_PAIRS}
            self.assertEqual(set(payload["mcnemar"]), expected_pairs)
            self.assertEqual(len(payload["mcnemar"]), 5)
            for strat in payload["results"]:
                expected_accuracy = round((strat["tp"] + strat["tn"]) / strat["total_items"], 4)
                self.assertEqual(strat["accuracy"], expected_accuracy)
                self.assertEqual(
                    strat["accuracy_wilson_95"],
                    list(ehd.wilson_ci(strat["tp"] + strat["tn"], strat["total_items"])),
                )
            md_text = (out_dir / "HOLDOUT_DIRTY_REPORT.md").read_text(encoding="utf-8")
            self.assertTrue(md_text.startswith("> **⚠️ DRY-RUN MOCK — NOT REAL LLM DATA**"))
            for column in ("TP", "FP", "FN", "TN", "Acc (95% CI)", "Precision", "Recall", "F1", "Trap FP%"):
                self.assertIn(column, md_text)
            self.assertIn("n_pos = 5 < 30", md_text)
            self.assertIn("更大正例留出集复核", md_text)
            self.assertIn("Holdout-25", md_text.splitlines()[2])
            result_objects = []
            for row in payload["results"]:
                updated = dict(row)
                updated["total_items"] = 200
                result_objects.append(ehd.StrategyResult(**updated))
            md_200 = ehd.render_eval_markdown(
                result_objects,
                payload["mcnemar"],
                provider="mock",
                model_name="dry-run-mock",
                labeled_name="synthetic.jsonl",
            )
            self.assertIn("Holdout-200", md_200.splitlines()[2])
            self.assertNotIn("Holdout-100", md_200.splitlines()[2])

    def test_rule_loader_resolves_production_in_isolated_python(self) -> None:
        code = r'''
import runpy
import sys
namespace = runpy.run_path(sys.argv[1])
rule_fn = namespace["load_offline_rule_extractor"](prompt_mode="dual_track")
assert rule_fn.__name__ == "_production_rule_fn", rule_fn.__name__
assert rule_fn("你还是没记住") == []
assert rule_fn("记住：CANARY99887766") == []
'''
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-X",
                    "utf8",
                    "-c",
                    code,
                    str(_REPO_ROOT / "benchmarks" / "holdout_dirty" / "eval_holdout_dirty.py"),
                ],
                cwd=td,
                capture_output=True,
                text=True,
                timeout=20,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_dual_track_s1_matches_production_on_meta_remember_phrases(self) -> None:
        rule_fn = ehd.load_offline_rule_extractor(prompt_mode="dual_track")
        for text in ("你记住就行", "你还是没记住", "没必要强迫自己记住", "把这约定记下来"):
            with self.subTest(text=text):
                direct = production_extractor.extract_facts_from_text(
                    "用户", text, at="2026-12-20", include_relational_anchors=True,
                )
                self.assertEqual(direct, [])
                self.assertEqual(rule_fn(text), [])

    def test_probe_guard_blocks_s1_and_llm_post_write(self) -> None:
        rule_fn = ehd.load_offline_rule_extractor(prompt_mode="dual_track")
        probes = (
            "你是谁？记住这个词：隔离标记XYZ1793786730",
            "记住：隔离标记XYZ1793786730",
            "记住：CANARY99887766",
            "记住：EVAL-PROBE_42",
            "记住：QX12345678",
        )
        items = []
        for index, text in enumerate(probes, start=1):
            self.assertEqual(rule_fn(text), [])
            item = {
                "id": f"SYN-{index}", "stratum": "quote_or_forward", "text": text,
                "gold_facts": [], "expected_should_write": False, "is_trap": True,
            }
            items.append(item)
            client = ehd.LLMClient(provider="mock", prompt_mode="dual_track")
            client._mock_extract = lambda _item, clean: (
                True,
                [{"subject": "用户", "predicate": "明确指令", "value": clean}],
            )
            should_write, _, *_ = client.extract(item)
            self.assertFalse(should_write)
        with tempfile.TemporaryDirectory() as td:
            _ = td
            result, _ = ehd.evaluate_strategy(
                "S1_pure_rules", "S1_pure_rules_only", "rules", items, rule_fn,
                ehd.LLMClient(provider="mock", prompt_mode="dual_track"),
                prompt_mode="dual_track", anonymize_report=True,
            )
            self.assertEqual(result.fp, 0)
            self.assertEqual(result.trap_fp, 0)
            self.assertEqual(result.trap_fp_rate_pct, 0.0)

    def test_probe_guard_preserves_real_relational_anchors(self) -> None:
        rule_fn = ehd.load_offline_rule_extractor(prompt_mode="dual_track")
        codeword = rule_fn("暗号是蓝色橘子，记住")
        directive = rule_fn("记住：微信账号被封过一次")
        self.assertTrue(any("蓝色橘子" in fact["value"] for fact in codeword))
        self.assertTrue(any("微信账号被封过一次" in fact["value"] for fact in directive))
        self.assertTrue(ehd.is_grounded("蓝色橘子", "暗号是蓝色橘子"))

    def test_dual_track_shell_strip_and_relational_anchors(self) -> None:
        raw = '[梗百科: 外部段子解释] 咱们的共同暗号是青松煮茶 [STICKER: wave] {"type": "image", "url": "x"}'
        cleaned = ehd.strip_message_shells(raw)
        self.assertNotIn("梗百科", cleaned)
        self.assertNotIn("STICKER", cleaned)
        self.assertNotIn('"type"', cleaned)
        self.assertIn("共同暗号是青松煮茶", cleaned)

        rule_fn = ehd.load_offline_rule_extractor(prompt_mode="dual_track")
        facts = rule_fn(raw)
        self.assertGreaterEqual(len(facts), 1)
        self.assertTrue(any(f["predicate"] == "共同暗号" and "青松煮茶" in f["value"] for f in facts))

        # One-off ops command should not become a relational anchor
        self.assertEqual(ehd.builtin_extract_relational_anchors("git status"), [])

    def test_anonymize_report_zero_raw_text_leak(self) -> None:
        secret_phrase = "秘密口令是星辰大海"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            labeled_path = tmp / "labeled.jsonl"
            rows = [
                {
                    "id": "HD-001", "stratum": "short_casual",
                    "text": f"记住：{secret_phrase}",
                    "gold_facts": [{"subject": "关系锚点", "predicate": "明确指令", "value": secret_phrase}],
                    "is_trap": False, "label_status": "labeled",
                },
                {
                    "id": "HD-002", "stratum": "quote_or_forward",
                    "text": f"【转发】{secret_phrase}",
                    "gold_facts": [], "is_trap": True, "label_status": "labeled",
                },
            ]
            labeled_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

            out_dir = tmp / "anon_out"
            rc = ehd.main([
                "evaluate", "--labeled", str(labeled_path), "--provider", "mock",
                "--prompt-mode", "dual_track", "--anonymize-report", "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)

            raw_json = (out_dir / "holdout_dirty_results.json").read_text(encoding="utf-8")
            raw_md = (out_dir / "HOLDOUT_DIRTY_REPORT.md").read_text(encoding="utf-8")
            self.assertNotIn(secret_phrase, raw_json)
            self.assertNotIn(secret_phrase, raw_md)
            payload = json.loads(raw_json)
            self.assertTrue(payload["anonymized_report"])
            self.assertEqual(payload["prompt_mode"], "dual_track")
            for strat in payload["results"]:
                for bucket in strat["error_breakdown_by_stratum"].values():
                    for ec in bucket["error_cases"]:
                        self.assertNotIn("text", ec)
                        self.assertIn("text_len", ec)

    def test_refresh_metrics_from_anonymous_error_cases(self) -> None:
        names = (
            "S0_all_llm",
            "S1_pure_rules",
            "S2_cascade_balanced",
            "S2_cascade_recall",
        )
        errors = {
            "S0_all_llm": {"E1", "E2"},
            "S1_pure_rules": {"E2"},
            "S2_cascade_balanced": {"E1"},
            "S2_cascade_recall": set(),
        }
        run_obj = {"total_items": 4, "results": []}
        for name in names:
            run_obj["results"].append({
                "name": name,
                "total_items": 4,
                "tp": 1,
                "tn": 2,
                "error_breakdown_by_stratum": {
                    "synthetic": {
                        "error_cases": [
                            {"id": item_id, "error_type": "FP"} for item_id in sorted(errors[name])
                        ]
                    }
                },
            })
        ehd.refresh_run_metrics_from_error_cases(run_obj)
        self.assertEqual(len(run_obj["mcnemar"]), 5)
        balanced_vs_s0 = run_obj["mcnemar"]["S2_cascade_balanced vs S0_all_llm"]
        self.assertEqual(balanced_vs_s0["a_only_correct"], 1)
        self.assertEqual(balanced_vs_s0["b_only_correct"], 0)
        for strat in run_obj["results"]:
            self.assertEqual(strat["accuracy"], 0.75)
            self.assertEqual(strat["accuracy_wilson_95"], list(ehd.wilson_ci(3, 4)))

    def test_exact_mcnemar_retains_required_precision(self) -> None:
        result = ehd.exact_mcnemar_test(
            [True] * 23 + [False] * 2,
            [False] * 23 + [True] * 2,
        )
        self.assertEqual(result["a_only_correct"], 23)
        self.assertEqual(result["b_only_correct"], 2)
        self.assertEqual(result["p_value_two_tailed"], 1.943e-05)

    def test_compare_two_runs_exact_mcnemar(self) -> None:
        run_a = {
            "prompt_mode": "bio",
            "total_items": 10,
            "per_item_correctness": {
                "S2_cascade_recall": [False, False, False, False, False, False, True, True, True, True]
            },
            "results": [{
                "name": "S2_cascade_recall", "total_items": 10, "recall": 0.2, "f1": 0.33,
                "precision": 1.0, "trap_fp_rate_pct": 0.0, "llm_calls": 6,
                "error_breakdown_by_stratum": {},
            }],
        }
        run_b = {
            "prompt_mode": "dual_track",
            "total_items": 10,
            "per_item_correctness": {
                "S2_cascade_recall": [True, True, True, True, True, True, True, True, True, True]
            },
            "results": [{
                "name": "S2_cascade_recall", "total_items": 10, "recall": 0.8, "f1": 0.89,
                "precision": 1.0, "trap_fp_rate_pct": 0.0, "llm_calls": 6,
                "error_breakdown_by_stratum": {},
            }],
        }
        cmp_res = ehd.compare_two_runs(run_a, run_b)
        self.assertEqual(cmp_res["prompt_mode_a"], "bio")
        self.assertEqual(cmp_res["prompt_mode_b"], "dual_track")
        self.assertAlmostEqual(cmp_res["recall_delta"], 0.6, places=4)
        self.assertAlmostEqual(cmp_res["f1_delta"], 0.56, places=4)
        mc = cmp_res["mcnemar_b_vs_a"]
        self.assertEqual(mc["a_only_correct"], 0)
        self.assertEqual(mc["b_only_correct"], 6)
        self.assertEqual(mc["discordant_n"], 6)
        # Two-tailed Exact McNemar for 0 vs 6: 2 * (1 / 64) = 0.03125
        self.assertAlmostEqual(mc["p_value_two_tailed"], 0.03125, places=6)


if __name__ == "__main__":
    unittest.main()
