#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""情绪余波与跨轮延迟衰减引擎（0 API 成本，非数值化内感受残留）。

设计哲学：
- 真人不会上一秒委屈/被怼毛，下一秒换个话题就瞬间切回微笑；
- 五类典型情绪余波按各自半衰期指数衰减，睡够一觉大幅清零负面余波；
- 对提示词只输出 1 句无数字、无百分比、无命令式情绪标签的自然身体/心境残留感；
- 强度低于渲染阈值时返回空字符串，做到零 Token 浪费。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATE_FILENAME = "emotional_residue.json"

# 各类情绪余波半衰期（分钟）
HALF_LIVES_MIN: dict[str, float] = {
    "hurt": 150.0,     # 委屈 / 心里堵
    "annoyed": 45.0,   # 被怼毛 / 有点赌气
    "amused": 35.0,    # 笑岔气 / 轻快
    "warm": 90.0,      # 被暖到 / 踏实
    "groggy": 25.0,    # 刚睡醒发懵
}

NEGATIVE_KINDS = ("hurt", "annoyed")
CLEANUP_THRESHOLD = 0.12
RENDER_THRESHOLD = 0.22

# 严禁出现数字、小数、百分号或情绪打分命令词
_RESIDUE_PHRASES: dict[str, tuple[str, str]] = {
    # (中强度 phrasing, 高强度 phrasing)
    "hurt": (
        "心里还有点发堵，没全缓过来，话头会比平常短一点。",
        "刚才那点堵得慌的劲儿还没全散，话头自然会短一点。",
    ),
    "annoyed": (
        "刚才被呛得还有点毛，语气里带着点没顺过来的气。",
        "刚才那股赌气劲儿还在，这会儿还没完全顺过气。",
    ),
    "amused": (
        "刚才那股乐劲儿还挂在嘴角，语气里带点轻快。",
        "刚笑得有点岔气，这会儿嘴角还压不太下来。",
    ),
    "warm": (
        "心口还留着点踏实的暖意，说话会比平常软一点。",
        "刚才被暖到了，整个人松弛不少，语气也温和点。",
    ),
    "groggy": (
        "刚醒没多久，脑子还有点黏糊，反应慢半拍。",
        "刚从被窝里挣扎出来，眼皮发沉，说话有点含糊。",
    ),
}

# 极简无 LLM 触发检测规则（宁缺毋滥，日常闲聊返回 None）
_TRIGGER_RULES: tuple[tuple[str, float, re.Pattern[str]], ...] = (
    (
        "hurt",
        0.68,
        re.compile(r"(?:好委屈|心里堵|不想理你|真伤人|别管我了|太敷衍了|算了当我没说)"),
    ),
    (
        "annoyed",
        0.62,
        re.compile(r"(?:唐完了|就这[？?]|少放屁|闭嘴|笨死了|菜死了|别赖账|气死我了)"),
    ),
    (
        "amused",
        0.58,
        re.compile(r"(?:笑死|笑岔气|哈哈哈哈|乐死|逗死我了|太好笑了)"),
    ),
    (
        "warm",
        0.55,
        re.compile(r"(?:谢谢你陪|有你真好|暖到了|挺踏实|抱抱|照顾好自己|别熬夜)"),
    ),
    (
        "groggy",
        0.52,
        re.compile(r"(?:刚睡醒|刚醒|好困|眼皮打架|睡懵了|迷迷糊糊)"),
    ),
)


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


def _state_path(data_dir: Path | None) -> Path:
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    return base / STATE_FILENAME


