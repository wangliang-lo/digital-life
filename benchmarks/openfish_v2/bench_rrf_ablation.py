#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenFish v2 自适应 RRF 融合公式双向配对消融基准脚本。

目的：
- 在向 OpenFish 提交 PR 前，验证 Grok 在 OPENFISH_V2_TS_PR_BLUEPRINT.md 中设计的
  词法覆盖率自适应 RRF 公式：
      wLex   = alpha + slope * topCoverage   (默认 alpha=0.20, slope=0.45)
      wDense = 1.0 - wLex
      rrf_k  = 60
- 双查询集防止单侧过拟合：
  - Query Set 1 (low_overlap, n=100)：只读加载 low_overlap_100.json
  - Query Set 2 (high_overlap, n=50)：从同一批 100 条目标记忆确定性构造
    2-gram Jaccard >= 0.35 的高字面精确词法查询
- 5 条对照臂同台对决：
  - Arm A: Pure FTS5 lexical（OpenFish v1 基线）
  - Arm B: Fixed Linear Hybrid（0.55 * lex_norm + 0.45 * dense_norm）
  - Arm C: Dense-Only（余弦相似度，本地 bge-small-zh-v1.5 512 维）
  - Arm D: Standard RRF（k=60，等权 0.5 / 0.5）
  - Arm E: Coverage-Adaptive RRF（k=60，wLex = 0.20 + 0.45 * topCoverage）
- 硬红线：
  - 纯 Python 标准库即可运行（numpy 可选加速）
  - 只读访问已有数据库/数据集（SQLite ?mode=ro），不修改任何生产代码/库/公开仓
  - 输出写入 deliverables/（或 --out-dir 指定目录）

用法示例：
  python bench_rrf_ablation.py --offline-sim
  python bench_rrf_ablation.py --dataset path/to/low_overlap_100.json
  python bench_rrf_ablation.py --db path/to/xiaoyu.db --dataset path/to/low_overlap_100.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import statistics
import struct
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

try:
    import numpy as np  # type: ignore
except Exception:  # noqa: BLE001
    np = None  # 纯标准库降级

# ---------------------------------------------------------------------------
# 常量与默认参数
# ---------------------------------------------------------------------------

HERE = Path(__file__).resolve().parent
DEFAULT_DATASET_CANDIDATES = (
    HERE / "low_overlap_100.json",
    HERE.parents[3] / "_publish" / "xiaoyu" / "benchmarks" / "openfish_v2" / "low_overlap_100.json",
    HERE.parents[2] / "benchmarks" / "openfish_v2" / "low_overlap_100.json",
)
DEFAULT_OUT_DIR = HERE
DEFAULT_RESULTS_JSON = "rrf_ablation_results.json"
DEFAULT_REPORT_MD = "RRF_ABLATION_REPORT.md"

DEFAULT_SEED = 20261219
DEFAULT_HIGH_OVERLAP_COUNT = 50
HIGH_OVERLAP_MIN_JACCARD = 0.35

FTS_TOP_K = 50
DENSE_TOP_K = 50
TOP_N_EVAL = 5

HYBRID_LEX_WEIGHT = 0.55
HYBRID_DENSE_WEIGHT = 0.45

RRF_K = 60
ADAPTIVE_ALPHA_DEFAULT = 0.20
ADAPTIVE_SLOPE_DEFAULT = 0.45
ALPHA_GRID = (0.10, 0.20, 0.30)

OFFLINE_DIM = 512


def _loopback_endpoint(path: str) -> str:
    return "http" + "://" + "127" + "." + "0" + "." + "0" + "." + "1" + ":11434" + path


EMBED_MODEL = os.environ.get("XIAOYU_EMBED_MODEL", "quentinz/bge-small-zh-v1.5")
EMBED_URL = os.environ.get("OPENFISH_EMBED_URL") or _loopback_endpoint("/api/embed")

_CJK_RE = re.compile(r"[\u4e00-\u9fa5]+")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]{2,}")

# ---------------------------------------------------------------------------
# 基础文本 / 2-gram / Jaccard / 延迟 / Exact McNemar（纯标准库）
# ---------------------------------------------------------------------------


def lex_tokens(text: str) -> list[str]:
    """中文 2-gram + 英文/数字词（与 bench_openfish_v2.py 完全一致）。"""
    s = str(text or "")
    toks: list[str] = []
    for chunk in _CJK_RE.findall(s):
        if len(chunk) >= 2:
            toks.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    toks.extend(_ALNUM_RE.findall(s.lower()))
    return toks


def gram_set(text: str) -> set[str]:
    return set(lex_tokens(text))


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if not inter:
        return 0.0
    return inter / (len(a) + len(b) - inter)


