#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0-API 注意力闸门 + 只追加事件账本 + 口头禅 6 小时冷却器。

设计目标（纯 Python 标准库，无硬编码绝对路径）：
1. LifeEventLog：独立只追加 SQLite（life_events.db），记录 inbound / outbound / skip / shadow；
2. evaluate_attention_gate：调用 DeepSeek 之前的确定性分流（skip / minimal / llm），
   默认 shadow=True（只记决策不实际拦截），便于先跑满 3 天验收误拦率 <= 5%；
3. 口头禅 / 状态句 6 小时冷却器（phrase_cooldown.json）：
   6 小时内说过 -> suppress；24 小时内说满 2 次 -> inject_with_hint；其余 -> inject；
   夜间 nightly_forget 自动清理超过 7 天的过期记录。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_EVENTS_DB_NAME = "life_events.db"
COOLDOWN_FILENAME = "phrase_cooldown.json"

DEFAULT_TRACKED_PHRASES: tuple[str, ...] = (
    "土还是新的",
    "院子是空的",
    "眼皮越来越沉",
    "胸口发沉",
    "先搁床头",
    "明天再走",
    "战略让子",
)

# 低信息量消息正则：在吗/在么/哦+/嗯+/额+/哈{2,}/。+/\.+/\?+
_LOW_INFO_RE = re.compile(
    r"^(?:在吗|在么|哦+|嗯+|额+|哈{2,}|。+|\.+|\?+|？+)[!！。.？?~～\s]*$"
)

_GROUP_CHANNELS = {"group", "wechat_group", "qq_group", "chat_group"}


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _parse_iso(raw: Any, fallback: datetime) -> datetime:
    text = str(raw or "").strip()
    if not text:
        return fallback
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=fallback.tzinfo)
    except ValueError:
        return fallback


def is_low_info_message(msg: str) -> bool:
    """判定消息是否属于低信息量敷衍/试探（在吗/哦/嗯/哈哈/标点）。"""
    cleaned = str(msg or "").strip()
    if not cleaned:
        return True
    return bool(_LOW_INFO_RE.match(cleaned))


# ---------------------------------------------------------------------------
# 1. 只追加事件日志（独立 life_events.db，不触碰主库 xiaoyu.db）
# ---------------------------------------------------------------------------

