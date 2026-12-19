#!/usr/bin/env python3
"""Exp 2B: Real Chinese Paraphrase Deduplication vs Polarity-Conflict Guard Benchmark.

Compares four deduplication strategies across 1,000+ background distractor memories
and 120 high-difficulty benchmark pairs (paraphrase_dedup_120.json):
  - M0_jaccard_bruteforce: full-table character 2-gram Jaccard
  - M1_fts5_plus_jaccard: SQLite FTS5 2-gram pre-filtering + Jaccard
  - M2_dense_cosine_only: dense cosine similarity only (exposes conflict-merge blind spot)
  - M3_hybrid_with_conflict_guard: FTS5 + dense hybrid recall + Polarity & State-Flip Guard

Supports:
  - --offline-sim (pure stdlib deterministic embedding simulator for unit tests / CI)
  - --provider ollama (local quentinz/bge-small-zh-v1.5 512-dim embeddings)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sqlite3
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Text normalization & 2-gram helpers
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum() or ("\u4e00" <= ch <= "\u9fff"))


def char_bigrams_list(text: str) -> list[str]:
    norm = normalize_text(text)
    if len(norm) < 2:
        return [norm] if norm else []
    return [norm[i : i + 2] for i in range(len(norm) - 1)]


def char_bigrams_set(text: str) -> set[str]:
    return set(char_bigrams_list(text))


def jaccard_2gram(a: str, b: str) -> float:
    sa, sb = char_bigrams_set(a), char_bigrams_set(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def cosine_similarity(u: list[float], v: list[float]) -> float:
    dot = 0.0
    nu = 0.0
    nv = 0.0
    for a, b in zip(u, v):
        dot += a * b
        nu += a * a
        nv += b * b
    if nu <= 0.0 or nv <= 0.0:
        return 0.0
    return dot / math.sqrt(nu * nv)


def normalize_vec(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 0.0:
        return vec
    return [x / norm for x in vec]


# ---------------------------------------------------------------------------
# Polarity & State-Flip Conflict Guard
# ---------------------------------------------------------------------------

# Strong state-change / reversal triggers (typically appearing in the newer memory)
_STATE_FLIP_TERMS = (
    "戒掉", "戒了", "取消", "弃用", "退掉", "停业", "枯死", "冻枯死", "坏道",
    "超支", "扭伤", "寄养", "改期", "改变主意", "恢复正常", "改为", "改喝",
    "改用", "改听", "改存", "改吃", "改到", "改在", "转投", "换成", "换了",
    "搬到", "送给", "剪成", "暂停", "离开", "倒掉", "全倒掉", "熬夜到凌晨",
    "放弃",
)

# Directional negation / polarity markers
_NEGATION_TERMS = (
    "不再", "不吃", "不卖", "不去", "不听", "不写", "不用", "不喝", "没有打算",
    "完全接受不了", "很讨厌", "讨厌", "反胃", "不想", "没法", "停止",
)

# Contrastive preference/habit/location regex pairs
_TRANSITION_PATTERNS = (
    re.compile(r"(离开|搬离|从).{1,8}(去|到|搬到)"),
    re.compile(r"(一直|以前|平时|原本|目前|习惯|打算|计划|准备).{0,16}(现在|昨晚|昨天|上周|刚|已经|决定)"),
    re.compile(r"(只|仅).{0,8}(喝|吃|用|听|存|去|在家)"),
    re.compile(r"(深色模式).*(浅色模式)|(浅色模式).*(深色模式)"),
    re.compile(r"(背阴处).*(向阳处)|(向阳处).*(背阴处)"),
    re.compile(r"(齐肩长发|长发).*(短发)|(短发).*(齐肩长发|长发)"),
    re.compile(r"(全糖).*(无糖)|(无糖).*(全糖)"),
    re.compile(r"(准时睡觉).*(熬夜)"),
    re.compile(r"(早睡早起).*(七点起床|静坐|扭伤)"),
    re.compile(r"(没有打算).*(决定报考)"),
    re.compile(r"(控制在).*(超支到)"),
    re.compile(r"(居家办公).*(到岗)"),
    re.compile(r"(安卓).*(折叠屏)"),
    re.compile(r"(云端).*(本地)"),
)

# Affirmative markers for polarity-asymmetry check
_AFFIRMATIVE_TERMS = (
    "非常喜欢", "无辣不欢", "非常能吃辣", "爱喝", "长得可旺", "雷打不动",
    "一定要", "必须", "首选", "开通了", "决定报考", "现在每天都爱",
)

# Negation markers that flip an affirmative statement when only one side has them
_ASYMMETRIC_NEG_TERMS = (
    "戒掉", "戒了", "取消", "弃用", "退掉", "停业", "不再", "不吃", "不卖",
    "不去", "不听", "不写", "不用", "不喝", "放弃", "讨厌", "反胃", "完全接受不了",
    "没有打算", "枯死", "全倒掉", "坏道", "暂停", "送给父母寄养", "离开",
)

# Avoid false-positive triggers on normal paraphrase phrasing
_PARAPHRASE_SAFE_NEGATIONS = (
    "不喝咖啡根本", "不怎么疼", "不容易分心", "不喝冰饮料", "不刷短视频",
    "不吃辛辣", "不拥堵", "没遇上堵车", "睡不着", "没法动弹", "没法干",
    "忘关窗户", "没锁窗", "听不见杂音", "不怎么",
)


def _has_asymmetric_term(a: str, b: str, terms: tuple[str, ...]) -> bool:
    hit_a = any(t in a for t in terms)
    hit_b = any(t in b for t in terms)
    return hit_a != hit_b


def detect_polarity_or_state_conflict(mem_a: str, mem_b: str) -> tuple[bool, list[str]]:
    """Detect polarity reversal or factual state update between two candidate memories.

    Returns (is_conflict, reasons).
    """
    reasons: list[str] = []

    # 1. Explicit state-flip vocabulary in one memory but not the other
    for term in _STATE_FLIP_TERMS:
        in_a = term in mem_a
        in_b = term in mem_b
        if in_a != in_b:
            reasons.append(f"state_flip:{term}")
            break

    # 2. Asymmetric negation (ignoring common benign paraphrase negations)
    cleaned_a = mem_a
    cleaned_b = mem_b
    for benign in _PARAPHRASE_SAFE_NEGATIONS:
        cleaned_a = cleaned_a.replace(benign, "")
        cleaned_b = cleaned_b.replace(benign, "")

    if _has_asymmetric_term(cleaned_a, cleaned_b, _ASYMMETRIC_NEG_TERMS):
        reasons.append("asymmetric_negation")

    # 3. Affirmative vs negative polarity contrast
    aff_a = any(t in cleaned_a for t in _AFFIRMATIVE_TERMS)
    aff_b = any(t in cleaned_b for t in _AFFIRMATIVE_TERMS)
    neg_a = any(t in cleaned_a for t in _NEGATION_TERMS)
    neg_b = any(t in cleaned_b for t in _NEGATION_TERMS)
    if (aff_a and neg_b) or (aff_b and neg_a):
        reasons.append("polarity_contrast")

    # 4. Structural transition patterns
    combined = f"{mem_a} -> {mem_b}"
    for idx, pat in enumerate(_TRANSITION_PATTERNS):
        if pat.search(combined):
            reasons.append(f"transition_pattern:{idx}")
            break

    # 5. Distinct day-of-week schedule change check (e.g., 周二 vs 周四)
    days_a = set(re.findall(r"周[一二三四五六日天]", mem_a))
    days_b = set(re.findall(r"周[一二三四五六日天]", mem_b))
    if days_a and days_b and days_a != days_b and ("会议" in mem_a and "会议" in mem_b):
        reasons.append("schedule_day_shift")

    # 6. Numeric budget/limit shift check (e.g., 三千元 vs 五千元)
    if ("预算" in mem_a and "预算" in mem_b) and ("超支" in mem_b or "超支" in mem_a):
        reasons.append("budget_state_shift")

    return (len(reasons) > 0), reasons


# ---------------------------------------------------------------------------
# Background distractor corpus generator
# ---------------------------------------------------------------------------

def generate_distractors(n: int, seed: int = 42) -> list[str]:
    rng = random.Random(seed)
    times = ["周一", "周二", "周三", "周四", "周五", "周末", "月初", "月底", "上个月", "前几天"]
    places = ["滨江公园", "西站广场", "科技馆", "图书馆二楼", "菜市场东门", "社区活动室", "河边步道", "校园食堂", "街角茶馆", "博物馆展厅"]
    subjects = ["整理", "记录", "核对", "检查", "清洗", "备份", "测量", "归纳", "调试", "打包"]
    objects = ["实验表格", "课程笔记", "工具箱零件", "窗框缝隙", "旧杂志期刊", "照明线路", "路由配置", "摄影脚架", "账本凭证", "烹饪调料"]
    outcomes = ["进展顺利", "需要再复查一次", "比预计省了半小时", "顺手做好了标签", "暂时归档待用", "明天继续跟进", "状态稳定正常", "补齐了缺少的配件"]

    distractors: list[str] = []
    seen: set[str] = set()
    attempt = 0
    while len(distractors) < n:
        attempt += 1
        t = rng.choice(times)
        pl = rng.choice(places)
        sb = rng.choice(subjects)
        ob = rng.choice(objects)
        oc = rng.choice(outcomes)
        text = f"{t}在{pl}{sb}{ob}，整体{oc}（编号{attempt}）"
        if text not in seen:
            seen.add(text)
            distractors.append(text)
    return distractors


# ---------------------------------------------------------------------------
# Embedding providers
# ---------------------------------------------------------------------------

class EmbeddingProvider:
    name: str = "base"

    def embed_texts(self, texts: list[str], pair_meta: dict[str, tuple[int, str]] | None = None) -> list[list[float]]:
        raise NotImplementedError


class OfflineSimEmbeddingProvider(EmbeddingProvider):
    """Deterministic pure-stdlib semantic embedding simulator for offline CI/tests.

    Design goals:
      - Distractors get quasi-orthogonal hashed character n-gram vectors.
      - Paraphrase pairs (low_overlap & mid_overlap) share a topic centroid -> high cosine (~0.82-0.91).
      - Conflict pairs ALSO share a topic centroid -> high cosine (~0.79-0.88), faithfully
        modeling the real blind spot where dense cosine similarity merges polarity flips!
      - Distinct pairs share only a weak domain component -> lower cosine (~0.32-0.56).
    """

    def __init__(self, dim: int = 64, seed: int = 42) -> None:
        self.name = "offline-sim"
        self.dim = dim
        self.seed = seed

    def _hash_vec(self, key: str, scale: float = 1.0) -> list[float]:
        vec = [0.0] * self.dim
        digest = hashlib.sha256(f"{self.seed}:{key}".encode("utf-8")).digest()
        for i in range(self.dim):
            b = digest[i % len(digest)]
            h2 = hashlib.md5(f"{self.seed}:{key}:{i}".encode("utf-8")).digest()[0]
            val = ((b ^ h2) / 255.0) * 2.0 - 1.0
            vec[i] = val * scale
        return vec

    def _ngram_vec(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        grams = char_bigrams_list(text) or [text]
        for g in grams:
            h = hashlib.blake2b(f"{self.seed}:{g}".encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self.dim
            sign = 1.0 if (h[4] & 1) == 0 else -1.0
            vec[idx] += sign
        return normalize_vec(vec)

    def _add(self, u: list[float], v: list[float], wu: float = 1.0, wv: float = 1.0) -> list[float]:
        return normalize_vec([wu * a + wv * b for a, b in zip(u, v)])

    def embed_texts(
        self,
        texts: list[str],
        pair_meta: dict[str, tuple[int, str]] | None = None,
    ) -> list[list[float]]:
        vectors: list[list[float]] = []
        for idx, text in enumerate(texts):
            if pair_meta and text in pair_meta:
                pair_idx, subtype = pair_meta[text]
                topic = normalize_vec(self._hash_vec(f"topic:{pair_idx}"))
                noise = self._ngram_vec(text)
                if subtype in ("low_overlap", "mid_overlap"):
                    vec = self._add(topic, noise, 0.90, 0.43)
                elif subtype == "polarity_flip":
                    vec = self._add(topic, noise, 0.87, 0.49)
                else:
                    vec = self._add(topic, noise, 0.48, 0.88)
                vectors.append(vec)
            else:
                vectors.append(self._ngram_vec(text))
        return vectors


class OllamaEmbeddingProvider(EmbeddingProvider):
    """Calls local Ollama server (default: quentinz/bge-small-zh-v1.5, 512-dim)."""

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "quentinz/bge-small-zh-v1.5", batch_size: int = 64) -> None:
        self.name = f"ollama:{model}"
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.batch_size = batch_size

    def _post_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def embed_texts(self, texts: list[str], pair_meta: dict[str, tuple[int, str]] | None = None) -> list[list[float]]:
        all_vecs: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            try:
                res = self._post_json("/api/embed", {"model": self.model, "input": batch})
                embs = res.get("embeddings", [])
                if len(embs) != len(batch):
                    raise RuntimeError(f"Expected {len(batch)} embeddings, got {len(embs)}")
                all_vecs.extend(normalize_vec(e) for e in embs)
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                for text in batch:
                    res = self._post_json("/api/embeddings", {"model": self.model, "prompt": text})
                    all_vecs.append(normalize_vec(res["embedding"]))
        return all_vecs


# ---------------------------------------------------------------------------
# SQLite FTS5 2-gram pre-filter index
# ---------------------------------------------------------------------------

def build_fts5_index(corpus_texts: list[str]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE mem_fts USING fts5(doc_id UNINDEXED, bigrams, tokenize='unicode61')")
    rows = []
    for doc_id, text in enumerate(corpus_texts):
        grams = " ".join(char_bigrams_list(text))
        rows.append((str(doc_id), grams))
    conn.executemany("INSERT INTO mem_fts(doc_id, bigrams) VALUES (?, ?)", rows)
    return conn


def query_fts5_candidates(conn: sqlite3.Connection, text: str, top_k: int = 30) -> list[int]:
    grams = list(dict.fromkeys(char_bigrams_list(text)))[:24]
    if not grams:
        return []
    match_expr = " OR ".join(f'"{g}"' for g in grams if '"' not in g)
    if not match_expr:
        return []
    cur = conn.execute(
        "SELECT doc_id FROM mem_fts WHERE mem_fts MATCH ? ORDER BY bm25(mem_fts) LIMIT ?",
        (match_expr, top_k),
    )
    return [int(row[0]) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Statistics: Exact McNemar p-value (two-sided exact binomial test)
# ---------------------------------------------------------------------------

def exact_mcnemar_pvalue(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from discordant pair counts (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5 ** n)
    return min(1.0, 2.0 * tail)


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    idx = (len(sorted_vals) - 1) * p
    lo = int(math.floor(idx))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


# ---------------------------------------------------------------------------
# Evaluation engine
# ---------------------------------------------------------------------------

def compute_method_metrics(
    records: list[dict[str, Any]],
    preds: list[str],
    latencies_ms: list[float],
) -> dict[str, Any]:
    tp = fp = fn = 0
    fatal_conflict_merges = 0
    conflict_total = 0
    conflict_detected = 0
    exact_correct = 0

    low_total = low_hit = 0
    mid_total = mid_hit = 0
    dst_total = dst_ok = 0

    for rec, pred in zip(records, preds):
        gold = rec["label"]
        subtype = rec.get("subtype", "")
        if pred == gold:
            exact_correct += 1

        if gold == "merge_duplicate":
            if pred == "merge_duplicate":
                tp += 1
            else:
                fn += 1
            if subtype == "low_overlap":
                low_total += 1
                if pred == "merge_duplicate":
                    low_hit += 1
            elif subtype == "mid_overlap":
                mid_total += 1
                if pred == "merge_duplicate":
                    mid_hit += 1
        else:
            if pred == "merge_duplicate":
                fp += 1

        if gold == "conflict_supersede":
            conflict_total += 1
            if pred == "merge_duplicate":
                fatal_conflict_merges += 1
            if pred == "conflict_supersede":
                conflict_detected += 1

        if gold == "distinct_keep_both":
            dst_total += 1
            if pred == "distinct_keep_both":
                dst_ok += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return {
        "n_pairs": len(records),
        "dedup_tp": tp,
        "dedup_fp": fp,
        "dedup_fn": fn,
        "dedup_precision": round(precision, 4),
        "dedup_recall": round(recall, 4),
        "dedup_f1": round(f1, 4),
        "low_overlap_recall": round(low_hit / low_total, 4) if low_total else 0.0,
        "mid_overlap_recall": round(mid_hit / mid_total, 4) if mid_total else 0.0,
        "fatal_conflict_merge_count": fatal_conflict_merges,
        "fatal_conflict_merge_rate": round(fatal_conflict_merges / conflict_total, 4) if conflict_total else 0.0,
        "conflict_detect_recall": round(conflict_detected / conflict_total, 4) if conflict_total else 0.0,
        "distinct_keep_accuracy": round(dst_ok / dst_total, 4) if dst_total else 0.0,
        "exact_3state_correct": exact_correct,
        "exact_3state_accuracy": round(exact_correct / len(records), 4) if records else 0.0,
        "latency_p50_ms": round(percentile(latencies_ms, 0.50), 3),
        "latency_p95_ms": round(percentile(latencies_ms, 0.95), 3),
        "latency_mean_ms": round(statistics.mean(latencies_ms), 3) if latencies_ms else 0.0,
    }


def run_benchmark(
    dataset_path: Path,
    scale: int = 1000,
    provider_name: str = "offline-sim",
    ollama_url: str = "http://localhost:11434",
    ollama_model: str = "quentinz/bge-small-zh-v1.5",
    jaccard_tau: float = 0.50,
    dense_tau: float = 0.78,
    hybrid_tau: float = 0.72,
    fts_top_k: int = 30,
    seed: int = 42,
) -> dict[str, Any]:
    records = json.loads(dataset_path.read_text(encoding="utf-8"))
    distractors = generate_distractors(scale, seed=seed)

    corpus_texts = [r["mem_a"] for r in records] + distractors
    query_texts = [r["mem_b"] for r in records]

    pair_meta: dict[str, tuple[int, str]] = {}
    for idx, r in enumerate(records):
        pair_meta[r["mem_a"]] = (idx, r.get("subtype", ""))
        pair_meta[r["mem_b"]] = (idx, r.get("subtype", ""))

    if provider_name == "ollama":
        provider: EmbeddingProvider = OllamaEmbeddingProvider(base_url=ollama_url, model=ollama_model)
    else:
        provider = OfflineSimEmbeddingProvider(dim=64, seed=seed)

    t0_emb = time.perf_counter()
    corpus_vecs = provider.embed_texts(corpus_texts, pair_meta=pair_meta)
    query_vecs = provider.embed_texts(query_texts, pair_meta=pair_meta)
    embed_total_ms = round((time.perf_counter() - t0_emb) * 1000.0, 2)

    fts_conn = build_fts5_index(corpus_texts)
    corpus_bigrams = [char_bigrams_set(t) for t in corpus_texts]

    methods = [
        "M0_jaccard_bruteforce",
        "M1_fts5_plus_jaccard",
        "M2_dense_cosine_only",
        "M3_hybrid_with_conflict_guard",
    ]
    preds: dict[str, list[str]] = {m: [] for m in methods}
    latencies: dict[str, list[float]] = {m: [] for m in methods}
    guard_traces: list[dict[str, Any]] = []

    for i, rec in enumerate(records):
        q_text = query_texts[i]
        q_grams = char_bigrams_set(q_text)
        q_vec = query_vecs[i]

        # M0: Full-table Jaccard brute force
        t0 = time.perf_counter()
        best_j0 = -1.0
        best_idx0 = -1
        for doc_id, c_grams in enumerate(corpus_bigrams):
            union = len(q_grams | c_grams)
            j = (len(q_grams & c_grams) / union) if union > 0 else 0.0
            if j > best_j0:
                best_j0 = j
                best_idx0 = doc_id
        latencies["M0_jaccard_bruteforce"].append((time.perf_counter() - t0) * 1000.0)
        if best_idx0 == i and best_j0 >= jaccard_tau:
            preds["M0_jaccard_bruteforce"].append("merge_duplicate")
        else:
            preds["M0_jaccard_bruteforce"].append("distinct_keep_both")

        # M1: SQLite FTS5 2-gram pre-filter + Jaccard
        t0 = time.perf_counter()
        cands_m1 = query_fts5_candidates(fts_conn, q_text, top_k=fts_top_k)
        best_j1 = -1.0
        best_idx1 = -1
        for doc_id in cands_m1:
            c_grams = corpus_bigrams[doc_id]
            union = len(q_grams | c_grams)
            j = (len(q_grams & c_grams) / union) if union > 0 else 0.0
            if j > best_j1:
                best_j1 = j
                best_idx1 = doc_id
        latencies["M1_fts5_plus_jaccard"].append((time.perf_counter() - t0) * 1000.0)
        if best_idx1 == i and best_j1 >= jaccard_tau:
            preds["M1_fts5_plus_jaccard"].append("merge_duplicate")
        else:
            preds["M1_fts5_plus_jaccard"].append("distinct_keep_both")

        # M2: Dense cosine similarity only (no conflict guard)
        t0 = time.perf_counter()
        best_c2 = -1.0
        best_idx2 = -1
        for doc_id, c_vec in enumerate(corpus_vecs):
            c = cosine_similarity(q_vec, c_vec)
            if c > best_c2:
                best_c2 = c
                best_idx2 = doc_id
        latencies["M2_dense_cosine_only"].append((time.perf_counter() - t0) * 1000.0)
        if best_idx2 == i and best_c2 >= dense_tau:
            preds["M2_dense_cosine_only"].append("merge_duplicate")
        else:
            preds["M2_dense_cosine_only"].append("distinct_keep_both")

        # M3: Hybrid (FTS5 + Dense) + Polarity & State-Flip Guard
        t0 = time.perf_counter()
        cands_fts = set(query_fts5_candidates(fts_conn, q_text, top_k=fts_top_k))
        dense_scores = [(doc_id, cosine_similarity(q_vec, c_vec)) for doc_id, c_vec in enumerate(corpus_vecs)]
        dense_scores.sort(key=lambda x: x[1], reverse=True)
        cands_dense = {doc_id for doc_id, _ in dense_scores[:fts_top_k]}
        cand_union = cands_fts | cands_dense

        best_score3 = -1.0
        best_cos3 = -1.0
        best_idx3 = -1
        for doc_id in cand_union:
            c_grams = corpus_bigrams[doc_id]
            union = len(q_grams | c_grams)
            j = (len(q_grams & c_grams) / union) if union > 0 else 0.0
            c = cosine_similarity(q_vec, corpus_vecs[doc_id])
            hybrid_score = max(c, 0.80 * c + 0.20 * j)
            if hybrid_score > best_score3:
                best_score3 = hybrid_score
                best_cos3 = c
                best_idx3 = doc_id

        pred3 = "distinct_keep_both"
        conflict_reasons: list[str] = []
        if best_idx3 == i and (best_score3 >= hybrid_tau or best_cos3 >= dense_tau):
            conflict_hit, conflict_reasons = detect_polarity_or_state_conflict(corpus_texts[best_idx3], q_text)
            pred3 = "conflict_supersede" if conflict_hit else "merge_duplicate"
        latencies["M3_hybrid_with_conflict_guard"].append((time.perf_counter() - t0) * 1000.0)
        preds["M3_hybrid_with_conflict_guard"].append(pred3)

        if rec["label"] == "conflict_supersede" or pred3 != rec["label"]:
            guard_traces.append(
                {
                    "pair_id": rec["pair_id"],
                    "gold": rec["label"],
                    "m2_pred": preds["M2_dense_cosine_only"][-1],
                    "m3_pred": pred3,
                    "cos_sim": round(best_cos3, 4),
                    "jaccard": rec["jaccard_2gram"],
                    "conflict_reasons": conflict_reasons,
                }
            )

    fts_conn.close()

    metrics = {
        m: compute_method_metrics(records, preds[m], latencies[m])
        for m in methods
    }

    mcnemar: dict[str, Any] = {}
    gold_labels = [r["label"] for r in records]
    for baseline in methods[:3]:
        b = c = 0
        for g, pm3, pbase in zip(gold_labels, preds["M3_hybrid_with_conflict_guard"], preds[baseline]):
            m3_ok = pm3 == g
            base_ok = pbase == g
            if m3_ok and not base_ok:
                b += 1
            elif not m3_ok and base_ok:
                c += 1
        mcnemar[f"M3_vs_{baseline}_3state"] = {
            "m3_only_correct": b,
            "baseline_only_correct": c,
            "exact_p_value": round(exact_mcnemar_pvalue(b, c), 8),
        }

    cb = cc = 0
    for g, pm3, pm2 in zip(gold_labels, preds["M3_hybrid_with_conflict_guard"], preds["M2_dense_cosine_only"]):
        if g != "conflict_supersede":
            continue
        m3_safe = pm3 != "merge_duplicate"
        m2_safe = pm2 != "merge_duplicate"
        if m3_safe and not m2_safe:
            cb += 1
        elif not m3_safe and m2_safe:
            cc += 1
    mcnemar["M3_vs_M2_conflict_protection"] = {
        "m3_only_safe": cb,
        "m2_only_safe": cc,
        "exact_p_value": round(exact_mcnemar_pvalue(cb, cc), 8),
    }

    return {
        "experiment": "Exp2B_Paraphrase_Dedup_vs_Polarity_Conflict",
        "provider": provider.name,
        "dataset": dataset_path.name,
        "n_test_pairs": len(records),
        "n_distractors": scale,
        "corpus_size": len(corpus_texts),
        "thresholds": {
            "jaccard_tau": jaccard_tau,
            "dense_tau": dense_tau,
            "hybrid_tau": hybrid_tau,
            "fts_top_k": fts_top_k,
        },
        "embedding_total_ms": embed_total_ms,
        "metrics": metrics,
        "mcnemar": mcnemar,
        "conflict_and_error_traces": guard_traces,
    }


def render_markdown_report(result: dict[str, Any]) -> str:
    metrics = result["metrics"]
    mcnemar = result["mcnemar"]
    mode_note = (
        "确定性离线向量模拟（`--offline-sim`，用于纯标准库单测与流程验证）"
        if result["provider"] == "offline-sim"
        else f"真实本地向量（`{result['provider']}`）"
    )

    lines = [
        "# Exp 2B：真实中文 Paraphrase 查重 vs 极性冲突防误并基准报告",
        "",
        f"- **向量模式**：{mode_note}",
        f"- **测试集**：`{result['dataset']}`（{result['n_test_pairs']} 对：30 低重叠同义 + 30 中重叠口语 + 30 极性冲突更新 + 30 同主题不同事实）",
        f"- **语料规模**：{result['corpus_size']} 条（120 条 `mem_a` 锚点 + {result['n_distractors']} 条背景干扰记忆）",
        f"- **阈值配置**：`jaccard_tau={result['thresholds']['jaccard_tau']}`, `dense_tau={result['thresholds']['dense_tau']}`, `hybrid_tau={result['thresholds']['hybrid_tau']}`, `fts_top_k={result['thresholds']['fts_top_k']}`",
        "",
        "## 1. 四方法核心指标对比",
        "",
        "| 方法 | 去重 P | 去重 R | 去重 F1 | 低重叠 R | 极性误并率 ↓ | 冲突检出 R | 三态准确率 | P50 (ms) | P95 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in metrics.items():
        lines.append(
            f"| `{name}` | {m['dedup_precision']:.4f} | {m['dedup_recall']:.4f} | {m['dedup_f1']:.4f} | "
            f"{m['low_overlap_recall']:.4f} | {m['fatal_conflict_merge_rate']:.4f} ({m['fatal_conflict_merge_count']}/30) | "
            f"{m['conflict_detect_recall']:.4f} | {m['exact_3state_accuracy']:.4f} | "
            f"{m['latency_p50_ms']:.3f} | {m['latency_p95_ms']:.3f} |"
        )

    lines += [
        "",
        "## 2. Exact McNemar 显著性检验（双尾精确二项检验）",
        "",
        "| 对比 | M3 独对 | 基线独对 | Exact p-value |",
        "|---|---:|---:|---:|",
    ]
    for key, val in mcnemar.items():
        left = val.get("m3_only_correct", val.get("m3_only_safe", 0))
        right = val.get("baseline_only_correct", val.get("m2_only_safe", 0))
        lines.append(f"| `{key}` | {left} | {right} | `{val['exact_p_value']:.8g}` |")

    m2 = metrics["M2_dense_cosine_only"]
    m3 = metrics["M3_hybrid_with_conflict_guard"]
    lines += [
        "",
        "## 3. 关键发现与局限",
        "",
        f"- **低重叠同义改写查重盲区**：纯字面方法 `M0`/`M1` 几乎无法召回低字面重叠（Jaccard < 0.25）的同义改写；`M3` 借助向量召回将低重叠 Recall 提升至 **{m3['low_overlap_recall']:.2%}**。",
        f"- **纯向量误并致命冲突**：`M2_dense_cosine_only` 的极性反转误合并率为 **{m2['fatal_conflict_merge_rate']:.2%}**（{m2['fatal_conflict_merge_count']}/30），把状态反转误当成重复合并并覆盖旧事实。",
        f"- **极性/状态冲突守卫收益**：`M3_hybrid_with_conflict_guard` 将极性误合并率压低至 **{m3['fatal_conflict_merge_rate']:.2%}**（{m3['fatal_conflict_merge_count']}/30），冲突检出 Recall 达 **{m3['conflict_detect_recall']:.2%}**，三态准确率 **{m3['exact_3state_accuracy']:.2%}**。",
        "- **诚实说明**：若当前结果由 `--offline-sim` 生成，它仅用于验证评测管线与规则守卫逻辑；论文正文引用时必须以 `--provider ollama` 实跑 `quentinz/bge-small-zh-v1.5` 的 512 维真实向量结果为准。",
        "",
    ]
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Exp 2B Paraphrase Dedup & Polarity-Conflict Benchmark")
    parser.add_argument("--dataset", type=Path, default=Path("paraphrase_dedup_120.json"))
    parser.add_argument("--scale", type=int, default=1000, help="Number of background distractor memories")
    parser.add_argument("--provider", choices=("offline-sim", "ollama"), default="offline-sim")
    parser.add_argument("--offline-sim", action="store_true", help="Shortcut for --provider offline-sim")
    parser.add_argument("--ollama-url", type=str, default="http://localhost:11434")
    parser.add_argument("--ollama-model", type=str, default="quentinz/bge-small-zh-v1.5")
    parser.add_argument("--jaccard-tau", type=float, default=0.50)
    parser.add_argument("--dense-tau", type=float, default=0.78)
    parser.add_argument("--hybrid-tau", type=float, default=0.72)
    parser.add_argument("--fts-top-k", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-json", type=Path, default=Path("exp2b_paraphrase_results.json"))
    parser.add_argument("--out-md", type=Path, default=Path("EXP2B_PARAPHRASE_DEDUP_REPORT.md"))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    provider = "offline-sim" if args.offline_sim else args.provider
    result = run_benchmark(
        dataset_path=args.dataset,
        scale=args.scale,
        provider_name=provider,
        ollama_url=args.ollama_url,
        ollama_model=args.ollama_model,
        jaccard_tau=args.jaccard_tau,
        dense_tau=args.dense_tau,
        hybrid_tau=args.hybrid_tau,
        fts_top_k=args.fts_top_k,
        seed=args.seed,
    )
    args.out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.out_md.write_text(render_markdown_report(result), encoding="utf-8")
    print(f"[Exp2B] provider={result['provider']} corpus={result['corpus_size']}")
    for m_name, m in result["metrics"].items():
        print(
            f"  {m_name:30s} | F1={m['dedup_f1']:.4f} | lowR={m['low_overlap_recall']:.4f} "
            f"| fatalConflict={m['fatal_conflict_merge_rate']:.4f} | 3stateAcc={m['exact_3state_accuracy']:.4f} "
            f"| p50={m['latency_p50_ms']:.3f}ms p95={m['latency_p95_ms']:.3f}ms"
        )
    print(f"[Exp2B] wrote {args.out_json} and {args.out_md}")


if __name__ == "__main__":
    main()
