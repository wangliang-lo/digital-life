#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0-API 双时态事实自动抽取与增量同步器（为 bitemporal_facts.py 自动喂数）。

功能：
1. sync_structured_sources：只读扫描 reading_log.jsonl / garden.json / sleep_state.json；
2. extract_facts_from_text：0 LLM 正则规则抽取个人事实与状态变更，带外部文本防污染守卫；
3. sync_from_traces_readonly：以 ?mode=ro 只读扫描 traces 表，按游标增量同步并原子更新游标；
   可选传入本地 ollama_fn（不传则纯规则 0 LLM，绝不调用外部 API）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

try:
    from bitemporal_facts import upsert_fact as _bf_upsert_fact
except ImportError:
    _bf_upsert_fact = None  # type: ignore[assignment]

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CURSOR_FILENAME = "bitemporal_sync_cursor.json"

# 1. 戒/改/换类句式
_CHANGE_RE = re.compile(
    r"(?:把)?([^，。！？；;\s]{1,12}?)(?:戒了|停了|取消了|枯了|涂掉|送回老家).*?"
    r"(?:改喝|改种|改成去?|换了|重画了?|改叫)([^，。！？；;\s]{1,16})"
)
# 2. 改名/作息/跳槽/出差
_RENAME_RE = re.compile(r"改名叫[「“\"']?([^，。！？」”\"'\s]{1,10})[」”\"']?")
_SCHEDULE_RE = re.compile(r"改到(\d{1,2}点半?|[一二三四五六七八九十]+点半?)")
_JOB_MOVE_RE = re.compile(r"跳去([^，。！？；;\s]{2,12})")
_TRIP_RE = re.compile(r"去([^，。！？；;\s]{2,10})出差")
# 3. 明确过敏/忌口
_ALLERGY_RE = re.compile(r"对([^，。！？；;\s]{1,8}?)(?:严重)?过敏")
_RASH_RE = re.compile(r"吃([^，。！？；;\s]{1,8}?).{0,8}起(?:红)?疹")

_NOISE_PREFIX_RE = re.compile(r"^(?:最近|前阵子|今天|昨天|上周|还是|其实|已经|干脆|顺手|打算|准备|现在|我|他|她)+")


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _clean_val(raw: str) -> str:
    s = str(raw or "").strip("「」“”\"'‘’。！？!?,，；; ")
    s = re.sub(r"(?:了|啦|吧|呢|啊|出差|苗)?$", lambda m: m.group(0) if m.group(0) == "苗" else "", s)
    return s.strip()


def _clean_old(raw: str) -> str:
    s = _NOISE_PREFIX_RE.sub("", str(raw or "").strip())
    return s.strip("「」“”\"'‘’。！？!?,，；; ")


def _infer_predicate_from_change(old_val: str, new_val: str, full_text: str) -> str:
    joined = f"{old_val}{new_val}{full_text}"
    if any(k in joined for k in ("喝", "茶", "美式", "咖啡", "奶", "饮")):
        return "早上饮品"
    if any(k in joined for k in ("种", "薄荷", "番茄", "盆", "花", "树", "院子")):
        return "窗台植物"
    if any(k in joined for k in ("出差", "成都", "深圳", "上海", "北京", "杭州")):
        return "出差地点"
    if any(k in joined for k in ("画", "涂掉", "蓝鲸", "乌龟")):
        return "画布涂鸦"
    if any(k in joined for k in ("叫", "名")):
        return "名字"
    if any(k in joined for k in ("轴", "键盘")):
        return "键盘轴体"
    if any(k in joined for k in ("点", "睡", "醒")):
        return "作息"
    return "近期状态"


def _standalone_upsert_fact(
    db_path: Path,
    subject: str,
    predicate: str,
    value: str,
    *,
    valid_from: str | None = None,
    source_quote: str = "",
    confidence: float = 1.0,
    ingested_at: str | None = None,
) -> dict[str, Any]:
    """独立兜底 upsert（与 G8 bitemporal_facts.py 表结构 100% 一致）。"""
    if _bf_upsert_fact is not None:
        return _bf_upsert_fact(
            db_path,
            subject,
            predicate,
            value,
            valid_from=valid_from,
            source_quote=source_quote,
            confidence=confidence,
            ingested_at=ingested_at,
        )

    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    v_from = (valid_from or _now_local().date().isoformat()).strip()
    ing = (ingested_at or _now_local().isoformat(timespec="seconds")).strip()
    conf = max(0.0, min(1.0, float(confidence)))

    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    try:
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
        with con:
            existing = con.execute(
                "SELECT id, value, source_quote, confidence FROM facts "
                "WHERE subject = ? AND predicate = ? AND valid_to IS NULL ORDER BY id DESC LIMIT 1",
                (subject, predicate),
            ).fetchone()
            if existing is None:
                cur = con.execute(
                    "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                    "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                    (subject, predicate, value, v_from, ing, source_quote, conf),
                )
                return {
                    "action": "inserted",
                    "old_id": None,
                    "new_id": int(cur.lastrowid),
                    "old_value": None,
                    "new_value": value,
                }
            old_id = int(existing["id"])
            old_val = str(existing["value"])
            if old_val == value:
                con.execute(
                    "UPDATE facts SET source_quote = ?, confidence = ? WHERE id = ?",
                    (str(existing["source_quote"] or "") or source_quote, max(float(existing["confidence"] or 0.0), conf), old_id),
                )
                return {
                    "action": "unchanged",
                    "old_id": old_id,
                    "new_id": old_id,
                    "old_value": old_val,
                    "new_value": value,
                }
            cur = con.execute(
                "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                (subject, predicate, value, v_from, ing, source_quote, conf),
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
                "new_value": value,
            }
    finally:
        con.close()


