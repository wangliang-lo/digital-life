#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""53 天真实纵向生长遥测分析器 + 匿名双子图 SVG 生成器（fig7）。

100% 纯 Python 标准库，严格只读（file:...?mode=ro + PRAGMA query_only = ON），
运行前后校验源数据库 SHA-256 绝不变。
严格零原文泄漏（Zero-Raw-Text Guarantee）：JSON / Markdown / SVG 中仅输出
日期桶、相对天数、计数、分位数（P50/P90/P99）、均值与占比，绝不输出任何
单条对话原文、人名、用户名或绝对路径。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import re
import sqlite3
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Okabe-Ito colorblind-friendly palette (aligned with generate_paper_figures.py)
# ---------------------------------------------------------------------------
PALETTE = {
    "bg": "#FFFFFF",
    "surface": "#F8FAFC",
    "ink": "#0F172A",
    "ink_secondary": "#334155",
    "muted": "#64748B",
    "grid": "#E2E8F0",
    "axis": "#475569",
    "border": "#CBD5E1",
    "blue": "#0072B2",
    "sky": "#56B4E9",
    "teal": "#009E73",
    "orange": "#E69F00",
    "vermilion": "#D55E00",
    "purple": "#CC79A7",
}

FONT_SANS = (
    "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, "
    "'Noto Sans SC', 'Microsoft YaHei', Arial, sans-serif"
)

CANONICAL_BOOK_STATUSES = (
    "detail",
    "summary",
    "ghost",
    "suppressed",
    "superseded",
    "other",
)

FORBIDDEN_CHANNEL_KEYWORDS = ("group", "room", "public", "broadcast", "channel_all")
SYSTEM_MSG_PREFIXES = (
    "[probe]",
    "[sys]",
    "[system]",
    "system:",
    "heartbeat",
    "[cron]",
    "[proactive]",
    "[timer]",
    "[tick]",
    "[wake]",
    "[sleep]",
    "[dream]",
    "[diary]",
    "[life]",
    "eval-probe",
)
_NON_HUMAN_TEXT_RE = re.compile(
    r"(?:【自由时间】|EVAL-PROBE|eval_probe|__EVAL__|solver-channel|\[SOLVER|"
    r"【协作频道】|【讨论频道】|【系统|【有人来了】|"
    r"\[系统：现在|午安提醒|早安提醒|小玩具|"
    r"群聊|微信群|【群|\[群|"
    r"\[(?:SYSTEM|PROACTIVE|CRON|HEARTBEAT|TIMER|TICK|WAKE|SLEEP|DREAM|DIARY|LIFE|READ_FULL)\b|"
    r"现在没人等你回话|这段是你的，不是任务|"
    r"\[延迟测试\]|占位测试延迟|SOLVER-\d)",
    re.S | re.I,
)
_BAD_TRACE_UID_RE = re.compile(
    r"(?:eval|probe|solver|system|cron|test|check|spam|ignore|demo|burst|timing|tone)",
    re.I,
)

# Internal control tags to strip from assistant replies before bubble length stats
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_PAIRED_TAG_RE = re.compile(
    r"\[(THOUGHT|DOODLE|PAINT|STICKER|GARDEN|GOMOKU|MOMENTS|SELF_CONTROL|MEMORY_CONTROL|"
    r"WEB_SEARCH|OPEN|KEEP_MEMORY|PROACTIVE_LATER|SYSTEM|CRON|DIARY|LIFE)\b[^\]]*\].*?\[/\1\]",
    re.S | re.I,
)
_SINGLE_TAG_RE = re.compile(
    r"\[(?:THOUGHT|DOODLE|PAINT|STICKER|GARDEN|GOMOKU|MOMENTS|SELF_CONTROL|MEMORY_CONTROL|"
    r"WEB_SEARCH|OPEN|KEEP_MEMORY|PROACTIVE_LATER|SYSTEM|CRON|DIARY|LIFE|READ_FULL)\b[^\]]*\]",
    re.I,
)

CONFOUNDER_DISCLOSURE = (
    "诚实声明（Confounder Disclosure）：该纵向周期内存在开发者持续迭代代码、"
    "提示词与记忆门禁策略的混杂因素。因此本遥测用于展示真实部署负载、"
    "四态记忆累积结构与回复节奏稳定性（Anti-Drift Telemetry），"
    "而非无混杂的纯自然漂移因果归因。"
)


# ---------------------------------------------------------------------------
# Read-only SQLite & Integrity Helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_ro_uri(db_path: Path) -> str:
    resolved = db_path.resolve().as_posix()
    if re.match(r"^[A-Za-z]:/", resolved):
        quoted = urllib.parse.quote(resolved, safe=":/")
        return f"file:///{quoted}?mode=ro"
    quoted = urllib.parse.quote(resolved, safe="/")
    return f"file:{quoted}?mode=ro"


