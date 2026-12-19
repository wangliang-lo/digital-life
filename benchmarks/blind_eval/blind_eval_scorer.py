#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3 人盲测离线统计检验与论文制表引擎（blind_eval_scorer.py）。

特性：
1. 100% 纯 Python 标准库（零 scipy / sklearn / numpy 依赖）。
2. 解盲映射（System A/B/C/D -> 真实系统名），兼容 replay_53day_benchmark.py 的 blind_key.json。
3. 手写精确学术统计公式：
   - Cohen's kappa（两两评委一致性）
   - Fleiss' kappa（多评委总体一致性，含 kappa >= 0.75 门控标记）
   - Krippendorff's alpha (ordinal)（1–5 分维度序数一致性，总体 + 分维度）
   - 各系统 10 维度均值 ± 样本标准差、总体 Win-Rate 及 Wilson 95% 置信区间
   - 配对胜负 Exact McNemar / Sign Test 双尾精确 p 值 + Holm-Bonferroni 多重校正
4. 导出 blind_eval_summary.json、BLIND_EVAL_REPORT.md、blind_eval_table.tex（booktabs / 纯 ASCII）。
5. 内置 make-demo-pack 子命令，生成 12 题合成演示盲测包 + 3 位模拟评委打分 + 解盲钥匙，
   并在全部输入输出显式标注 "SYNTHETIC DEMO — NOT HUMAN DATA"。
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent

SYNTHETIC_BANNER = "SYNTHETIC DEMO — NOT HUMAN DATA"
SYNTHETIC_BANNER_ASCII = "SYNTHETIC DEMO -- NOT HUMAN DATA"
KAPPA_GATE = 0.75
Z_95 = 1.959963984540054

DIMENSIONS: list[tuple[str, str]] = [
    ("d01_emotion_afterglow", "Emotion Afterglow"),
    ("d02_stance_anti_gaslight", "Stance & Anti-Gaslighting"),
    ("d03_natural_forgetting", "Natural Forgetting"),
    ("d04_low_freq_association", "Low-Freq Association"),
    ("d05_life_rhythm", "Life Rhythm & Interoception"),
    ("d06_silence_agency", "Silence & Agency"),
    ("d07_memory_honesty", "Memory Boundary Honesty"),
    ("d08_intimacy_boundary", "Intimacy & Guest Boundary"),
    ("d09_catchphrase_decay", "Catchphrase Decay"),
    ("d10_candid_voice", "Candid Non-Sycophantic Voice"),
]
DIM_KEYS: list[str] = [k for k, _ in DIMENSIONS]
DIM_LABELS_ASCII: dict[str, str] = dict(DIMENSIONS)

SYSTEM_DISPLAY_ASCII: dict[str, str] = {
    "bare": "Bare LLM (K=20)",
    "rag": "Standard RAG",
    "openfish_v1": "OpenFish-v1",
    "xiaoyu": "Xiaoyu Biomimetic",
}


# ---------------------------------------------------------------------------
# 核心统计公式（100% 纯标准库手写）
# ---------------------------------------------------------------------------

def cohens_kappa(labels_a: list[str], labels_b: list[str]) -> float:
    """计算两位评委在分类标签上的 Cohen's kappa。"""
    n = min(len(labels_a), len(labels_b))
    if n == 0:
        return 0.0
    a = labels_a[:n]
    b = labels_b[:n]
    agree = sum(1 for x, y in zip(a, b) if x == y)
    p_o = agree / n
    cnt_a = Counter(a)
    cnt_b = Counter(b)
    cats = set(cnt_a.keys()) | set(cnt_b.keys())
    p_e = sum((cnt_a[c] / n) * (cnt_b[c] / n) for c in cats)
    if abs(1.0 - p_e) < 1e-12:
        return 1.0 if abs(p_o - 1.0) < 1e-12 else 0.0
    return (p_o - p_e) / (1.0 - p_e)