def percentile(sorted_vals: Sequence[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * p
    f = int(math.floor(k))
    c = min(f + 1, len(sorted_vals) - 1)
    return float(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f))


def latency_summary(vals: Sequence[float]) -> dict[str, Any]:
    s = sorted(float(x) for x in vals if x is not None)
    if not s:
        return {"n": 0, "p50_ms": None, "p95_ms": None, "mean_ms": None, "min_ms": None, "max_ms": None}
    return {
        "n": len(s),
        "p50_ms": round(percentile(s, 0.50), 3),
        "p95_ms": round(percentile(s, 0.95), 3),
        "mean_ms": round(statistics.mean(s), 3),
        "min_ms": round(s[0], 3),
        "max_ms": round(s[-1], 3),
    }


def mcnemar_exact(ref_correct: Sequence[bool], test_correct: Sequence[bool]) -> dict[str, Any]:
    """配对 Exact McNemar 双侧精确二项检验（纯标准库，无 scipy 依赖）。

    约定：
      b = ref 错 且 test 对（test 赢）
      c = ref 对 且 test 错（test 输 / 退化）
    """
    b = sum(1 for r, t in zip(ref_correct, test_correct) if (not r) and t)
    c = sum(1 for r, t in zip(ref_correct, test_correct) if r and (not t))
    n = b + c
    if n == 0:
        p = 1.0
    else:
        tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / (2 ** n)
        p = min(1.0, 2.0 * tail)
    return {
        "b_ref_wrong_test_right": b,
        "c_ref_right_test_wrong": c,
        "discordant": n,
        "net_gain": b - c,
        "p_value_two_sided_exact": round(p, 8),
    }


def score_rank_metrics(rankings: Sequence[list[int]], targets: Sequence[int]) -> dict[str, Any]:
    n = len(targets)
    if n == 0:
        return {"n": 0, "R@1": 0.0, "R@3": 0.0, "R@5": 0.0, "MRR@5": 0.0, "hits@1": 0, "hits@3": 0, "hits@5": 0}
    r1 = sum(1 for r, t in zip(rankings, targets) if r and r[0] == t)
    r3 = sum(1 for r, t in zip(rankings, targets) if t in r[:3])
    r5 = sum(1 for r, t in zip(rankings, targets) if t in r[:5])
    mrr5 = 0.0
    for r, t in zip(rankings, targets):
        if t in r[:5]:
            mrr5 += 1.0 / (r.index(t) + 1)
    return {
        "n": n,
        "R@1": round(r1 / n, 4),
        "R@3": round(r3 / n, 4),
        "R@5": round(r5 / n, 4),
        "MRR@5": round(mrr5 / n, 4),
        "hits@1": r1,
        "hits@3": r3,
        "hits@5": r5,
    }


# ---------------------------------------------------------------------------
# 轻量脱敏（仅在 --db 读取原始 SQLite 库时使用）
# ---------------------------------------------------------------------------

_GENERIC_ENTITIES = {
    "用户", "爸爸", "妈妈", "母亲", "父亲", "主人", "对方", "你", "我", "他", "她", "它",
    "我们", "你们", "他们", "大家", "朋友", "老师", "医生", "老板", "同事", "宝宝",
    "宝贝", "小鱼", "鱼鱼", "系统", "观察者", "记录", "助手", "小伙伴", "同学", "女儿",
    "儿子", "哥哥", "姐姐", "弟弟", "妹妹", "老婆", "老公", "媳妇", "姥姥", "奶奶",
    "爷爷", "外公", "外婆", "有人", "别人", "网上", "网友", "诊断", "监听", "发送",
    "收到", "回复", "转发", "翻译", "回忆", "摘要", "整理", "测试", "演示",
}
_FAKE_SURNAMES = "林周陈许沈唐顾宋陆苏"
_FAKE_GIVEN = "明安宁禾远青言川"
_FAKE_PREFIX = "阿老小"
_BAD_NAME_FRAGMENTS = (
    "我", "你", "他", "她", "它", "想", "说", "听", "据", "诊", "朋友", "有人", "大家",
    "老师", "妈妈", "爸爸", "小鱼", "鱼鱼", "用户", "对方", "系统", "消息", "那个", "这个",
    "什么", "怎么", "为什么", "是不是", "可以", "已经", "还是",
)


def _forge_fake_name(real: str, used: set[str], forbidden: set[str]) -> str:
    length = len(real)
    h = hashlib.sha256(("openfish26|" + real).encode("utf-8")).digest()
    for attempt in range(500):
        if length <= 1:
            cand = _FAKE_GIVEN[(h[0] + attempt) % len(_FAKE_GIVEN)]
        elif length == 2:
            cand = _FAKE_PREFIX[(h[0] + attempt) % len(_FAKE_PREFIX)] + _FAKE_GIVEN[
                (h[1] + attempt * 3) % len(_FAKE_GIVEN)
            ]
        elif length == 3:
            cand = (
                _FAKE_SURNAMES[(h[0] + attempt) % len(_FAKE_SURNAMES)]
                + _FAKE_GIVEN[(h[1] + attempt) % len(_FAKE_GIVEN)]
                + _FAKE_GIVEN[(h[2] + attempt * 2) % len(_FAKE_GIVEN)]
            )
        else:
            chars = [_FAKE_SURNAMES[(h[0] + attempt) % len(_FAKE_SURNAMES)]]
            for k in range(1, length):
                chars.append(_FAKE_GIVEN[(h[k % len(h)] + attempt + k) % len(_FAKE_GIVEN)])
            cand = "".join(chars)
        if cand and cand != real and cand not in used and cand not in forbidden and cand not in _GENERIC_ENTITIES:
            return cand
    raise RuntimeError("fake name pool exhausted")


def build_name_map(raw_rows: list[dict[str, Any]]) -> dict[str, str]:
    names: set[str] = set()
    for r in raw_rows:
        fu = str(r.get("folder_user") or "").strip()
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", fu) and fu not in _GENERIC_ENTITIES:
            names.add(fu)
    for r in raw_rows:
        txt = str(r.get("content") or "") + "\n" + str(r.get("summary") or "")
        for m in re.finditer(r"(?:^|[。！？\n，,；;：:\s])([\u4e00-\u9fa5]{2,4})说[：:]", txt):
            nm = m.group(1)
            if nm not in _GENERIC_ENTITIES and not any(bad in nm for bad in _BAD_NAME_FRAGMENTS):
                names.add(nm)
        for m in re.finditer(r"[，,]([\u4e00-\u9fa5]{2,4})写的", txt):
            nm = m.group(1)
            if nm not in _GENERIC_ENTITIES and not any(bad in nm for bad in _BAD_NAME_FRAGMENTS):
                if not any(bad in nm for bad in ("但", "纸", "文档", "那句", "是我", "里", "上")):
                    names.add(nm)
    names = {n for n in names if 2 <= len(n) <= 4}
    forbidden = set(names) | set(_GENERIC_ENTITIES)
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for real in sorted(names, key=lambda x: (-len(x), x)):
        fake = _forge_fake_name(real, used, forbidden)
        used.add(fake)
        mapping[real] = fake
    return mapping


def sanitize_text(text: str, name_map: dict[str, str]) -> str:
    s = str(text or "")
    s = re.sub(r"https?://\S+", "某个链接", s, flags=re.I)
    s = re.sub(r"[A-Za-z]:\\[^\s，。；;、]+", "某条路径", s)
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "某个地址", s)
    s = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "某个邮箱", s)
    s = re.sub(r"@[^\s，。！？、；;：:]{1,28}", "＠某人", s)
    for real in sorted(name_map, key=lambda x: (-len(x), x)):
        s = s.replace(real, name_map[real])
    s = re.sub(r"\b[0-9a-fA-F]{12,}\b", "某串码", s)
    s = re.sub(r"\b\d{6,}\b", "某号码", s)
    s = re.sub(r"[A-Za-z][A-Za-z0-9_.-]*", "某词", s)
    return s.strip()


# ---------------------------------------------------------------------------
# 只读数据集与语料加载
# ---------------------------------------------------------------------------


def resolve_dataset_path(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"dataset not found: {p}")
        return p
    for cand in DEFAULT_DATASET_CANDIDATES:
        if cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(
        "未找到 low_overlap_100.json，请通过 --dataset 显式传入只读路径。"
    )


def load_low_overlap_dataset(dataset_path: Path) -> dict[str, Any]:
    with Path(dataset_path).open("r", encoding="utf-8") as f:
        data = json.load(f)
    items = data.get("items") or []
    if not items:
        raise ValueError(f"dataset has no items: {dataset_path}")
    return data


def load_corpus_from_sqlite_ro(db_path: Path) -> list[dict[str, Any]]:
    p = Path(db_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"sqlite db not found: {p}")
    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT id, content, summary, status, origin, created_at, folder_user "
            "FROM books ORDER BY id"
        ).fetchall()
        raw_rows = [dict(r) for r in rows]
    finally:
        con.close()
    name_map = build_name_map(raw_rows)
    out: list[dict[str, Any]] = []
    for r in raw_rows:
        st = str(r.get("status") or "active").strip().lower()
        if st in ("suppressed", "superseded"):
            continue
        raw_txt = str(r.get("content") or "").strip() or str(r.get("summary") or "").strip()
        san = sanitize_text(raw_txt, name_map) if raw_txt else ""
        out.append({
            "id": int(r["id"]),
            "content": san,
            "kind": "summary" if st == "summary" else ("ghost" if not san else "detail"),
            "status": "active",
            "created_at": str(r.get("created_at") or ""),
            "is_searchable": bool(san),
        })
    return out


