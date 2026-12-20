#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读状态与未完成小事汇总 v2（P1 精修版：补齐 14 天衰减、抑制防反弹、全联系人开放约定）。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

_CELL_NAMES = {
    1: "左上", 2: "上中", 3: "右上",
    4: "左中", 5: "中间", 6: "右中",
    7: "左下", 8: "下中", 9: "右下",
}
_OPPONENT_NAMES = {"father": "爸爸", "toy": "小玩具", "bot": "机器人"}
_ROOM_NAMES = {
    "desk": "书桌", "easel": "画架", "bed": "床上",
    "window": "窗边", "garden": "院子", "sofa": "沙发",
}
_SYSTEM_LINE_RE = re.compile(
    r"^[（(](?:涂鸦画好了|涂鸦没画成|⚠️\s*涂鸦漏画|画布|开了一局|你落了|这步不算|画好了|我下 \d|嗯)"
)


def _read_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if data is not None else default
    except Exception:  # noqa: BLE001
        return default


def _read_jsonl(path: Path, tail: int = 40) -> list[dict[str, Any]]:
    try:
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        out: list[dict[str, Any]] = []
        for line in lines[-tail:]:
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    out.append(item)
            except Exception:  # noqa: BLE001
                continue
        return out
    except Exception:  # noqa: BLE001
        return []