def _is_grounded_against_outside(value: str, own_text: str, outside_text: str) -> bool:
    """防污染守卫：核心值必须出现在本人亲口文本 own_text 中，不能仅来自 outside_text。"""
    val = str(value or "").strip()
    if not val:
        return False
    if val not in own_text:
        return False
    if outside_text and val in outside_text:
        # 仅当本人文本中出现明确确认/自述词时才允许与外部文本重合
        confirm_re = re.compile(r"(?:我本人|我自己|我试了|确实|改喝|改种|换了|改叫|严重过敏|我就按)")
        if not confirm_re.search(own_text):
            return False
    return True


def extract_facts_from_text(
    speaker: str,
    text: str,
    *,
    at: str,
    outside_text: str = "",
) -> list[dict[str, Any]]:
    """0 LLM 规则抽取中文个人事实与状态变更，带外部文本防污染守卫。"""
    own = str(text or "").strip()
    outside = str(outside_text or "").strip()
    subj = str(speaker or "未知").strip() or "未知"
    v_from = str(at or _now_local().date().isoformat())[:10]
    if not own:
        return []

    facts: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_fact(s: str, pred: str, val: str, conf: float = 0.85) -> None:
        v = val.strip()
        if not v:
            return
        if not _is_grounded_against_outside(v, own, outside):
            return
        key = (s, pred, v)
        if key in seen:
            return
        seen.add(key)
        facts.append({
            "subject": s,
            "predicate": pred,
            "value": v,
            "valid_from": v_from,
            "source_quote": own[:120],
            "confidence": conf,
        })

    # 1. 戒/改/换类
    for m in _CHANGE_RE.finditer(own):
        old_raw = _clean_old(m.group(1))
        new_val = _clean_val(m.group(2))
        if not new_val:
            continue
        pred = _infer_predicate_from_change(old_raw, new_val, own)
        target_subj = "院子" if pred == "窗台植物" else subj
        add_fact(target_subj, pred, new_val, conf=0.90)

    # 2. 改名
    for m in _RENAME_RE.finditer(own):
        name_val = _clean_val(m.group(1))
        add_fact(subj, "名字", name_val, conf=0.92)

    # 3. 作息改点
    for m in _SCHEDULE_RE.finditer(own):
        time_val = m.group(1).strip()
        if time_val:
            add_fact(subj, "作息", time_val, conf=0.85)

    # 4. 跳槽 / 出差
    for m in _JOB_MOVE_RE.finditer(own):
        loc = _clean_val(m.group(1))
        add_fact(subj, "工作地点", loc, conf=0.88)
    for m in _TRIP_RE.finditer(own):
        loc = _clean_val(m.group(1))
        add_fact(subj, "出差地点", loc, conf=0.90)

    # 5. 过敏 / 忌口
    for m in _ALLERGY_RE.finditer(own):
        item = _clean_val(m.group(1))
        if item:
            add_fact(subj, "过敏原", item, conf=0.95)
    for m in _RASH_RE.finditer(own):
        item = _clean_val(m.group(1))
        if item:
            add_fact(subj, "忌口过敏", item, conf=0.90)

    return facts


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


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