def _load_state(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        if not isinstance(obj, dict):
            return {}
        items = obj.get("items")
        return items if isinstance(items, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_save_state(path: Path, items: dict[str, dict[str, Any]], now: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": now.isoformat(timespec="seconds"),
        "items": items,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _decay_value(intensity: float, elapsed_minutes: float, half_life_min: float) -> float:
    if intensity <= 0.0:
        return 0.0
    dt = max(0.0, float(elapsed_minutes))
    return float(intensity) * (0.5 ** (dt / max(1.0, float(half_life_min))))


def current_residues(
    data_dir: Path | None = None,
    now: datetime | None = None,
) -> dict[str, float]:
    """按指数半衰期实时计算当前有效余波，低于 CLEANUP_THRESHOLD 自动归零剔除。"""
    ref_now = _now_local(now)
    path = _state_path(data_dir)
    items = _load_state(path)
    if not items:
        return {}

    active: dict[str, float] = {}
    for kind, entry in items.items():
        if kind not in HALF_LIVES_MIN or not isinstance(entry, dict):
            continue
        base_val = float(entry.get("intensity") or 0.0)
        at = _parse_iso(entry.get("at"), ref_now)
        elapsed_min = max(0.0, (ref_now - at).total_seconds() / 60.0)
        val = _decay_value(base_val, elapsed_min, HALF_LIVES_MIN[kind])
        if val >= CLEANUP_THRESHOLD:
            active[kind] = round(min(1.0, val), 4)
    return active


def record_event(
    data_dir: Path | None,
    kind: str,
    intensity: float = 0.6,
    trigger: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """记录一次情绪余波事件，同类事件叠加采用柔和饱和公式并原子落盘。"""
    if kind not in HALF_LIVES_MIN:
        raise ValueError(f"不支持的余波类型: {kind!r}（可选: {', '.join(HALF_LIVES_MIN)}）")

    ref_now = _now_local(now)
    path = _state_path(data_dir)
    raw_items = _load_state(path)

    # 先对现有所有类型执行实时衰减清理
    cleaned: dict[str, dict[str, Any]] = {}
    for k, entry in raw_items.items():
        if k not in HALF_LIVES_MIN or not isinstance(entry, dict):
            continue
        at = _parse_iso(entry.get("at"), ref_now)
        elapsed_min = max(0.0, (ref_now - at).total_seconds() / 60.0)
        decayed = _decay_value(float(entry.get("intensity") or 0.0), elapsed_min, HALF_LIVES_MIN[k])
        if decayed >= CLEANUP_THRESHOLD:
            cleaned[k] = {
                "intensity": round(min(1.0, decayed), 4),
                "at": ref_now.isoformat(timespec="seconds"),
                "trigger": str(entry.get("trigger") or "")[:60],
            }

    add_val = max(0.0, min(1.0, float(intensity)))
    decayed_old = float(cleaned[kind]["intensity"]) if kind in cleaned else 0.0
    new_val = min(1.0, decayed_old + add_val * (1.0 - decayed_old * 0.5))

    if new_val >= CLEANUP_THRESHOLD:
        cleaned[kind] = {
            "intensity": round(new_val, 4),
            "at": ref_now.isoformat(timespec="seconds"),
            "trigger": str(trigger or "").strip()[:60],
        }
    else:
        cleaned.pop(kind, None)

    _atomic_save_state(path, cleaned, ref_now)
    return {
        "updated_at": ref_now.isoformat(timespec="seconds"),
        "kind": kind,
        "intensity": round(new_val, 4),
        "items": cleaned,
    }


def apply_sleep_reset(
    data_dir: Path | None,
    sleep_hours: float,
    now: datetime | None = None,
) -> dict[str, Any]:
    """睡眠后重置：睡够 >= 4 小时，负面余波大幅清零（x0.15）并注入轻量 groggy。"""
    ref_now = _now_local(now)
    path = _state_path(data_dir)
    active = current_residues(data_dir, now=ref_now)
    hours = max(0.0, float(sleep_hours))
    stamp = ref_now.isoformat(timespec="seconds")

    next_items: dict[str, dict[str, Any]] = {}
    if hours >= 4.0:
        for k, val in active.items():
            if k in NEGATIVE_KINDS:
                scaled = val * 0.15
                if scaled >= CLEANUP_THRESHOLD:
                    next_items[k] = {"intensity": round(scaled, 4), "at": stamp, "trigger": "sleep_residual"}
            elif k in ("warm", "amused"):
                scaled = val * 0.5
                if scaled >= CLEANUP_THRESHOLD:
                    next_items[k] = {"intensity": round(scaled, 4), "at": stamp, "trigger": "sleep_residual"}
        # 注入刚睡醒的轻量发懵余波
        next_items["groggy"] = {"intensity": 0.42, "at": stamp, "trigger": "just_woke_up"}
    else:
        for k, val in active.items():
            scaled = val * 0.75
            if scaled >= CLEANUP_THRESHOLD:
                next_items[k] = {"intensity": round(scaled, 4), "at": stamp, "trigger": "short_nap"}

    _atomic_save_state(path, next_items, ref_now)
    return {
        "updated_at": stamp,
        "sleep_hours": hours,
        "items": next_items,
    }


def render_residue_block(
    data_dir: Path | None = None,
    now: datetime | None = None,
) -> str:
    """输出 1 句无数字、无情绪标签的自然内感受残留句；低强度返回空字符串。"""
    active = current_residues(data_dir, now=now)
    if not active:
        return ""

    # 仅取当前最强的一条余波，避免提示词膨胀与情绪打架
    top_kind, top_val = max(active.items(), key=lambda kv: kv[1])
    if top_val < RENDER_THRESHOLD:
        return ""

    mid_phrase, high_phrase = _RESIDUE_PHRASES[top_kind]
    return high_phrase if top_val >= 0.55 else mid_phrase


def detect_residue_from_turn(user_text: str, reply_text: str = "") -> tuple[str, float] | None:
    """轻量无 LLM 触发检测（宁缺毋滥，日常闲聊返回 None）。"""
    combined = f"{user_text or ''}\n{reply_text or ''}".strip()
    if not combined:
        return None
    for kind, base_intensity, pattern in _TRIGGER_RULES:
        if pattern.search(combined):
            return kind, base_intensity
    return None
