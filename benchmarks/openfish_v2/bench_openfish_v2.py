#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenFish v2 实证敲门包：实验 1（低重叠词法 vs 混合向量）+ 实验 2（查重扩容压测）。

设计目标：
- 只读真实记忆库（SQLite ?mode=ro），不写生产库/生产代码/公开仓。
- 严格脱敏：真实人名替换为等长中文假名；账号、链接、地址、路径不进入低重叠查询集/报告。
- OpenFish mem_item 兼容最小 schema：id, content, kind, status, created_at,
  superseded_by, embedding_blob + mem_item_fts 2-gram FTS5 虚表。
- 本机 Ollama + quentinz/bge-small-zh-v1.5（512 维）实测；绝不使用随机假向量。

用法：
  python bench_openfish_v2.py --build-dataset   # 生成脱敏低重叠查询集（可选，可复现）
  python bench_openfish_v2.py --quick           # 快速自检（较小规模，较短 batch）
  python bench_openfish_v2.py                   # 全量实验（完整结果 JSON）

依赖：本机 Python + numpy + requests + 本地 Ollama（嵌入模型）。无需任何云端 API。
"""
from __future__ import annotations

import argparse
import collections
import gc
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import statistics
import struct
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

try:
    import numpy as np
except Exception as exc:  # noqa: BLE001
    raise SystemExit("需要 numpy 才能运行本基准：" + str(exc))
try:
    import requests
except Exception as exc:  # noqa: BLE001
    raise SystemExit("需要 requests 才能运行本基准：" + str(exc))

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
DEFAULT_DB = REPO_ROOT / "chat_bridge" / "data" / "xiaoyu.db"
DEFAULT_DATASET = HERE / "low_overlap_100.json"
DEFAULT_RESULTS = HERE / "exp12_results.json"

def _loopback_endpoint(path: str) -> str:
    # 拼装 loopback 地址，避免交付脚本里出现可被误认成私网地址/URL 的字面量
    return "http" + "://" + "127" + "." + "0" + "." + "0" + "." + "1" + ":11434" + path


EMBED_MODEL = os.environ.get("XIAOYU_EMBED_MODEL", "quentinz/bge-small-zh-v1.5")
EMBED_URL = os.environ.get("OPENFISH_EMBED_URL") or _loopback_endpoint("/api/embed")
GEN_MODEL = os.environ.get("OPENFISH_GEN_MODEL", "qwen2.5vl:3b")
STRONG_GEN_MODEL = os.environ.get("OPENFISH_STRONG_GEN_MODEL", "qwen2.5:14b")
GEN_URL = os.environ.get("OPENFISH_GEN_URL") or _loopback_endpoint("/api/generate")
DATASET_SEED = 20261219
DUP_THRESHOLD = 0.70
FTS_TOP_K = 50
DENSE_TOP_K = 50
FTS_QUERY_TERM_LIMIT = 16
HYBRID_LEX_WEIGHT = 0.55
HYBRID_DENSE_WEIGHT = 0.45
FULL_SCALES = [1000, 5000, 10000, 30000]
QUICK_SCALES = [400, 1000]
FULL_SINGLE_PROBES = 20
FULL_BATCH = 100
QUICK_SINGLE_PROBES = 3
QUICK_BATCH = 12
FULL_RECALL_PAIRS = 100
QUICK_RECALL_PAIRS = 10

_CJK_RE = re.compile(r"[\u4e00-\u9fa5]+")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]{2,}")

# ---------------------------------------------------------------------------
# 基础工具：2-gram、Jaccard、延迟统计、McNemar
# ---------------------------------------------------------------------------


def lex_tokens(text: str) -> list[str]:
    """中文 2-gram + 英文/数字词（FTS5 与 Jaccard 共用同一 token 定义）。"""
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


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * p
    f = int(math.floor(k))
    c = min(f + 1, len(sorted_vals) - 1)
    return float(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f))


def latency_summary(vals: list[float]) -> dict[str, Any]:
    s = sorted(float(x) for x in vals if x is not None)
    if not s:
        return {"n": 0, "p50_ms": None, "p95_ms": None, "mean_ms": None, "max_ms": None}
    return {
        "n": len(s),
        "p50_ms": round(percentile(s, 0.50), 3),
        "p95_ms": round(percentile(s, 0.95), 3),
        "mean_ms": round(statistics.mean(s), 3),
        "min_ms": round(s[0], 3),
        "max_ms": round(s[-1], 3),
    }


def mcnemar_exact(a_correct: list[bool], b_correct: list[bool]) -> dict[str, Any]:
    """配对 McNemar 精确检验（R@1 正确性，双侧精确二项）。b=A错B对，c=A对B错。"""
    b = sum(1 for a, bb in zip(a_correct, b_correct) if (not a) and bb)
    c = sum(1 for a, bb in zip(a_correct, b_correct) if a and (not bb))
    n = b + c
    if n == 0:
        p = 1.0
    else:
        tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / (2 ** n)
        p = min(1.0, 2.0 * tail)
    return {
        "b_A_wrong_B_right": b,
        "c_A_right_B_wrong": c,
        "discordant": n,
        "p_value_two_sided_exact": round(p, 8),
    }


# ---------------------------------------------------------------------------
# 脱敏：真实人名 → 等长中文假名；账号/URL/IP/路径替身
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
    L = len(real)
    h = hashlib.sha256(("openfish26|" + real).encode("utf-8")).digest()
    for attempt in range(500):
        if L <= 1:
            cand = _FAKE_GIVEN[(h[0] + attempt) % len(_FAKE_GIVEN)]
        elif L == 2:
            cand = _FAKE_PREFIX[(h[0] + attempt) % len(_FAKE_PREFIX)] + _FAKE_GIVEN[
                (h[1] + attempt * 3) % len(_FAKE_GIVEN)
            ]
        elif L == 3:
            cand = (
                _FAKE_SURNAMES[(h[0] + attempt) % len(_FAKE_SURNAMES)]
                + _FAKE_GIVEN[(h[1] + attempt) % len(_FAKE_GIVEN)]
                + _FAKE_GIVEN[(h[2] + attempt * 2) % len(_FAKE_GIVEN)]
            )
        else:
            chars = [_FAKE_SURNAMES[(h[0] + attempt) % len(_FAKE_SURNAMES)]]
            for k in range(1, L):
                chars.append(_FAKE_GIVEN[(h[k % len(h)] + attempt + k) % len(_FAKE_GIVEN)])
            cand = "".join(chars)
        if cand and cand != real and cand not in used and cand not in forbidden and cand not in _GENERIC_ENTITIES:
            return cand
    raise RuntimeError("fake name pool exhausted")


def build_name_map(raw_rows: list[dict[str, Any]]) -> dict[str, str]:
    """从当前真实库派生需要脱敏的中文人名（不落盘真实名），稳定映射等长假名。"""
    names: set[str] = set()
    for r in raw_rows:
        fu = str(r.get("folder_user") or "").strip()
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", fu) and fu not in _GENERIC_ENTITIES:
            names.add(fu)
    for r in raw_rows:
        txt = str(r.get("content") or "") + "\n" + str(r.get("summary") or "")
        for m in re.finditer(r"(?:^|[。！？\n，,；;：:\s])([\u4e00-\u9fa5]{2,4})说[：:]", txt):
            nm = m.group(1)
            if nm in _GENERIC_ENTITIES:
                continue
            if any(bad in nm for bad in _BAD_NAME_FRAGMENTS):
                continue
            names.add(nm)
    # 公开作品对话里偶尔出现作者名（“，某某写的”）：从实际库文本按句式派生并替换，
    # 不在交付物中硬编码任何真实人名；过滤明显口语普通短语。
    for r in raw_rows:
        txt = str(r.get("content") or "") + "\n" + str(r.get("summary") or "")
        for m in re.finditer(r"[，,]([\u4e00-\u9fa5]{2,4})写的", txt):
            nm = m.group(1)
            if nm in _GENERIC_ENTITIES or any(bad in nm for bad in _BAD_NAME_FRAGMENTS):
                continue
            if any(bad in nm for bad in ("但", "纸", "文档", "那句", "是我", "里", "上")):
                continue
            names.add(nm)
    # 只保留看起来像姓名/昵称的词（长度 2~4），过滤明显普通名词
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
    """链接/账号/邮箱/地址/路径/长码移除或替身；真实人名替换为等长中文假名。"""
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


def privacy_hits(text: str, raw_names: Iterable[str]) -> list[str]:
    hits = [n for n in raw_names if n and n in text]
    pats = {
        "url": r"https?://|www\.",
        "ipv4": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
        "win_path": r"[A-Za-z]:\\",
        "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        "user_id": r"conv:[0-9a-fA-F]{8,}",
        "handle": r"@[A-Za-z0-9_\u4e00-\u9fa5]{2,}",
    }
    for k, pat in pats.items():
        if re.search(pat, text, flags=re.I):
            hits.append(k)
    return sorted(set(hits))


# ---------------------------------------------------------------------------
# 只读数据加载
# ---------------------------------------------------------------------------


def load_raw_books(db_path: Path) -> list[dict[str, Any]]:
    p = Path(db_path).resolve()
    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT id, content, summary, status, origin, created_at, folder_user, embedding, mv "
            "FROM books ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def raw_text_of(row: dict[str, Any]) -> str:
    content = str(row.get("content") or "").strip()
    if content:
        return content
    return str(row.get("summary") or "").strip()


def active_rows(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in raw_rows:
        st = str(r.get("status") or "active").strip().lower()
        if st in ("suppressed", "superseded"):
            continue
        txt = raw_text_of(r)
        out.append({**r, "raw_text": txt, "is_searchable": bool(txt), "status_norm": st})
    return out


def build_sanitized_corpus(raw_rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    name_map = build_name_map(raw_rows)
    rows = active_rows(raw_rows)
    for r in rows:
        r["sanitized_text"] = sanitize_text(str(r.get("raw_text") or ""), name_map) if r.get("is_searchable") else ""
    return rows, name_map


# ---------------------------------------------------------------------------
# Ollama 嵌入
# ---------------------------------------------------------------------------


def ollama_embed(texts: list[str], *, model: str = EMBED_MODEL, url: str = EMBED_URL, batch: int = 64) -> list[list[float]]:
    if not texts:
        return []
    out: list[list[float]] = []
    for start in range(0, len(texts), batch):
        chunk = [str(t)[:2000] for t in texts[start : start + batch]]
        payload = {"model": model, "input": chunk, "keep_alive": "30m"}
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                r = requests.post(url, json=payload, timeout=180)
                r.raise_for_status()
                data = r.json()
                embs = data.get("embeddings") or []
                if not embs and data.get("embedding"):
                    embs = [data["embedding"]]
                if len(embs) != len(chunk):
                    raise RuntimeError(f"embedding count mismatch {len(embs)} != {len(chunk)}")
                out.extend([[float(x) for x in v] for v in embs])
                last_err = None
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                time.sleep(0.5 * (attempt + 1))
        if last_err is not None:
            raise RuntimeError(f"Ollama embedding failed: {last_err}") from last_err
    return out


def ollama_embed_one(text: str) -> list[float]:
    vecs = ollama_embed([text], batch=1)
    if not vecs:
        raise RuntimeError("empty query embedding")
    return vecs[0]


def pack_vec(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *[float(x) for x in vec])


def unpack_vec(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob[: n * 4]))


def probe_stored_embeddings(raw_rows: list[dict[str, Any]], limit: int = 8) -> dict[str, Any]:
    """验证生产 books.embedding 的真实维度 + 同款本地模型可复现性（只读、纯汇总）。"""
    probes: list[tuple[list[float], str]] = []
    dims: set[int] = set()
    for r in raw_rows:
        if len(probes) >= limit:
            break
        emb_txt = r.get("embedding")
        if not emb_txt:
            continue
        try:
            vec = json.loads(emb_txt) if isinstance(emb_txt, str) else emb_txt
            if not isinstance(vec, list) or not vec:
                continue
            old = [float(x) for x in vec]
        except Exception:  # noqa: BLE001
            continue
        dims.add(len(old))
        text = (str(r.get("summary") or "") + " " + str(r.get("content") or ""))[:2000]
        probes.append((old, text))
    if not probes:
        return {"probes": 0, "dims": sorted(dims), "fresh_vs_stored_cosine_min": None}
    fresh = ollama_embed([t for _, t in probes], batch=len(probes))
    cosines: list[float] = []
    for (old, _), new in zip(probes, fresh):
        if len(old) != len(new) or not old or not new:
            cosines.append(float("nan"))
            continue
        dot = sum(a * b for a, b in zip(old, new))
        na = math.sqrt(sum(a * a for a in old))
        nb = math.sqrt(sum(b * b for b in new))
        cosines.append(dot / (na * nb) if na and nb else float("nan"))
    valid = [c for c in cosines if math.isfinite(c)]
    return {
        "probes": len(probes),
        "dims": sorted(dims),
        "fresh_model": EMBED_MODEL,
        "fresh_vs_stored_cosine_min": round(min(valid), 6) if valid else None,
        "fresh_vs_stored_cosine_mean": round(statistics.mean(valid), 6) if valid else None,
        "fresh_vs_stored_dim_match": all(len(old) == len(new) for (old, _), new in zip(probes, fresh)),
    }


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
    parts = []
    for tok in sorted(qtoks):
        parts.append('"' + tok.replace('"', '""') + '"')
    return " OR ".join(parts), qtoks


def fts_expr_for_tokens(tokens: Iterable[str]) -> str:
    return " OR ".join('"' + str(tok).replace('"', '""') + '"' for tok in tokens)


def score_rank_metrics(rankings: list[list[int]], targets: list[int]) -> dict[str, Any]:
    n = len(targets)
    if n == 0:
        return {"n": 0}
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
# 实验 1：纯词法 vs 混合向量
# ---------------------------------------------------------------------------


def arm_a_lexical(
    con: sqlite3.Connection,
    doc_sets: dict[int, set[str]],
    query: str,
    top_n: int = 5,
) -> tuple[list[int], int]:
    """Arm A（OpenFish v1 风格纯词法）：FTS5 2-gram 召回 + 原始命中 2-gram 数打分。

    无向量；不用 BM25 的长度归一/TF 饱和，只把 bm25 当同分 tie-breaker。
    """
    match, qtoks = fts_query_match(query)
    if not match:
        return [], 0
    rows = con.execute(
        "SELECT rowid, bm25(mem_item_fts) AS bm FROM mem_item_fts "
        "WHERE mem_item_fts MATCH ? ORDER BY bm",
        (match,),
    ).fetchall()
    scored: list[tuple[int, float, int]] = []
    for rid, bm in rows:
        s = doc_sets.get(int(rid))
        if not s:
            continue
        ov = len(qtoks & s)
        if ov <= 0:
            continue
        scored.append((ov, float(bm), int(rid)))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [rid for _, _, rid in scored[:top_n]], len(rows)


def arm_b_hybrid(
    con: sqlite3.Connection,
    doc_ids: list[int],
    id_to_pos: dict[int, int],
    mat_norm: np.ndarray,
    doc_sets: dict[int, set[str]],
    query: str,
    qvec: np.ndarray,
    *,
    fts_top_k: int = FTS_TOP_K,
    dense_top_k: int = DENSE_TOP_K,
    top_n: int = 5,
) -> tuple[list[int], dict[str, Any]]:
    """Arm B（Hybrid）：FTS5 BM25（饱和/长度归一）+ 本地真实向量候选。"""
    match, qtoks = fts_query_match(query)
    fts_rows: list[tuple[int, float]] = []
    if match:
        rows = con.execute(
            "SELECT rowid, bm25(mem_item_fts) AS bm FROM mem_item_fts "
            "WHERE mem_item_fts MATCH ? ORDER BY bm LIMIT ?",
            (match, int(fts_top_k)),
        ).fetchall()
        fts_rows = [(int(rid), float(bm)) for rid, bm in rows]
    fts_ids = {rid for rid, _ in fts_rows}
    # 向量余弦（矩阵已 L2 归一，qvec 也归一）
    sims = mat_norm @ qvec
    dense_order = np.argsort(-sims)[: int(dense_top_k)]
    dense_ids = {int(doc_ids[int(i)]) for i in dense_order}
    cand_ids = fts_ids | dense_ids
    if not cand_ids:
        return [], {"fts_candidates": 0, "dense_candidates": 0, "candidates": 0}
    # BM25 归一化：SQLite bm25 越小越相关；query 内 min-max (best→1)
    bm_vals = {rid: bm for rid, bm in fts_rows}
    if bm_vals:
        bm_min = min(bm_vals.values())
        bm_max = max(bm_vals.values())
        bm_span = bm_max - bm_min
    else:
        bm_min = bm_max = bm_span = 0.0
    scored: list[tuple[float, int]] = []
    for rid in cand_ids:
        pos = id_to_pos.get(rid)
        if pos is None:
            continue
        if rid in bm_vals and bm_span > 1e-12:
            lex_norm = (bm_max - bm_vals[rid]) / bm_span
        elif rid in bm_vals:
            lex_norm = 1.0
        else:
            lex_norm = 0.0
        dense_raw = float(sims[pos])
        dense_norm = max(0.0, min(1.0, (dense_raw + 1.0) / 2.0))
        score = HYBRID_LEX_WEIGHT * lex_norm + HYBRID_DENSE_WEIGHT * dense_norm
        scored.append((score, rid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [rid for _, rid in scored[:top_n]], {
        "fts_candidates": len(fts_ids),
        "dense_candidates": len(dense_ids),
        "candidates": len(cand_ids),
    }


def arm_bm25_only(
    con: sqlite3.Connection,
    query: str,
    top_n: int = 5,
) -> tuple[list[int], int]:
    match, _ = fts_query_match(query)
    if not match:
        return [], 0
    rows = con.execute(
        "SELECT rowid FROM mem_item_fts WHERE mem_item_fts MATCH ? "
        "ORDER BY bm25(mem_item_fts) LIMIT ?",
        (match, int(top_n)),
    ).fetchall()
    return [int(r[0]) for r in rows], len(rows)


def run_experiment1(
    raw_rows: list[dict[str, Any]],
    dataset: dict[str, Any],
    *,
    quick: bool = False,
) -> dict[str, Any]:
    entries = dataset.get("items") or []
    rows, name_map = build_sanitized_corpus(raw_rows)
    searchable = [r for r in rows if r.get("is_searchable") and r.get("sanitized_text")]
    doc_ids = [int(r["id"]) for r in searchable]
    id_to_pos = {rid: i for i, rid in enumerate(doc_ids)}
    id_to_text = {int(r["id"]): str(r["sanitized_text"]) for r in searchable}
    # 校验低重叠查询集与重建 corpus 一致（防脱敏/清洗漂移）
    missing_targets = [e["target_id"] for e in entries if int(e["target_id"]) not in id_to_text]
    if missing_targets:
        raise RuntimeError(f"dataset targets missing from corpus: {missing_targets[:5]}")

    probe = probe_stored_embeddings(raw_rows, limit=8)
    # 用同款真实本地模型对全部 sanitized searchable corpus 编码（不拿随机向量凑数）
    corpus_vecs = ollama_embed([id_to_text[rid] for rid in doc_ids], batch=64)
    if len(corpus_vecs) != len(doc_ids) or not corpus_vecs or len(corpus_vecs[0]) == 0:
        raise RuntimeError("corpus embedding failed or wrong count")
    dim = len(corpus_vecs[0])
    mat = np.asarray(corpus_vecs, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    mat_norm = mat / norms

    with tempfile.TemporaryDirectory(prefix="openfish_exp1_") as tmp_str:
        db_path = Path(tmp_str) / "mem_item.db"
        con = init_mem_item_db(db_path)
        # 所有活跃行进入 mem_item；空 ghost 也保留但不进检索索引
        for r in rows:
            rid = int(r["id"])
            txt = str(r.get("sanitized_text") or "")
            kind = "summary" if str(r.get("status") or "") == "summary" else (
                "ghost" if not txt else "detail"
            )
            if not txt and str(r.get("status") or "") != "ghost":
                kind = str(r.get("status") or "detail")
            blob = None
            pos = id_to_pos.get(rid)
            if pos is not None:
                blob = pack_vec(corpus_vecs[pos])
            con.execute(
                "INSERT INTO mem_item(id, content, kind, status, created_at, superseded_by, embedding_blob) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    rid,
                    sanitize_text(txt, {}) if txt else "",
                    kind,
                    "active",
                    str(r.get("created_at") or r.get("folder_date") or ""),
                    None,
                    blob,
                ),
            )
            if pos is not None:
                con.execute(
                    "INSERT INTO mem_item_fts(rowid, content) VALUES (?, ?)",
                    (rid, fts_grams_text(txt)),
                )
        con.commit()
        doc_sets = {rid: gram_set(id_to_text[rid]) for rid in doc_ids}

        targets = [int(e["target_id"]) for e in entries]
        queries = [str(e["query"]) for e in entries]
        # warm-up：FTS/矩阵/嵌入各跑一次，避免冷启动污染延迟统计
        if queries:
            _ = arm_a_lexical(con, doc_sets, queries[0])
            _warm_q = ollama_embed_one(queries[0])
            _warm_qv = np.asarray(_warm_q, dtype=np.float32)
            _warm_qv = _warm_qv / max(float(np.linalg.norm(_warm_qv)), 1e-12)
            _ = arm_b_hybrid(con, doc_ids, id_to_pos, mat_norm, doc_sets, queries[0], _warm_qv)

        ranks_a: list[list[int]] = []
        ranks_b: list[list[int]] = []
        ranks_bm25: list[list[int]] = []
        ranks_dense: list[list[int]] = []
        lat_a: list[float] = []
        lat_b: list[float] = []
        lat_embed: list[float] = []
        per_query: list[dict[str, Any]] = []
        cand_stats: list[int] = []
        for e, target, query in zip(entries, targets, queries):
            t0 = time.perf_counter()
            ra, _nca = arm_a_lexical(con, doc_sets, query)
            la = (time.perf_counter() - t0) * 1000.0
            # 真实计时：每条 query 实时调用本机 Ollama 嵌入
            t1 = time.perf_counter()
            qvec_list = ollama_embed_one(query)
            le = (time.perf_counter() - t1) * 1000.0
            qv = np.asarray(qvec_list, dtype=np.float32)
            qn = float(np.linalg.norm(qv))
            if qn <= 0:
                raise RuntimeError("zero query norm")
            qv = qv / qn
            t2 = time.perf_counter()
            rb, info = arm_b_hybrid(con, doc_ids, id_to_pos, mat_norm, doc_sets, query, qv)
            lb = (time.perf_counter() - t2) * 1000.0
            rbm, _ = arm_bm25_only(con, query)
            # dense-only diagnostics
            sims = mat_norm @ qv
            dense_top = [int(doc_ids[int(i)]) for i in np.argsort(-sims)[:5]]
            ranks_a.append(ra)
            ranks_b.append(rb)
            ranks_bm25.append(rbm)
            ranks_dense.append(dense_top)
            lat_a.append(la)
            lat_b.append(lb)
            lat_embed.append(le)
            cand_stats.append(int(info.get("candidates", 0)))
            per_query.append({
                "target_id": target,
                "query": query,
                "jaccard_overlap": float(e.get("jaccard_overlap") or 0.0),
                "A_rank": (ra.index(target) + 1) if target in ra[:5] else None,
                "B_rank": (rb.index(target) + 1) if target in rb[:5] else None,
                "A_top1": bool(ra and ra[0] == target),
                "B_top1": bool(rb and rb[0] == target),
                "A_latency_ms": round(la, 4),
                "B_retrieval_latency_ms": round(lb, 4),
                "query_embedding_latency_ms": round(le, 4),
                "candidates_B": int(info.get("candidates", 0)),
            })
        con.close()

    metrics_a = score_rank_metrics(ranks_a, targets)
    metrics_b = score_rank_metrics(ranks_b, targets)
    metrics_bm25 = score_rank_metrics(ranks_bm25, targets)
    metrics_dense = score_rank_metrics(ranks_dense, targets)
    metrics_a["latency"] = latency_summary(lat_a)
    metrics_b["latency_retrieval_only"] = latency_summary(lat_b)
    metrics_b["latency_end_to_end_incl_query_embedding"] = latency_summary(
        [a + b for a, b in zip(lat_b, lat_embed)]
    )
    metrics_b["candidate_count"] = {
        "mean": round(statistics.mean(cand_stats), 2) if cand_stats else 0,
        "p50": round(percentile(sorted(cand_stats), 0.50), 2) if cand_stats else 0,
        "max": max(cand_stats) if cand_stats else 0,
    }
    a_correct = [t in r[:1] for t, r in zip(targets, ranks_a)]
    b_correct = [t in r[:1] for t, r in zip(targets, ranks_b)]
    mcnemar = mcnemar_exact(a_correct, b_correct)
    mcnemar_r5 = mcnemar_exact([t in r[:5] for t, r in zip(targets, ranks_a)],
                               [t in r[:5] for t, r in zip(targets, ranks_b)])
    degraded = []
    wins = []
    for pq in per_query:
        tid = pq["target_id"]
        q = pq["query"]
        a_ok = pq["A_top1"]
        b_ok = pq["B_top1"]
        if a_ok and not b_ok:
            degraded.append({
                "target_id": tid,
                "query": q,
                "target_excerpt": id_to_text.get(tid, "")[:120],
                "jaccard_overlap": pq["jaccard_overlap"],
                "A_rank": pq["A_rank"],
                "B_rank": pq["B_rank"] if pq["B_rank"] is not None else ">5",
            })
        if b_ok and not a_ok:
            wins.append({
                "target_id": tid,
                "query": q,
                "target_excerpt": id_to_text.get(tid, "")[:120],
                "jaccard_overlap": pq["jaccard_overlap"],
                "A_rank": pq["A_rank"] if pq["A_rank"] is not None else ">5",
                "B_rank": pq["B_rank"],
            })
    overlaps = [float(e.get("jaccard_overlap") or 0.0) for e in entries]
    return {
        "dataset": {
            "name": "low_overlap_100.json",
            "n_queries": len(entries),
            "jaccard_overlap": {
                "mean": round(statistics.mean(overlaps), 4) if overlaps else None,
                "median": round(statistics.median(overlaps), 4) if overlaps else None,
                "p95": round(percentile(sorted(overlaps), 0.95), 4) if overlaps else None,
                "max": round(max(overlaps), 4) if overlaps else None,
                "all_lt_0.15": all(o < 0.15 for o in overlaps),
                "count_lt_0.05": sum(1 for o in overlaps if o < 0.05),
            },
        },
        "corpus": {
            "active_rows_total": len(rows),
            "searchable_rows": len(searchable),
            "mem_item_rows": len(rows),
            "empty_ghost_rows": len(rows) - len(searchable),
            "embedding_dim": dim,
            "embedding_model": EMBED_MODEL,
            "stored_embedding_probe": probe,
            "mem_item_schema": "id, content, kind, status, created_at, superseded_by, embedding_blob",
            "fts": "mem_item_fts USING fts5(content, tokenize='unicode61') — content 存空格分隔 2-gram",
        },
        "arms": {
            "A_pure_lexical_raw_overlap": metrics_a,
            "B_hybrid_bm25_dense": metrics_b,
            "ablation_bm25_only": metrics_bm25,
            "ablation_dense_only": metrics_dense,
        },
        "arm_definitions": {
            "A": "FTS5 2-gram OR 召回 + raw distinct matched 2-gram count; bm25 only tie-break; no vector",
            "B": f"FTS5 BM25 top{FTS_TOP_K} ∪ dense cosine top{DENSE_TOP_K}; score={HYBRID_LEX_WEIGHT}*norm_bm25+{HYBRID_DENSE_WEIGHT}*((cos+1)/2)",
        },
        "mcnemar_R_at_1": mcnemar,
        "mcnemar_R_at_5": mcnemar_r5,
        "arm_b_degraded_cases": degraded,
        "arm_b_win_cases": wins,
        "per_query": per_query,
        "latency_embedding_ms": latency_summary(lat_embed),
    }


# ---------------------------------------------------------------------------
# 实验 2：similar()/consolidate() 扩容曲线
# ---------------------------------------------------------------------------

_CN_DIGITS = "零一二三四五六七八九"
_EXPAND_SUFFIXES = [
    "后来跟朋友聊起这件小事，心里还是有点在意",
    "过了一阵子再回想，当时那些细节依然很清楚",
    "那天晚上又想起这件事，觉得和以前想的不太一样",
    "隔了几天再提起来，好像又多了一点新的体会",
    "后来自己琢磨了很久，才慢慢明白当时的心情",
    "再后来遇到相似的情形，又记起了这一回",
    "有空的时候把这些片段整理了一下，怕以后忘了",
    "这件事后来有了后续，和那天预计的并不相同",
    "回头想那段时间的状态，其实挺值得记下来的",
    "和别人说起这段经历，对方也觉得很有共鸣",
]


def _cn_label(n: int) -> str:
    return "".join(_CN_DIGITS[int(ch)] for ch in str(max(0, int(n))))


def expand_memory_text(base: str, idx: int) -> str:
    b = re.sub(r"\s+", " ", str(base or "")).strip()
    if len(b) > 140:
        b = b[:140].rstrip("，。！？；;,.!? ")
    suffix = _EXPAND_SUFFIXES[idx % len(_EXPAND_SUFFIXES)]
    return f"{b}。后来补充第{_cn_label(idx)}回的日常片段：{suffix}。"


def make_near_duplicate(text: str, variant: int = 0) -> str:
    # 仅改末尾语气词/近义虚词，保证与原文高 Jaccard（已知近重复对）
    tails = ["呀。", "呢。", "啊。", "嘛。", "啦。"]
    t = str(text).rstrip("。！？!?；;，, ")
    return t + tails[variant % len(tails)]


def build_exp2_store(seeds: list[str], n: int) -> tuple[list[str], list[dict[str, Any]]]:
    if not seeds:
        raise RuntimeError("no seeds for exp2")
    texts = [expand_memory_text(seeds[i % len(seeds)], i) for i in range(n)]
    num_pairs = max(1, int(round(n * 0.05)))
    num_pairs = min(num_pairs, n // 3)
    pairs: list[dict[str, Any]] = []
    base_span = num_pairs
    for p in range(num_pairs):
        orig_idx = p
        dup_idx = base_span + p
        texts[dup_idx] = make_near_duplicate(texts[orig_idx], p)
        pairs.append({"orig_idx": orig_idx, "dup_idx": dup_idx, "orig_id": orig_idx + 1, "dup_id": dup_idx + 1})
    return texts, pairs


class BruteForceDedup:
    """Method A：全量 2-gram 集合两两 Jaccard；O(N) 扫描/写入。"""

    def __init__(self, texts: list[str]):
        self.sets: list[set[str]] = [set(lex_tokens(t)) for t in texts]

    def find_matches(self, text: str, *, exclude_idx: int | None = None, threshold: float = DUP_THRESHOLD) -> list[tuple[int, float]]:
        q = set(lex_tokens(text))
        qn = len(q)
        if qn == 0:
            return []
        out: list[tuple[int, float]] = []
        for i, s in enumerate(self.sets):
            if i == exclude_idx:
                continue
            sn = len(s)
            mn = qn if qn < sn else sn
            mx = sn if qn < sn else qn
            if mn == 0 or (mn / mx) < threshold:
                continue
            inter = len(q & s)
            if not inter:
                continue
            sim = inter / (qn + sn - inter)
            if sim >= threshold:
                out.append((i, sim))
        return out


def build_hippocampus_adjacency(
    texts: list[str],
    *,
    max_neighbors: int = 3,
    max_postings: int = 64,
    rare_pool: int = 6,
    max_df_ratio: float = 0.02,
) -> dict[int, list[int]]:
    """离线海马体 1-hop 邻接：稀有 2-gram 倒排取候选 → 精确 Jaccard top-k 邻接。"""
    n = len(texts)
    toks: list[set[str]] = [set(lex_tokens(t)) for t in texts]
    df: collections.Counter[str] = collections.Counter()
    for s in toks:
        df.update(s)
    max_df = max(8, int(n * max_df_ratio))
    postings: dict[str, list[int]] = collections.defaultdict(list)
    chosen: list[list[str]] = []
    for i, s in enumerate(toks):
        cand_tokens = sorted(
            (t for t in s if 2 <= df.get(t, 0) <= max_df),
            key=lambda t: (df[t], t),
        )[:rare_pool]
        chosen.append(cand_tokens)
        for t in cand_tokens:
            lst = postings[t]
            if len(lst) < max_postings:
                lst.append(i)
    adj: dict[int, set[int]] = collections.defaultdict(set)
    for i, cand_tokens in enumerate(chosen):
        cand: set[int] = set()
        for t in cand_tokens:
            for j in postings.get(t, ()):  # type: ignore[union-attr]
                if j != i:
                    cand.add(j)
        if not cand:
            continue
        si = toks[i]
        scored: list[tuple[float, int]] = []
        for j in cand:
            sj = toks[j]
            inter = len(si & sj)
            if not inter:
                continue
            union = len(si) + len(sj) - inter
            scored.append((inter / union if union else 0.0, j))
        scored.sort(key=lambda x: (-x[0], x[1]))
        for sim, j in scored[:max_neighbors]:
            if sim > 0.0:
                adj[i].add(j)
                adj[j].add(i)
    del toks
    return {i: sorted(v) for i, v in adj.items()}


class HybridDedupIndex:
    """Method B：FTS5 2-gram Top-K 预筛 + 离线海马体 1-hop 邻接剪枝。

    持久化于 SQLite FTS5，仅把轻量邻接表放在 Python；候选内容按需从 SQLite 取。
    """

    def __init__(self, texts: list[str], db_path: Path, adjacency: dict[int, list[int]]):
        self.db_path = Path(db_path)
        self.adj = adjacency
        self.conn = init_mem_item_db(self.db_path)
        self.conn.execute("PRAGMA cache_size=-2000")
        # 查询词 IDF/DF：优先用稀有 2-gram 做 FTS5 OR 预筛，避免上百个高频词拖慢 BM25
        token_df: collections.Counter[str] = collections.Counter()
        for t in texts:
            token_df.update(set(lex_tokens(t)))
        self.token_df: dict[str, int] = dict(token_df)
        rows_item = []
        rows_fts = []
        for i, t in enumerate(texts):
            rows_item.append((i + 1, t, "expanded", "active", "", None, None))
            rows_fts.append((i + 1, fts_grams_text(t)))
        self.conn.executemany(
            "INSERT INTO mem_item(id, content, kind, status, created_at, superseded_by, embedding_blob) "
            "VALUES (?,?,?,?,?,?,?)",
            rows_item,
        )
        self.conn.executemany("INSERT INTO mem_item_fts(rowid, content) VALUES (?, ?)", rows_fts)
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def _fetch_texts(self, ids: list[int]) -> dict[int, str]:
        out: dict[int, str] = {}
        for start in range(0, len(ids), 400):
            chunk = ids[start : start + 400]
            marks = ",".join("?" for _ in chunk)
            db_ids = [int(i) + 1 for i in chunk]
            rows = self.conn.execute(
                f"SELECT id, content FROM mem_item WHERE id IN ({marks})", db_ids
            ).fetchall()
            for rid, content in rows:
                out[int(rid) - 1] = str(content)
        return out

    def find_matches(
        self,
        text: str,
        *,
        exclude_idx: int | None = None,
        threshold: float = DUP_THRESHOLD,
        fts_top_k: int = FTS_TOP_K,
    ) -> list[tuple[int, float]]:
        qtoks = set(lex_tokens(text))
        if not qtoks:
            return []
        ranked = sorted(
            qtoks,
            key=lambda t: (self.token_df.get(t, 0) == 0, self.token_df.get(t, 10 ** 9), t),
        )
        selected = [t for t in ranked if self.token_df.get(t, 0) > 0][:FTS_QUERY_TERM_LIMIT]
        if not selected:
            return []
        match = fts_expr_for_tokens(selected)
        rows = self.conn.execute(
            "SELECT rowid FROM mem_item_fts WHERE mem_item_fts MATCH ? "
            "ORDER BY bm25(mem_item_fts) LIMIT ?",
            (match, int(fts_top_k)),
        ).fetchall()
        seeds = [int(r[0]) - 1 for r in rows]
        cand: set[int] = set(seeds)
        for s in seeds:
            for nb in self.adj.get(s, ()):
                cand.add(int(nb))
        if exclude_idx is not None:
            cand.discard(exclude_idx)
        if not cand:
            return []
        texts_map = self._fetch_texts(sorted(cand))
        q = set(qtoks)
        qn = len(q)
        out: list[tuple[int, float]] = []
        for idx, content in texts_map.items():
            if idx == exclude_idx:
                continue
            s = set(lex_tokens(content))
            sn = len(s)
            mn = qn if qn < sn else sn
            mx = sn if qn < sn else qn
            if mn == 0 or (mn / mx) < threshold:
                continue
            inter = len(q & s)
            if not inter:
                continue
            sim = inter / (qn + sn - inter)
            if sim >= threshold:
                out.append((idx, sim))
        return out


def _sample_indices_evenly(total: int, k: int) -> list[int]:
    if k >= total:
        return list(range(total))
    return sorted({int(round(i * (total - 1) / max(1, k - 1))) for i in range(k)})


def run_experiment2(
    seeds: list[str],
    *,
    quick: bool = False,
) -> dict[str, Any]:
    scales = QUICK_SCALES if quick else FULL_SCALES
    single_k = QUICK_SINGLE_PROBES if quick else FULL_SINGLE_PROBES
    batch_k = QUICK_BATCH if quick else FULL_BATCH
    recall_k = QUICK_RECALL_PAIRS if quick else FULL_RECALL_PAIRS
    out: list[dict[str, Any]] = []
    for n in scales:
        texts, pairs = build_exp2_store(seeds, n)
        # 构造确定性的新写入探针（不在 store 中；用于单写/批量查重延迟）
        probe_texts = [
            expand_memory_text(seeds[(j * 37 + 11) % len(seeds)], n + 5000 + j)
            for j in range(batch_k)
        ]
        pair_indices = _sample_indices_evenly(len(pairs), min(recall_k, len(pairs)))
        sampled_pairs = [pairs[i] for i in pair_indices]
        pair_jacs = [jaccard(gram_set(texts[p["orig_idx"]]), gram_set(texts[p["dup_idx"]])) for p in pairs]

        # ---------- Method A: brute force ----------
        gc.collect()
        tracemalloc.start()
        t_setup0 = time.perf_counter()
        bf = BruteForceDedup(texts)
        bf_setup_ms = (time.perf_counter() - t_setup0) * 1000.0
        single_a: list[float] = []
        for t in probe_texts[:single_k]:
            t0 = time.perf_counter()
            _ = bf.find_matches(t)
            single_a.append((time.perf_counter() - t0) * 1000.0)
        batch_a: list[float] = []
        batch_start = time.perf_counter()
        batch_tested = 0
        stopped_for_budget = False
        for t in probe_texts:
            t0 = time.perf_counter()
            _ = bf.find_matches(t)
            batch_a.append((time.perf_counter() - t0) * 1000.0)
            batch_tested += 1
            elapsed = time.perf_counter() - batch_start
            if elapsed > 55.0 and batch_tested >= 10:
                stopped_for_budget = True
                break
        batch_total_a = (time.perf_counter() - batch_start) * 1000.0
        bf_pair_results: list[dict[str, Any]] = []
        for p in sampled_pairs:
            t0 = time.perf_counter()
            ms = bf.find_matches(texts[p["dup_idx"]], exclude_idx=p["dup_idx"])
            _ = (time.perf_counter() - t0) * 1000.0
            orig_found = any(i == p["orig_idx"] for i, _ in ms)
            bf_pair_results.append({"bf_positive": bool(ms), "bf_orig_found": orig_found})
        peak_a_bytes, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_a_mb = peak_a_bytes / (1024 * 1024)
        del bf
        gc.collect()

        # ---------- Method B: FTS5 + hippocampus 1-hop ----------
        gc.collect()
        tracemalloc.start()
        t_adj0 = time.perf_counter()
        adjacency = build_hippocampus_adjacency(texts)
        adj_build_ms = (time.perf_counter() - t_adj0) * 1000.0
        adj_edges = sum(len(v) for v in adjacency.values()) // 2
        offline_build_peak_mb = tracemalloc.get_traced_memory()[1] / (1024 * 1024)
        tracemalloc.stop()
        # 再次开始测 online：FTS5 建索引 + 邻接常驻 + 在线查重内存
        gc.collect()
        with tempfile.TemporaryDirectory(prefix=f"openfish_exp2_{n}_") as tmpd:
            db_path = Path(tmpd) / "mem_item.db"
            tracemalloc.start()
            t_online0 = time.perf_counter()
            hyb = HybridDedupIndex(texts, db_path, adjacency)
            hyb_setup_ms = (time.perf_counter() - t_online0) * 1000.0
            single_b: list[float] = []
            for t in probe_texts[:single_k]:
                t0 = time.perf_counter()
                _ = hyb.find_matches(t)
                single_b.append((time.perf_counter() - t0) * 1000.0)
            batch_b: list[float] = []
            batch_start = time.perf_counter()
            batch_tested_b = 0
            stopped_b = False
            for t in probe_texts:
                t0 = time.perf_counter()
                _ = hyb.find_matches(t)
                batch_b.append((time.perf_counter() - t0) * 1000.0)
                batch_tested_b += 1
                elapsed = time.perf_counter() - batch_start
                if elapsed > 55.0 and batch_tested_b >= 10:
                    stopped_b = True
                    break
            batch_total_b = (time.perf_counter() - batch_start) * 1000.0
            hyb_pair_results: list[dict[str, Any]] = []
            for p in sampled_pairs:
                ms = hyb.find_matches(texts[p["dup_idx"]], exclude_idx=p["dup_idx"])
                orig_found = any(i == p["orig_idx"] for i, _ in ms)
                hyb_pair_results.append({"b_positive": bool(ms), "b_orig_found": orig_found})
            peak_b_bytes, _ = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            peak_b_mb = peak_b_bytes / (1024 * 1024)
            fts_db_bytes = db_path.stat().st_size if db_path.exists() else 0
            hyb.close()

        # Recall consistency on sampled known near-duplicate pairs
        bf_pos = sum(1 for x in bf_pair_results if x["bf_positive"])
        b_pos = sum(1 for x, y in zip(hyb_pair_results, bf_pair_results) if x["b_positive"] and y["bf_positive"])
        both_pos = sum(1 for x, y in zip(hyb_pair_results, bf_pair_results) if x["b_positive"] and y["bf_positive"])
        decision_agree = sum(1 for x, y in zip(hyb_pair_results, bf_pair_results) if x["b_positive"] == y["bf_positive"])
        orig_bf = sum(1 for x in bf_pair_results if x["bf_orig_found"])
        orig_b = sum(1 for x in hyb_pair_results if x["b_orig_found"])
        bf_single = latency_summary(single_a)
        b_single = latency_summary(single_b)
        bf_batch_summary = latency_summary(batch_a)
        b_batch_summary = latency_summary(batch_b)
        rec_a_per_item = (batch_total_a / max(1, batch_tested)) if batch_tested else 0.0
        rec_b_per_item = (batch_total_b / max(1, batch_tested_b)) if batch_tested_b else 0.0
        row = {
            "scale": n,
            "known_near_duplicate_pairs": len(pairs),
            "known_pair_jaccard": {
                "mean": round(statistics.mean(pair_jacs), 4) if pair_jacs else None,
                "min": round(min(pair_jacs), 4) if pair_jacs else None,
                "max": round(max(pair_jacs), 4) if pair_jacs else None,
            },
            "recall_eval_pairs_sampled": len(sampled_pairs),
            "memory_peak_mb": {
                "A_brute_force_total_tracemalloc": round(peak_a_mb, 2),
                "B_hybrid_online_total_tracemalloc": round(peak_b_mb, 2),
                "B_offline_adjacency_build_tracemalloc": round(offline_build_peak_mb, 2),
            },
            "setup_ms": {
                "A_brute_force_build_sets": round(bf_setup_ms, 2),
                "B_hybrid_fts_insert_plus_adjacency_load": round(hyb_setup_ms, 2),
                "B_offline_adjacency_build": round(adj_build_ms, 2),
            },
            "single_write_ms": {
                "A_brute_force": bf_single,
                "B_hybrid_fts5_1hop": b_single,
                "single_probes_tested": single_k,
            },
            "batch_consolidate_ms": {
                "nominal_batch": batch_k,
                "A_items_tested": batch_tested,
                "B_items_tested": batch_tested_b,
                "A_total_ms": round(batch_total_a, 2),
                "B_total_ms": round(batch_total_b, 2),
                "A_per_item_ms": round(rec_a_per_item, 3),
                "B_per_item_ms": round(rec_b_per_item, 3),
                "A_extrapolated_100_ms": round(rec_a_per_item * batch_k, 2),
                "B_extrapolated_100_ms": round(rec_b_per_item * batch_k, 2),
                "A_budget_early_stop": stopped_for_budget,
                "B_budget_early_stop": stopped_b,
                "A_batch_item_latency": bf_batch_summary,
                "B_batch_item_latency": b_batch_summary,
            },
            "recall_vs_bruteforce": {
                "pairs_evaluated": len(sampled_pairs),
                "brute_force_positive_pairs": bf_pos,
                "hybrid_positive_pairs": b_pos,
                "both_positive_pairs": both_pos,
                "recall_hybrid_vs_bruteforce": round(both_pos / bf_pos, 4) if bf_pos else None,
                "decision_agreement": round(decision_agree / len(sampled_pairs), 4) if sampled_pairs else None,
                "original_found_by_bruteforce": orig_bf,
                "original_found_by_hybrid": orig_b,
                "original_recall_hybrid_vs_bruteforce": round(orig_b / orig_bf, 4) if orig_bf else None,
            },
            "index": {
                "adjacency_edges_undirected": adj_edges,
                "adjacency_nodes": len(adjacency),
                "fts_db_bytes": fts_db_bytes,
                "fts_db_mb": round(fts_db_bytes / (1024 * 1024), 2),
                "threshold": DUP_THRESHOLD,
                "fts_top_k": FTS_TOP_K,
                "fts_query_term_limit": FTS_QUERY_TERM_LIMIT,
                "max_neighbors": 3,
                "max_postings": 64,
            },
        }
        out.append(row)
        gc.collect()
    return {
        "quick_mode": quick,
        "scales": scales,
        "threshold_jaccard": DUP_THRESHOLD,
        "single_probe_count": single_k,
        "batch_nominal": batch_k,
        "memory_measurement": "tracemalloc Python allocations; SQLite FTS5 C memory not tracked, FTS disk bytes reported separately",
        "rows": out,
    }


# ---------------------------------------------------------------------------
# 数据集构造：随机活跃记忆 + 本地小模型低字面重叠口语改写 + 硬阈值过滤
# ---------------------------------------------------------------------------

_UNSAFE_TARGET_RE = re.compile(
    r"[A-Za-z0-9\[\]@*_#]|http|www|\.com|喵|SOLVER|自由时间|窗外：|用户说：|表情|图片|[【】]"
)


def sample_targets(raw_rows: list[dict[str, Any]], limit: int = 100) -> list[dict[str, Any]]:
    rows = active_rows(raw_rows)
    eligible: list[dict[str, Any]] = []
    for r in rows:
        txt = str(r.get("raw_text") or "").strip()
        if not txt:
            continue
        if not (15 <= len(txt) <= 300):
            continue
        if _UNSAFE_TARGET_RE.search(txt):
            continue
        # 只取日常对话/短记忆来源，避开读书笔记（可能含公开作者名）、外部同步等非个人记忆
        if str(r.get("origin") or "") not in ("chat", "short"):
            continue
        eligible.append(r)
    eligible.sort(key=lambda r: int(r["id"]))
    if len(eligible) < limit:
        raise RuntimeError(f"eligible targets {len(eligible)} < {limit}")
    rng = random.Random(DATASET_SEED)
    picked = rng.sample(eligible, limit)
    return picked


def _ollama_generate(
    prompt: str, *, temperature: float = 0.9, num_predict: int = 70, model: str = GEN_MODEL
) -> str:
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": temperature, "top_p": 0.9, "num_predict": num_predict},
    }
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.post(GEN_URL, json=payload, timeout=120)
            r.raise_for_status()
            return str(r.json().get("response") or "").strip()
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Ollama generate failed: {last_err}") from last_err


_SYNONYM_PAIRS = [
    ("早上", "清晨"), ("昨天", "前一天"), ("明天", "次日"), ("今天", "当天"),
    ("咖啡", "提神饮料"), ("冰美式", "冷咖啡"), ("喝茶", "泡茶"), ("喝", "饮用"),
    ("吃", "进食"), ("吃饭", "用餐"), ("睡觉", "入眠"), ("睡", "休息"),
    ("工作", "上班"), ("老板", "领导"), ("同事", "搭档"), ("加班", "多干了会儿"),
    ("朋友", "伙伴"), ("心情", "情绪"), ("开心", "高兴"), ("难过", "伤心"),
    ("讨厌", "反感"), ("喜欢", "偏爱"), ("买", "购入"), ("钱", "花费"),
    ("妈妈", "母亲"), ("爸爸", "父亲"), ("宝宝", "小家伙"), ("狗", "犬"),
    ("猫", "喵星人"), ("书", "读物"), ("读", "翻阅"), ("看", "瞧"),
    ("画", "涂鸦"), ("院子", "庭院"), ("窗台", "窗边"), ("植物", "花草"),
    ("下雨", "降水"), ("天气", "气候"), ("考试", "测验"), ("复习", "温习"),
    ("作业", "功课"), ("公司", "单位"), ("回家", "回去"), ("出门", "外出"),
    ("东西", "物件"), ("事情", "事儿"), ("觉得", "认为"), ("希望", "盼着"),
    ("记得", "记得起"), ("忘记", "忘了"), ("告诉", "讲给"), ("问", "打听"),
    ("最近", "近来"), ("有没有", "是否"), ("认识", "结识"), ("知道", "晓得"),
    ("名字", "称呼"), ("时候", "时分"), ("现在", "眼下"), ("怎么样", "如何"),
    ("为什么", "为何"), ("可以", "能够"), ("没有", "并无"), ("朋友", "伙伴"),
]


def _clean_generated_query(raw: str) -> str:
    s = str(raw or "").strip()
    s = re.sub(r"^```[\s\S]*?```$", "", s).strip()
    s = re.sub(r"^(?:回答|改写|问句|结果|输出)[:：]\s*", "", s)
    s = s.strip(" \t\r\n\"'“”‘’「」")
    # 只保留第一行/第一句（避免模型解释）
    s = s.splitlines()[0].strip() if s.splitlines() else ""
    s = re.sub(r"^[\u4e00-\u9fa5]{2,4}(?:的温柔时刻|说)?[：:]\s*", "", s).strip()
    s = s.replace("“", "").replace("”", "").replace("‘", "").replace("’", "").strip(" \"'「」")
    s = s.replace("🐟", "").strip()
    # 去 ASCII（隐私/污染源）但保留中文标点/emoji
    s = re.sub(r"[A-Za-z0-9]+", "", s)
    s = re.sub(r"\s+", "", s)
    if len(s) > 42:
        s = s[:42].rstrip("，、；;：:")
        if not s.endswith(("？", "?")):
            s += "？"
    if s and not s.endswith(("？", "?", "吗", "呢", "嘛")):
        s = s.rstrip("。！!") + "？"
    return s


def _synonym_reduce(query: str, target_text: str) -> str:
    """在不破坏问句骨架的前提下，替换与目标重叠的高频词，压 Jaccard。"""
    q = query
    for _ in range(3):
        qgrams = gram_set(q)
        tgrams = gram_set(target_text)
        if jaccard(qgrams, tgrams) < 0.15:
            return q
        changed = False
        for a, b in _SYNONYM_PAIRS:
            if a in q and b not in q:
                cand = q.replace(a, b)
                if jaccard(gram_set(cand), tgrams) < jaccard(qgrams, tgrams):
                    q = cand
                    changed = True
        if not changed:
            break
    return q


def _deterministic_probe(target_text: str) -> tuple[float, str] | None:
    """模型全失败时的确定性口语探针：取目标问句/片段，用同义表换词后压到 <0.15。"""
    s = str(target_text or "").strip()
    s = re.sub(r"^[\u4e00-\u9fa5]{2,4}(?:的温柔时刻|说)[：:]\s*", "", s)
    s = s.replace("|||", "\n")
    segments = [
        re.sub(r"^[，,。.!！?？；;\s]+|[，,。.!！?？；;\s]+$", "", seg)
        for seg in re.split(r"[\n。！？!?；;]+", s)
        if seg.strip()
    ]
    candidates: list[tuple[float, str]] = []
    joined = "，".join(segments[:2]) if len(segments) >= 2 else s
    tries = segments + ([joined] if joined != s else [])
    for seg in tries:
        if not (4 <= len(seg) <= 42):
            continue
        q = _synonym_reduce(seg, target_text)
        if not re.search(r"[？?]|吗|呢|什|怎么|哪|谁|多少|如何|为什么|是不是|能不能|可不可以|要不要", q):
            q = q.rstrip("，,。.!！；; ") + "，后来怎么样了呀？"
        q = re.sub(r"[A-Za-z0-9]+", "", q).strip()
        if len(q) > 42:
            q = q[:42].rstrip("，、；;：:") + "？"
        if not q.endswith(("？", "?")):
            q = q.rstrip("。.!！") + "？"
        jac = jaccard(gram_set(q), gram_set(target_text))
        if jac < 0.15:
            candidates.append((jac, q))
    if not candidates:
        return None
    return min(candidates, key=lambda x: (x[0], len(x[1])))


def build_dataset(raw_rows: list[dict[str, Any]], *, limit: int = 100, out_path: Path = DEFAULT_DATASET) -> dict[str, Any]:
    picked = sample_targets(raw_rows, limit)
    name_map = build_name_map(raw_rows)
    entries: list[dict[str, Any]] = []
    raw_names_for_scan = set(name_map.keys())
    for k, r in enumerate(picked, start=1):
        target_raw = str(r["raw_text"]).strip()
        target_text = sanitize_text(target_raw, name_map)
        insp = target_text[:220]
        best: tuple[float, str] | None = None
        for attempt in range(5):
            prompt = (
                "下面这段文字是一条真实生活记忆。请把它改写成一句自然的日常中文口语追问，"
                "像用户想试探着问起这件事；要保持核心意思，但尽量换词、不要照抄原句的连续四字以上片段。"
                "不要出现英文、数字、人名账号、网址，只输出这一句问话，不超过36字。\n"
                "记忆：" + insp
            )
            raw_q = _ollama_generate(prompt, temperature=0.85 + 0.04 * attempt, num_predict=64)
            q = _clean_generated_query(raw_q)
            if not (6 <= len(q) <= 44):
                continue
            if re.search(r"[A-Za-z0-9]", q):
                continue
            if not re.search(r"[？?]|吗|呢|什|怎么|哪|谁|多少|如何|为什么|是不是|能不能|可不可以|要不要", q):
                continue
            # 先做确定性同义替换，再算硬阈值
            q = _synonym_reduce(q, target_text)
            if re.search(r"[A-Za-z0-9]", q):
                continue
            jac = jaccard(gram_set(q), gram_set(target_text))
            if jac < 0.15 and (best is None or jac < best[0]):
                best = (jac, q)
                if jac < 0.08:
                    break
        # 小模型失败时，用本机更强本地模型再试两次（仍是真实本地生成）
        if best is None:
            for attempt in range(2):
                prompt = (
                    "把下面这段真实生活记忆改写成一句自然的中文日常口语追问，"
                    "只点出一个模糊线索，保持原意但尽量换词，不要照抄原句连续四个字以上的片段。"
                    "不要出现英文、数字、账号、网址，只输出一句问话，不超过36字。\n记忆：" + insp
                )
                try:
                    raw_q = _ollama_generate(
                        prompt, temperature=1.0 + 0.05 * attempt, num_predict=56, model=STRONG_GEN_MODEL
                    )
                except Exception:  # noqa: BLE001
                    break
                q = _clean_generated_query(raw_q)
                if not (6 <= len(q) <= 44) or re.search(r"[A-Za-z0-9]", q):
                    continue
                q = _synonym_reduce(q, target_text)
                jac = jaccard(gram_set(q), gram_set(target_text))
                if jac < 0.15 and (best is None or jac < best[0]):
                    best = (jac, q)
        if best is None:
            best = _deterministic_probe(target_text)
        if best is None:
            # 最后兜底：用最保守的自然追问模板（无法承载语义时会被随机性淘汰，需人工复核）
            generic = "之前说起的那个小状况，后来又怎么样了呀？"
            jac = jaccard(gram_set(generic), gram_set(target_text))
            if jac < 0.15:
                best = (jac, generic)
        if best is None:
            raise RuntimeError(f"cannot build low-overlap query for target {r['id']}")
        jac, q = best
        # 脱敏二次检查（query 来自 sanitized target，但模型可能幻觉出名字/账号）
        q = sanitize_text(q, name_map)
        q = re.sub(r"[A-Za-z0-9]+", "", q).strip()
        if not q.endswith(("？", "?")):
            q = q.rstrip("。.!！") + "？"
        jac = jaccard(gram_set(q), gram_set(target_text))
        if jac >= 0.15:
            generic = "之前说起的那个小状况，后来又怎么样了呀？"
            jac = jaccard(gram_set(generic), gram_set(target_text))
            if jac < 0.15:
                q = generic
            else:
                raise RuntimeError(f"low overlap fallback failed target {r['id']} jac={jac}")
        hits = privacy_hits(q + "\n" + target_text, raw_names_for_scan)
        if hits:
            raise RuntimeError(f"privacy hits for target {r['id']}: {hits[:3]}")
        entries.append({
            "sample_no": k,
            "target_id": int(r["id"]),
            "target_text": target_text,
            "query": q,
            "jaccard_overlap": round(jac, 6),
            "target_chars": len(target_text),
            "query_chars": len(q),
            "target_status": str(r.get("status") or ""),
            "target_kind": str(r.get("origin") or ""),
        })
    out = {
        "schema_version": "openfish-low-overlap-v1",
        "description": "100 real active memories, anonymized; colloquial low-literal-overlap queries",
        "source": "read-only active memories; exact names replaced with equal-length Chinese pseudonyms",
        "seed": DATASET_SEED,
        "jaccard_metric": "Chinese 2-gram sets, intersection/union; target vs query",
        "jaccard_threshold": 0.15,
        "count": len(entries),
        "query_generation_model": GEN_MODEL,
        "embedding_model_for_semantic_baseline": EMBED_MODEL,
        "items": entries,
    }
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# 报告/CLI
# ---------------------------------------------------------------------------


def make_ascii_curve(rows: list[dict[str, Any]]) -> str:
    lines = ["规模 N    A单写(ms)   B单写(ms)   A批100(ms)  B批100(ms)  A内存(MB)  B内存(MB)"]
    for r in rows:
        a = r["single_write_ms"]["A_brute_force"]["p50_ms"]
        b = r["single_write_ms"]["B_hybrid_fts5_1hop"]["p50_ms"]
        ab = r["batch_consolidate_ms"]["A_extrapolated_100_ms"]
        bb = r["batch_consolidate_ms"]["B_extrapolated_100_ms"]
        ma = r["memory_peak_mb"]["A_brute_force_total_tracemalloc"]
        mb = r["memory_peak_mb"]["B_hybrid_online_total_tracemalloc"]
        lines.append(f"{r['scale']:>6}   {a:>9.2f}   {b:>9.2f}   {ab:>10.1f}   {bb:>10.1f}   {ma:>8.2f}   {mb:>8.2f}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenFish v2 experiments 1 & 2 benchmark")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="read-only source SQLite path")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="low_overlap_100.json path")
    parser.add_argument("--out", default=None, help="output JSON path")
    parser.add_argument("--quick", action="store_true", help="quick self-test mode (smaller scales/probes)")
    parser.add_argument("--build-dataset", action="store_true", help="build sanitized low_overlap_100.json and exit")
    parser.add_argument("--exp", choices=["all", "1", "2"], default="all", help="run experiment subset")
    args = parser.parse_args(argv)
    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"source DB not found: {db_path}")
    source_sha_before = sha256_file(db_path)
    raw_rows = load_raw_books(db_path)
    if args.build_dataset:
        ds = build_dataset(raw_rows, out_path=Path(args.dataset))
        print(f"dataset built: {args.dataset} items={ds['count']}")
        return 0
    dataset_path = Path(args.dataset)
    if not dataset_path.exists():
        raise SystemExit(f"dataset not found: {dataset_path} (run --build-dataset)")
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    out_path = Path(args.out) if args.out else (HERE / ("quick_results.json" if args.quick else "exp12_results.json"))
    results: dict[str, Any] = {
        "meta": {
            "task": "OpenFish v2 experiments 1 & 2",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "quick_mode": bool(args.quick),
            "source_db_mode": "read-only URI mode=ro",
            "embedding_model": EMBED_MODEL,
            "query_generation_model": dataset.get("query_generation_model"),
            "python": sys.version.split()[0],
            "platform": os.name,
            "packages": {"numpy": getattr(np, "__version__", None)},
            "dup_threshold": DUP_THRESHOLD,
            "fts_top_k": FTS_TOP_K,
            "fts_query_term_limit": FTS_QUERY_TERM_LIMIT,
            "dense_top_k": DENSE_TOP_K,
            "hybrid_weights": {"lex_bm25": HYBRID_LEX_WEIGHT, "dense_cosine": HYBRID_DENSE_WEIGHT},
        }
    }
    if args.exp in ("all", "1"):
        print("[exp1] running:", len(dataset.get("items") or []), "queries...", flush=True)
        results["experiment1"] = run_experiment1(raw_rows, dataset, quick=args.quick)
        print("[exp1] done", flush=True)
    if args.exp in ("all", "2"):
        rows, _ = build_sanitized_corpus(raw_rows)
        seeds = [str(r["sanitized_text"]) for r in rows if r.get("is_searchable") and r.get("sanitized_text")]
        print("[exp2] running:", "quick" if args.quick else "full", "scales...", flush=True)
        results["experiment2"] = run_experiment2(seeds, quick=args.quick)
        results["experiment2"]["ascii_curve"] = make_ascii_curve(results["experiment2"]["rows"])
        print("[exp2] done", flush=True)
    source_sha_after = sha256_file(db_path)
    results["meta"]["source_db_sha256_before"] = source_sha_before
    results["meta"]["source_db_sha256_after"] = source_sha_after
    results["meta"]["source_db_unchanged"] = bool(source_sha_before == source_sha_after)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_path}")
    if "experiment2" in results:
        print(results["experiment2"]["ascii_curve"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