def open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(_make_ro_uri(db_path), uri=True)
    conn.execute("PRAGMA query_only = ON;")
    return conn


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone(timedelta(hours=8)))
        except (ValueError, OSError):
            return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
            return dt
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
        return dt
    except ValueError:
        return None


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolated percentile (0 <= p <= 100)."""
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return round(float(xs[0]), 2)
    pos = (p / 100.0) * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = min(len(xs) - 1, lo + 1)
    frac = pos - lo
    return round(float(xs[lo] * (1.0 - frac) + xs[hi] * frac), 2)


def summarize_distribution(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "p99": 0.0}
    mean_v = sum(values) / len(values)
    return {
        "count": len(values),
        "mean": round(float(mean_v), 2),
        "p50": percentile(values, 50.0),
        "p90": percentile(values, 90.0),
        "p99": percentile(values, 99.0),
    }


def summarize_numeric_stats(values: list[float]) -> dict[str, float | int] | None:
    if not values:
        return None
    return {
        "count": len(values),
        "mean": round(sum(values) / len(values), 2),
        "p50": percentile(values, 50.0),
        "p90": percentile(values, 90.0),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
    }


def strip_tags_and_split_bubbles(reply_text: str) -> list[str]:
    """剥离 [THOUGHT]/[DOODLE]/[PAINT] 等内部控制标签并按 ||| 拆气泡。"""
    s = str(reply_text or "")
    if not s:
        return []
    s = _THINK_BLOCK_RE.sub("", s)
    s = _PAIRED_TAG_RE.sub("", s)
    s = _SINGLE_TAG_RE.sub("", s)
    bubbles: list[str] = []
    for part in s.split("|||"):
        cleaned = re.sub(r"\s+", " ", part).strip()
        if cleaned:
            bubbles.append(cleaned)
    return bubbles


def _is_human_trace(
    user_text: str,
    channel: str,
    user_id: str,
) -> bool:
    ch = str(channel or "").strip().lower()
    if ch and any(bad in ch for bad in FORBIDDEN_CHANNEL_KEYWORDS):
        return False
    if user_id and _BAD_TRACE_UID_RE.search(user_id):
        return False
    s = str(user_text or "").strip()
    if not s:
        return False
    low = s.lower()
    if any(low.startswith(pfx) for pfx in SYSTEM_MSG_PREFIXES):
        return False
    if _NON_HUMAN_TEXT_RE.search(s):
        return False
    return True


def _normalize_book_status(raw_status: Any) -> str:
    s = str(raw_status or "").strip().lower()
    if not s:
        return "other"
    if s in ("detail", "active", "raw", "full"):
        return "detail"
    if s in ("summary", "summarized", "digest", "compressed"):
        return "summary"
    if s in ("ghost", "faded", "archived"):
        return "ghost"
    if s in ("suppressed", "forgotten", "soft_forgot", "soft_forget", "deleted"):
        return "suppressed"
    if s in ("superseded", "replaced", "obsolete", "expired"):
        return "superseded"
    return "other"


# ---------------------------------------------------------------------------
# Telemetry Computation (Zero Raw Text Output)
# ---------------------------------------------------------------------------
def analyze_database(db_path: Path) -> dict[str, Any]:
    sha_before = sha256_file(db_path)
    conn = open_readonly_sqlite(db_path)
    conn.row_factory = sqlite3.Row

    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        traces_table = next(
            (t for t in ("traces", "turns", "conversations", "messages") if t in tables),
            None,
        )
        books_table = "books" if "books" in tables else None

        trace_dates: list[date] = []
        total_traces = 0
        valid_human_turns = 0
        filtered_non_human = 0
        daily_total: dict[date, int] = {}
        daily_human: dict[date, int] = {}
        hour_counts: list[int] = [0] * 24

        # (date, bubble_lengths, bubble_count)
        reply_records: list[tuple[date, list[int], int]] = []

        if traces_table:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({traces_table})").fetchall()}
            ts_col = next((c for c in ("created_at", "ts", "timestamp", "time") if c in cols), None)
            ch_col = next(
                (c for c in (("channel", "platform") if traces_table == "traces" else ("channel", "source", "platform")) if c in cols),
                None,
            )
            uid_col = next((c for c in ("user_id", "speaker_id", "speaker", "sender") if c in cols), None)
            user_col = next(
                (c for c in ("user_text", "user_msg", "user_message", "query", "content") if c in cols),
                None,
            )
            reply_col = next(
                (c for c in ("reply", "assistant_reply", "historical_reply", "bot_reply", "assistant_text") if c in cols),
                None,
            )

            rows = conn.execute(f"SELECT * FROM {traces_table}").fetchall()
            for row in rows:
                total_traces += 1
                dt = _parse_ts(row[ts_col]) if ts_col else None
                d = dt.date() if dt else None
                if d is not None:
                    trace_dates.append(d)
                    daily_total[d] = daily_total.get(d, 0) + 1

                u_txt = str(row[user_col] or "") if user_col else ""
                ch = str(row[ch_col] or "") if ch_col else ""
                uid = str(row[uid_col] or "") if uid_col else ""

                if _is_human_trace(u_txt, ch, uid):
                    valid_human_turns += 1
                    if d is not None:
                        daily_human[d] = daily_human.get(d, 0) + 1
                    if dt is not None:
                        hour_counts[dt.hour] += 1
                    if reply_col:
                        bubbles = strip_tags_and_split_bubbles(str(row[reply_col] or ""))
                        if bubbles and d is not None:
                            reply_records.append((d, [len(b) for b in bubbles], len(bubbles)))
                else:
                    filtered_non_human += 1

        # Books telemetry (graceful degradation if missing)
        book_dates: list[date] = []
        status_counts: dict[str, int] = {k: 0 for k in CANONICAL_BOOK_STATUSES}
        access_counts: list[float] = []
        scores: list[float] = []
        mv_values: list[float] = []
        ghost_hits_values: list[float] = []
        total_books = 0
        access_count_available = False
        mv_available = False
        ghost_hits_available = False

        if books_table:
            bcols = {r[1] for r in conn.execute(f"PRAGMA table_info({books_table})").fetchall()}
            b_ts_col = next(
                (c for c in ("created_at", "ts", "timestamp", "ingested_at", "updated_at", "time") if c in bcols),
                None,
            )
            b_status_col = next((c for c in ("status", "state", "tier") if c in bcols), None)
            b_acc_col = "access_count" if "access_count" in bcols else None
            access_count_available = b_acc_col is not None
            b_mv_col = "mv" if "mv" in bcols else None
            mv_available = b_mv_col is not None
            b_ghost_hits_col = "ghost_hits" if "ghost_hits" in bcols else None
            ghost_hits_available = b_ghost_hits_col is not None
            b_score_col = next(
                (c for c in ("score", "importance", "weight", "salience", "confidence") if c in bcols),
                None,
            )

            brows = conn.execute(f"SELECT * FROM {books_table}").fetchall()
            for row in brows:
                total_books += 1
                st = _normalize_book_status(row[b_status_col]) if b_status_col else "other"
                status_counts[st] = status_counts.get(st, 0) + 1

                dt = _parse_ts(row[b_ts_col]) if b_ts_col else None
                if dt is not None:
                    book_dates.append(dt.date())

                if b_acc_col and row[b_acc_col] is not None:
                    try:
                        access_counts.append(float(row[b_acc_col]))
                    except (ValueError, TypeError):
                        pass

                if b_mv_col and row[b_mv_col] is not None:
                    try:
                        mv_values.append(float(row[b_mv_col]))
                    except (ValueError, TypeError):
                        pass

                if b_ghost_hits_col and row[b_ghost_hits_col] is not None:
                    try:
                        ghost_hits_values.append(float(row[b_ghost_hits_col]))
                    except (ValueError, TypeError):
                        pass

                if b_score_col and row[b_score_col] is not None:
                    try:
                        scores.append(float(row[b_score_col]))
                    except (ValueError, TypeError):
                        pass
    finally:
        conn.close()

    sha_after = sha256_file(db_path)
    if sha_after != sha_before:
        raise RuntimeError(
            f"源数据库只读校验失败！SHA-256 发生变化：{sha_before} -> {sha_after}"
        )

    all_dates = trace_dates + book_dates
    if all_dates:
        start_date = min(all_dates)
        end_date = max(all_dates)
        span_days = (end_date - start_date).days + 1
    else:
        start_date = end_date = date(2026, 10, 28)
        span_days = 0

    # Daily series (Day 1..Day N)
    daily_series: list[dict[str, Any]] = []
    if span_days > 0:
        for offset in range(span_days):
            cur = start_date + timedelta(days=offset)
            daily_series.append(
                {
                    "day_index": offset + 1,
                    "date": cur.isoformat(),
                    "human_turns": daily_human.get(cur, 0),
                    "total_traces": daily_total.get(cur, 0),
                }
            )

    # Weekly book growth
    num_weeks = max(1, math.ceil(span_days / 7.0)) if span_days > 0 else 1
    weekly_new_books = [0] * num_weeks
    for d in book_dates:
        w = max(0, min(num_weeks - 1, (d - start_date).days // 7))
        weekly_new_books[w] += 1

    weekly_memory_series: list[dict[str, Any]] = []
    cum = 0
    for w_idx, new_cnt in enumerate(weekly_new_books, start=1):
        cum += new_cnt
        weekly_memory_series.append(
            {
                "week_index": w_idx,
                "label": f"W{w_idx}",
                "new_books": new_cnt,
                "cumulative_books": cum,
            }
        )

    # Status ratios
    status_ratios_pct = {
        k: round((v / total_books * 100.0), 2) if total_books > 0 else 0.0
        for k, v in status_counts.items()
    }
    high_access_count = sum(1 for x in access_counts if x >= 3.0) if access_count_available else None
    high_access_pct = (
        round((high_access_count / total_books * 100.0), 2)
        if high_access_count is not None and total_books > 0
        else (0.0 if high_access_count is not None else None)
    )
    access_count_distribution = summarize_distribution(access_counts) if access_count_available else None
    mv_stats = summarize_numeric_stats(mv_values) if mv_available else None
    ghost_hits_positive_count = (
        sum(1 for value in ghost_hits_values if value > 0) if ghost_hits_available else None
    )
    ghost_hits_positive_ratio = (
        round(ghost_hits_positive_count / total_books, 4)
        if ghost_hits_positive_count is not None and total_books > 0
        else (0.0 if ghost_hits_positive_count is not None else None)
    )
    ghost_hits_max = round(max(ghost_hits_values), 2) if ghost_hits_values else None

    # Weekly reply bubble rhythm stability
    weekly_bubble_lens: list[list[float]] = [[] for _ in range(num_weeks)]
    weekly_bubble_counts: list[list[float]] = [[] for _ in range(num_weeks)]
    all_bubble_lens: list[float] = []
    all_bubble_counts: list[float] = []
    for d, lens, cnt in reply_records:
        w = max(0, min(num_weeks - 1, (d - start_date).days // 7))
        weekly_bubble_lens[w].extend(float(x) for x in lens)
        weekly_bubble_counts[w].append(float(cnt))
        all_bubble_lens.extend(float(x) for x in lens)
        all_bubble_counts.append(float(cnt))

    weekly_rhythm_series: list[dict[str, Any]] = []
    for w_idx in range(num_weeks):
        lens = weekly_bubble_lens[w_idx]
        cnts = weekly_bubble_counts[w_idx]
        weekly_rhythm_series.append(
            {
                "week_index": w_idx + 1,
                "label": f"W{w_idx + 1}",
                "reply_turns": len(cnts),
                "bubble_count": len(lens),
                "bubble_len_p50": percentile(lens, 50.0),
                "bubble_len_p90": percentile(lens, 90.0),
                "bubble_len_p99": percentile(lens, 99.0),
                "bubble_len_mean": round(sum(lens) / len(lens), 2) if lens else 0.0,
                "avg_bubbles_per_turn": round(sum(cnts) / len(cnts), 2) if cnts else 0.0,
            }
        )

    # Circadian distribution
    hour_total = sum(hour_counts)
    circadian = [
        {
            "hour": h,
            "label": f"{h:02d}",
            "count": hour_counts[h],
            "pct": round((hour_counts[h] / hour_total * 100.0), 2) if hour_total > 0 else 0.0,
        }
        for h in range(24)
    ]

    return {
        "schema_probe": {
            "traces_table_found": bool(traces_table),
            "books_table_found": bool(books_table),
            "source_db_sha256_verified": sha_before,
        },
        "zero_raw_text_guarantee": True,
        "confounder_disclosure": CONFOUNDER_DISCLOSURE,
        "lifecycle": {
            "start_date": start_date.isoformat() if span_days > 0 else "",
            "end_date": end_date.isoformat() if span_days > 0 else "",
            "span_days": span_days,
            "total_traces": total_traces,
            "valid_human_turns": valid_human_turns,
            "filtered_non_human": filtered_non_human,
            "daily_series": daily_series,
        },
        "memory_dynamics": {
            "total_books": total_books,
            "status_counts": status_counts,
            "status_ratios_pct": status_ratios_pct,
            "high_access_threshold": 3,
            "access_count_available": access_count_available,
            "high_access_books": high_access_count,
            "high_access_ratio": (
                round(high_access_count / total_books, 4)
                if high_access_count is not None and total_books > 0
                else (0.0 if high_access_count is not None else None)
            ),
            "access_count_distribution": access_count_distribution,
            "high_access_count": high_access_count,
            "high_access_pct": high_access_pct,
            "access_count_stats": access_count_distribution,
            "mv_available": mv_available,
            "mv_stats": mv_stats,
            "ghost_hits_available": ghost_hits_available,
            "ghost_hits_positive_count": ghost_hits_positive_count,
            "ghost_hits_positive_ratio": ghost_hits_positive_ratio,
            "ghost_hits_max": ghost_hits_max,
            "score_stats": summarize_distribution(scores),
            "weekly_series": weekly_memory_series,
        },
        "persona_rhythm": {
            "overall_bubble_len": summarize_distribution(all_bubble_lens),
            "overall_avg_bubbles_per_turn": (
                round(sum(all_bubble_counts) / len(all_bubble_counts), 2)
                if all_bubble_counts
                else 0.0
            ),
            "weekly_series": weekly_rhythm_series,
        },
        "circadian_rhythm": circadian,
    }


# ---------------------------------------------------------------------------
# Pure-stdlib Okabe-Ito Dual-Panel SVG Generator (fig7)
# ---------------------------------------------------------------------------
def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def render_fig7_svg(telemetry: dict[str, Any]) -> str:
    width, height = 1040, 440
    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        "  <title>53-Day Longitudinal Growth Dynamics (Anonymous Telemetry)</title>",
        "  <desc>Dual-panel Okabe-Ito chart: daily human turns vs cumulative memory books, and weekly reply bubble length P50/P90 stability.</desc>",
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="{PALETTE["bg"]}" />',
        f'  <text x="36" y="34" font-family="{FONT_SANS}" font-size="16" font-weight="700" fill="{PALETTE["ink"]}">Fig. 7 — In-the-Wild Longitudinal Growth Telemetry (Zero Raw Text)</text>',
        f'  <text x="36" y="54" font-family="{FONT_SANS}" font-size="11.5" fill="{PALETTE["muted"]}">Span: {telemetry["lifecycle"]["span_days"]} days | Valid Human Turns: {telemetry["lifecycle"]["valid_human_turns"]} | Memory Books: {telemetry["memory_dynamics"]["total_books"]} | Read-only (?mode=ro)</text>',
    ]

    # ---------------- Panel A (Left): Daily Human Turns + Cumulative Books ----------------
    ax, ay, aw, ah = 62, 92, 410, 268
    lines.append(f'  <rect x="{ax}" y="{ay}" width="{aw}" height="{ah}" fill="{PALETTE["surface"]}" stroke="{PALETTE["border"]}" stroke-width="1" rx="4" />')
    lines.append(f'  <text x="{ax}" y="{ay - 12}" font-family="{FONT_SANS}" font-size="12.5" font-weight="600" fill="{PALETTE["ink_secondary"]}">(a) Daily Human Turns &amp; Cumulative Memory Growth</text>')

    daily = telemetry["lifecycle"]["daily_series"]
    weekly_mem = telemetry["memory_dynamics"]["weekly_series"]
    max_turns = max((d["human_turns"] for d in daily), default=1) or 1
    max_books = max((w["cumulative_books"] for w in weekly_mem), default=1) or 1

    # Horizontal grid lines (4 intervals)
    for step in range(5):
        gy = ay + ah - (ah * step / 4.0)
        lines.append(f'  <line x1="{ax}" y1="{gy:.2f}" x2="{ax + aw}" y2="{gy:.2f}" stroke="{PALETTE["grid"]}" stroke-width="1" />')
        tv = int(round(max_turns * step / 4.0))
        bv = int(round(max_books * step / 4.0))
        lines.append(f'  <text x="{ax - 8}" y="{gy + 4:.2f}" text-anchor="end" font-family="{FONT_SANS}" font-size="10" fill="{PALETTE["sky"]}">{tv}</text>')
        lines.append(f'  <text x="{ax + aw + 8}" y="{gy + 4:.2f}" text-anchor="start" font-family="{FONT_SANS}" font-size="10" fill="{PALETTE["blue"]}">{bv}</text>')

    if daily:
        n_days = len(daily)
        slot_w = aw / max(1, n_days)
        bar_w = max(2.0, slot_w * 0.68)
        for i, d in enumerate(daily):
            bh = (d["human_turns"] / max_turns) * (ah - 10)
            bx = ax + i * slot_w + (slot_w - bar_w) / 2.0
            by = ay + ah - bh
            lines.append(f'  <rect x="{bx:.2f}" y="{by:.2f}" width="{bar_w:.2f}" height="{bh:.2f}" fill="{PALETTE["sky"]}" opacity="0.80" />')
        # X-axis labels
        tick_indices = sorted({0, n_days // 2, n_days - 1})
        for ti in tick_indices:
            tx = ax + (ti + 0.5) * slot_w
            lbl = f"D{daily[ti]['day_index']}"
            lines.append(f'  <text x="{tx:.2f}" y="{ay + ah + 16}" text-anchor="middle" font-family="{FONT_SANS}" font-size="10" fill="{PALETTE["muted"]}">{_esc(lbl)}</text>')

    if weekly_mem:
        nw = len(weekly_mem)
        pts: list[str] = []
        for i, w in enumerate(weekly_mem):
            px = ax + ((i + 0.5) / nw) * aw
            py = ay + ah - (w["cumulative_books"] / max_books) * (ah - 14)
            pts.append(f"{px:.2f},{py:.2f}")
            lines.append(f'  <circle cx="{px:.2f}" cy="{py:.2f}" r="3.5" fill="{PALETTE["blue"]}" stroke="{PALETTE["bg"]}" stroke-width="1" />')
        if len(pts) >= 2:
            lines.append(f'  <polyline points="{" ".join(pts)}" fill="none" stroke="{PALETTE["blue"]}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" />')

    # Legend Panel A
    lines.append(f'  <rect x="{ax}" y="{ay + ah + 32}" width="12" height="8" fill="{PALETTE["sky"]}" />')
    lines.append(f'  <text x="{ax + 18}" y="{ay + ah + 40}" font-family="{FONT_SANS}" font-size="10.5" fill="{PALETTE["ink_secondary"]}">Daily human turns (left axis)</text>')
    lines.append(f'  <line x1="{ax + 185}" y1="{ay + ah + 36}" x2="{ax + 205}" y2="{ay + ah + 36}" stroke="{PALETTE["blue"]}" stroke-width="2.4" />')
    lines.append(f'  <text x="{ax + 211}" y="{ay + ah + 40}" font-family="{FONT_SANS}" font-size="10.5" fill="{PALETTE["ink_secondary"]}">Cumulative books (right axis)</text>')

    # ---------------- Panel B (Right): Weekly Reply Bubble Length P50/P90 ----------------
    bx0, by0, bw, bh = 576, 92, 410, 268
    lines.append(f'  <rect x="{bx0}" y="{by0}" width="{bw}" height="{bh}" fill="{PALETTE["surface"]}" stroke="{PALETTE["border"]}" stroke-width="1" rx="4" />')
    lines.append(f'  <text x="{bx0}" y="{by0 - 12}" font-family="{FONT_SANS}" font-size="12.5" font-weight="600" fill="{PALETTE["ink_secondary"]}">(b) Weekly Reply Bubble Length Stability (Anti-Drift)</text>')

    rhythm = telemetry["persona_rhythm"]["weekly_series"]
    max_len = max(
        max((r["bubble_len_p90"] for r in rhythm), default=0.0),
        70.0,
    )
    max_len = math.ceil(max_len / 20.0) * 20.0

    for step in range(5):
        gy = by0 + bh - (bh * step / 4.0)
        lines.append(f'  <line x1="{bx0}" y1="{gy:.2f}" x2="{bx0 + bw}" y2="{gy:.2f}" stroke="{PALETTE["grid"]}" stroke-width="1" />')
        lv = int(round(max_len * step / 4.0))
        lines.append(f'  <text x="{bx0 - 8}" y="{gy + 4:.2f}" text-anchor="end" font-family="{FONT_SANS}" font-size="10" fill="{PALETTE["muted"]}">{lv}</text>')

    # Target reference dashed lines (P50=25 chars, P90=60 chars)
    for ref_val, ref_lbl, ref_color in ((25.0, "target P50", PALETTE["teal"]), (60.0, "target P90", PALETTE["vermilion"])):
        if ref_val <= max_len:
            ry = by0 + bh - (ref_val / max_len) * (bh - 10)
            lines.append(f'  <line x1="{bx0}" y1="{ry:.2f}" x2="{bx0 + bw}" y2="{ry:.2f}" stroke="{ref_color}" stroke-width="1.2" stroke-dasharray="5,4" opacity="0.65" />')
            lines.append(f'  <text x="{bx0 + bw - 4}" y="{ry - 4:.2f}" text-anchor="end" font-family="{FONT_SANS}" font-size="9" fill="{ref_color}">{_esc(ref_lbl)} ({int(ref_val)})</text>')

    if rhythm:
        nw = len(rhythm)
        p50_pts: list[str] = []
        p90_pts: list[str] = []
        for i, r in enumerate(rhythm):
            px = bx0 + ((i + 0.5) / nw) * bw
            y50 = by0 + bh - (r["bubble_len_p50"] / max_len) * (bh - 10)
            y90 = by0 + bh - (r["bubble_len_p90"] / max_len) * (bh - 10)
            p50_pts.append(f"{px:.2f},{y50:.2f}")
            p90_pts.append(f"{px:.2f},{y90:.2f}")
            lines.append(f'  <circle cx="{px:.2f}" cy="{y50:.2f}" r="3.6" fill="{PALETTE["teal"]}" stroke="{PALETTE["bg"]}" stroke-width="1" />')
            lines.append(f'  <circle cx="{px:.2f}" cy="{y90:.2f}" r="3.6" fill="{PALETTE["vermilion"]}" stroke="{PALETTE["bg"]}" stroke-width="1" />')
            lines.append(f'  <text x="{px:.2f}" y="{by0 + bh + 16}" text-anchor="middle" font-family="{FONT_SANS}" font-size="10" fill="{PALETTE["muted"]}">{_esc(r["label"])}</text>')
        if len(p50_pts) >= 2:
            lines.append(f'  <polyline points="{" ".join(p50_pts)}" fill="none" stroke="{PALETTE["teal"]}" stroke-width="2.2" stroke-linejoin="round" />')
            lines.append(f'  <polyline points="{" ".join(p90_pts)}" fill="none" stroke="{PALETTE["vermilion"]}" stroke-width="2.2" stroke-linejoin="round" />')

    # Legend Panel B
    lines.append(f'  <line x1="{bx0}" y1="{by0 + bh + 36}" x2="{bx0 + 20}" y2="{by0 + bh + 36}" stroke="{PALETTE["teal"]}" stroke-width="2.2" />')
    lines.append(f'  <text x="{bx0 + 26}" y="{by0 + bh + 40}" font-family="{FONT_SANS}" font-size="10.5" fill="{PALETTE["ink_secondary"]}">Bubble length P50 (chars)</text>')
    lines.append(f'  <line x1="{bx0 + 185}" y1="{by0 + bh + 36}" x2="{bx0 + 205}" y2="{by0 + bh + 36}" stroke="{PALETTE["vermilion"]}" stroke-width="2.2" />')
    lines.append(f'  <text x="{bx0 + 211}" y="{by0 + bh + 40}" font-family="{FONT_SANS}" font-size="10.5" fill="{PALETTE["ink_secondary"]}">Bubble length P90 (chars)</text>')

    lines.append(
        f'  <text x="36" y="{height - 14}" font-family="{FONT_SANS}" font-size="10" fill="{PALETTE["muted"]}">Note: Telemetry reflects continuous real deployment including developer code/prompt iterations (not an unconfounded natural-drift study).</text>'
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_markdown_report(telemetry: dict[str, Any]) -> str:
    lc = telemetry["lifecycle"]
    md = telemetry["memory_dynamics"]
    pr = telemetry["persona_rhythm"]
    sp = telemetry["schema_probe"]

    access_na = "N/A（数据库 schema 未记录 access_count 列）"
    if md["access_count_available"]:
        access_lines = [
            f"- **高访问记忆（`access_count >= {md['high_access_threshold']}`）**：`{md['high_access_books']}`（占比 `{md['high_access_pct']:.2f}%`）",
            f"- **访问次数分布**：mean `{md['access_count_distribution']['mean']}` / P50 `{md['access_count_distribution']['p50']}` / P90 `{md['access_count_distribution']['p90']}` / P99 `{md['access_count_distribution']['p99']}`",
        ]
    else:
        access_lines = [
            f"- **高访问记忆（`access_count >= {md['high_access_threshold']}`）**：{access_na}",
            f"- **访问次数分布**：{access_na}",
        ]
    if md["mv_stats"] is None:
        mv_line = "- **记忆价值 `mv`**：N/A（数据库 schema 未记录 mv 列或列内无可用数值）"
    else:
        mv = md["mv_stats"]
        mv_line = (
            f"- **记忆价值 `mv`**：mean `{mv['mean']}` / P50 `{mv['p50']}` / "
            f"P90 `{mv['p90']}` / min `{mv['min']}` / max `{mv['max']}`"
        )
    if not md["ghost_hits_available"]:
        ghost_line = "- **幽灵记忆命中 `ghost_hits`**：N/A（数据库 schema 未记录 ghost_hits 列）"
    else:
        ghost_max = "N/A" if md["ghost_hits_max"] is None else f"{md['ghost_hits_max']:g}"
        ghost_line = (
            f"- **幽灵记忆命中 `ghost_hits`**：`>0` 共 `{md['ghost_hits_positive_count']}` 条"
            f"（占比 `{md['ghost_hits_positive_ratio'] * 100:.2f}%`），最大值 `{ghost_max}`"
        )

    lines = [
        "# 53 天真实纵向生长遥测报告（In-the-Wild Longitudinal Deployment Telemetry）",
        "",
        f"> **隐私声明**：`zero_raw_text_guarantee = true`（零原文、零人名、零用户名、零绝对路径）。",
        f"> **只读校验**：源库 SHA-256（运行前后已核验一致）：`{sp['source_db_sha256_verified']}`",
        "",
        f"**{telemetry['confounder_disclosure']}**",
        "",
        "## 1. 活跃生命周期总览",
        "",
        f"- **起止跨度**：`{lc['start_date']}` → `{lc['end_date']}`（共 `{lc['span_days']}` 天）",
        f"- **总 traces**：`{lc['total_traces']}`",
        f"- **有效人类轮次**：`{lc['valid_human_turns']}`（剔除非人类/系统/群聊/探针：`{lc['filtered_non_human']}`）",
        "",
        "## 2. 四态记忆演进动力学（`books`）",
        "",
        f"- **记忆总量**：`{md['total_books']}`",
        *access_lines,
        mv_line,
        ghost_line,
        "",
        "| 状态 (`status`) | 数量 | 占比 |",
        "|---|---:|---:|",
    ]
    for st in CANONICAL_BOOK_STATUSES:
        lines.append(f"| `{st}` | {md['status_counts'].get(st, 0)} | {md['status_ratios_pct'].get(st, 0.0):.2f}% |")

    lines.extend(
        [
            "",
            "## 3. 人格节奏稳定性（Anti-Drift Telemetry）",
            "",
            f"- **全局单气泡字数**：mean `{pr['overall_bubble_len']['mean']}` / P50 `{pr['overall_bubble_len']['p50']}` / P90 `{pr['overall_bubble_len']['p90']}` / P99 `{pr['overall_bubble_len']['p99']}`",
            f"- **全局每轮气泡数均值**：`{pr['overall_avg_bubbles_per_turn']}`",
            "",
            "| 周次 | 回复轮次 | 气泡总数 | 字数 P50 | 字数 P90 | 每轮均值气泡数 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for w in pr["weekly_series"]:
        lines.append(
            f"| `{w['label']}` | {w['reply_turns']} | {w['bubble_count']} | "
            f"{w['bubble_len_p50']:.1f} | {w['bubble_len_p90']:.1f} | {w['avg_bubbles_per_turn']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 4. 昼夜互动节律（24 小时分布）",
            "",
            "| 时段 | 轮次 | 占比 | 时段 | 轮次 | 占比 |",
            "|---|---:|---:|---|---:|---:|",
        ]
    )
    circ = telemetry["circadian_rhythm"]
    for h in range(12):
        c1, c2 = circ[h], circ[h + 12]
        lines.append(
            f"| `{c1['label']}:00` | {c1['count']} | {c1['pct']:.1f}% | "
            f"`{c2['label']}:00` | {c2['count']} | {c2['pct']:.1f}% |"
        )
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="53 天真实纵向生长遥测分析器 + 匿名生长曲线图 fig7（严格只读）"
    )
    ap.add_argument("--db", required=True, help="源 SQLite 数据库路径（强制 mode=ro）")
    ap.add_argument("--out-dir", required=True, help="输出目录")
    ap.add_argument("--fig-out", default="", help="可选 SVG 输出路径（默认 <out-dir>/fig7_53day_growth_dynamics.svg）")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"ERROR: 数据库不存在：{db_path}", file=sys.stderr)
        return 1

    telemetry = analyze_database(db_path)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fig_path = Path(args.fig_out) if args.fig_out else (out_dir / "fig7_53day_growth_dynamics.svg")
    fig_path.parent.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "growth_53day_telemetry.json"
    md_path = out_dir / "GROWTH_53DAY_REPORT.md"

    json_path.write_text(json.dumps(telemetry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown_report(telemetry), encoding="utf-8")
    fig_path.write_text(render_fig7_svg(telemetry), encoding="utf-8")

    summary = {
        "ok": True,
        "span_days": telemetry["lifecycle"]["span_days"],
        "valid_human_turns": telemetry["lifecycle"]["valid_human_turns"],
        "total_books": telemetry["memory_dynamics"]["total_books"],
        "zero_raw_text_guarantee": True,
        "outputs": {
            "telemetry_json": str(json_path),
            "report_md": str(md_path),
            "fig7_svg": str(fig_path),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