class LifeEventLog:
    """PROJECTMEM 风格只追加事件日志。"""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else (DEFAULT_DATA_DIR / DEFAULT_EVENTS_DB_NAME)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def _init_schema(self) -> None:
        con = self._connect()
        try:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS life_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    speaker_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    ref_seq INTEGER
                )
                """
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_life_events_speaker_seq ON life_events(speaker_id, seq)"
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_life_events_kind_ts ON life_events(kind, ts)"
            )
            con.commit()
        finally:
            con.close()

    def append(
        self,
        kind: str,
        channel: str,
        speaker_id: str,
        payload: Any,
        ref_seq: int | None = None,
        ts: datetime | str | None = None,
    ) -> int:
        """只追加一条事件，返回自增 seq。"""
        if isinstance(ts, datetime):
            ts_str = _now_local(ts).isoformat(timespec="seconds")
        elif isinstance(ts, str) and ts.strip():
            ts_str = ts.strip()
        else:
            ts_str = _now_local().isoformat(timespec="seconds")

        payload_str = (
            payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        )
        con = self._connect()
        try:
            cur = con.execute(
                "INSERT INTO life_events (ts, kind, channel, speaker_id, payload, ref_seq) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (ts_str, str(kind), str(channel), str(speaker_id), payload_str, ref_seq),
            )
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    def recent_for_speaker(self, speaker_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """按时间正序返回某说话人最近 limit 条事件。"""
        if limit <= 0:
            return []
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT seq, ts, kind, channel, speaker_id, payload, ref_seq "
                "FROM life_events WHERE speaker_id = ? ORDER BY seq DESC LIMIT ?",
                (str(speaker_id), int(limit)),
            ).fetchall()
        finally:
            con.close()

        out: list[dict[str, Any]] = []
        for r in reversed(rows):
            raw_p = str(r["payload"])
            try:
                parsed_p: Any = json.loads(raw_p)
            except json.JSONDecodeError:
                parsed_p = raw_p
            out.append({
                "seq": int(r["seq"]),
                "ts": str(r["ts"]),
                "kind": str(r["kind"]),
                "channel": str(r["channel"]),
                "speaker_id": str(r["speaker_id"]),
                "payload": parsed_p,
                "ref_seq": r["ref_seq"],
            })
        return out

    def count_recent_skips(self, hours: float = 24.0, now: datetime | None = None) -> int:
        """统计最近 hours 小时内的 skip / shadow_skip 次数。"""
        ref_now = _now_local(now)
        cutoff = ref_now - timedelta(hours=max(0.0, float(hours)))
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT ts, kind, payload FROM life_events WHERE kind IN ('skip', 'shadow_gate', 'gate')"
            ).fetchall()
        finally:
            con.close()

        count = 0
        for r in rows:
            dt = _parse_iso(r["ts"], ref_now)
            if dt < cutoff:
                continue
            kind = str(r["kind"])
            if kind == "skip":
                count += 1
            else:
                try:
                    p = json.loads(str(r["payload"]))
                    if isinstance(p, dict) and p.get("decision") == "skip":
                        count += 1
                except json.JSONDecodeError:
                    continue
        return count

    def export_shadow_report(self, hours: float = 72.0, now: datetime | None = None) -> dict[str, Any]:
        """导出最近 hours 小时 shadow 模式闸门分布报告，供人工抽查误拦率。"""
        ref_now = _now_local(now)
        cutoff = ref_now - timedelta(hours=max(0.0, float(hours)))
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT seq, ts, channel, speaker_id, kind, payload FROM life_events "
                "WHERE kind IN ('shadow_gate', 'gate', 'skip') ORDER BY seq ASC"
            ).fetchall()
        finally:
            con.close()

        decisions = {"skip": 0, "minimal": 0, "llm": 0}
        by_reason: dict[str, int] = {}
        samples_skip: list[dict[str, Any]] = []
        total = 0

        for r in rows:
            dt = _parse_iso(r["ts"], ref_now)
            if dt < cutoff:
                continue
            kind = str(r["kind"])
            try:
                p = json.loads(str(r["payload"]))
            except json.JSONDecodeError:
                p = {}
            if kind == "skip" and not isinstance(p, dict):
                p = {"decision": "skip", "reason": "direct_skip"}

            dec = str(p.get("decision") or ("skip" if kind == "skip" else "llm"))
            if dec not in decisions:
                dec = "llm"
            decisions[dec] += 1
            total += 1
            reason = str(p.get("reason") or "unspecified")
            by_reason[reason] = by_reason.get(reason, 0) + 1
            if dec == "skip" and len(samples_skip) < 10:
                samples_skip.append({
                    "seq": int(r["seq"]),
                    "ts": str(r["ts"]),
                    "channel": str(r["channel"]),
                    "speaker_id": str(r["speaker_id"]),
                    "reason": reason,
                    "msg": str(p.get("msg") or "")[:40],
                })

        skip_rate = round(decisions["skip"] / total, 4) if total else 0.0
        return {
            "window_hours": hours,
            "total_evaluated": total,
            "decisions": decisions,
            "skip_rate": skip_rate,
            "by_reason": by_reason,
            "skip_samples": samples_skip,
        }


# ---------------------------------------------------------------------------
# 2. 确定性注意力闸门（0 API 成本，支持 shadow 模式）
# ---------------------------------------------------------------------------

def evaluate_attention_gate(
    msg: str,
    *,
    channel: str = "private",
    mentioned: bool = False,
    hour: int = 12,
    sleepy: bool = False,
    focus_mode: str = "",
    focus_minutes: float = 0.0,
    low_info_streak: int = 0,
    shadow: bool = True,
) -> dict[str, Any]:
    """在调用外部 LLM 前执行纯本地确定性分流（skip / minimal / llm）。"""
    ch = str(channel or "").strip().lower()
    is_group = (ch in _GROUP_CHANNELS) or ("group" in ch)
    low_info = is_low_info_message(msg)

    decision = "llm"
    reason = "normal_turn"

    if mentioned:
        decision = "llm"
        reason = "explicitly_mentioned"
    elif is_group and low_info:
        decision = "skip"
        reason = "group_unmentioned_low_info"
    elif int(low_info_streak) >= 2 and low_info:
        decision = "skip"
        reason = "low_info_streak"
    elif (1 <= int(hour) < 6) and sleepy and low_info:
        decision = "skip"
        reason = "late_night_sleepy_low_info"
    elif str(focus_mode or "").strip() and float(focus_minutes) >= 1.5 and low_info:
        decision = "minimal"
        reason = f"focus_mode_{focus_mode}"

    effective = "llm" if shadow else decision
    return {
        "decision": decision,
        "effective": effective,
        "reason": reason,
        "shadow": bool(shadow),
        "low_info": low_info,
    }


# ---------------------------------------------------------------------------
# 3. 口头禅与状态句 6 小时冷却器（phrase_cooldown.json，原子写盘）
# ---------------------------------------------------------------------------

def _cooldown_path(data_dir: Path | None) -> Path:
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    return base / COOLDOWN_FILENAME


def _load_cooldown(path: Path) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(obj, dict):
            cleaned: dict[str, list[str]] = {}
            for k, v in obj.items():
                if isinstance(v, list):
                    cleaned[str(k)] = [str(x) for x in v if str(x).strip()]
            return cleaned
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _atomic_save_cooldown(path: Path, table: dict[str, list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(table, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def record_spoken_phrases(
    data_dir: Path | None,
    reply_text: str,
    tracked_phrases: list[str] | None = None,
    now: datetime | None = None,
) -> list[str]:
    """扫描回复文本中实际说出口的追踪短语，追加时间戳并原子落盘。"""
    text = str(reply_text or "").strip()
    if not text:
        return []
    phrases = list(tracked_phrases) if tracked_phrases is not None else list(DEFAULT_TRACKED_PHRASES)
    hit = [p for p in phrases if p and p in text]
    if not hit:
        return []

    ref_now = _now_local(now)
    stamp = ref_now.isoformat(timespec="seconds")
    path = _cooldown_path(data_dir)
    table = _load_cooldown(path)
    for p in hit:
        table.setdefault(p, []).append(stamp)
    _atomic_save_cooldown(path, table)
    return hit


def phrase_gate(
    data_dir: Path | None,
    phrase: str,
    now: datetime | None = None,
    cooldown_hours: float = 6.0,
    daily_max: int = 2,
) -> str:
    """判定某口头禅/状态句是否可注入提示词：'suppress' / 'inject_with_hint' / 'inject'。"""
    p = str(phrase or "").strip()
    if not p:
        return "suppress"
    ref_now = _now_local(now)
    table = _load_cooldown(_cooldown_path(data_dir))
    stamps = table.get(p) or []
    if not stamps:
        return "inject"

    cd_cutoff = ref_now - timedelta(hours=max(0.0, float(cooldown_hours)))
    day_cutoff = ref_now - timedelta(hours=24.0)

    count_24h = 0
    for s in stamps:
        dt = _parse_iso(s, ref_now)
        if dt >= cd_cutoff:
            return "suppress"
        if dt >= day_cutoff:
            count_24h += 1

    if count_24h >= int(daily_max):
        return "inject_with_hint"
    return "inject"


def nightly_forget(
    data_dir: Path | None,
    keep_days: int = 7,
    now: datetime | None = None,
) -> int:
    """清理超过 keep_days 天的口头禅历史时间戳，返回清理条目数。"""
    ref_now = _now_local(now)
    cutoff = ref_now - timedelta(days=max(1, int(keep_days)))
    path = _cooldown_path(data_dir)
    if not path.exists():
        return 0
    table = _load_cooldown(path)

    removed = 0
    next_table: dict[str, list[str]] = {}
    for phrase, stamps in table.items():
        kept: list[str] = []
        for s in stamps:
            dt = _parse_iso(s, ref_now)
            if dt >= cutoff:
                kept.append(s)
            else:
                removed += 1
        if kept:
            next_table[phrase] = kept

    _atomic_save_cooldown(path, next_table)
    return removed
