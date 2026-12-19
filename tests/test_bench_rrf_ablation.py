#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bench_rrf_ablation.py 离线单元测试（纯标准库，无需 Ollama）。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'benchmarks' / 'openfish_v2', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import bench_rrf_ablation as mod  # noqa: E402


def _make_synthetic_dataset(n: int = 12) -> dict:
    """构造 12 条含书名号/数字/口语对话的合成脱敏记忆，用于离线闭环单测。"""
    base_texts = [
        ("101", "陆青川说：昨天看了《我与地坛》，庙里那棵老树让人想了很久", "他提到的那本散文集里有什么景物？"),
        ("102", "顾安远说：周末下雨天想吃楼下的热汤面，补觉到中午12点", "下雨休息日他馋啥吃的？"),
        ("103", "许禾宁说：刚放学到家就摸鱼，数学作业还剩3道题没写完", "下课回家偷懒功课还没收尾吗？"),
        ("104", "阿明说：今天贴吧刷到帖子，讨论《人间草木》里讲的美食", "网上那个帖子聊哪部书的吃食？"),
        ("105", "小远说：灯我给你留着，画还差2笔，画完就早点睡觉晚安", "作画快收笔准备歇息了吧？"),
        ("106", "老明说：井字棋对面让小玩具来下，先手后手无所谓", "跟玩偶对弈棋盘游戏是谁先走？"),
        ("107", "陆青川说：我这里没下雪，前几天2026年1月下过一场小雪", "上次飘雪是什么时候？"),
        ("108", "顾安远说：今天上午刚吃橘子，酸甜度刚好买了5斤", "早晨进食哪种柑橘类水果？"),
        ("109", "许禾宁说：火锅店倒闭了，下次约好再找一家新店吃饭", "常去的那家涮锅铺子关门了吗？"),
        ("110", "阿言说：能接住你情绪的人才是真朋友，不用天天聊天24小时", "你觉得挚友最重要的特质是什么？"),
        ("111", "小远说：你喜欢我叫你什么呢，鱼鱼还是小猫都可以", "平时你更偏好哪一种昵称称呼？"),
        ("112", "陆青川说：手机里存着以前拍的蓝色气球照片，晚上发给你看", "相册里保存的旧影像能瞧瞧么？"),
    ]
    items = []
    for idx, (tid, txt, q) in enumerate(base_texts[:n], 1):
        ov = mod.jaccard(mod.gram_set(txt), mod.gram_set(q))
        items.append({
            "sample_no": idx,
            "target_id": int(tid),
            "target_text": txt,
            "query": q,
            "jaccard_overlap": round(ov, 6),
            "target_chars": len(txt),
            "query_chars": len(q),
            "target_status": "detail",
            "target_kind": "chat",
        })
    return {
        "schema_version": "openfish-low-overlap-v1-synthetic",
        "count": len(items),
        "items": items,
    }


def _make_deterministic_embedder(items: list[dict], dim: int = 16):
    """为每条 target 和它的 query 分配高相似确定性正交基向量，便于精准验证 5 臂行为。"""
    id_by_text: dict[str, int] = {}
    for idx, e in enumerate(items):
        id_by_text[e["target_text"]] = idx
        id_by_text[e["query"]] = idx

    def _embed(texts):
        vecs = []
        for t in texts:
            v = [0.0] * dim
            if t in id_by_text:
                slot = id_by_text[t] % dim
                v[slot] = 1.0
                # 加入微弱固定偏移保证高重叠子串也有余弦方向
                v[(slot + 1) % dim] = 0.05
            else:
                # 对于构造出来的 high_overlap 查询，匹配包含它的 target_text
                matched = None
                for e in items:
                    if t[:6] and t[:6] in e["target_text"]:
                        matched = id_by_text[e["target_text"]]
                        break
                if matched is not None:
                    slot = matched % dim
                    v[slot] = 0.98
                    v[(slot + 1) % dim] = 0.08
                else:
                    v = mod.offline_sim_embed_one(t, dim=dim, seed=42)
            vecs.append(mod._normalize_vec(v))
        return vecs

    return _embed