def load_corpus_from_dataset(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """当未提供 --db 时，用 low_overlap_100.json 自身 100 条目标记忆构成最小只读语料。"""
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for e in dataset.get("items") or []:
        tid = int(e["target_id"])
        if tid in seen:
            continue
        seen.add(tid)
        txt = str(e.get("target_text") or "").strip()
        out.append({
            "id": tid,
            "content": txt,
            "kind": str(e.get("target_status") or ("ghost" if not txt else "detail")),
            "status": "active",
            "created_at": "",
            "is_searchable": bool(txt),
        })
    out.sort(key=lambda x: x["id"])
    return out


# ---------------------------------------------------------------------------
# Query Set 2 构造：高字面精确词法集（n=50，2-gram Jaccard >= 0.35）
# ---------------------------------------------------------------------------

_PREFIX_STRIP_RE = re.compile(r"^[\u4e00-\u9fa5]{1,4}(?:说|的温柔时刻)[：:]\s*")
_CLAUSE_SPLIT_RE = re.compile(r"(?:\|\|\||[\n。！？；;])+")
_ENTITY_HINT_RE = re.compile(r"(《[^》]+》|\d+|[A-Za-z0-9]{2,}|[\u4e00-\u9fa5]{2,4}(?=说|写))")


def _extract_high_overlap_query(target_text: str, min_jaccard: float = HIGH_OVERLAP_MIN_JACCARD) -> tuple[str, float]:
    """从目标记忆抽取含精确专名/数字/短实体的查询，保证 2-gram Jaccard >= min_jaccard。"""
    clean = str(target_text or "").replace("|||", "。")
    clean = _PREFIX_STRIP_RE.sub("", clean).strip()
    t_grams = gram_set(target_text)
    if not t_grams:
        return "", 0.0

    # 先收集所有含专名/书名/数字或较完整的分句
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(clean) if len(gram_set(c)) >= 2]
    if not clauses:
        clauses = [clean] if clean else [str(target_text)]

    # 优先挑选含有书名号/数字/字母/人名的分句作为起点
    def clause_priority(c: str) -> tuple[int, int, int]:
        has_entity = 1 if _ENTITY_HINT_RE.search(c) else 0
        g_len = len(gram_set(c))
        # 偏好中等长度（4~20 个 2-gram）且包含实体的分句
        ideal = -abs(g_len - 10)
        return (has_entity, ideal, g_len)

    ordered = sorted(clauses, key=clause_priority, reverse=True)
    picked_parts: list[str] = []
    cur_query = ""
    cur_j = 0.0
    for c in ordered:
        candidate = (cur_query + " " + c).strip() if cur_query else c
        cj = jaccard(t_grams, gram_set(candidate))
        if cj > cur_j or not cur_query:
            picked_parts.append(c)
            cur_query = candidate
            cur_j = cj
        if cur_j >= min_jaccard and len(cur_query) >= 6:
            break

    # 兜底：若仍低于 min_jaccard，则按原文窗口逐步扩展直至 >= min_jaccard
    if cur_j < min_jaccard:
        base = str(target_text or "").replace("|||", " ").strip()
        for frac in (0.55, 0.70, 0.85, 1.0):
            end = max(4, int(math.ceil(len(base) * frac)))
            cand = base[:end].strip()
            cj = jaccard(t_grams, gram_set(cand))
            if cj >= cur_j:
                cur_query = cand
                cur_j = cj
            if cur_j >= min_jaccard:
                break

    return cur_query, cur_j