def sync_structured_sources(
    data_dir: Path,
    facts_db: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """只读读取 reading_log.jsonl / garden.json / sleep_state.json，同步进双时态账本。"""
    base = Path(data_dir)
    today = _now_local(now).date().isoformat()
    stats = {"inserted": 0, "superseded": 0, "unchanged": 0}

    def record_res(res: dict[str, Any]) -> None:
        act = str(res.get("action") or "")
        if act in stats:
            stats[act] += 1

    # 1. reading_log.jsonl（书名 -> 最新章节）
    latest_by_book: dict[str, dict[str, Any]] = {}
    for row in _read_jsonl_safe(base / "reading_log.jsonl"):
        book = str(row.get("book") or "").strip()
        ch = row.get("chapter")
        at = str(row.get("at") or today)[:10]
        if not book or ch is None:
            continue
        prev = latest_by_book.get(book)
        if prev is None or at >= prev["at"]:
            latest_by_book[book] = {"at": at, "chapter": ch, "summary": str(row.get("summary") or "")}
    for book, info in latest_by_book.items():
        val = f"第{info['chapter']}章"
        record_res(_standalone_upsert_fact(
            facts_db, "小鱼", f"阅读进度·{book}", val,
            valid_from=info["at"], source_quote=info["summary"][:80], confidence=1.0,
        ))

    # 2. garden.json（院子 -> 当前植物）
    garden = _read_json_safe(base / "garden.json")
    if garden:
        plant = str(garden.get("plant") or garden.get("current_plant") or garden.get("crop") or "").strip()
        if not plant:
            status = str(garden.get("status") or "").strip()
            plant = status or "空地"
        at = str(garden.get("updated_at") or today)[:10]
        record_res(_standalone_upsert_fact(
            facts_db, "院子", "窗台植物", plant,
            valid_from=at, source_quote=f"garden.json:{plant}", confidence=1.0,
        ))

    # 3. sleep_state.json（小鱼 -> 睡眠状态）
    sleep_st = _read_json_safe(base / "sleep_state.json")
    if sleep_st:
        is_asleep = sleep_st.get("asleep")
        if isinstance(is_asleep, bool):
            val = "睡着" if is_asleep else "醒着"
        else:
            val = str(sleep_st.get("state") or sleep_st.get("status") or "").strip()
        if val:
            at = str(sleep_st.get("updated_at") or sleep_st.get("since") or today)[:10]
            record_res(_standalone_upsert_fact(
                facts_db, "小鱼", "当前作息状态", val,
                valid_from=at, source_quote=f"sleep_state.json:{val}", confidence=0.95,
            ))

    return stats


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sync_from_traces_readonly(
    db_path: Path,
    data_dir: Path,
    facts_db: Path,
    *,
    ollama_fn: Callable[[str], str] | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """以 ?mode=ro 只读打开 db_path 的 traces 表，按游标增量抽取双时态事实。"""
    base = Path(data_dir)
    cursor_path = base / CURSOR_FILENAME
    cursor = _read_json_safe(cursor_path)
    last_id = int(cursor.get("last_trace_id") or 0)

    p = Path(db_path).resolve()
    if not p.exists():
        return {"scanned": 0, "last_trace_id": last_id, "inserted": 0, "superseded": 0, "unchanged": 0}

    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(traces)").fetchall()}
        if not cols:
            return {"scanned": 0, "last_trace_id": last_id, "inserted": 0, "superseded": 0, "unchanged": 0}

        c_id = "id" if "id" in cols else "rowid"
        c_at = "created_at" if "created_at" in cols else "''"
        c_user = "user_text" if "user_text" in cols else ("message" if "message" in cols else "''")
        c_reply = "reply" if "reply" in cols else "''"
        c_speaker = "speaker" if "speaker" in cols else "'爸爸'"

        sql = (
            f"SELECT {c_id} AS _id, {c_at} AS _at, {c_speaker} AS _speaker, "
            f"{c_user} AS _user_text, {c_reply} AS _reply "
            f"FROM traces WHERE {c_id} > ? ORDER BY {c_id} ASC LIMIT ?"
        )
        rows = con.execute(sql, (last_id, int(limit))).fetchall()
    finally:
        con.close()

    stats = {"scanned": len(rows), "last_trace_id": last_id, "inserted": 0, "superseded": 0, "unchanged": 0}
    max_id = last_id

    for r in rows:
        tid = int(r["_id"])
        if tid > max_id:
            max_id = tid
        at = str(r["_at"] or _now_local().date().isoformat())[:10]
        speaker = str(r["_speaker"] or "爸爸")
        user_text = str(r["_user_text"] or "").strip()
        reply_text = str(r["_reply"] or "").strip()

        extracted = extract_facts_from_text(speaker, user_text, at=at)
        if reply_text:
            extracted.extend(extract_facts_from_text("小鱼", reply_text, at=at))

        # 若提供可选本地 ollama_fn，则允许额外补充结构化抽取
        if ollama_fn is not None and user_text:
            try:
                raw = ollama_fn(user_text)
                parsed = json.loads(raw) if raw else []
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict) and item.get("value"):
                            if _is_grounded_against_outside(str(item["value"]), user_text, ""):
                                extracted.append({
                                    "subject": str(item.get("subject") or speaker),
                                    "predicate": str(item.get("predicate") or "近期状态"),
                                    "value": str(item["value"]),
                                    "valid_from": at,
                                    "source_quote": user_text[:120],
                                    "confidence": float(item.get("confidence") or 0.8),
                                })
            except Exception:  # noqa: BLE001
                pass

        for f in extracted:
            res = _standalone_upsert_fact(
                facts_db,
                f["subject"],
                f["predicate"],
                f["value"],
                valid_from=f["valid_from"],
                source_quote=f["source_quote"],
                confidence=f["confidence"],
            )
            act = str(res.get("action") or "")
            if act in stats:
                stats[act] += 1

    if rows:
        stats["last_trace_id"] = max_id
        _atomic_write_json(cursor_path, {
            "last_trace_id": max_id,
            "updated_at": _now_local().isoformat(timespec="seconds"),
        })

    return stats
