#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""睡眠期「离线海马体」联想与艾宾浩斯遗忘模块（0 外部 API 成本，非破坏性）。

三大子引擎：
1. 艾宾浩斯动态保留率分层（vivid / fading / dormant），写入 hippocampus_retention.json；
2. 跨天卡片联想网络（A-MEM 启发，0 LLM 离线构边），写入 memory_links.jsonl；
3. 原话立场漂移账本（Verbatim Opinion Drift，100% 逐字保留原话），写入 opinion_drift.jsonl。

铁律：对 xiaoyu.db 永远以 ?mode=ro 只读打开，绝不修改或删除 books 主表任何行。
依赖：仅使用 Python 标准库；numpy 可选（try/except 自动降级纯 Python）。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import struct
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

try:  # 可选加速依赖，缺失时自动纯 Python 降级
    import numpy as np  # type: ignore
    _HAS_NUMPY = True
except Exception:  # noqa: BLE001
    np = None  # type: ignore
    _HAS_NUMPY = False

_STOPWORDS = {
    "今天", "昨天", "明天", "现在", "时候", "这个", "那个", "一下", "什么",
    "怎么", "其实", "还是", "就是", "可以", "没有", "不要", "知道", "觉得",
    "一点", "事情", "东西", "这么", "那么", "这里", "那里", "自己", "因为",
    "所以", "虽然", "但是", "如果", "而且", "已经", "我们", "你们", "他们",
    "出来", "进去", "起来", "下去", "一个", "两个", "有点", "觉得", "晚上",
    "早上", "下午", "中午", "天气", "日记",
    # 高频泛词/情绪衬词：压掉伪主题配对（如"最近/感觉/天真"）
    "最近", "感觉", "天真", "实在", "真的", "好像", "可能", "或者", "然后",
    "比较", "非常", "特别", "挺", "太", "很", "更", "最", "也", "都", "还",
    "没意思", "意思", "开心", "舒服", "安静", "吵闹", "节奏",
}
_FILLER_PHRASES = tuple(sorted((w for w in _STOPWORDS if len(w) >= 2), key=len, reverse=True))

_NEG_MARKERS = (
    "讨厌", "烦", "不想", "卡住", "卡在", "枯了", "枯透", "输了", "憋屈",
    "难看", "丑", "潮叽叽", "吵", "反酸", "熬夜", "害怕", "讨厌死", "最烦",
    "没意思", "受不了", "太冷", "起不来",
)
_POS_MARKERS = (
    "助眠", "顺眼", "喜欢", "翻完", "赢回", "复仇成功", "好看", "酷", "挺好",
    "舒服", "清净", "安静", "挺暖", "开心", "来劲", "真绝", "没以前那么烦",
    "不错", "改种", "躺平",
)


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)


def _read_jsonl_safe(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _parse_dt(raw: Any, fallback: datetime) -> datetime:
    text = str(raw or "").strip()
    if not text:
        return fallback
    try:
        if len(text) == 10:
            d = date.fromisoformat(text)
            return datetime(d.year, d.month, d.day, tzinfo=fallback.tzinfo)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=fallback.tzinfo)
        return dt
    except ValueError:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
        if m:
            try:
                d = date.fromisoformat(m.group(1))
                return datetime(d.year, d.month, d.day, tzinfo=fallback.tzinfo)
            except ValueError:
                pass
    return fallback


def _extract_tokens(text: str) -> list[str]:
    """抽取过滤停用词后的中文 2-gram 与英文/数字词作为主题锚点。"""
    s = str(text or "")
    # 先剔除"最近/感觉/天真/第N天"等高频衬词，避免相邻停用词拼出
    # "近感/四天/第四"这类伪主题锚点（仅按 2-gram 过滤是拦不住的）。
    s = re.sub(r"第[0-9一二三四五六七八九十百]+天?", " ", s)
    for phrase in _FILLER_PHRASES:
        s = s.replace(phrase, " ")
    tokens: list[str] = []
    for chunk in re.findall(r"[\u4e00-\u9fa5]{2,}", s):
        if len(chunk) == 2:
            if chunk not in _STOPWORDS:
                tokens.append(chunk)
        else:
            for i in range(len(chunk) - 1):
                bg = chunk[i : i + 2]
                if bg not in _STOPWORDS:
                    tokens.append(bg)
    for w in re.findall(r"[A-Za-z0-9]{2,}", s.lower()):
        tokens.append(w)
    return tokens