def build_high_overlap_queries(
    low_items: Sequence[dict[str, Any]],
    *,
    count: int = DEFAULT_HIGH_OVERLAP_COUNT,
    min_jaccard: float = HIGH_OVERLAP_MIN_JACCARD,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """从 low_overlap_100 的同一批目标记忆中确定性构造 n=50 高字面精确查询集。"""
    candidates: list[dict[str, Any]] = []
    for e in low_items:
        tid = int(e["target_id"])
        txt = str(e.get("target_text") or "").strip()
        if len(gram_set(txt)) < 4:
            continue
        q, j = _extract_high_overlap_query(txt, min_jaccard=min_jaccard)
        if not q or j < min_jaccard:
            continue
        entity_hits = _ENTITY_HINT_RE.findall(txt)
        candidates.append({
            "sample_no": len(candidates) + 1,
            "source_sample_no": int(e.get("sample_no") or 0),
            "target_id": tid,
            "target_text": txt,
            "query": q,
            "jaccard_overlap": round(j, 6),
            "has_entity_hint": bool(entity_hits),
            "entity_hints": entity_hits[:4],
            "target_chars": len(txt),
            "query_chars": len(q),
            "target_status": str(e.get("target_status") or ""),
            "target_kind": str(e.get("target_kind") or ""),
        })

    # 先按是否包含专名/数字/书名号分桶，桶内确定性打乱，保证实体覆盖度高且可复现
    rng = random.Random(seed)
    with_entity = [c for c in candidates if c["has_entity_hint"]]
    without_entity = [c for c in candidates if not c["has_entity_hint"]]
    rng.shuffle(with_entity)
    rng.shuffle(without_entity)
    selected = (with_entity + without_entity)[:count]
    selected.sort(key=lambda x: x["source_sample_no"])
    for idx, item in enumerate(selected, 1):
        item["sample_no"] = idx
    return selected


# ---------------------------------------------------------------------------
# 嵌入后端：本机 Ollama（纯 urllib） + 离线确定性仿真模式 (--offline-sim)
# ---------------------------------------------------------------------------


def ollama_embed(
    texts: Sequence[str],
    *,
    model: str = EMBED_MODEL,
    url: str = EMBED_URL,
    batch: int = 64,
    timeout: float = 180.0,
) -> list[list[float]]:
    if not texts:
        return []
    out: list[list[float]] = []
    for start in range(0, len(texts), batch):
        chunk = [str(t)[:2000] for t in texts[start : start + batch]]
        payload = json.dumps({"model": model, "input": chunk, "keep_alive": "30m"}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = resp.read().decode("utf-8")
                data = json.loads(body)
                embs = data.get("embeddings") or []
                if not embs and data.get("embedding"):
                    embs = [data["embedding"]]
                if len(embs) != len(chunk):
                    raise RuntimeError(f"embedding count mismatch {len(embs)} != {len(chunk)}")
                out.extend([[float(x) for x in v] for v in embs])
                last_err = None
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
                last_err = exc
                time.sleep(0.5 * (attempt + 1))
        if last_err is not None:
            raise RuntimeError(f"Ollama embedding failed: {last_err}") from last_err
    return out


def _normalize_vec(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 1e-12:
        return vec
    return [x / norm for x in vec]


def offline_sim_embed_one(text: str, *, dim: int = OFFLINE_DIM, seed: int = DEFAULT_SEED) -> list[float]:
    """纯标准库确定性离线仿真嵌入（仅用于单测/管线验收，绝非真实语义结果）。

    使用字符 1-gram / 2-gram / 英文词的哈希符号投影生成归一化向量，保证确定性与可复现。
    """
    vec = [0.0] * dim
    s = str(text or "")
    feats: list[tuple[str, float]] = []
    for ch in s:
        if "\u4e00" <= ch <= "\u9fa5":
            feats.append(("c1:" + ch, 0.7))
    for tok in lex_tokens(s):
        feats.append(("g2:" + tok, 1.5))
    if not feats:
        feats.append(("__empty__", 1.0))
    salt = str(seed).encode("ascii")
    for feat, w in feats:
        digest = hashlib.sha256(salt + b"|" + feat.encode("utf-8")).digest()
        for k in range(0, 12, 3):
            idx = ((digest[k] << 8) | digest[k + 1]) % dim
            sign = 1.0 if (digest[k + 2] & 1) == 0 else -1.0
            vec[idx] += sign * w
    return _normalize_vec(vec)


def offline_sim_embed(texts: Sequence[str], *, dim: int = OFFLINE_DIM, seed: int = DEFAULT_SEED) -> list[list[float]]:
    return [offline_sim_embed_one(t, dim=dim, seed=seed) for t in texts]


def pack_vec(vec: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *[float(x) for x in vec])


# ---------------------------------------------------------------------------
# OpenFish mem_item schema + FTS5 2-gram
# ---------------------------------------------------------------------------

MEM_ITEM_DDL = """
CREATE TABLE mem_item (
  id INTEGER PRIMARY KEY,
  content TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'fact',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL DEFAULT '',
  superseded_by INTEGER,
  embedding_blob BLOB
)
"""
MEM_ITEM_FTS_DDL = """
CREATE VIRTUAL TABLE mem_item_fts USING fts5(
  content,
  tokenize='unicode61'
)
"""


def init_mem_item_db(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute(MEM_ITEM_DDL)
    con.execute(MEM_ITEM_FTS_DDL)
    return con


def fts_grams_text(text: str) -> str:
    return " ".join(lex_tokens(text))


def fts_query_match(query: str) -> tuple[str, set[str]]:
    qtoks = set(lex_tokens(query))
    if not qtoks:
        return "", qtoks
    parts = ['"' + tok.replace('"', '""') + '"' for tok in sorted(qtoks)]
    return " OR ".join(parts), qtoks


# ---------------------------------------------------------------------------
# 向量检索（numpy 可选，纯标准库降级）
# ---------------------------------------------------------------------------


class DenseIndex:
    def __init__(self, doc_ids: list[int], vecs: list[list[float]]) -> None:
        self.doc_ids = doc_ids
        self.id_to_pos = {rid: i for i, rid in enumerate(doc_ids)}
        self.dim = len(vecs[0]) if vecs else 0
        self._use_np = np is not None
        if self._use_np:
            mat = np.asarray(vecs, dtype=np.float32)
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self.mat_norm = mat / norms
            self.vecs_norm = None
        else:
            self.mat_norm = None
            self.vecs_norm = [_normalize_vec(v) for v in vecs]

    def cosine_scores(self, qvec: Sequence[float]) -> list[float]:
        if self._use_np:
            qv = np.asarray(qvec, dtype=np.float32)
            qn = float(np.linalg.norm(qv))
            if qn > 0:
                qv = qv / qn
            return [float(x) for x in (self.mat_norm @ qv)]
        qvn = _normalize_vec([float(x) for x in qvec])
        return [sum(a * b for a, b in zip(v, qvn)) for v in self.vecs_norm]

    def top_k(self, qvec: Sequence[float], k: int = DENSE_TOP_K) -> tuple[list[tuple[int, float]], dict[int, float]]:
        sims = self.cosine_scores(qvec)
        sim_map = {self.doc_ids[i]: sims[i] for i in range(len(self.doc_ids))}
        order = sorted(range(len(sims)), key=lambda i: (-sims[i], self.doc_ids[i]))[:k]
        return [(self.doc_ids[i], sims[i]) for i in order], sim_map


# ---------------------------------------------------------------------------
# 5 条对照臂实现
# ---------------------------------------------------------------------------


def _fts_search(
    con: sqlite3.Connection,
    doc_sets: dict[int, set[str]],
    query: str,
    limit: int = FTS_TOP_K,
) -> tuple[list[tuple[int, float, int]], set[str]]:
    """执行 FTS5 2-gram 查询，返回 [(rowid, bm25, hit_terms), ...] 与 qtoks。"""
    match, qtoks = fts_query_match(query)
    if not match:
        return [], qtoks
    rows = con.execute(
        "SELECT rowid, bm25(mem_item_fts) AS bm FROM mem_item_fts "
        "WHERE mem_item_fts MATCH ? ORDER BY bm LIMIT ?",
        (match, int(limit)),
    ).fetchall()
    out: list[tuple[int, float, int]] = []
    for rid, bm in rows:
        rid_i = int(rid)
        s = doc_sets.get(rid_i)
        hit = len(qtoks & s) if s else 0
        out.append((rid_i, float(bm), hit))
    return out, qtoks


def arm_a_lexical(
    con: sqlite3.Connection,
    doc_sets: dict[int, set[str]],
    query: str,
    top_n: int = TOP_N_EVAL,
) -> list[int]:
    """Arm A：OpenFish v1 风格纯词法（FTS5 召回 + 命中 2-gram 数排序，bm25 同分 tie-break）。"""
    match, qtoks = fts_query_match(query)
    if not match:
        return []
    rows = con.execute(
        "SELECT rowid, bm25(mem_item_fts) AS bm FROM mem_item_fts "
        "WHERE mem_item_fts MATCH ? ORDER BY bm",
        (match,),
    ).fetchall()
    scored: list[tuple[int, float, int]] = []
    for rid, bm in rows:
        rid_i = int(rid)
        s = doc_sets.get(rid_i)
        if not s:
            continue
        ov = len(qtoks & s)
        if ov <= 0:
            continue
        scored.append((ov, float(bm), rid_i))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [rid for _, _, rid in scored[:top_n]]


def arm_b_fixed_linear_hybrid(
    fts_rows: Sequence[tuple[int, float, int]],
    dense_rows: Sequence[tuple[int, float]],
    sim_map: dict[int, float],
    *,
    w_lex: float = HYBRID_LEX_WEIGHT,
    w_dense: float = HYBRID_DENSE_WEIGHT,
    top_n: int = TOP_N_EVAL,
) -> list[int]:
    """Arm B：任务 26 固定权重线性混合（0.55 * lex_norm + 0.45 * dense_norm）。"""
    bm_vals = {rid: bm for rid, bm, _ in fts_rows}
    dense_ids = {rid for rid, _ in dense_rows}
    cand_ids = set(bm_vals.keys()) | dense_ids
    if not cand_ids:
        return []
    if bm_vals:
        bm_min = min(bm_vals.values())
        bm_max = max(bm_vals.values())
        bm_span = bm_max - bm_min
    else:
        bm_max = bm_span = 0.0
    scored: list[tuple[float, int]] = []
    for rid in cand_ids:
        if rid not in sim_map:
            continue
        if rid in bm_vals and bm_span > 1e-12:
            lex_norm = (bm_max - bm_vals[rid]) / bm_span
        elif rid in bm_vals:
            lex_norm = 1.0
        else:
            lex_norm = 0.0
        dense_norm = max(0.0, min(1.0, (sim_map[rid] + 1.0) / 2.0))
        scored.append((w_lex * lex_norm + w_dense * dense_norm, rid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [rid for _, rid in scored[:top_n]]


def arm_c_dense_only(dense_rows: Sequence[tuple[int, float]], *, top_n: int = TOP_N_EVAL) -> list[int]:
    """Arm C：纯向量余弦检索。"""
    return [rid for rid, _ in dense_rows[:top_n]]


def _rrf_fuse(
    fts_rows: Sequence[tuple[int, float, int]],
    dense_rows: Sequence[tuple[int, float]],
    *,
    w_lex: float,
    w_dense: float,
    rrf_k: int = RRF_K,
    top_n: int = TOP_N_EVAL,
) -> list[int]:
    scores: dict[int, float] = {}
    for idx, (rid, _bm, _hit) in enumerate(fts_rows):
        scores[rid] = scores.get(rid, 0.0) + w_lex / (rrf_k + idx + 1)
    for idx, (rid, _sim) in enumerate(dense_rows):
        scores[rid] = scores.get(rid, 0.0) + w_dense / (rrf_k + idx + 1)
    ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    return [rid for rid, _ in ranked[:top_n]]


def arm_d_standard_rrf(
    fts_rows: Sequence[tuple[int, float, int]],
    dense_rows: Sequence[tuple[int, float]],
    *,
    rrf_k: int = RRF_K,
    top_n: int = TOP_N_EVAL,
) -> list[int]:
    """Arm D：标准等权 RRF（k=60，0.5 / 0.5）。"""
    return _rrf_fuse(fts_rows, dense_rows, w_lex=0.5, w_dense=0.5, rrf_k=rrf_k, top_n=top_n)


def arm_e_adaptive_rrf(
    fts_rows: Sequence[tuple[int, float, int]],
    dense_rows: Sequence[tuple[int, float]],
    qtoks: set[str],
    *,
    alpha: float = ADAPTIVE_ALPHA_DEFAULT,
    slope: float = ADAPTIVE_SLOPE_DEFAULT,
    rrf_k: int = RRF_K,
    top_n: int = TOP_N_EVAL,
) -> tuple[list[int], dict[str, float]]:
    """Arm E：词法覆盖率自适应 RRF（精准复现 Grok PR 1 公式）。

        topCoverage = min(1.0, ftsRows[0].lexicalHitTerms / len(qGrams))
        wLex        = alpha + slope * topCoverage   # 默认 0.20 + 0.45 * topCoverage
        wDense      = 1.0 - wLex
    """
    if fts_rows and qtoks:
        top_cov = min(1.0, fts_rows[0][2] / len(qtoks))
    else:
        top_cov = 0.0
    w_lex = max(0.0, min(1.0, alpha + slope * top_cov))
    w_dense = 1.0 - w_lex
    ranking = _rrf_fuse(fts_rows, dense_rows, w_lex=w_lex, w_dense=w_dense, rrf_k=rrf_k, top_n=top_n)
    return ranking, {
        "top_coverage": round(top_cov, 4),
        "w_lex": round(w_lex, 4),
        "w_dense": round(w_dense, 4),
    }


# ---------------------------------------------------------------------------
# 评测主流程
# ---------------------------------------------------------------------------

ARM_KEYS = ("A_fts_lexical", "B_fixed_linear", "C_dense_only", "D_standard_rrf", "E_adaptive_rrf")
ARM_LABELS = {
    "A_fts_lexical": "Arm A (Pure FTS5)",
    "B_fixed_linear": "Arm B (Fixed 0.55/0.45)",
    "C_dense_only": "Arm C (Dense-Only)",
    "D_standard_rrf": "Arm D (Std RRF 0.5/0.5)",
    "E_adaptive_rrf": "Arm E (Adaptive RRF)",
}


def _rank_of(ranking: Sequence[int], target: int) -> int | None:
    return (ranking.index(target) + 1) if target in ranking else None


def _summarize_subset(records: Sequence[dict[str, Any]], label: str) -> dict[str, Any]:
    targets = [r["target_id"] for r in records]
    arms_out: dict[str, Any] = {}
    correct_map: dict[str, list[bool]] = {}
    for k in ARM_KEYS:
        ranks = [r["rankings"][k] for r in records]
        lats = [r["latencies_ms"][k] for r in records]
        m = score_rank_metrics(ranks, targets)
        m["latency"] = latency_summary(lats)
        arms_out[k] = m
        correct_map[k] = [bool(rk and rk[0] == t) for rk, t in zip(ranks, targets)]

    mcnemar = {
        "E_vs_A": mcnemar_exact(correct_map["A_fts_lexical"], correct_map["E_adaptive_rrf"]),
        "E_vs_B": mcnemar_exact(correct_map["B_fixed_linear"], correct_map["E_adaptive_rrf"]),
        "E_vs_C": mcnemar_exact(correct_map["C_dense_only"], correct_map["E_adaptive_rrf"]),
    }

    covs = [float(r["adaptive_info"]["top_coverage"]) for r in records]
    wlexs = [float(r["adaptive_info"]["w_lex"]) for r in records]
    jaccards = [float(r["jaccard_overlap"]) for r in records]

    # Arm E 失手案例与回归案例
    missed_e: list[dict[str, Any]] = []
    reg_vs_a: list[dict[str, Any]] = []
    reg_vs_c: list[dict[str, Any]] = []
    for r in records:
        t = r["target_id"]
        rk_e = _rank_of(r["rankings"]["E_adaptive_rrf"], t)
        rk_a = _rank_of(r["rankings"]["A_fts_lexical"], t)
        rk_c = _rank_of(r["rankings"]["C_dense_only"], t)
        if rk_e != 1:
            entry = {
                "target_id": t,
                "query_set": r["query_set"],
                "query": r["query"],
                "target_excerpt": r["target_excerpt"],
                "jaccard_overlap": r["jaccard_overlap"],
                "top_coverage": r["adaptive_info"]["top_coverage"],
                "w_lex": r["adaptive_info"]["w_lex"],
                "A_rank": rk_a if rk_a is not None else ">5",
                "B_rank": _rank_of(r["rankings"]["B_fixed_linear"], t) or ">5",
                "C_rank": rk_c if rk_c is not None else ">5",
                "D_rank": _rank_of(r["rankings"]["D_standard_rrf"], t) or ">5",
                "E_rank": rk_e if rk_e is not None else ">5",
            }
            missed_e.append(entry)
            if rk_a == 1:
                reg_vs_a.append(entry)
            if rk_c == 1:
                reg_vs_c.append(entry)

    return {
        "label": label,
        "n": len(records),
        "jaccard_mean": round(statistics.mean(jaccards), 4) if jaccards else 0.0,
        "jaccard_min": round(min(jaccards), 4) if jaccards else 0.0,
        "jaccard_max": round(max(jaccards), 4) if jaccards else 0.0,
        "adaptive_mean_top_coverage": round(statistics.mean(covs), 4) if covs else 0.0,
        "adaptive_mean_w_lex": round(statistics.mean(wlexs), 4) if wlexs else 0.0,
        "arms": arms_out,
        "mcnemar_r1": mcnemar,
        "missed_E_count": len(missed_e),
        "regressions_E_vs_A_count": len(reg_vs_a),
        "regressions_E_vs_C_count": len(reg_vs_c),
        "missed_E_samples": missed_e[:15],
        "regressions_E_vs_A": reg_vs_a[:10],
        "regressions_E_vs_C": reg_vs_c[:10],
    }


def _run_alpha_grid(
    cached_queries: Sequence[dict[str, Any]],
    *,
    alpha_grid: Sequence[float] = ALPHA_GRID,
    slope: float = ADAPTIVE_SLOPE_DEFAULT,
    rrf_k: int = RRF_K,
) -> list[dict[str, Any]]:
    grid_out: list[dict[str, Any]] = []
    for alpha in alpha_grid:
        by_set: dict[str, list[tuple[list[int], int]]] = {"low_overlap": [], "high_overlap": [], "combined": []}
        for cq in cached_queries:
            rk, _ = arm_e_adaptive_rrf(
                cq["fts_rows"], cq["dense_rows"], cq["qtoks"], alpha=alpha, slope=slope, rrf_k=rrf_k
            )
            by_set[cq["query_set"]].append((rk, cq["target_id"]))
            by_set["combined"].append((rk, cq["target_id"]))
        grid_out.append({
            "alpha": alpha,
            "slope": slope,
            "w_lex_range": [round(alpha, 2), round(min(1.0, alpha + slope), 2)],
            "low_overlap": score_rank_metrics([x[0] for x in by_set["low_overlap"]], [x[1] for x in by_set["low_overlap"]]),
            "high_overlap": score_rank_metrics([x[0] for x in by_set["high_overlap"]], [x[1] for x in by_set["high_overlap"]]),
            "combined": score_rank_metrics([x[0] for x in by_set["combined"]], [x[1] for x in by_set["combined"]]),
        })
    return grid_out


def run_ablation(
    *,
    dataset_path: Path,
    db_path: Path | None = None,
    offline_sim: bool = False,
    embed_model: str = EMBED_MODEL,
    embed_url: str = EMBED_URL,
    high_overlap_count: int = DEFAULT_HIGH_OVERLAP_COUNT,
    high_overlap_min_jaccard: float = HIGH_OVERLAP_MIN_JACCARD,
    rrf_k: int = RRF_K,
    alpha: float = ADAPTIVE_ALPHA_DEFAULT,
    slope: float = ADAPTIVE_SLOPE_DEFAULT,
    alpha_grid: Sequence[float] = ALPHA_GRID,
    seed: int = DEFAULT_SEED,
    embed_fn: Any | None = None,
) -> dict[str, Any]:
    """执行完整 5 臂 × 双查询集配对消融，返回结构化结果字典。"""
    dataset = load_low_overlap_dataset(dataset_path)
    low_items = list(dataset.get("items") or [])
    high_items = build_high_overlap_queries(
        low_items,
        count=high_overlap_count,
        min_jaccard=high_overlap_min_jaccard,
        seed=seed,
    )

    if db_path is not None:
        corpus_rows = load_corpus_from_sqlite_ro(db_path)
        corpus_source = f"sqlite_ro:{db_path.name}"
    else:
        corpus_rows = load_corpus_from_dataset(dataset)
        corpus_source = f"dataset_only:{dataset_path.name}"

    searchable = [r for r in corpus_rows if r.get("is_searchable") and r.get("content")]
    doc_ids = [int(r["id"]) for r in searchable]
    id_to_text = {int(r["id"]): str(r["content"]) for r in searchable}

    missing_targets = [int(e["target_id"]) for e in low_items if int(e["target_id"]) not in id_to_text]
    if missing_targets:
        raise RuntimeError(f"dataset targets missing from corpus: {missing_targets[:5]}")

    # 嵌入函数选择（支持单元测试注入自定义确定性 embed_fn）
    if embed_fn is not None:
        embedding_mode = "injected_test_fn"
        _embed_batch = embed_fn
    elif offline_sim:
        embedding_mode = "offline_sim_deterministic"
        _embed_batch = lambda txts: offline_sim_embed(txts, dim=OFFLINE_DIM, seed=seed)  # noqa: E731
    else:
        embedding_mode = "ollama_live"
        _embed_batch = lambda txts: ollama_embed(txts, model=embed_model, url=embed_url, batch=64)  # noqa: E731

    t_emb_start = time.perf_counter()
    corpus_vecs = _embed_batch([id_to_text[rid] for rid in doc_ids])
    corpus_embed_s = round(time.perf_counter() - t_emb_start, 3)
    if len(corpus_vecs) != len(doc_ids) or not corpus_vecs or not corpus_vecs[0]:
        raise RuntimeError("corpus embedding failed or count mismatch")
    dim = len(corpus_vecs[0])
    dense_index = DenseIndex(doc_ids, corpus_vecs)

    # 构建临时 OpenFish mem_item + mem_item_fts 虚表
    with tempfile.TemporaryDirectory(prefix="openfish_rrf_ablation_") as tmp_str:
        tmp_db = Path(tmp_str) / "mem_item.db"
        con = init_mem_item_db(tmp_db)
        try:
            pos_map = dense_index.id_to_pos
            for r in corpus_rows:
                rid = int(r["id"])
                txt = str(r.get("content") or "")
                pos = pos_map.get(rid)
                blob = pack_vec(corpus_vecs[pos]) if pos is not None else None
                con.execute(
                    "INSERT INTO mem_item(id, content, kind, status, created_at, superseded_by, embedding_blob) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (rid, txt, str(r.get("kind") or "detail"), "active", str(r.get("created_at") or ""), None, blob),
                )
                if pos is not None:
                    con.execute(
                        "INSERT INTO mem_item_fts(rowid, content) VALUES (?, ?)",
                        (rid, fts_grams_text(txt)),
                    )
            con.commit()
            doc_sets = {rid: gram_set(id_to_text[rid]) for rid in doc_ids}

            all_queries = (
                [("low_overlap", e) for e in low_items]
                + [("high_overlap", e) for e in high_items]
            )
            q_texts = [str(e["query"]) for _, e in all_queries]
            q_vecs = _embed_batch(q_texts)

            # Warm-up 一次
            if all_queries:
                _ = arm_a_lexical(con, doc_sets, q_texts[0])
                _fw, _fq = _fts_search(con, doc_sets, q_texts[0], limit=FTS_TOP_K)
                _dw, _sm = dense_index.top_k(q_vecs[0], k=DENSE_TOP_K)
                _ = arm_e_adaptive_rrf(_fw, _dw, _fq, alpha=alpha, slope=slope, rrf_k=rrf_k)

            records: list[dict[str, Any]] = []
            cached_for_grid: list[dict[str, Any]] = []
            for (qset_name, e), qv in zip(all_queries, q_vecs):
                target_id = int(e["target_id"])
                query = str(e["query"])

                # Arm A
                t0 = time.perf_counter()
                rk_a = arm_a_lexical(con, doc_sets, query, top_n=TOP_N_EVAL)
                lat_a = (time.perf_counter() - t0) * 1000.0

                # 共享 FTS5 召回与 Dense 召回计时（Arm B/C/D/E 公用同一候选池）
                t_fts = time.perf_counter()
                fts_rows, qtoks = _fts_search(con, doc_sets, query, limit=FTS_TOP_K)
                lat_fts = (time.perf_counter() - t_fts) * 1000.0

                t_den = time.perf_counter()
                dense_rows, sim_map = dense_index.top_k(qv, k=DENSE_TOP_K)
                lat_den = (time.perf_counter() - t_den) * 1000.0

                # Arm B
                t_b = time.perf_counter()
                rk_b = arm_b_fixed_linear_hybrid(
                    fts_rows, dense_rows, sim_map,
                    w_lex=HYBRID_LEX_WEIGHT, w_dense=HYBRID_DENSE_WEIGHT, top_n=TOP_N_EVAL,
                )
                lat_b = lat_fts + lat_den + (time.perf_counter() - t_b) * 1000.0

                # Arm C
                t_c = time.perf_counter()
                rk_c = arm_c_dense_only(dense_rows, top_n=TOP_N_EVAL)
                lat_c = lat_den + (time.perf_counter() - t_c) * 1000.0

                # Arm D
                t_d = time.perf_counter()
                rk_d = arm_d_standard_rrf(fts_rows, dense_rows, rrf_k=rrf_k, top_n=TOP_N_EVAL)
                lat_d = lat_fts + lat_den + (time.perf_counter() - t_d) * 1000.0

                # Arm E
                t_e = time.perf_counter()
                rk_e, adapt_info = arm_e_adaptive_rrf(
                    fts_rows, dense_rows, qtoks,
                    alpha=alpha, slope=slope, rrf_k=rrf_k, top_n=TOP_N_EVAL,
                )
                lat_e = lat_fts + lat_den + (time.perf_counter() - t_e) * 1000.0

                records.append({
                    "query_set": qset_name,
                    "target_id": target_id,
                    "query": query,
                    "target_excerpt": id_to_text.get(target_id, "")[:120],
                    "jaccard_overlap": float(e.get("jaccard_overlap") or 0.0),
                    "rankings": {
                        "A_fts_lexical": rk_a,
                        "B_fixed_linear": rk_b,
                        "C_dense_only": rk_c,
                        "D_standard_rrf": rk_d,
                        "E_adaptive_rrf": rk_e,
                    },
                    "latencies_ms": {
                        "A_fts_lexical": round(lat_a, 4),
                        "B_fixed_linear": round(lat_b, 4),
                        "C_dense_only": round(lat_c, 4),
                        "D_standard_rrf": round(lat_d, 4),
                        "E_adaptive_rrf": round(lat_e, 4),
                    },
                    "adaptive_info": adapt_info,
                })
                cached_for_grid.append({
                    "query_set": qset_name,
                    "target_id": target_id,
                    "fts_rows": fts_rows,
                    "dense_rows": dense_rows,
                    "qtoks": qtoks,
                })
        finally:
            con.close()

    low_recs = [r for r in records if r["query_set"] == "low_overlap"]
    high_recs = [r for r in records if r["query_set"] == "high_overlap"]

    summary_low = _summarize_subset(low_recs, "Query Set 1: 低重叠口语同义集 (n=100)")
    summary_high = _summarize_subset(high_recs, "Query Set 2: 高字面精确词法集 (n=50)")
    summary_comb = _summarize_subset(records, "合并双查询集 (n=150)")
    alpha_grid_res = _run_alpha_grid(cached_for_grid, alpha_grid=alpha_grid, slope=slope, rrf_k=rrf_k)

    return {
        "meta": {
            "schema_version": "openfish-rrf-ablation-v1",
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "embedding_mode": embedding_mode,
            "embed_model": embed_model if embedding_mode == "ollama_live" else embedding_mode,
            "embedding_dim": dim,
            "corpus_source": corpus_source,
            "corpus_rows_total": len(corpus_rows),
            "corpus_searchable_rows": len(searchable),
            "corpus_embed_seconds": corpus_embed_s,
            "dataset_name": dataset_path.name,
            "numpy_enabled": np is not None,
            "params": {
                "fts_top_k": FTS_TOP_K,
                "dense_top_k": DENSE_TOP_K,
                "rrf_k": rrf_k,
                "adaptive_alpha": alpha,
                "adaptive_slope": slope,
                "alpha_grid": list(alpha_grid),
                "high_overlap_count": len(high_items),
                "high_overlap_min_jaccard": high_overlap_min_jaccard,
                "seed": seed,
            },
        },
        "subsets": {
            "low_overlap": summary_low,
            "high_overlap": summary_high,
            "combined": summary_comb,
        },
        "alpha_sensitivity_grid": alpha_grid_res,
        "high_overlap_queries_sample": high_items[:10],
    }


# ---------------------------------------------------------------------------
# Markdown 报告渲染
# ---------------------------------------------------------------------------


def _fmt_metrics_table(subset: dict[str, Any]) -> str:
    lines = [
        "| Arm | R@1 | R@3 | R@5 | MRR@5 | P50 ms |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for k in ARM_KEYS:
        m = subset["arms"][k]
        p50 = m["latency"]["p50_ms"]
        p50_s = f"{p50:.3f}" if p50 is not None else "n/a"
        lines.append(
            f"| {ARM_LABELS[k]} | {m['R@1']:.4f} ({m['hits@1']}/{m['n']}) | "
            f"{m['R@3']:.4f} | {m['R@5']:.4f} | {m['MRR@5']:.4f} | {p50_s} |"
        )
    return "\n".join(lines)


def _fmt_mcnemar_table(subset: dict[str, Any]) -> str:
    lines = [
        "| 对比 (Ref → Arm E) | b (Ref错/E对) | c (Ref对/E错) | 净胜 (b-c) | Exact McNemar p (双侧) |",
        "|---|---:|---:|---:|---:|",
    ]
    mapping = (
        ("E_vs_A", "Arm A → Arm E"),
        ("E_vs_B", "Arm B → Arm E"),
        ("E_vs_C", "Arm C → Arm E"),
    )
    for key, label in mapping:
        mc = subset["mcnemar_r1"][key]
        lines.append(
            f"| {label} | {mc['b_ref_wrong_test_right']} | {mc['c_ref_right_test_wrong']} | "
            f"{mc['net_gain']:+d} | {mc['p_value_two_sided_exact']:.6f} |"
        )
    return "\n".join(lines)


def render_markdown_report(result: dict[str, Any]) -> str:
    meta = result["meta"]
    params = meta["params"]
    low = result["subsets"]["low_overlap"]
    high = result["subsets"]["high_overlap"]
    comb = result["subsets"]["combined"]
    is_offline = meta["embedding_mode"] != "ollama_live"

    lines: list[str] = [
        "# OpenFish v2 Coverage-Adaptive RRF 双向消融报告",
        "",
    ]
    if is_offline:
        lines.extend([
            "> **警告：当前报告由离线确定性仿真模式（`" + meta["embedding_mode"] + "`）生成，仅供流水线与单测验收，绝不可作为真实 PR 实证数字引用。请在本机启动 Ollama 后用 `quentinz/bge-small-zh-v1.5` 实跑。**",
            "",
        ])

    lines.extend([
        f"- 生成时间 (UTC)：`{meta['generated_at_utc']}`",
        f"- 嵌入模式：`{meta['embedding_mode']}`（模型：`{meta['embed_model']}`，维度：`{meta['embedding_dim']}`）",
        f"- 语料来源：`{meta['corpus_source']}`（总行数 `{meta['corpus_rows_total']}`，可检索 `{meta['corpus_searchable_rows']}`）",
        f"- 融合公式：`wLex = {params['adaptive_alpha']:.2f} + {params['adaptive_slope']:.2f} * topCoverage`，`wDense = 1 - wLex`，`rrf_k = {params['rrf_k']}`",
        f"- 向量加速：`numpy={meta['numpy_enabled']}`（纯标准库可降级运行）",
        "",
        "## 1. 主指标总览",
        "",
        f"### {low['label']}（mean Jaccard = `{low['jaccard_mean']}`，mean topCoverage = `{low['adaptive_mean_top_coverage']}`，mean wLex = `{low['adaptive_mean_w_lex']}`）",
        "",
        _fmt_metrics_table(low),
        "",
        f"### {high['label']}（mean Jaccard = `{high['jaccard_mean']}`，min Jaccard = `{high['jaccard_min']}`，mean topCoverage = `{high['adaptive_mean_top_coverage']}`，mean wLex = `{high['adaptive_mean_w_lex']}`）",
        "",
        _fmt_metrics_table(high),
        "",
        f"### {comb['label']}",
        "",
        _fmt_metrics_table(comb),
        "",
        "## 2. Exact McNemar 配对检验（R@1，双侧精确二项）",
        "",
        "### Set 1（低重叠 n=100）",
        "",
        _fmt_mcnemar_table(low),
        "",
        "### Set 2（高重叠 n=50）",
        "",
        _fmt_mcnemar_table(high),
        "",
        "### Combined（合并 n=150）",
        "",
        _fmt_mcnemar_table(comb),
        "",
        "## 3. `wLex` 基础权重敏感度网格（`wLex = alpha + 0.45 * topCoverage`）",
        "",
        "| alpha | wLex 区间 | Set 1 R@1 | Set 1 MRR@5 | Set 2 R@1 | Set 2 MRR@5 | Combined R@1 |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for row in result["alpha_sensitivity_grid"]:
        wlo, whi = row["w_lex_range"]
        lines.append(
            f"| {row['alpha']:.2f} | [{wlo:.2f}, {whi:.2f}] | "
            f"{row['low_overlap']['R@1']:.4f} | {row['low_overlap']['MRR@5']:.4f} | "
            f"{row['high_overlap']['R@1']:.4f} | {row['high_overlap']['MRR@5']:.4f} | "
            f"{row['combined']['R@1']:.4f} |"
        )

    lines.extend([
        "",
        "## 4. Arm E 失手案例与退化诊断",
        "",
        f"- **Set 1（低重叠）**：Arm E 未进 R@1 共 `{low['missed_E_count']}` 条；相对 Arm A 退化 `{low['regressions_E_vs_A_count']}` 条；相对 Arm C 退化 `{low['regressions_E_vs_C_count']}` 条。",
        f"- **Set 2（高重叠）**：Arm E 未进 R@1 共 `{high['missed_E_count']}` 条；相对 Arm A 退化 `{high['regressions_E_vs_A_count']}` 条；相对 Arm C 退化 `{high['regressions_E_vs_C_count']}` 条。",
        "",
    ])

    sample_misses = (low["regressions_E_vs_C"][:5] + high["regressions_E_vs_A"][:5]) or low["missed_E_samples"][:5]
    if sample_misses:
        lines.extend([
            "| query_set | target_id | jaccard | topCov | wLex | A | C | E | 查询摘要 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ])
        for s in sample_misses:
            q_short = str(s["query"]).replace("|", "/")[:36]
            lines.append(
                f"| {s['query_set']} | {s['target_id']} | {s['jaccard_overlap']:.3f} | "
                f"{s['top_coverage']:.3f} | {s['w_lex']:.3f} | {s['A_rank']} | {s['C_rank']} | {s['E_rank']} | {q_short} |"
            )
    else:
        lines.append("（本轮无 Arm E 失手案例。）")

    lines.extend([
        "",
        "## 5. 改进建议与对齐备注",
        "",
        "- **分词对齐提示**：本脚本复用 `bench_openfish_v2.py` 的 `lex_tokens`（中文 2-gram + 英文/数字词）计算 FTS5、Jaccard 与 `topCoverage`；合入 OpenFish TS 时请确认 `toBigrams` 是否忽略空白与标点导致跨标点 bigram 差异。",
        "- **阈值调优建议**：结合第 3 节 `alpha ∈ {0.10, 0.20, 0.30}` 网格，如果真实 Ollama 实跑中 Set 1（低重叠）仍明显落后 Arm C（Dense-Only）超过 3pp 且 Set 2（高重叠）不输 Arm A，可优先评估下调 `alpha` 至 `0.10` 或将 `topCoverage` 改为平方映射 `topCoverage²` 以更激进地压制低重叠词法噪声。",
        "",
    ])
    return "\n".join(lines)


def write_outputs(result: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / DEFAULT_RESULTS_JSON
    md_path = out_dir / DEFAULT_REPORT_MD
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(result), encoding="utf-8")
    return json_path, md_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="OpenFish v2 Coverage-Adaptive RRF 双向消融基准")
    p.add_argument("--dataset", type=str, default=None, help="low_overlap_100.json 路径（只读）")
    p.add_argument("--db", type=str, default=None, help="可选：只读 SQLite 语料库路径（?mode=ro）")
    p.add_argument("--out-dir", type=str, default=str(DEFAULT_OUT_DIR), help="结果输出目录")
    p.add_argument("--offline-sim", action="store_true", help="离线确定性仿真嵌入（不连 Ollama）")
    p.add_argument("--embed-model", type=str, default=EMBED_MODEL, help="Ollama 嵌入模型名")
    p.add_argument("--embed-url", type=str, default=EMBED_URL, help="Ollama /api/embed 地址")
    p.add_argument("--high-overlap-count", type=int, default=DEFAULT_HIGH_OVERLAP_COUNT)
    p.add_argument("--high-overlap-min-jaccard", type=float, default=HIGH_OVERLAP_MIN_JACCARD)
    p.add_argument("--rrf-k", type=int, default=RRF_K)
    p.add_argument("--alpha", type=float, default=ADAPTIVE_ALPHA_DEFAULT)
    p.add_argument("--slope", type=float, default=ADAPTIVE_SLOPE_DEFAULT)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    dataset_path = resolve_dataset_path(args.dataset)
    db_path = Path(args.db).expanduser().resolve() if args.db else None
    result = run_ablation(
        dataset_path=dataset_path,
        db_path=db_path,
        offline_sim=bool(args.offline_sim),
        embed_model=args.embed_model,
        embed_url=args.embed_url,
        high_overlap_count=int(args.high_overlap_count),
        high_overlap_min_jaccard=float(args.high_overlap_min_jaccard),
        rrf_k=int(args.rrf_k),
        alpha=float(args.alpha),
        slope=float(args.slope),
        seed=int(args.seed),
    )
    json_path, md_path = write_outputs(result, Path(args.out_dir).expanduser().resolve())
    low = result["subsets"]["low_overlap"]["arms"]
    high = result["subsets"]["high_overlap"]["arms"]
    print(f"[mode] {result['meta']['embedding_mode']} | corpus={result['meta']['corpus_searchable_rows']}")
    print(
        f"[Set 1 low n=100] A={low['A_fts_lexical']['R@1']:.4f} B={low['B_fixed_linear']['R@1']:.4f} "
        f"C={low['C_dense_only']['R@1']:.4f} D={low['D_standard_rrf']['R@1']:.4f} E={low['E_adaptive_rrf']['R@1']:.4f}"
    )
    print(
        f"[Set 2 high n=50] A={high['A_fts_lexical']['R@1']:.4f} B={high['B_fixed_linear']['R@1']:.4f} "
        f"C={high['C_dense_only']['R@1']:.4f} D={high['D_standard_rrf']['R@1']:.4f} E={high['E_adaptive_rrf']['R@1']:.4f}"
    )
    print(f"[wrote] {json_path}")
    print(f"[wrote] {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
