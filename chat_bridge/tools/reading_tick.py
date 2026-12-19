# -*- coding: utf-8 -*-
"""读书推进：她「读书」这段活动结束时，真的把一章翻过去（0 Token）。

2026-12-04：life_loop 的 reading 只改状态标签，章节只有聊天里发 [READ: 书, 章]
才会被标记，于是她可以说「翻着书呢」而书 40 小时停在第一章。
这里每 10 分钟看一次 life_state：本次读书会话（按 since 去重）满 12 分钟就
把当前书的下一个未读章标记为已读，并记一行 reading_log.jsonl。
不动记忆库正文，不调用模型。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DB = DATA / "xiaoyu.db"
LIFE = DATA / "life_state.json"
STATE = DATA / "reading_tick_state.json"
LOG = DATA / "reading_log.jsonl"
MIN_MINUTES = 12.0
MAX_PER_DAY = 3
MIN_GAP_MINUTES = 90.0


def _now() -> datetime:
    return datetime.now().astimezone()


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _conn() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def _read_log_rows() -> list[dict]:
    if not LOG.exists():
        return []
    rows: list[dict] = []
    for line in LOG.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append(item)
        except Exception:  # noqa: BLE001
            continue
    return rows


def _today_count(now: datetime) -> int:
    day = now.date().isoformat()
    return sum(1 for row in _read_log_rows() if str(row.get("at") or "").startswith(day))


def _minutes_since_last_book_advance(book: str, now: datetime) -> float | None:
    for row in reversed(_read_log_rows()):
        if str(row.get("book") or "") != book:
            continue
        try:
            when = datetime.fromisoformat(str(row.get("at") or ""))
            if when.tzinfo is None:
                when = when.astimezone()
            return (now - when).total_seconds() / 60.0
        except Exception:  # noqa: BLE001
            continue
    return None


_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def _cn_to_int(token: str) -> int | None:
    s = str(token or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    num = 0
    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if num == 0 and unit == 10 and total == 0:
                num = 1
            total += num * unit
            num = 0
        else:
            return None
    val = total + num
    return val if val > 0 else None


def _extract_claimed_chapter(con: sqlite3.Connection, hours: float = 12.0,
                             now: datetime | None = None) -> int | None:
    current = now or _now()
    cutoff = (current - timedelta(hours=hours)).replace(tzinfo=None).isoformat(timespec="seconds")
    try:
        rows = con.execute(
            "SELECT reply FROM traces WHERE reply != '' AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT 60",
            (cutoff,),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return None
    pat = re.compile(r"第\s*([0-9零〇一二两三四五六七八九十百千]{1,6})\s*章")
    for row in rows:
        m = pat.search(str(row["reply"] or ""))
        if m:
            parsed = _cn_to_int(m.group(1))
            if parsed is not None:
                return parsed
    return None


_CHAPTER_TOKEN = "0-9" + "".join(_CN_DIGITS) + "".join(_CN_UNITS)
_CHAPTER_RE = re.compile(r"(?:\u7b2c\s*)?([" + _CHAPTER_TOKEN + r"]{1,6})\s*\u7ae0")
_READING_HOLD_RE = re.compile("|".join(re.escape(word) for word in (
    "\u5361\u7740", "\u5361\u5728", "\u6ca1\u7ffb", "\u8fd8\u6ca1\u7ffb",
    "\u6ca1\u770b", "\u8fd8\u6ca1\u770b", "\u6ca1\u8bfb", "\u8fd8\u6ca1\u8bfb",
    "\u6b20\u7740", "\u5148\u4e0d\u770b", "\u61d2\u5f97\u7ffb", "\u7559\u7740",
    "\u505c\u5728", "\u8fd8\u6ca1\u52a8",
)))
_LAST_CHAPTER_RE = re.compile("\u6700\u540e\u4e00\u7ae0")
_LAST_CHAPTER_HOLD_RE = re.compile("|".join(re.escape(word) for word in (
    "\u7b49", "\u518d\u7ffb", "\u6ca1\u7ffb", "\u6ca1\u770b",
    "\u6b20", "\u7559\u7740", "\u4e0d\u72af\u61d2",
)))
_REMAIN_RE = re.compile(
    "(?:\u8fd8\u5269|\u8fd8\u6b20|\u6b20\u7740|\u5269\u4e0b)\\s*"
    "([\u4e00\u4e8c\u4e24\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\\d]+)\\s*\u7ae0"
)
_REMAIN_PREFIX_RE = re.compile(
    "(?:\u8fd8\u5269|\u8fd8\u6b20|\u6b20\u7740|\u5269\u4e0b)\\s*$"
)


def _reading_clause(text: str, start: int, end: int) -> str:
    boundaries = "\uff0c\u3002\uff01\uff1f\uff1b\n"
    left = max(text.rfind(mark, 0, start) for mark in boundaries) + 1
    right_candidates = [text.find(mark, end) for mark in boundaries]
    right_candidates = [pos for pos in right_candidates if pos >= 0]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left:right]


def _check_her_reading_hold(
    con: sqlite3.Connection,
    book: str,
    next_chapter: int,
    total_chapters: int,
    hours: float = 12.0,
    now: datetime | None = None,
) -> tuple[bool, str]:
    current = now or _now()
    cutoff = (current - timedelta(hours=hours)).replace(tzinfo=None).isoformat(timespec="seconds")
    try:
        rows = con.execute(
            "SELECT reply FROM traces WHERE reply != '' AND created_at >= ? "
            "ORDER BY created_at DESC LIMIT 60",
            (cutoff,),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return False, ""
    for row in rows:
        text = str(row["reply"] or "")
        for match in _CHAPTER_RE.finditer(text):
            prefix = text[max(0, match.start() - 8):match.start()]
            if _REMAIN_PREFIX_RE.search(prefix) or prefix.endswith("\u6700\u540e"):
                continue
            chapter = _cn_to_int(match.group(1))
            if chapter is None or chapter > next_chapter:
                continue
            if _READING_HOLD_RE.search(_reading_clause(text, match.start(), match.end())):
                return True, f"Chapter {chapter} of {book} is explicitly unread or stuck; automatic advance paused"
        if (
            next_chapter == total_chapters
            and _LAST_CHAPTER_RE.search(text)
            and _LAST_CHAPTER_HOLD_RE.search(text)
        ):
            return True, f"The final chapter of {book} is explicitly unread; automatic advance paused"
        remaining = _REMAIN_RE.search(text)
        if remaining:
            remain = _cn_to_int(remaining.group(1))
            if remain is not None:
                max_done = total_chapters - remain
                if next_chapter > max_done:
                    return True, (
                        f"{book} still has {remain} unread chapters; "
                        f"chapter {next_chapter} exceeds the allowed position {max_done}"
                    )
    return False, ""


def pick_book(con: sqlite3.Connection) -> tuple[str, int, str] | None:
    """优先接着最近在读的书；都读完了就挑一本没开始的。"""
    rows = con.execute(
        "SELECT book_name, COUNT(*) n, COUNT(NULLIF(read_at,'')) done, "
        "MAX(NULLIF(read_at,'')) last FROM book_chapters GROUP BY book_name"
    ).fetchall()
    active = [r for r in rows if 0 < r["done"] < r["n"]]
    active.sort(key=lambda r: str(r["last"] or ""), reverse=True)
    todo = active or [r for r in rows if r["done"] == 0]
    if not todo:
        return None
    book = str(todo[0]["book_name"])
    row = con.execute(
        "SELECT chapter_num, summary FROM book_chapters "
        "WHERE book_name=? AND read_at='' ORDER BY CAST(chapter_num AS INTEGER) LIMIT 1",
        (book,),
    ).fetchone()
    if not row:
        return None
    return book, int(row["chapter_num"]), str(row["summary"] or "")


def main() -> int:
    life = _load(LIFE)
    if str(life.get("activity") or "") != "reading":
        return 0
    since = str(life.get("since") or "")
    try:
        started = datetime.fromisoformat(since)
        if started.tzinfo is None:
            started = started.astimezone()
    except Exception:  # noqa: BLE001
        return 0
    now = _now()
    if (_now() - started).total_seconds() < MIN_MINUTES * 60:
        return 0
    state = _load(STATE)
    if state.get("last_session") == since:
        return 0
    if _today_count(now) >= MAX_PER_DAY:
        state["last_session"] = since
        state["at"] = now.isoformat(timespec="seconds")
        state["paused_reason"] = f"今日自动翻页已达上限 {MAX_PER_DAY} 章"
        _write(STATE, state)
        return 0
    con = _conn()
    try:
        picked = pick_book(con)
        if not picked:
            state["last_session"] = since
            state["at"] = now.isoformat(timespec="seconds")
            state["note"] = "没有未读章节了"
            _write(STATE, state)
            return 0
        book, chapter, summary = picked
        total_chapters = int(con.execute(
            "SELECT COUNT(*) FROM book_chapters WHERE book_name=?",
            (book,),
        ).fetchone()[0] or 0)
        held, paused_reason = _check_her_reading_hold(
            con, book, chapter, total_chapters, hours=12.0, now=now,
        )
        if held:
            state["last_session"] = since
            state["at"] = now.isoformat(timespec="seconds")
            state["paused_reason"] = paused_reason
            _write(STATE, state)
            return 0
        gap = _minutes_since_last_book_advance(book, now)
        if gap is not None and gap < MIN_GAP_MINUTES:
            state["last_session"] = since
            state["at"] = now.isoformat(timespec="seconds")
            state["paused_reason"] = f"距上次推进《{book}》仅 {gap:.0f} 分钟（需≥{MIN_GAP_MINUTES:.0f}分钟）"
            _write(STATE, state)
            return 0
        stamp = now.isoformat(timespec="seconds")
        claimed = _extract_claimed_chapter(con, hours=12.0, now=now)
        db_done = max(0, chapter - 1)
        if claimed is not None:
            state["claimed"] = {"book": book, "chapter": claimed, "at": stamp}
            if claimed < db_done:
                state["last_session"] = since
                state["at"] = stamp
                state["paused_reason"] = f"她提到第{claimed}章，低于库内已读第{db_done}章，暂停自动推进"
                _write(STATE, state)
                return 0
        con.execute(
            "UPDATE book_chapters SET read_at=? WHERE book_name=? AND chapter_num=? AND read_at=''",
            (stamp, book, chapter),
        )
        con.commit()
        rec = {"at": stamp, "book": book, "chapter": chapter, "summary": summary[:120]}
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        state["last_session"] = since
        state["at"] = stamp
        state["last"] = rec
        state.pop("paused_reason", None)
        _write(STATE, state)
        if sys.stdout is not None:
            print(f"读到《{book}》第 {chapter} 章")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