def _decode_embedding(raw: Any) -> list[float] | None:
    if raw is None:
        return None
    if isinstance(raw, list) and raw:
        try:
            return [float(x) for x in raw]
        except (TypeError, ValueError):
            return None
    if isinstance(raw, (bytes, bytearray)) and len(raw) >= 8 and len(raw) % 4 == 0:
        n = len(raw) // 4
        return list(struct.unpack(f"<{n}f", raw))
    if isinstance(raw, str) and raw.startswith("["):
        try:
            arr = json.loads(raw)
            if isinstance(arr, list) and arr:
                return [float(x) for x in arr]
        except (ValueError, TypeError):
            return None
    return None


def _cosine_py(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def load_books_readonly(db_path: Path) -> list[dict[str, Any]]:
    """以 ?mode=ro 只读读取 SQLite books 表（自动兼容常见列名）。"""
    p = Path(db_path).resolve()
    if not p.exists():
        return []
    ro_uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(ro_uri, uri=True)
    try:
        cols = [row[1] for row in con.execute("PRAGMA table_info(books)").fetchall()]
        if not cols:
            return []
        col_set = set(cols)

        def pick(*names: str) -> str | None:
            for nm in names:
                if nm in col_set:
                    return nm
            return None

        c_id = pick("id", "rowid")
        c_content = pick("content", "text", "body", "memory", "title")
        c_summary = pick("summary")
        # summary 书 content 已清空：回退用 summary 参与保留率与主题分层
        if "content" in col_set and "summary" in col_set:
            text_expr = "CASE WHEN TRIM(COALESCE(content, '')) != '' THEN content ELSE summary END"
        elif c_content:
            text_expr = c_content
        elif c_summary:
            text_expr = c_summary
        else:
            return []
        c_at = pick("last_accessed", "updated_at", "created_at", "at", "ts")
        c_created = pick("created_at", "at", "ts", "last_accessed", "updated_at")
        c_reh = pick("rehearsal_count", "access_count", "hits", "recall_count")
        c_imp = pick("mv", "importance", "weight", "salience")
        c_emb = pick("embedding", "emb", "vector")

        select_exprs = [
            f"{c_id or 'rowid'} AS _id",
            f"{text_expr} AS _text",
            f"{c_at or 'NULL'} AS _last_at",
            f"{c_created or 'NULL'} AS _created_at",
            f"{c_reh or '0'} AS _rehearsal",
            f"{c_imp or '0'} AS _importance",
            f"{c_emb or 'NULL'} AS _embedding",
        ]
        # 软遗忘/被覆写的书不参与任何保留率与联想边构建（防止僵尸复活）
        where_sql = ""
        if "status" in col_set:
            where_sql = " WHERE COALESCE(status, 'active') NOT IN ('suppressed', 'superseded')"
        rows = con.execute(
            f"SELECT {', '.join(select_exprs)} FROM books{where_sql}"
        ).fetchall()
        out: list[dict[str, Any]] = []
        for mid, txt, last_at, created_at, reh, imp, emb in rows:
            s_txt = str(txt or "").strip()
            if not s_txt:
                continue
            out.append({
                "id": int(mid),
                "text": s_txt,
                "last_accessed": last_at or created_at or "",
                "created_at": created_at or last_at or "",
                "rehearsal_count": int(reh or 0),
                "importance": float(imp or 0.0),
                "embedding": _decode_embedding(emb),
            })
        return out
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 1. 艾宾浩斯动态保留率分层（非破坏性）
# ---------------------------------------------------------------------------

def compute_retention(
    delta_days: float,
    rehearsal_count: int = 0,
    salience_boost: float = 0.0,
    base_stability: float = 10.0,
) -> float:
    """R(t) = exp(-dt / S), S = S0 * (1 + 0.6 * ln(1 + rehearsal)) * (1 + salience_boost)."""
    dt = max(0.0, float(delta_days))
    reh = max(0, int(rehearsal_count))
    boost = max(0.0, min(2.0, float(salience_boost)))
    stability = max(0.5, float(base_stability)) * (1.0 + 0.6 * math.log1p(reh)) * (1.0 + boost)
    return math.exp(-dt / stability)


def classify_tier(retention: float) -> str:
    if retention >= 0.55:
        return "vivid"
    if retention >= 0.20:
        return "fading"
    return "dormant"


def build_retention_snapshot(
    memories: list[dict[str, Any]],
    now: datetime | None = None,
    base_stability: float = 10.0,
) -> dict[str, Any]:
    ref_now = now or datetime.now().astimezone()
    max_imp = max((max(0.0, float(m.get("importance") or 0.0)) for m in memories), default=0.0)

    items: dict[str, dict[str, Any]] = {}
    counts = {"vivid": 0, "fading": 0, "dormant": 0}

    for m in memories:
        mid = int(m["id"])
        dt_obj = _parse_dt(m.get("last_accessed") or m.get("created_at"), ref_now)
        delta_days = max(0.0, (ref_now - dt_obj).total_seconds() / 86400.0)
        imp = max(0.0, float(m.get("importance") or 0.0))
        salience_boost = (imp / max_imp) if max_imp > 0.0 else 0.0
        reh = int(m.get("rehearsal_count") or 0)
        r = compute_retention(delta_days, reh, salience_boost, base_stability=base_stability)
        tier = classify_tier(r)
        counts[tier] += 1
        items[str(mid)] = {
            "retention": round(r, 4),
            "tier": tier,
            "delta_days": round(delta_days, 2),
            "rehearsal_count": reh,
            "salience_boost": round(salience_boost, 3),
        }

    return {
        "generated_at": ref_now.isoformat(timespec="seconds"),
        "base_stability": base_stability,
        "summary": counts,
        "total": len(memories),
        "items": items,
    }


def retention_multiplier(memory_id: int, snapshot: dict[str, Any]) -> float:
    """纯函数：返回检索微调乘数（vivid=1.0, fading=0.80~0.95, dormant=0.60）。"""
    items = snapshot.get("items") if isinstance(snapshot, dict) else None
    if not isinstance(items, dict):
        return 1.0
    entry = items.get(str(memory_id))
    if not isinstance(entry, dict):
        return 1.0
    tier = str(entry.get("tier") or "vivid")
    r = float(entry.get("retention") or 1.0)
    if tier == "vivid":
        return 1.0
    if tier == "fading":
        return round(0.80 + 0.15 * max(0.0, min(1.0, (r - 0.20) / 0.35)), 4)
    return 0.60


# ---------------------------------------------------------------------------
# 2. 跨天卡片联想网络（A-MEM Zettelkasten 启发，0 LLM）
# ---------------------------------------------------------------------------

def build_memory_links(
    memories: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    window_days: int = 7,
    top_k: int = 3,
    min_score: float = 0.18,
    dup_threshold: float = 0.92,
) -> list[dict[str, Any]]:
    """为最近 window_days 天内的新记忆构建跨天高价值联想边（过滤当天与近似重复）。"""
    ref_now = now or datetime.now().astimezone()
    cutoff = ref_now - timedelta(days=max(1, int(window_days)))
    stamp = ref_now.isoformat(timespec="seconds")

    # 预处理日期与词法集合 + IDF
    n_docs = max(1, len(memories))
    df: Counter[str] = Counter()
    parsed: list[dict[str, Any]] = []

    for m in memories:
        dt_obj = _parse_dt(m.get("created_at") or m.get("last_accessed"), ref_now)
        toks = set(_extract_tokens(str(m.get("text") or "")))
        for t in toks:
            df[t] += 1
        parsed.append({
            "id": int(m["id"]),
            "date": dt_obj.date().isoformat(),
            "dt": dt_obj,
            "tokens": toks,
            "embedding": m.get("embedding"),
        })

    idf = {t: math.log((n_docs + 1.0) / (c + 1.0)) + 1.0 for t, c in df.items()}
    idf_sq = {t: v * v for t, v in idf.items()}
    # 高 DF 泛词剪枝：df > 15% 文档的词没有区分度，直接不进倒排索引/相似度
    max_df = max(3, int(n_docs * 0.15))
    for p in parsed:
        link_toks = {t for t in p["tokens"] if df.get(t, 0) <= max_df}
        p["link_tokens"] = link_toks
        p["link_norm"] = math.sqrt(sum(idf_sq.get(t, 1.0) for t in link_toks))
    recent = [p for p in parsed if p["dt"] >= cutoff]

    # 若全部新记忆都有向量且可用 numpy，批量矩阵计算余弦；否则逐对 IDF 加权 Jaccard
    use_emb_all = all(p["embedding"] is not None for p in parsed) and len(parsed) > 1
    emb_matrix = None
    if use_emb_all and _HAS_NUMPY:
        mat = np.asarray([p["embedding"] for p in parsed], dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        emb_matrix = mat / norms

    id_to_idx = {p["id"]: i for i, p in enumerate(parsed)}

    # 倒排索引加速纯词法扫描，确保 500 条记忆 << 0.1s
    inverted: dict[str, list[int]] = defaultdict(list)
    for idx, p in enumerate(parsed):
        for t in p["link_tokens"]:
            inverted[t].append(idx)

    links: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()

    for src in recent:
        s_idx = id_to_idx[src["id"]]
        s_toks = src["link_tokens"]
        if not s_toks and src["embedding"] is None:
            continue

        if use_emb_all:
            cand_indices = range(len(parsed))
        else:
            cand_set: set[int] = set()
            for t in s_toks:
                for ci in inverted.get(t, ()):
                    if ci != s_idx:
                        cand_set.add(ci)
            cand_indices = cand_set

        candidates: list[tuple[float, dict[str, Any], list[str]]] = []
        for ci in cand_indices:
            if ci == s_idx:
                continue
            dst = parsed[ci]
            # 过滤同一天（避免自环/当天复读）
            if dst["date"] == src["date"]:
                continue

            shared = s_toks & dst["link_tokens"]
            if use_emb_all:
                if emb_matrix is not None:
                    score = float(np.dot(emb_matrix[s_idx], emb_matrix[ci]))
                else:
                    score = _cosine_py(src["embedding"], dst["embedding"])
            else:
                if not shared:
                    continue
                w_inter = sum(idf_sq.get(t, 1.0) for t in shared)
                norm_s = src["link_norm"]
                norm_d = dst["link_norm"]
                cosine = (w_inter / (norm_s * norm_d)) if (norm_s * norm_d) > 0 else 0.0
                min_len = min(len(s_toks), len(dst["link_tokens"]))
                overlap = (len(shared) / min_len) if min_len > 0 else 0.0
                score = 0.5 * cosine + 0.5 * overlap

            if score > dup_threshold or score < min_score:
                continue
            top_anchors = sorted(shared, key=lambda t: idf.get(t, 1.0), reverse=True)[:4]
            candidates.append((score, dst, top_anchors))

        candidates.sort(key=lambda x: x[0], reverse=True)
        kept = 0
        for score, dst, anchors in candidates:
            pair_key = (min(src["id"], dst["id"]), max(src["id"], dst["id"]))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            links.append({
                "src_id": src["id"],
                "dst_id": dst["id"],
                "score": round(score, 4),
                "shared_anchors": anchors,
                "link_type": "thematic_bridge",
                "created_at": stamp,
            })
            kept += 1
            if kept >= top_k:
                break

    return links


def expand_associated_ids(
    seed_ids: list[int],
    links_path: Path,
    max_hops: int = 1,
    limit: int = 5,
) -> list[tuple[int, float, list[str]]]:
    """根据 memory_links.jsonl 以 BFS 快速拉起跨天关联记忆 ID（< 2ms）。"""
    seeds = {int(x) for x in seed_ids}
    if not seeds or limit <= 0 or max_hops <= 0:
        return []
    rows = _read_jsonl_safe(Path(links_path))
    if not rows:
        return []

    adj: dict[int, list[tuple[int, float, list[str]]]] = defaultdict(list)
    for r in rows:
        try:
            u = int(r["src_id"])
            v = int(r["dst_id"])
            sc = float(r.get("score") or 0.0)
            anc = [str(a) for a in (r.get("shared_anchors") or [])]
        except (KeyError, TypeError, ValueError):
            continue
        adj[u].append((v, sc, anc))
        adj[v].append((u, sc, anc))

    visited = set(seeds)
    best: dict[int, tuple[float, list[str]]] = {}
    frontier = [(sid, 1.0) for sid in seeds]

    for _ in range(max_hops):
        next_frontier: list[tuple[int, float]] = []
        for node, weight in frontier:
            for nb, sc, anc in adj.get(node, ()):
                if nb in seeds:
                    continue
                eff = weight * sc
                prev = best.get(nb)
                if prev is None or eff > prev[0]:
                    best[nb] = (eff, anc)
                if nb not in visited:
                    visited.add(nb)
                    next_frontier.append((nb, eff))
        frontier = next_frontier

    ranked = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)
    return [(nid, round(val[0], 4), val[1]) for nid, val in ranked[:limit]]


# ---------------------------------------------------------------------------
# 3. 原话立场漂移账本（Verbatim Opinion Drift，100% 逐字保留）
# ---------------------------------------------------------------------------

def _sentiment_polarity(text: str) -> int:
    """粗粒度情绪极性：-1 负面，+1 正面，0 中性/混合时按末尾倾向判定。"""
    s = str(text or "")
    # 「没以前那么烦」这类显式反转短语归为正面
    if "没以前那么烦" in s or "没以前那么讨厌" in s:
        return 1
    neg = sum(1 for m in _NEG_MARKERS if m in s)
    pos = sum(1 for m in _POS_MARKERS if m in s)
    if neg > 0 and pos == 0:
        return -1
    if pos > 0 and neg == 0:
        return 1
    if pos > neg:
        return 1
    if neg > pos:
        return -1
    return 0


def detect_opinion_drifts(
    opinions_path: Path,
    existing_drifts: list[dict[str, Any]] | None = None,
    *,
    now: datetime | None = None,
    min_gap_days: int = 2,
) -> list[dict[str, Any]]:
    """扫描 her_opinions.jsonl，配对跨时间 (>= min_gap_days) 的极性反转原话。"""
    ref_now = now or datetime.now().astimezone()
    stamp = ref_now.isoformat(timespec="seconds")
    opinions = _read_jsonl_safe(Path(opinions_path))

    existing = list(existing_drifts or [])
    seen_pairs: set[tuple[str, str]] = {
        (
            str((d.get("old") or {}).get("quote") or ""),
            str((d.get("new") or {}).get("quote") or ""),
        )
        for d in existing
    }

    parsed: list[dict[str, Any]] = []
    for row in opinions:
        quote = str(row.get("quote") or "").strip()
        if not quote:
            continue
        dt_obj = _parse_dt(row.get("at") or row.get("ts"), ref_now)
        topics = [str(t).strip() for t in (row.get("topics") or []) if str(t).strip()]
        anchors = set(topics) if topics else set(_extract_tokens(quote))
        parsed.append({
            "at": dt_obj.date().isoformat(),
            "date": dt_obj.date(),
            "quote": quote,  # 原话 100% 逐字保留
            "anchors": anchors,
            "explicit_topics": bool(topics),
            "polarity": _sentiment_polarity(quote),
        })

    parsed.sort(key=lambda x: x["date"])
    new_drifts: list[dict[str, Any]] = []

    for i in range(len(parsed)):
        old = parsed[i]
        if old["polarity"] == 0:
            continue
        for j in range(i + 1, len(parsed)):
            new = parsed[j]
            if (new["date"] - old["date"]).days < min_gap_days:
                continue
            if new["polarity"] == 0 or new["polarity"] == old["polarity"]:
                continue
            shared = sorted(old["anchors"] & new["anchors"])
            if not shared:
                continue
            # 无显式 topics 的自动 2-gram 主题：至少 2 个共享锚点才算真反转
            if (not old.get("explicit_topics") and not new.get("explicit_topics")
                    and len(shared) < 2):
                continue
            key = (old["quote"], new["quote"])
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            new_drifts.append({
                "topic_anchors": shared[:4],
                "old": {"at": old["at"], "quote": old["quote"]},
                "new": {"at": new["at"], "quote": new["quote"]},
                "drift_type": "sentiment_shift",
                "detected_at": stamp,
            })

    return existing + new_drifts


def recall_drift_block(query: str, drift_path: Path, limit: int = 2) -> str:
    """按当前查询主题渲染自然短句立场演进提示块。"""
    q = str(query or "").strip()
    if not q or limit <= 0:
        return ""
    drifts = _read_jsonl_safe(Path(drift_path))
    if not drifts:
        return ""

    hits: list[dict[str, Any]] = []
    for d in drifts:
        anchors = [str(a) for a in (d.get("topic_anchors") or []) if str(a)]
        if any(a in q for a in anchors):
            hits.append(d)
    if not hits:
        return ""
    # 最新立场反转优先（原实现正序扫到最老一条就 break）
    hits.sort(
        key=lambda d: (
            str((d.get("new") or {}).get("at") or ""),
            str((d.get("old") or {}).get("at") or ""),
        ),
        reverse=True,
    )
    hits = hits[:limit]

    lines = ["【你以前的看法后来变了（原话对比，聊天碰到再自然提）】"]
    for h in hits:
        topic = (h.get("topic_anchors") or ["这事"])[0]
        old = h.get("old") or {}
        new = h.get("new") or {}
        lines.append(
            f"- 聊「{topic}」：{old.get('at', '')} 说“{old.get('quote', '')}” → "
            f"{new.get('at', '')} 变成“{new.get('quote', '')}”"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 睡眠期一键整合入口
# ---------------------------------------------------------------------------

def run_sleep_consolidation(
    db_path: Path,
    data_dir: Path,
    *,
    now: datetime | None = None,
    window_days: int = 7,
    top_k: int = 3,
    base_stability: float = 10.0,
) -> dict[str, Any]:
    """睡眠期离线整合：只读 db_path，原子写出 retention/links/drift 三个副产物文件。"""
    ref_now = now or datetime.now().astimezone()
    base = Path(data_dir)
    base.mkdir(parents=True, exist_ok=True)

    memories = load_books_readonly(Path(db_path))

    # 1. 艾宾浩斯保留率快照
    snapshot = build_retention_snapshot(memories, now=ref_now, base_stability=base_stability)
    retention_path = base / "hippocampus_retention.json"
    _atomic_write_json(retention_path, snapshot)

    # 2. 跨天联想边
    links = build_memory_links(memories, now=ref_now, window_days=window_days, top_k=top_k)
    links_path = base / "memory_links.jsonl"
    # 增量保留历史高分跨天边（剔除已 suppressed/superseded/消失节点），
    # 不再每晚全量覆盖抹掉 >window_days 的老跨天联想。
    active_ids = {int(m["id"]) for m in memories}
    merged_links: dict[tuple[int, int], dict[str, Any]] = {}

    def _consider_link(row: Any) -> None:
        if not isinstance(row, dict):
            return
        try:
            u = int(row["src_id"])
            v = int(row["dst_id"])
            sc = float(row.get("score") or 0.0)
        except (KeyError, TypeError, ValueError):
            return
        if u == v or u not in active_ids or v not in active_ids:
            return
        key = (min(u, v), max(u, v))
        prev = merged_links.get(key)
        if prev is None or sc > float(prev.get("score") or 0.0):
            merged = dict(row)
            merged["src_id"] = u
            merged["dst_id"] = v
            merged["score"] = round(sc, 4)
            merged_links[key] = merged

    for old_row in _read_jsonl_safe(links_path):
        _consider_link(old_row)
    for new_row in links:
        _consider_link(new_row)
    by_src: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for merged in merged_links.values():
        by_src[int(merged["src_id"])].append(merged)
    kept_links: list[dict[str, Any]] = []
    for src_rows in by_src.values():
        src_rows.sort(
            key=lambda r: (float(r.get("score") or 0.0), -int(r.get("dst_id") or 0)),
            reverse=True,
        )
        kept_links.extend(src_rows[: max(1, int(top_k))])
    kept_links.sort(
        key=lambda r: (int(r["src_id"]), -float(r.get("score") or 0.0), int(r["dst_id"]))
    )
    _atomic_write_jsonl(links_path, kept_links)

    # 3. 原话立场漂移配对（增量去重）
    opinions_path = base / "her_opinions.jsonl"
    drift_path = base / "opinion_drift.jsonl"
    existing_drifts = _read_jsonl_safe(drift_path)
    merged_drifts = detect_opinion_drifts(opinions_path, existing_drifts=existing_drifts, now=ref_now)
    _atomic_write_jsonl(drift_path, merged_drifts)

    return {
        "memories_scanned": len(memories),
        "retention_summary": snapshot["summary"],
        "links_written": len(kept_links),
        "links_new": len(links),
        "drifts_total": len(merged_drifts),
        "drifts_added": len(merged_drifts) - len(existing_drifts),
        "numpy_used": _HAS_NUMPY,
        "outputs": {
            "retention": str(retention_path),
            "links": str(links_path),
            "drift": str(drift_path),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="睡眠期离线海马体联想与艾宾浩斯遗忘模块")
    parser.add_argument("--db", required=True, help="xiaoyu.db 只读路径")
    parser.add_argument("--data-dir", required=True, help="输出与 her_opinions.jsonl 所在目录")
    parser.add_argument("--window-days", type=int, default=7)
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args(argv)

    summary = run_sleep_consolidation(
        db_path=Path(args.db),
        data_dir=Path(args.data_dir),
        window_days=args.window_days,
        top_k=args.top_k,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