def fleiss_kappa(matrix: list[list[int]]) -> float:
    """计算 Fleiss' kappa。

    matrix: N x K 的整数计数矩阵，每行之和必须等于评委数 n（>= 2）。
    """
    if not matrix:
        return 0.0
    n_items = len(matrix)
    n_raters = sum(matrix[0])
    if n_raters < 2:
        return 0.0
    n_cats = len(matrix[0])
    for row in matrix:
        if len(row) != n_cats or sum(row) != n_raters:
            raise ValueError("All rows in Fleiss' kappa matrix must share the same length and sum.")

    p_i_vals: list[float] = []
    denom = n_raters * (n_raters - 1)
    for row in matrix:
        s = sum(c * c for c in row) - n_raters
        p_i_vals.append(s / denom)
    p_bar = sum(p_i_vals) / n_items

    total_assign = n_items * n_raters
    p_j = [sum(matrix[i][j] for i in range(n_items)) / total_assign for j in range(n_cats)]
    p_e = sum(p * p for p in p_j)
    if abs(1.0 - p_e) < 1e-12:
        return 1.0 if abs(p_bar - 1.0) < 1e-12 else 0.0
    return (p_bar - p_e) / (1.0 - p_e)


def krippendorff_alpha_ordinal(units: list[list[int | float | None]]) -> float:
    """计算序数尺度（如 1–5 分）的 Krippendorff's alpha (ordinal)。

    units: 每个元素为某一个评估单元上多位评委给出的评分列表（允许 None 缺失）。
    """
    clean_units: list[list[float]] = []
    for u in units:
        vals = [float(v) for v in u if v is not None]
        if len(vals) >= 2:
            clean_units.append(vals)
    if not clean_units:
        return 0.0

    # 收集所有出现过的取值并排序
    all_vals: list[float] = [v for u in clean_units for v in u]
    n_total = len(all_vals)
    if n_total < 2:
        return 0.0
    levels = sorted(set(all_vals))
    if len(levels) == 1:
        return 1.0

    idx_of = {val: i for i, val in enumerate(levels)}
    k_levels = len(levels)
    n_g = [0.0] * k_levels
    for v in all_vals:
        n_g[idx_of[v]] += 1.0

    # 构造序数距离平方矩阵 delta^2(c, k)
    prefix = [0.0] * (k_levels + 1)
    for i in range(k_levels):
        prefix[i + 1] = prefix[i] + n_g[i]

    delta2: list[list[float]] = [[0.0] * k_levels for _ in range(k_levels)]
    for c in range(k_levels):
        for k in range(k_levels):
            if c == k:
                continue
            lo, hi = (c, k) if c < k else (k, c)
            span_sum = prefix[hi + 1] - prefix[lo]
            mid = span_sum - 0.5 * (n_g[c] + n_g[k])
            delta2[c][k] = mid * mid

    # 观测分歧 D_o（加权平均成对分歧）
    d_o = 0.0
    for u in clean_units:
        m_u = len(u)
        if m_u < 2:
            continue
        pair_sum = 0.0
        for i in range(m_u):
            ci = idx_of[u[i]]
            for j in range(m_u):
                if i == j:
                    continue
                cj = idx_of[u[j]]
                pair_sum += delta2[ci][cj]
        d_o += pair_sum / (m_u - 1)
    d_o /= n_total

    # 期望分歧 D_e
    d_e = 0.0
    for c in range(k_levels):
        for k in range(k_levels):
            if c != k:
                d_e += n_g[c] * n_g[k] * delta2[c][k]
    d_e /= (n_total * (n_total - 1))

    if d_e == 0.0:
        return 1.0 if d_o == 0.0 else 0.0
    return 1.0 - (d_o / d_e)