def _parse_dt(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.astimezone()
    except Exception:  # noqa: BLE001
        return None


_UNFINISHED_MAX_AGE = timedelta(days=14)
_REPEAT_LIMIT = 2


def _file_mtime_dt(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except OSError:
        return None


def _is_fresh(item: Any, now: datetime, *, fallback_mtime: datetime | None = None) -> bool:
    if not isinstance(item, dict):
        if fallback_mtime is not None:
            return now - fallback_mtime <= _UNFINISHED_MAX_AGE
        return True
    stamps = [
        _parse_dt(item.get(key))
        for key in ("updated_at", "at", "created_at", "started_at")
    ]
    valid = [stamp for stamp in stamps if stamp is not None]
    if not valid:
        if fallback_mtime is not None:
            return now - fallback_mtime <= _UNFINISHED_MAX_AGE
        return True
    return now - max(valid) <= _UNFINISHED_MAX_AGE


def _today_her_texts(data_dir: Path, now: datetime) -> list[str]:
    texts: list[str] = []
    for item in _read_jsonl(data_dir / "solver_channel.jsonl", tail=200):
        if item.get("from") != "xiaoyu" or item.get("type") != "message":
            continue
        at = _parse_dt(item.get("at"))
        if at is None or at.date() != now.date():
            continue
        text = str(item.get("text") or "").strip()
        if text:
            texts.append(text)
    return texts


def _suppress_repeated_unfinished_with_topics(block: str, her_texts: list[str]) -> tuple[str, list[str]]:
    if not block:
        return "", []
    lines = block.splitlines()
    kept = [lines[0]]
    suppressed_topics: list[str] = []
    normalized_replies = [re.sub(r"\s+", "", text) for text in her_texts]
    for line in lines[1:]:
        topic = line.split("\uff1a", 1)[1].strip() if "\uff1a" in line else ""
        normalized_topic = re.sub(r"\s+", "", topic)
        repeats = (
            sum(normalized_topic in reply for reply in normalized_replies)
            if len(normalized_topic) >= 4 else 0
        )
        if repeats < _REPEAT_LIMIT:
            kept.append(line)
        elif normalized_topic:
            suppressed_topics.append(normalized_topic)
    return (("\n".join(kept) if len(kept) > 1 else ""), suppressed_topics)


def _suppress_repeated_unfinished(block: str, her_texts: list[str]) -> str:
    filtered, _ = _suppress_repeated_unfinished_with_topics(block, her_texts)
    return filtered


def collect(data_dir: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """只读采集她的真实状态与跨天保留的未完成小事（全项 14 天衰减）。"""
    base = Path(data_dir) if data_dir else DATA_DIR
    ref_now = now if now else datetime.now().astimezone()
    if ref_now.tzinfo is None:
        ref_now = ref_now.astimezone()

    # 1. 当前活动
    life = _read_json(base / "life_state.json", {})
    activity = {}
    if isinstance(life, dict) and life:
        activity = {
            "activity": str(life.get("activity") or ""),
            "label": str(life.get("label") or ""),
            "room": str(life.get("room") or ""),
            "since": str(life.get("since") or ""),
        }

    # 2. 上次醒来时间
    sleep = _read_json(base / "sleep_state.json", {})
    woke_at = ""
    if isinstance(sleep, dict):
        woke_at = str(((sleep.get("last_sleep") or {}) if isinstance(sleep.get("last_sleep"), dict) else {}).get("woke_at") or "").strip()

    # 3. 正在读的书
    finished_raw = _read_json(base / "finished_books.json", [])
    finished_books = {
        str(item.get("book") or "").strip()
        for item in (finished_raw if isinstance(finished_raw, list) else [])
        if isinstance(item, dict) and str(item.get("book") or "").strip()
    }
    rtick = _read_json(base / "reading_tick_state.json", {})
    reading = None
    if isinstance(rtick, dict):
        last = rtick.get("last") if isinstance(rtick.get("last"), dict) else {}
        claimed = rtick.get("claimed") if isinstance(rtick.get("claimed"), dict) else {}
        book = str(last.get("book") or "").strip()
        try:
            chapter = int(last.get("chapter") or 0)
        except (TypeError, ValueError):
            chapter = 0
        if book and book not in finished_books and chapter > 0 and _is_fresh(last, ref_now):
            if str(claimed.get("book") or "").strip() == book:
                try:
                    claimed_ch = int(claimed.get("chapter") or 0)
                    if 0 < claimed_ch < chapter:
                        chapter = claimed_ch
                except (TypeError, ValueError):
                    pass
            reading = {"book": book, "chapter": chapter}

    # 4. 井字棋（补齐 14 天衰减检查）
    tic_path = base / "tictactoe.json"
    tic = _read_json(tic_path, {})
    tictactoe = None
    if isinstance(tic, dict) and _is_fresh(tic, ref_now, fallback_mtime=_file_mtime_dt(tic_path)):
        board = list(tic.get("board") or [])
        result = str(tic.get("result") or "").strip()
        turn = str(tic.get("turn") or "her").strip()
        if len(board) == 9 and not result and (any(board) or turn == "other"):
            opp = str(tic.get("opponent") or "bot").strip()
            her_cells = [(i + 1, _CELL_NAMES[i + 1]) for i, c in enumerate(board) if c == "her"]
            other_cells = [(i + 1, _CELL_NAMES[i + 1]) for i, c in enumerate(board) if c == "other"]
            free_cells = [i + 1 for i, c in enumerate(board) if not c]
            tictactoe = {
                "opponent": opp,
                "opponent_cn": _OPPONENT_NAMES.get(opp, opp or "对方"),
                "turn": turn,
                "her_cells": her_cells,
                "other_cells": other_cells,
                "free_cells": free_cells,
            }

    # 5. 画布未收工笔画
    canvas = _read_json(base / "canvas.json", {})
    strokes_count = 0
    canvas_title = ""
    if isinstance(canvas, dict):
        strokes_list = canvas.get("strokes")
        if isinstance(strokes_list, list):
            strokes_count = len(strokes_list)
        elif isinstance(canvas.get("strokes"), int):
            strokes_count = int(canvas.get("strokes") or 0)
        canvas_title = str(canvas.get("title") or "").strip()
    canvas_stale = isinstance(canvas, dict) and not _is_fresh(canvas, ref_now)

    # 6. 最近 72 小时内未画上去的涂鸦词
    doodle_unfinished = None
    doodles = _read_jsonl(base / "doodles.jsonl", tail=10)
    if doodles:
        latest_doodle = doodles[-1]
        skipped = [str(x).strip() for x in (latest_doodle.get("skipped") or []) if str(x).strip()]
        if skipped:
            dt = _parse_dt(latest_doodle.get("at"))
            if dt is None or (ref_now - dt) <= timedelta(hours=72):
                doodle_unfinished = {
                    "at": str(latest_doodle.get("at") or ""),
                    "skipped": skipped[:4],
                    "spec": str(latest_doodle.get("spec") or ""),
                }

    # 7. 近期心愿（带时间戳按 14 天衰减；纯字符串按文件 mtime 兜底 14 天衰减）
    wants_path = base / "wants.json"
    wants_mtime = _file_mtime_dt(wants_path)
    wants_raw = _read_json(wants_path, [])
    wants: list[str] = []
    if isinstance(wants_raw, list):
        for item in wants_raw[-2:]:
            if not _is_fresh(item, ref_now, fallback_mtime=wants_mtime):
                continue
            if isinstance(item, dict):
                txt = str(item.get("text") or "").strip()
            else:
                txt = str(item or "").strip()
            if txt and txt not in wants:
                wants.append(txt[:50])

    # 8. 未兑现的约定（放宽联系人过滤，扫描全部联系人而非仅 father/solver）
    promises: list[str] = []
    rel_raw = _read_json(base / "relationship_ledger.json", {})
    rel_people = rel_raw.get("people") if isinstance(rel_raw, dict) else {}
    if isinstance(rel_people, dict):
        for _, pinfo in rel_people.items():
            if not isinstance(pinfo, dict):
                continue
            for item in (pinfo.get("open_promises") or []):
                if not _is_fresh(item, ref_now):
                    continue
                txt = str((item.get("text") if isinstance(item, dict) else item) or "").strip()
                if txt and txt not in promises:
                    promises.append(txt[:50])
                if len(promises) >= 2:
                    break
            if len(promises) >= 2:
                break

    return {
        "now": ref_now.isoformat(timespec="seconds"),
        "activity": activity,
        "woke_at": woke_at,
        "reading": reading,
        "tictactoe": tictactoe,
        "canvas": {"strokes": strokes_count, "title": canvas_title, "stale": canvas_stale},
        "doodle_unfinished": doodle_unfinished,
        "wants": wants,
        "promises": promises,
    }


def recent_her_messages(data_dir: Path | None = None, limit: int = 3) -> list[str]:
    """取出最近几条真正由她自己在信道说的话（剔除系统附注行）。"""
    base = Path(data_dir) if data_dir else DATA_DIR
    rows = _read_jsonl(base / "solver_channel.jsonl", tail=80)
    collected: list[str] = []
    for item in rows:
        if item.get("from") != "xiaoyu" or item.get("type") != "message":
            continue
        raw = str(item.get("text") or "")
        own_lines = [
            ln.strip() for ln in raw.splitlines()
            if ln.strip() and not _SYSTEM_LINE_RE.match(ln.strip())
        ]
        if not own_lines:
            continue
        compact = " / ".join(own_lines)
        if len(compact) > 60:
            compact = compact[:57] + "..."
        if collected and collected[-1] == compact:
            continue
        collected.append(compact)
    return collected[-limit:]


def render_state_summary(snap: dict[str, Any]) -> str:
    """简洁陈述此刻客观状态，避免状态打架或记错棋盘归属。"""
    parts: list[str] = []
    act = snap.get("activity") or {}
    act_kind = str(act.get("activity") or "")
    act_label = str(act.get("label") or "")
    room = str(act.get("room") or "")
    room_cn = _ROOM_NAMES.get(room, room)
    canvas = snap.get("canvas") or {}
    strokes = int(canvas.get("strokes") or 0)

    if not canvas.get("stale") and (act_kind == "drawing" or strokes > 0):
        if strokes == 0:
            parts.append("现在在画架，画布上目前 0 笔（还没动笔）")
        else:
            title = f"《{canvas['title']}》" if canvas.get("title") else ""
            parts.append(f"现在在画架，画布上已有 {strokes} 笔{title}")
    elif act_kind and act_kind != "sleeping":
        loc = f"在{room_cn}" if room_cn else ""
        what = f"（{act_label}）" if act_label else ""
        if loc or what:
            parts.append(f"现在{loc}{what}".strip())

    woke_dt = _parse_dt(snap.get("woke_at"))
    now_dt = _parse_dt(snap.get("now"))
    if woke_dt and now_dt and woke_dt.date() == now_dt.date():
        parts.append(f"今日醒来 {woke_dt.strftime('%H:%M')}")

    lines: list[str] = []
    if parts:
        lines.append("【此刻真实状态】" + "；".join(parts) + "。")

    tic = snap.get("tictactoe")
    if isinstance(tic, dict):
        opp_cn = str(tic.get("opponent_cn") or "对方")
        her_str = "、".join(f"{p}{n}" for p, n in (tic.get("her_cells") or [])) or "暂无"
        other_str = "、".join(f"{p}{n}" for p, n in (tic.get("other_cells") or [])) or "暂无"
        free_str = "、".join(str(p) for p in (tic.get("free_cells") or [])) or "无"
        turn_str = "轮到你" if tic.get("turn") == "her" else f"等{opp_cn}落子"
        tic_line = (
            f"井字棋（对手：{opp_cn}）：你占 {her_str}；{opp_cn}占 {other_str}；"
            f"空着 {free_str}（{turn_str}）。"
        )
        if not lines:
            lines.append("【此刻真实状态】" + tic_line)
        else:
            lines.append(tic_line)

    return "\n".join(lines)


def render_unfinished_block(snap: dict[str, Any]) -> str:
    """温和列出手头未完成的事（跨天保留，不催单）。"""
    bullets: list[str] = []
    reading = snap.get("reading")
    if isinstance(reading, dict):
        bullets.append(f"- 书：《{reading['book']}》读到第 {reading['chapter']} 章")
    canvas = snap.get("canvas") or {}
    if not canvas.get("stale") and int(canvas.get("strokes") or 0) > 0:
        title = f"「{canvas['title']}」" if canvas.get("title") else ""
        bullets.append(f"- 画架：还有一张没收工的画（{canvas['strokes']} 笔{title}）")
    doodle_unfin = snap.get("doodle_unfinished")
    if isinstance(doodle_unfin, dict) and doodle_unfin.get("skipped"):
        bullets.append(f"- 涂鸦：上次有几个词没画上去（{'、'.join(doodle_unfin['skipped'])}）")
    for wish in (snap.get("wants") or []):
        if len(bullets) >= 5:
            break
        bullets.append(f"- 心愿：{wish}")
    for promise in (snap.get("promises") or []):
        if len(bullets) >= 5:
            break
        bullets.append(f"- 约定：{promise}")
    if not bullets:
        return ""
    return "【你手头还没做完的小事（想接着做、拖着或放下都随你，不用交差）】\n" + "\n".join(bullets[:5])


def render_recent_speech_block(
    lines: list[str],
    *,
    suppressed_topics: list[str] | None = None,
) -> str:
    """贴出最近 3 句自己的话；自动过滤刚被冷却抑制的重复主题，防次日反弹。"""
    sup = [re.sub(r"\s+", "", str(t)) for t in (suppressed_topics or []) if str(t).strip()]
    cleaned: list[str] = []
    for s in (lines or []):
        st = str(s).strip()
        if not st:
            continue
        norm_s = re.sub(r"\s+", "", st)
        if sup and any(tok and tok in norm_s for tok in sup):
            continue
        cleaned.append(st)
    if not cleaned:
        return ""
    body = "\n".join(f"- {s}" for s in cleaned)
    return "【你最近在信道里自己说过这几句（供参考，不必重复同样的句式）】\n" + body


def build_free_time_context(
    data_dir: Path | None = None,
    now: datetime | None = None,
    blank_turn: bool = False,
) -> str:
    """拼装自由时间附带的轻状态段；blank_turn=True 时留纯空白时间。"""
    if blank_turn:
        return ""
    snap = collect(data_dir=data_dir, now=now)
    recent = recent_her_messages(data_dir=data_dir, limit=3)
    base = Path(data_dir) if data_dir else DATA_DIR
    ref_now = _parse_dt(snap.get("now")) or datetime.now().astimezone()
    unfinished, suppressed_topics = _suppress_repeated_unfinished_with_topics(
        render_unfinished_block(snap),
        _today_her_texts(base, ref_now),
    )
    blocks = [
        render_state_summary(snap),
        unfinished,
        render_recent_speech_block(recent, suppressed_topics=suppressed_topics),
    ]
    non_empty = [b for b in blocks if b]
    return ("\n".join(non_empty) + "\n") if non_empty else ""
