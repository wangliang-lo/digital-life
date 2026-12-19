#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零图库轻量双时态事实账本（对标 Zep/Graphiti，无需 Neo4j、0 外部 API 成本）。

双时态维度：
- valid_from / valid_to ：事实在现实世界生效的时间区间 [T_valid_start, T_valid_end)
- ingested_at           ：系统记录该事实的摄入时间 T_ingest
- superseded_by         ：旧事实被新事实取代时自动指向新记录 id（永不物理删除）

设计目标：
- 新事实写入时在事务内自动封口旧活跃事实，支持时间旅行查询 query_as_of；
- render_conflict_aware_block 输出极短的冲突消解友好短句（无匹配返回 ""，0 token 浪费）。
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "bitemporal_facts.db"

_STOPWORDS = {
    "今天", "昨天", "明天", "现在", "时候", "这个", "那个", "一下", "什么",
    "怎么", "其实", "还是", "就是", "可以", "没有", "不要", "知道", "觉得",
    "早上", "晚上", "下午", "中午", "刚才", "最近", "是不是", "猜我",
}

# 查询口语 → 双时态谓词的同义词映射（谓词/值命中高分，主语命中只给低基础分）
_PREDICATE_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "早上饮品": ("喝", "饮品", "饮料", "咖啡", "茶", "美式", "拿铁", "豆浆", "奶", "水"),
    "窗台植物": ("植物", "花", "种", "院子", "窗台", "阳台", "薄荷", "番茄", "多肉", "绿萝", "盆栽"),
    "作息": ("睡", "熬夜", "几点", "起床", "作息", "休息"),
    "睡觉时间": ("睡", "熬夜", "几点", "作息", "入睡"),
    "起床节律": ("醒", "起床", "起不来", "作息", "闹钟"),
    "工作地点": ("工作", "上班", "在哪儿", "哪里", "公司", "岗位", "地点", "跳去", "离职"),
    "工作岗位": ("工作", "岗位", "做什么", "职位", "角色", "前端", "后端", "全栈", "算法"),
    "出差地点": ("出差", "去哪儿", "城市", "地点"),
    "键盘轴体": ("键盘", "轴", "外设", "青轴", "红轴"),
    "画布涂鸦": ("画", "涂鸦", "涂掉", "画布", "作品"),
    "游戏战绩": ("游戏", "战绩", "赢", "输", "连胜", "连败", "棋"),
    "天气态度": ("天气", "下雨", "晴天", "下雪", "喜欢", "讨厌"),
    "忌口过敏": ("不能吃", "忌口", "过敏", "不吃", "忌", "反胃", "红疹", "忌嘴"),
    "过敏原": ("不能吃", "忌口", "过敏", "不吃", "忌", "反胃", "红疹", "忌嘴"),
    "食物": ("吃", "食物", "不能吃", "忌口", "过敏", "喜欢", "不吃"),
}


def _predicate_query_score(pred: str, q: str) -> int:
    """谓词/语义关键词命中给高分（+8 直接谓词/谓词片段，+6 同义词）。"""
    if not pred or not q:
        return 0
    if pred in q:
        return 8
    parts = [p for p in re.split(r"[·/\s]+", pred) if len(p) >= 2]
    if any(part in q for part in parts):
        return 8
    for key, synonyms in _PREDICATE_QUERY_SYNONYMS.items():
        if key in pred and any(syn in q for syn in synonyms):
            return 6
    return 0


def _now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="seconds")


def _today_str(now: datetime | None = None) -> str:
    return _now_iso(now)[:10]