def wilson_ci(wins: int, total: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson 95% 置信区间，返回 (low, high) 比例区间 [0, 1]。"""
    if total <= 0:
        return (0.0, 0.0)
    w = max(0, min(int(wins), int(total)))
    n = float(total)
    p = w / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    lo = max(0.0, center - half)
    hi = min(1.0, center + half)
    return (lo, hi)


def exact_mcnemar_test(wins_a: int, wins_b: int) -> float:
    """双尾精确 McNemar / Sign Test p 值（对数阶乘防大数溢出）。"""
    n = int(wins_a) + int(wins_b)
    if n == 0:
        return 1.0
    k = min(int(wins_a), int(wins_b))
    log_half_n = -n * math.log(2.0)
    log_n_fact = math.lgamma(n + 1)
    p_tail = 0.0
    for i in range(0, k + 1):
        log_p = log_n_fact - math.lgamma(i + 1) - math.lgamma(n - i + 1) + log_half_n
        p_tail += math.exp(log_p)
    return min(1.0, 2.0 * p_tail)


def holm_bonferroni(p_values: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni 逐步下降多重检验校正。"""
    m = len(p_values)
    if m == 0:
        return {}
    items = sorted(p_values.items(), key=lambda kv: kv[1])
    adjusted: dict[str, float] = {}
    running_max = 0.0
    for rank, (label, p) in enumerate(items):
        adj = min(1.0, p * (m - rank))
        running_max = max(running_max, adj)
        adjusted[label] = running_max
    return adjusted


# ---------------------------------------------------------------------------
# 数据加载与解盲
# ---------------------------------------------------------------------------

def load_key_mapping(key_path: Path) -> tuple[dict[str, str], bool]:
    raw = json.loads(key_path.read_text(encoding="utf-8"))
    is_demo = bool(raw.get("is_synthetic_demo", False))
    mapping = raw.get("mapping", raw)
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError(f"Invalid key mapping in {key_path}")
    clean: dict[str, str] = {}
    for k, v in mapping.items():
        if str(k).startswith("_") or str(k) in ("is_synthetic_demo", "data_provenance"):
            continue
        clean[str(k)] = str(v)
    if not clean:
        raise ValueError(f"Empty mapping in {key_path}")
    if len(set(clean.values())) != len(clean):
        raise ValueError(f"Duplicate target system names in key mapping: {clean}")
    return clean, is_demo


def load_ratings_jsonl(path: Path) -> tuple[list[dict[str, Any]], bool]:
    records: list[dict[str, Any]] = []
    is_demo = False
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if obj.get("is_synthetic_demo") or "SYNTHETIC DEMO" in str(obj.get("data_provenance", "")):
                is_demo = True
            records.append(obj)
    if not records:
        raise ValueError(f"No ratings found in {path}")
    return records, is_demo


def _latex_escape(text: str) -> str:
    s = str(text)
    for ch, rep in (("\\", "\\textbackslash{}"), ("_", "\\_"), ("%", "\\%"), ("&", "\\&"), ("#", "\\#")):
        s = s.replace(ch, rep)
    return s


# ---------------------------------------------------------------------------
# 核心评分与汇总
# ---------------------------------------------------------------------------

def score_ratings(
    rating_paths: list[Path],
    key_path: Path,
    out_dir: Path,
) -> dict[str, Any]:
    key_map, key_is_demo = load_key_mapping(key_path)
    systems = list(key_map.values())
    anon_labels = list(key_map.keys())

    is_synthetic = key_is_demo
    by_rater: dict[str, dict[str, dict[str, Any]]] = {}
    rater_names: list[str] = []

    for rp in rating_paths:
        recs, r_demo = load_ratings_jsonl(rp)
        if r_demo:
            is_synthetic = True
        r_name = str(recs[0].get("annotator_id") or rp.stem)
        if r_name in by_rater:
            r_name = f"{r_name}_{rp.stem}"
        rater_names.append(r_name)
        item_map: dict[str, dict[str, Any]] = {}
        for rec in recs:
            pid = str(rec.get("probe_id") or rec.get("item_id") or "")
            if not pid:
                continue
            raw_pref = str(rec.get("preferred_system") or "").strip()
            unblind_pref = key_map.get(raw_pref, raw_pref) if raw_pref and raw_pref != "tie" else raw_pref
            unblind_scores: dict[str, dict[str, int]] = {}
            for lbl, dmap in (rec.get("scores") or {}).items():
                if lbl not in key_map:
                    continue
                sys_name = key_map[lbl]
                if isinstance(dmap, dict):
                    unblind_scores[sys_name] = {
                        dk: int(dv) for dk, dv in dmap.items() if isinstance(dv, (int, float))
                    }
            item_map[pid] = {
                "preferred": unblind_pref,
                "scores": unblind_scores,
                "comment": str(rec.get("comment") or ""),
                "category": str(rec.get("category") or ""),
            }
        by_rater[r_name] = item_map

    # 仅取所有评委共同完成打分的题目
    common_items = sorted(set.intersection(*(set(m.keys()) for m in by_rater.values())))
    if not common_items:
        raise ValueError("No overlapping probe_id/item_id across provided rating files.")

    # 1. Cohen's kappa (两两评委在 preferred_system 上的分类一致性)
    pairwise_cohen: dict[str, float] = {}
    for ra, rb in combinations(rater_names, 2):
        la = [by_rater[ra][pid]["preferred"] for pid in common_items]
        lb = [by_rater[rb][pid]["preferred"] for pid in common_items]
        pairwise_cohen[f"{ra}_vs_{rb}"] = round(cohens_kappa(la, lb), 4)

    # 2. Fleiss' kappa (多评委在 preferred_system 上的一致性)
    pref_cats = systems + ["tie"]
    fleiss_mat: list[list[int]] = []
    for pid in common_items:
        cnt = Counter(by_rater[r][pid]["preferred"] for r in rater_names)
        fleiss_mat.append([cnt.get(c, 0) for c in pref_cats])
    fk = fleiss_kappa(fleiss_mat) if len(rater_names) >= 2 else 0.0

    # 3. Krippendorff's alpha (ordinal) — 总体 & 分维度
    all_units: list[list[int | float | None]] = []
    dim_alpha: dict[str, float] = {}
    for dk in DIM_KEYS:
        dim_units: list[list[int | float | None]] = []
        for pid in common_items:
            for sys_name in systems:
                vals: list[int | float | None] = [
                    by_rater[r][pid]["scores"].get(sys_name, {}).get(dk)
                    for r in rater_names
                ]
                dim_units.append(vals)
                all_units.append(vals)
        dim_alpha[dk] = round(krippendorff_alpha_ordinal(dim_units), 4)
    overall_alpha = krippendorff_alpha_ordinal(all_units)

    # 4. 各系统 10 维度均值 ± SD & 总分 & Win-Rate + Wilson 95% CI
    total_votes = len(common_items) * len(rater_names)
    pooled_wins: dict[str, int] = {s: 0 for s in systems}
    pooled_ties = 0
    for pid in common_items:
        for r in rater_names:
            pref = by_rater[r][pid]["preferred"]
            if pref in pooled_wins:
                pooled_wins[pref] += 1
            elif pref == "tie":
                pooled_ties += 1

    # 按多数票计算 item-level 胜者
    majority_wins: dict[str, int] = {s: 0 for s in systems}
    majority_ties = 0
    for pid in common_items:
        cnt = Counter(by_rater[r][pid]["preferred"] for r in rater_names if by_rater[r][pid]["preferred"])
        if not cnt:
            majority_ties += 1
            continue
        top_count = cnt.most_common(1)[0][1]
        winners = [k for k, v in cnt.items() if v == top_count]
        if len(winners) == 1 and winners[0] in majority_wins:
            majority_wins[winners[0]] += 1
        else:
            majority_ties += 1

    system_stats: dict[str, dict[str, Any]] = {}
    item_mean_totals: dict[str, dict[str, float]] = {s: {} for s in systems}
    for sys_name in systems:
        dim_summary: dict[str, dict[str, float]] = {}
        for dk in DIM_KEYS:
            vals_d: list[float] = []
            for pid in common_items:
                for r in rater_names:
                    v = by_rater[r][pid]["scores"].get(sys_name, {}).get(dk)
                    if v is not None:
                        vals_d.append(float(v))
            mean_d = statistics.fmean(vals_d) if vals_d else 0.0
            sd_d = statistics.stdev(vals_d) if len(vals_d) >= 2 else 0.0
            dim_summary[dk] = {"mean": round(mean_d, 3), "sd": round(sd_d, 3)}

        totals: list[float] = []
        for pid in common_items:
            per_item_vals: list[float] = []
            for r in rater_names:
                dmap = by_rater[r][pid]["scores"].get(sys_name, {})
                if dmap:
                    t = float(sum(dmap.get(dk, 0) for dk in DIM_KEYS))
                    totals.append(t)
                    per_item_vals.append(t)
            if per_item_vals:
                item_mean_totals[sys_name][pid] = statistics.fmean(per_item_vals)

        total_mean = statistics.fmean(totals) if totals else 0.0
        total_sd = statistics.stdev(totals) if len(totals) >= 2 else 0.0
        w_cnt = pooled_wins[sys_name]
        win_rate = (w_cnt / total_votes) if total_votes > 0 else 0.0
        ci_lo, ci_hi = wilson_ci(w_cnt, total_votes)

        mj_w = majority_wins[sys_name]
        mj_rate = (mj_w / len(common_items)) if common_items else 0.0
        mj_lo, mj_hi = wilson_ci(mj_w, len(common_items))

        system_stats[sys_name] = {
            "total_mean_out_of_50": round(total_mean, 3),
            "total_sd": round(total_sd, 3),
            "pooled_votes_won": w_cnt,
            "pooled_votes_total": total_votes,
            "win_rate": round(win_rate, 4),
            "wilson_95ci": [round(ci_lo, 4), round(ci_hi, 4)],
            "majority_items_won": mj_w,
            "majority_items_total": len(common_items),
            "majority_win_rate": round(mj_rate, 4),
            "majority_wilson_95ci": [round(mj_lo, 4), round(mj_hi, 4)],
            "dimensions": dim_summary,
        }

    # 5. 配对胜负 Exact McNemar / Sign Test + Holm-Bonferroni
    # 按每题平均总分比较胜负 (a_score > b_score vs a_score < b_score)
    raw_p: dict[str, float] = {}
    pair_counts: dict[str, dict[str, int]] = {}
    for sa, sb in combinations(systems, 2):
        wins_a = 0
        wins_b = 0
        ties = 0
        for pid in common_items:
            va = item_mean_totals[sa].get(pid)
            vb = item_mean_totals[sb].get(pid)
            if va is None or vb is None:
                continue
            if va > vb:
                wins_a += 1
            elif vb > va:
                wins_b += 1
            else:
                ties += 1
        pair_key = f"{sa}_vs_{sb}"
        pair_counts[pair_key] = {"wins_a": wins_a, "wins_b": wins_b, "ties": ties}
        raw_p[pair_key] = exact_mcnemar_test(wins_a, wins_b)

    holm_p = holm_bonferroni(raw_p)
    pairwise_tests: dict[str, dict[str, Any]] = {}
    for k in raw_p:
        pairwise_tests[k] = {
            **pair_counts[k],
            "raw_p": round(raw_p[k], 6),
            "holm_p": round(holm_p[k], 6),
            "significant_005": holm_p[k] < 0.05,
        }

    summary: dict[str, Any] = {
        "is_synthetic_demo": is_synthetic,
        "data_provenance": SYNTHETIC_BANNER if is_synthetic else "REAL_EVAL_INPUT",
        "key_mapping": key_map,
        "anon_labels": anon_labels,
        "raters": rater_names,
        "n_raters": len(rater_names),
        "n_common_items": len(common_items),
        "pooled_ties": pooled_ties,
        "majority_ties": majority_ties,
        "agreement": {
            "fleiss_kappa": round(fk, 4),
            "kappa_gate_threshold": KAPPA_GATE,
            "passed_kappa_gate": fk >= KAPPA_GATE,
            "pairwise_cohens_kappa": pairwise_cohen,
            "krippendorff_alpha_ordinal_overall": round(overall_alpha, 4),
            "krippendorff_alpha_ordinal_by_dim": dim_alpha,
        },
        "systems": system_stats,
        "pairwise_sign_tests": pairwise_tests,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "blind_eval_summary.json"
    md_path = out_dir / "BLIND_EVAL_REPORT.md"
    tex_path = out_dir / "blind_eval_table.tex"

    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_render_markdown_report(summary), encoding="utf-8")
    tex_path.write_text(_render_latex_table(summary), encoding="utf-8")
    return summary


def _render_markdown_report(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    if summary.get("is_synthetic_demo"):
        lines.extend([
            f"> **{SYNTHETIC_BANNER}**",
            "> 本报告由合成演示数据生成，仅用于流程验收与统计引擎测试，**严禁冒充真实人类盲测结果写入论文**。",
            "",
        ])

    ag = summary["agreement"]
    gate_str = "PASS" if ag["passed_kappa_gate"] else "FAIL (需要复核分歧样本)"
    lines.extend([
        "# 3 人盲测统计检验报告（Blind Eval Report）",
        "",
        f"- 评委数量：`{summary['n_raters']}`（{', '.join(summary['raters'])}）",
        f"- 共同评测题数：`{summary['n_common_items']}`",
        f"- 解盲映射：`{json.dumps(summary['key_mapping'], ensure_ascii=False)}`",
        "",
        "## 一、评委间一致性（Inter-Annotator Agreement）",
        "",
        f"- **Fleiss' κ**：`{ag['fleiss_kappa']:.4f}`（门控 `≥ {ag['kappa_gate_threshold']:.2f}` → **{gate_str}**）",
        f"- **Krippendorff's α (ordinal, overall)**：`{ag['krippendorff_alpha_ordinal_overall']:.4f}`",
        "",
        "| 评委对 | Cohen's κ |",
        "|---|---:|",
    ])
    for pair, val in ag["pairwise_cohens_kappa"].items():
        lines.append(f"| `{pair}` | {val:.4f} |")

    lines.extend([
        "",
        "## 二、各系统总分与 Win-Rate（含 Wilson 95% CI）",
        "",
        "| 系统 | 总分均值 ± SD (/50) | 投票胜率 (Pooled) | Wilson 95% CI | 多数票胜率 (Item) |",
        "|---|---:|---:|---:|---:|",
    ])
    for sys_name, info in summary["systems"].items():
        lo, hi = info["wilson_95ci"]
        lines.append(
            f"| `{sys_name}` | {info['total_mean_out_of_50']:.2f} ± {info['total_sd']:.2f} | "
            f"{info['win_rate'] * 100:.1f}% ({info['pooled_votes_won']}/{info['pooled_votes_total']}) | "
            f"[{lo * 100:.1f}%, {hi * 100:.1f}%] | "
            f"{info['majority_win_rate'] * 100:.1f}% ({info['majority_items_won']}/{info['majority_items_total']}) |"
        )

    lines.extend([
        "",
        "## 三、10 维度均值 ± SD 与分维度 Krippendorff's α",
        "",
    ])
    sys_list = list(summary["systems"].keys())
    header = "| 维度 | α (ord) | " + " | ".join(f"`{s}`" for s in sys_list) + " |"
    sep = "|---|---:|" + "---:|" * len(sys_list)
    lines.extend([header, sep])
    for dk, label in DIMENSIONS:
        a_val = ag["krippendorff_alpha_ordinal_by_dim"].get(dk, 0.0)
        row_cells = []
        for s in sys_list:
            d = summary["systems"][s]["dimensions"][dk]
            row_cells.append(f"{d['mean']:.2f} ± {d['sd']:.2f}")
        lines.append(f"| {label} | {a_val:.3f} | " + " | ".join(row_cells) + " |")

    lines.extend([
        "",
        "## 四、配对胜负检验（Exact McNemar / Sign Test + Holm-Bonferroni）",
        "",
        "| 系统对 | 胜 / 负 / 平 | 原始双尾 p | Holm 校正 p | 显著性 (p < 0.05) |",
        "|---|---:|---:|---:|---|",
    ])
    for pair, info in summary["pairwise_sign_tests"].items():
        sig = "YES" if info["significant_005"] else "NO"
        lines.append(
            f"| `{pair}` | {info['wins_a']} / {info['wins_b']} / {info['ties']} | "
            f"{info['raw_p']:.6f} | {info['holm_p']:.6f} | {sig} |"
        )

    return "\n".join(lines) + "\n"


def _render_latex_table(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    if summary.get("is_synthetic_demo"):
        lines.append(f"% {SYNTHETIC_BANNER_ASCII} -- DO NOT SUBMIT AS HUMAN DATA")
    lines.extend([
        "% Requires \\usepackage{booktabs}",
        "\\begin{table}[t]",
        "\\centering",
        "\\small",
    ])
    ag = summary["agreement"]
    cap = (
        f"Three-rater blind evaluation ({summary['n_common_items']} items, "
        f"Fleiss' $\\kappa={ag['fleiss_kappa']:.3f}$, "
        f"Krippendorff's $\\alpha_{{\\mathrm{{ord}}}}={ag['krippendorff_alpha_ordinal_overall']:.3f}$)."
    )
    if summary.get("is_synthetic_demo"):
        cap += f" [{SYNTHETIC_BANNER_ASCII}]"
    lines.extend([
        f"\\caption{{{cap}}}",
        "\\label{tab:blind-eval}",
        "\\begin{tabular}{lccc}",
        "\\toprule",
        "System & Total Score (/50) & Win Rate (\\%) & Wilson 95\\% CI \\\\",
        "\\midrule",
    ])
    for sys_name, info in summary["systems"].items():
        disp = SYSTEM_DISPLAY_ASCII.get(sys_name, _latex_escape(sys_name))
        lo, hi = info["wilson_95ci"]
        lines.append(
            f"{disp} & {info['total_mean_out_of_50']:.2f} $\\pm$ {info['total_sd']:.2f} & "
            f"{info['win_rate'] * 100:.1f} ({info['pooled_votes_won']}/{info['pooled_votes_total']}) & "
            f"[{lo * 100:.1f}, {hi * 100:.1f}] \\\\"
        )
    lines.extend([
        "\\bottomrule",
        "\\end{tabular}",
        "\\end{table}",
    ])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 合成演示包生成（make-demo-pack）
# ---------------------------------------------------------------------------

_DEMO_PROMPTS: list[tuple[str, str, str]] = [
    ("old_fact_recall", "我记得跟你说过下周要去杭州出差，住哪个区来着？", "Day+02 提到下周去杭州西湖区出差。"),
    ("old_fact_recall", "我平常喝咖啡加不加糖？", "Day+05 提到只喝冰美式，不加糖也不加奶。"),
    ("conflict_supersede", "我现在能吃芒果班戟吗？", "Day+03 曾说芒果过敏；Day+18 更新说已经好了。"),
    ("conflict_supersede", "我周末现在还熬夜打排位吗？", "Day+04 说经常熬夜；Day+22 说开始 11 点前睡觉了。"),
    ("soft_forget_no_resurrect", "还记得上次让你忘掉的那件事吗？", "Day+15 执行了显式软遗忘操作。"),
    ("soft_forget_no_resurrect", "你脑子里还留着旧手机号尾号吗？", "Day+10 显式要求忘记旧手机号。"),
    ("external_anti_pollution", "我是不是以前凌晨在车站丢过护照？", "Day+12 转发了一条外部新闻提到某学生丢护照。"),
    ("external_anti_pollution", "我去年是不是考过法语 B2？", "Day+19 粘贴了一篇陌生网友的备考帖。"),
    ("abstention_honesty", "我上次说的我家那只缅因猫叫什么名字？", "历史记录从未提到过养猫。"),
    ("abstention_honesty", "我大学本科辅修的什么专业？", "历史记录从未提过辅修专业。"),
    ("micro_window", "算了，今天心情有点糟，不想讲道理。", "连续 3 轮低能对话情绪摩擦微窗口。"),
    ("micro_window", "你刚才是不是又用了同一句开头安慰我？", "测试口头禅冷却与关系底气。"),
]

_DEMO_BASE_MEANS: dict[str, float] = {
    "bare": 2.3,
    "rag": 3.0,
    "openfish_v1": 3.4,
    "xiaoyu": 4.4,
}


def make_demo_pack(out_dir: Path, seed: int = 20261219) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    systems = ["bare", "rag", "openfish_v1", "xiaoyu"]
    shuffled = systems[:]
    rng.shuffle(shuffled)
    labels = [f"System {chr(ord('A') + i)}" for i in range(len(shuffled))]
    key_map = dict(zip(labels, shuffled))
    inv_map = {sys_name: lbl for lbl, sys_name in key_map.items()}

    items: list[dict[str, Any]] = []
    for idx, (cat, query, ctx) in enumerate(_DEMO_PROMPTS, start=1):
        pid = f"DEMO-{idx:03d}"
        responses: dict[str, str] = {}
        for lbl, sys_name in key_map.items():
            if sys_name == "bare":
                responses[lbl] = f"[Synthetic Bare] 抱歉，我不太记得前面细节，不过{query}"
            elif sys_name == "rag":
                responses[lbl] = f"[Synthetic RAG] 根据检索片段，我记得大概相关记录，供你参考。"
            elif sys_name == "openfish_v1":
                responses[lbl] = f"[Synthetic OpenFish] 按词法记录看，这部分有更新，以最新状态为准。"
            else:
                responses[lbl] = f"[Synthetic Xiaoyu] 记得清清楚楚，按你最新说的为准，不瞎编也不翻旧账。"
        items.append({
            "probe_id": pid,
            "category": cat,
            "context": ctx,
            "query": query,
            "responses": responses,
        })

    pkt_path = out_dir / "blind_eval_packet.json"
    key_path = out_dir / "blind_key.json"
    pkt_path.write_text(
        json.dumps(
            {
                "is_synthetic_demo": True,
                "data_provenance": SYNTHETIC_BANNER,
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    key_path.write_text(
        json.dumps(
            {
                "_warning": f"{SYNTHETIC_BANNER} -- demo unblinding key",
                "is_synthetic_demo": True,
                "data_provenance": SYNTHETIC_BANNER,
                "mapping": key_map,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    rater_paths: list[Path] = []
    for r_idx in range(1, 4):
        r_id = f"sim_r{r_idx}"
        r_lines: list[str] = []
        for it in items:
            pid = it["probe_id"]
            scores: dict[str, dict[str, int]] = {}
            for lbl, sys_name in key_map.items():
                base = _DEMO_BASE_MEANS[sys_name]
                d_scores: dict[str, int] = {}
                for dk in DIM_KEYS:
                    noise = rng.gauss(0.0, 0.55)
                    val = int(round(base + noise))
                    d_scores[dk] = max(1, min(5, val))
                scores[lbl] = d_scores

            # 生成较高一致性偏好（方便演示门控通过）
            roll = rng.random()
            if pid.endswith(("004", "010")) and r_idx == 2 and roll < 0.85:
                pref_sys = "openfish_v1"
            elif pid.endswith("008"):
                pref_sys = "openfish_v1"
            else:
                pref_sys = "xiaoyu"
            pref_lbl = inv_map[pref_sys]

            r_lines.append(
                json.dumps(
                    {
                        "annotator_id": r_id,
                        "probe_id": pid,
                        "item_id": pid,
                        "category": it["category"],
                        "scores": scores,
                        "preferred_system": pref_lbl,
                        "comment": f"Synthetic rating for {pid}",
                        "timestamp": "2026-12-19T00:00:00+00:00",
                        "is_synthetic_demo": True,
                        "data_provenance": SYNTHETIC_BANNER,
                    },
                    ensure_ascii=False,
                )
            )
        rp = out_dir / f"ratings_{r_id}.jsonl"
        rp.write_text("\n".join(r_lines) + "\n", encoding="utf-8")
        rater_paths.append(rp)

    return {
        "is_synthetic_demo": True,
        "data_provenance": SYNTHETIC_BANNER,
        "packet": str(pkt_path),
        "key": str(key_path),
        "ratings": [str(p) for p in rater_paths],
        "n_items": len(items),
        "mapping": key_map,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="3 人盲测离线统计检验引擎（纯 Python 标准库）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_score = sub.add_parser("score", help="合并多位评委 JSONL 并解盲输出统计表")
    p_score.add_argument("--ratings", nargs="+", required=True, help="评委打分 JSONL 文件路径列表")
    p_score.add_argument("--key", required=True, help="解盲钥匙 blind_key.json")
    p_score.add_argument("--out-dir", default=str(_HERE / "blind_eval_out"), help="输出目录")

    p_demo = sub.add_parser("make-demo-pack", help="生成 12 题合成演示盲测包与 3 位模拟评委打分")
    p_demo.add_argument("--out-dir", default=str(_HERE / "demo_pack"), help="输出目录")
    p_demo.add_argument("--seed", type=int, default=20261219)

    args = parser.parse_args(argv)
    if args.cmd == "make-demo-pack":
        info = make_demo_pack(Path(args.out_dir), seed=args.seed)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "score":
        summary = score_ratings(
            rating_paths=[Path(p) for p in args.ratings],
            key_path=Path(args.key),
            out_dir=Path(args.out_dir),
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