class TestRrfAblation(unittest.TestCase):
    def test_mcnemar_exact(self):
        # b=4, c=0 -> 2 * (1 / 2^4) = 0.125
        res1 = mod.mcnemar_exact([False, False, False, False, True], [True, True, True, True, True])
        self.assertEqual(res1["b_ref_wrong_test_right"], 4)
        self.assertEqual(res1["c_ref_right_test_wrong"], 0)
        self.assertAlmostEqual(res1["p_value_two_sided_exact"], 0.125, places=6)

        # b=0, c=0 -> p=1.0
        res2 = mod.mcnemar_exact([True, False], [True, False])
        self.assertEqual(res2["discordant"], 0)
        self.assertEqual(res2["p_value_two_sided_exact"], 1.0)

        # b=2, c=2 -> p=1.0
        res3 = mod.mcnemar_exact([True, True, False, False], [False, False, True, True])
        self.assertEqual(res3["b_ref_wrong_test_right"], 2)
        self.assertEqual(res3["c_ref_right_test_wrong"], 2)
        self.assertEqual(res3["p_value_two_sided_exact"], 1.0)

    def test_adaptive_rrf_weights(self):
        # 低覆盖率 -> wLex 贴近 0.20（Doc 2 在 dense 排第 1，Doc 1 未进 dense 前排，dense 主导胜出）
        fts_low = [(1, -1.0, 0)]
        dense_low = [(2, 0.9)] + [(100 + i, 0.5 - i * 0.01) for i in range(25)] + [(1, 0.1)]
        rk_low, info_low = mod.arm_e_adaptive_rrf(fts_low, dense_low, {"甲乙", "丙丁", "戊己"})
        self.assertAlmostEqual(info_low["top_coverage"], 0.0, places=4)
        self.assertAlmostEqual(info_low["w_lex"], 0.20, places=4)
        self.assertAlmostEqual(info_low["w_dense"], 0.80, places=4)
        self.assertEqual(rk_low[0], 2)

        # 满覆盖率 -> wLex = 0.65, wDense = 0.35 -> FTS 首位保住 R@1
        fts_high = [(1, -5.0, 3)]
        dense_high = [(2, 0.9), (1, 0.2)]
        rk_high, info_high = mod.arm_e_adaptive_rrf(fts_high, dense_high, {"甲乙", "丙丁", "戊己"})
        self.assertAlmostEqual(info_high["top_coverage"], 1.0, places=4)
        self.assertAlmostEqual(info_high["w_lex"], 0.65, places=4)
        self.assertAlmostEqual(info_high["w_dense"], 0.35, places=4)
        self.assertEqual(rk_high[0], 1)

    def test_high_overlap_builder_threshold(self):
        ds = _make_synthetic_dataset(12)
        high = mod.build_high_overlap_queries(ds["items"], count=8, min_jaccard=0.35, seed=20261219)
        self.assertEqual(len(high), 8)
        for item in high:
            recomputed = mod.jaccard(mod.gram_set(item["target_text"]), mod.gram_set(item["query"]))
            self.assertGreaterEqual(recomputed, 0.35)
            self.assertGreaterEqual(item["jaccard_overlap"], 0.35)

    def test_full_pipeline_synthetic_and_offline_sim(self):
        ds = _make_synthetic_dataset(12)
        with tempfile.TemporaryDirectory(prefix="test_rrf_ablation_") as tmp_str:
            tmp = Path(tmp_str)
            ds_path = tmp / "low_overlap_synth.json"
            ds_path.write_text(json.dumps(ds, ensure_ascii=False, indent=2), encoding="utf-8")

            # 1) 注入确定性语义嵌入：Arm C 与 Arm E 在低重叠与高重叠上应全部命中
            res_inj = mod.run_ablation(
                dataset_path=ds_path,
                embed_fn=_make_deterministic_embedder(ds["items"], dim=16),
                high_overlap_count=6,
                high_overlap_min_jaccard=0.35,
            )
            self.assertEqual(res_inj["meta"]["embedding_mode"], "injected_test_fn")
            self.assertEqual(res_inj["subsets"]["low_overlap"]["n"], 12)
            self.assertEqual(res_inj["subsets"]["high_overlap"]["n"], 6)
            self.assertEqual(res_inj["subsets"]["combined"]["n"], 18)
            self.assertEqual(res_inj["subsets"]["low_overlap"]["arms"]["C_dense_only"]["R@1"], 1.0)
            self.assertGreaterEqual(res_inj["subsets"]["low_overlap"]["arms"]["E_adaptive_rrf"]["R@1"], 0.75)
            self.assertGreater(
                res_inj["subsets"]["low_overlap"]["arms"]["E_adaptive_rrf"]["R@1"],
                res_inj["subsets"]["low_overlap"]["arms"]["A_fts_lexical"]["R@1"],
            )
            self.assertEqual(res_inj["subsets"]["high_overlap"]["arms"]["E_adaptive_rrf"]["R@1"], 1.0)
            self.assertEqual(len(res_inj["alpha_sensitivity_grid"]), 3)
            self.assertEqual(
                [g["alpha"] for g in res_inj["alpha_sensitivity_grid"]],
                [0.10, 0.20, 0.30],
            )
            for mc_key in ("E_vs_A", "E_vs_B", "E_vs_C"):
                self.assertIn(mc_key, res_inj["subsets"]["combined"]["mcnemar_r1"])

            # 2) --offline-sim 端到端产物落盘与报告渲染检查
            res_sim = mod.run_ablation(
                dataset_path=ds_path,
                offline_sim=True,
                high_overlap_count=6,
                high_overlap_min_jaccard=0.35,
            )
            out_dir = tmp / "out"
            json_p, md_p = mod.write_outputs(res_sim, out_dir)
            self.assertTrue(json_p.is_file())
            self.assertTrue(md_p.is_file())
            loaded = json.loads(json_p.read_text(encoding="utf-8"))
            self.assertEqual(loaded["meta"]["embedding_mode"], "offline_sim_deterministic")
            md_text = md_p.read_text(encoding="utf-8")
            self.assertIn("离线确定性仿真模式", md_text)
            self.assertIn("Exact McNemar", md_text)
            self.assertIn("wLex", md_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