def _init_db(db_path: Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            predicate TEXT NOT NULL,
            value TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            ingested_at TEXT NOT NULL,
            superseded_by INTEGER,
            source_quote TEXT DEFAULT '',
            confidence REAL DEFAULT 1.0
        )
        """
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_facts_sp_valid ON facts(subject, predicate, valid_to)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_facts_subject_from ON facts(subject, valid_from)"
    )
    con.commit()
    return con


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "subject": str(row["subject"]),
        "predicate": str(row["predicate"]),
        "value": str(row["value"]),
        "valid_from": str(row["valid_from"]),
        "valid_to": str(row["valid_to"]) if row["valid_to"] is not None else None,
        "ingested_at": str(row["ingested_at"]),
        "superseded_by": int(row["superseded_by"]) if row["superseded_by"] is not None else None,
        "source_quote": str(row["source_quote"] or ""),
        "confidence": float(row["confidence"] if row["confidence"] is not None else 1.0),
    }


def upsert_fact(
    db_path: Path | None,
    subject: str,
    predicate: str,
    value: str,
    *,
    valid_from: str | None = None,
    source_quote: str = "",
    confidence: float = 1.0,
    ingested_at: str | None = None,
) -> dict[str, Any]:
    """写入或更新一条双时态事实（幂等去重 + 事务内自动封口旧事实）。"""
    subj = str(subject or "").strip()
    pred = str(predicate or "").strip()
    val = str(value or "").strip()
    if not subj or not pred or not val:
        raise ValueError("subject / predicate / value 均不能为空")

    v_from = str(valid_from).strip() if valid_from else _today_str()
    ing = str(ingested_at).strip() if ingested_at else _now_iso()
    conf = max(0.0, min(1.0, float(confidence)))
    quote = str(source_quote or "").strip()

    con = _init_db(Path(db_path) if db_path is not None else DEFAULT_DB_PATH)
    try:
        with con:
            existing = con.execute(
                "SELECT * FROM facts WHERE subject = ? AND predicate = ? AND valid_to IS NULL "
                "ORDER BY id DESC LIMIT 1",
                (subj, pred),
            ).fetchone()

            if existing is None:
                cur = con.execute(
                    "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                    "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                    (subj, pred, val, v_from, ing, quote, conf),
                )
                return {
                    "action": "inserted",
                    "old_id": None,
                    "new_id": int(cur.lastrowid),
                    "old_value": None,
                    "new_value": val,
                }

            old_id = int(existing["id"])
            old_val = str(existing["value"])
            if old_val == val:
                # 幂等去重：仅刷新更高置信度与补充证据，不新建重复行
                merged_quote = str(existing["source_quote"] or "") or quote
                merged_conf = max(float(existing["confidence"] or 0.0), conf)
                con.execute(
                    "UPDATE facts SET source_quote = ?, confidence = ? WHERE id = ?",
                    (merged_quote, merged_conf, old_id),
                )
                return {
                    "action": "unchanged",
                    "old_id": old_id,
                    "new_id": old_id,
                    "old_value": old_val,
                    "new_value": val,
                }

            # 值发生变化：事务内插入新事实，并自动封口旧活跃事实
            cur = con.execute(
                "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                (subj, pred, val, v_from, ing, quote, conf),
            )
            new_id = int(cur.lastrowid)
            con.execute(
                "UPDATE facts SET valid_to = ?, superseded_by = ? WHERE id = ?",
                (v_from, new_id, old_id),
            )
            return {
                "action": "superseded",
                "old_id": old_id,
                "new_id": new_id,
                "old_value": old_val,
                "new_value": val,
            }
    finally:
        con.close()


def query_current_facts(
    db_path: Path | None,
    *,
    subject: str = "",
    predicate: str = "",
) -> list[dict[str, Any]]:
    """仅返回 valid_to IS NULL 的当前有效事实。"""
    p = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not p.exists():
        return []
    con = _init_db(p)
    try:
        where = ["valid_to IS NULL"]
        params: list[Any] = []
        if subject.strip():
            where.append("subject = ?")
            params.append(subject.strip())
        if predicate.strip():
            where.append("predicate = ?")
            params.append(predicate.strip())
        sql = f"SELECT * FROM facts WHERE {' AND '.join(where)} ORDER BY subject, predicate, id"
        return [_row_to_dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def query_fact_history(
    db_path: Path | None,
    subject: str,
    predicate: str,
) -> list[dict[str, Any]]:
    """按 valid_from 升序返回某 (subject, predicate) 的完整双时态演进链。"""
    p = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not p.exists():
        return []
    con = _init_db(p)
    try:
        rows = con.execute(
            "SELECT * FROM facts WHERE subject = ? AND predicate = ? "
            "ORDER BY valid_from ASC, id ASC",
            (subject.strip(), predicate.strip()),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        con.close()


def query_as_of(
    db_path: Path | None,
    as_of_time: str,
    *,
    subject: str = "",
) -> list[dict[str, Any]]:
    """双时态时间旅行查询：valid_from <= as_of_time AND (valid_to IS NULL OR valid_to > as_of_time)。"""
    p = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not p.exists():
        return []
    t = str(as_of_time or "").strip()
    if not t:
        return []
    con = _init_db(p)
    try:
        where = ["valid_from <= ?", "(valid_to IS NULL OR valid_to > ?)"]
        params: list[Any] = [t, t]
        if subject.strip():
            where.append("subject = ?")
            params.append(subject.strip())
        sql = f"SELECT * FROM facts WHERE {' AND '.join(where)} ORDER BY subject, predicate, id"
        return [_row_to_dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def _cn_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()]+", "", str(text or ""))
    out: set[str] = set()
    for chunk in re.findall(r"[\u4e00-\u9fa5]{2,}", cleaned):
        if len(chunk) == 2:
            if chunk not in _STOPWORDS:
                out.add(chunk)
        else:
            for i in range(len(chunk) - 1):
                bg = chunk[i : i + 2]
                if bg not in _STOPWORDS:
                    out.add(bg)
    return out


def render_conflict_aware_block(
    db_path: Path | None,
    query_text: str,
    *,
    subject_hint: str = "",
    limit: int = 3,
) -> str:
    """召回与 query_text 相关的双时态事实，渲染冲突消解友好短句；无匹配返回 ''。"""
    q = str(query_text or "").strip()
    if not q or limit <= 0:
        return ""
    p = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not p.exists():
        return ""

    con = _init_db(p)
    try:
        rows = [_row_to_dict(r) for r in con.execute("SELECT * FROM facts ORDER BY valid_from ASC, id ASC").fetchall()]
    finally:
        con.close()
    if not rows:
        return ""

    # 按 (subject, predicate) 聚合完整演进链
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault((r["subject"], r["predicate"]), []).append(r)

    q_bg = _cn_bigrams(q)
    hint = subject_hint.strip()
    scored: list[tuple[int, str, list[dict[str, Any]]]] = []

    for (subj, pred), chain in grouped.items():
        current = next((x for x in reversed(chain) if x["valid_to"] is None), chain[-1])
        history_text = " ".join(
            [subj, pred] + [f"{x['value']} {x['source_quote']}" for x in chain]
        )
        score = 0
        # 主语命中只给低基础分：所有 subject=='爸爸' 的事实不再同等高分
        subject_hit = bool((hint and subj == hint) or (subj and subj in q))
        if subject_hit:
            score += 1
        # 谓词 / 同义关键词 / 值命中 = 高相关（+6~+8）
        pred_score = _predicate_query_score(pred, q)
        score += pred_score
        value_hit = any(x["value"] and x["value"] in q for x in chain)
        if value_hit:
            score += 8
        h_bg = _cn_bigrams(history_text)
        overlap = len(q_bg & h_bg)
        if overlap > 0:
            score += min(4, overlap)

        # 仅主语命中、完全没有谓词/值/词法证据的无关事实不注入；
        # 谓词/值命中足以让 Day 1 的低频硬事实在 Day 30 仍排进 Top-3。
        strong_hit = bool(pred_score > 0 or value_hit)
        if not strong_hit and overlap < 2:
            continue
        if hint and subj != hint and not strong_hit and overlap < 2:
            continue
        if score >= 2:
            scored.append((score, current["valid_from"], chain))

    if not scored:
        return ""

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    lines: list[str] = []
    for _, _, chain in scored[:limit]:
        current = next((x for x in reversed(chain) if x["valid_to"] is None), chain[-1])
        prevs = [x for x in chain if x["id"] != current["id"]]
        v_from = current["valid_from"][:10]
        if prevs:
            old_val = prevs[-1]["value"]
            lines.append(
                f"【最新状态（含变更）】{current['subject']}·{current['predicate']}："
                f"现在是「{current['value']}」（{v_from} 起；此前是「{old_val}」）。"
            )
        else:
            lines.append(
                f"【最新状态】{current['subject']}·{current['predicate']}："
                f"「{current['value']}」（{v_from} 起）。"
            )
    return "\n".join(lines)
