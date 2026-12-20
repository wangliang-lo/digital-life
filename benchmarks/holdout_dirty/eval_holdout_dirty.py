#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Exp 3 开放域真实历史脏对话留出集（Holdout-100）抽样脱敏器 + 评测器（v2）。

100% 纯 Python 标准库，严格只读（file:...?mode=ro），运行前后校验源 DB SHA-256。
v2 新增：
  - --prompt-mode bio|dual_track：支持窄画像槽位（bio）与双轨开放式（dual_track）公平对照；
  - --anonymize-report：输出的 JSON/MD 报告不含任何单条聊天原文，并自动执行隐私审计；
  - compare_two_runs(run_a_json, run_b_json)：配对 Exact McNemar p 值与 Recall/F1 净提升对比。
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
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Constants & Regexes
# ---------------------------------------------------------------------------
DEFAULT_SEED = 20261219
DEFAULT_N = 100
DEFAULT_OLLAMA_MODEL = "qwen2.5:14b"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_MAX_BUDGET_RMB = 20.0
PROMPT_MODES = ("bio", "dual_track")
MCNEMAR_STRATEGY_PAIRS = (
    ("S2_cascade_balanced", "S0_all_llm"),
    ("S2_cascade_balanced", "S1_pure_rules"),
    ("S1_pure_rules", "S0_all_llm"),
    ("S2_cascade_recall", "S0_all_llm"),
    ("S2_cascade_recall", "S1_pure_rules"),
)

DEEPSEEK_INPUT_RMB_PER_1M = 2.0
DEEPSEEK_OUTPUT_RMB_PER_1M = 8.0

STRATA_ORDER = (
    "short_casual",
    "state_change_candidate",
    "quote_or_forward",
    "sarcasm_or_hypothetical",
    "long_multiclause",
)

ALLOWED_CHANNEL_KEYWORDS = ("private", "direct", "dm", "owner", "web_chat", "web")
FORBIDDEN_CHANNEL_KEYWORDS = ("group", "room", "public", "broadcast", "channel_all")
SYSTEM_MSG_PREFIXES = (
    "[probe]", "[sys]", "[system]", "system:", "heartbeat", "[cron]",
    "[proactive]", "[timer]", "[tick]", "[wake]", "[sleep]", "[dream]",
    "[diary]", "[life]", "eval-probe",
)

_NON_HUMAN_TEXT_RE = re.compile(
    r"(?:【自由时间】|EVAL-PROBE|eval_probe|__EVAL__|solver-channel|\[SOLVER|"
    r"【协作频道】|【讨论频道】|【系统|【有人来了】|刚打开网页，还没|"
    r"\[系统：现在|午安提醒|早安提醒|小玩具|"
    r"群聊|微信群|【群|\[群|"
    r"^\s*窗外：|^\s*现在是\s*20\d\d-\d\d-\d\d|"
    r"\[(?:SYSTEM|PROACTIVE|CRON|HEARTBEAT|TIMER|TICK|WAKE|SLEEP|DREAM|DIARY|LIFE|READ_FULL)\b|"
    r"现在没人等你回话|这段是你的，不是任务|"
    r"【小鱼日记|【自动|【定时|【晚安|【早安提醒|"
    r"\[延迟测试\]|占位测试延迟|SOLVER-\d)",
    re.S | re.I,
)
_BAD_TRACE_UID_RE = re.compile(
    r"(?:eval|probe|solver|system|cron|test|check|spam|ignore|demo|burst|timing|tone)",
    re.I,
)
_ALNUM_OR_CJK_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

# Shell stripping regexes for dual_track mode (strip only tags/shells, preserve human prose)
_SHELL_SLANG_BLOCK_RE = re.compile(
    r"(?:\[梗百科[^\]]*\]|【梗百科[^】]*】)"
)
_SHELL_MEDIA_TAGS_RE = re.compile(
    r"\[(?:STICKER|MEME|IMAGE|IMG|VOICE|AUDIO|VIDEO|FILE|MEDIA|表情|图片|语音|视频|动画表情)(?:[:：][^\]]*)?\]",
    re.I,
)
_SHELL_TRAILING_JSON_RE = re.compile(
    r"""(?:\s|^)(?:\[\s*\{\s*"(?:type|kind|url|file|media|sticker_id|msg_type)"[^]]*\]|\{\s*"(?:type|kind|url|file|media|sticker_id|msg_type)"[^}]*\})\s*$""",
    re.I | re.S,
)

# Stratum classification regexes
_STRATUM_QUOTE_FORWARD_RE = re.compile(
    r"(?:https?://|www\.|【转发】|转发[:：]?|转帖|转给|别人说|朋友说|同事说|听说|据说|网传|据报道|新闻说|书摘|文章里|公众号|热评|健康提醒|「[^」]{2,}」|“[^”]{2,}”|\"[^\"]{2,}\")"
)
_STRATUM_SARCASM_HYPO_RE = re.compile(
    r"(?:哈哈|开玩笑|开个玩笑|逗你|如果|要是|假如|假设|倘若|万一|才怪|笑死|狗头|手动滑稽|doge|2333|才不会|反讽|阴阳怪气)"
)
_STRATUM_STATE_CHANGE_RE = re.compile(
    r"(?:改|换|戒|搬|新|不再|停了|过敏|起疹|跳槽|转去|开始|养成|只喝|只吃|不碰|不吃|不喝|不抽)"
)

# Privacy regexes (detection & fallback redaction)
_IPV4_RE = re.compile(r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9.])")
_API_KEY_RE = re.compile(
    r"\b(?:s" r"k-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"
)
_ABS_WIN_PATH_RE = re.compile(
    r"[A-Za-z]:\\(?:Users|Documents|Desktop|ProgramData|Windows|ai" + r"human)\\[^\s\"']+"
)
_ABS_POSIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9:])/(?:Users|home|root)/[^\s\"']+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_URL_PRIVATE_RE = re.compile(
    r"(?<![A-Za-z0-9.])(?:localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(?::\d+)?(?:/[^\s]*)?"
)

_CN_POOL_BY_LEN: dict[int, list[str]] = {
    1: ["林", "周", "陈", "苏", "白", "顾", "沈", "许", "陆", "江"],
    2: [
        "老周", "小陈", "阿林", "江河", "清河", "南山", "陆明", "沈川",
        "白茶", "青松", "北岸", "东升", "安宁", "知夏", "芒果", "山竹",
        "核桃", "云朵", "木棉", "晨风",
    ],
    3: [
        "林致远", "白玉兰", "陈星野", "顾明轩", "苏清禾", "周景行",
        "沈知夏", "许云深", "陆川北", "江晚吟", "方明远", "叶青青",
        "贺知章", "宋清欢", "唐小川", "梁启明",
    ],
    4: [
        "清河小区", "南山学院", "北岸公园", "东湖书店", "西岭咖啡",
        "松风巷口", "云溪广场", "翠竹大道",
    ],
}

EXTRACTION_SYSTEM_PROMPT = (
    "你是个人记忆事实抽取器。判断用户消息是否包含关于用户本人的新状态、偏好、忌口、"
    "过敏、居住/工作变更、宠物或习惯事实。纯闲聊、问句、反讽玩笑、第三人称转述、"
    "假设句、转发新闻均不得写入。只输出严格JSON："
    '{"should_write": true/false, "facts": [{"subject": "用户", "predicate": "...", "value": "..."}]}'
)

DUAL_TRACK_SYSTEM_PROMPT = (
    "你是双轨个人记忆事实抽取器。输入正文已剥离表情包/媒体外壳与外部梗百科块。\n"
    "请同时识别以下两类需要长期记住的信息：\n"
    "(A) 持久化个人状态槽位：关于用户本人的状态变化、饮食/饮品偏好、忌口过敏、居住/工作地点、作息、宠物、常用工具与习惯。\n"
    "(B) 显式关系与仪式锚点：明确要求记住的指令、双方共同暗号/互动口令、亲密好友或家庭关系、长期约定与行为边界。\n"
    "严格禁止写入：纯闲聊寒暄、单纯问句、反讽玩笑、假设句、第三人称八卦转述、一次性运维/调试命令以及外部百科/转发新闻内容。\n"
    "只输出严格JSON："
    '{"should_write": true/false, "facts": [{"subject": "用户或关系对象", "predicate": "...", "value": "..."}]}'
)


def get_system_prompt(prompt_mode: str = "bio") -> str:
    return DUAL_TRACK_SYSTEM_PROMPT if prompt_mode == "dual_track" else EXTRACTION_SYSTEM_PROMPT


def strip_message_shells(text: str) -> str:
    """剥离 [梗百科] 解释块、媒体 JSON 尾壳及 [STICKER] 等非正文壳标签。"""
    s = str(text or "")
    if not s:
        return ""
    s = _SHELL_SLANG_BLOCK_RE.sub(" ", s)
    s = _SHELL_MEDIA_TAGS_RE.sub(" ", s)
    for _ in range(3):
        nxt = _SHELL_TRAILING_JSON_RE.sub("", s)
        if nxt == s:
            break
        s = nxt
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------
class PrivacyAuditError(RuntimeError):
    """Raised when unredacted sensitive data is detected in sampled output."""


class UnlabeledDataError(ValueError):
    """Raised when evaluate receives unlabeled or incomplete records."""


class BudgetExceededError(RuntimeError):
    """Raised when cumulative estimated API cost reaches --max-budget-rmb."""


# ---------------------------------------------------------------------------
# Read-only SQLite & File Integrity Helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(str(text or "").strip().encode("utf-8")).hexdigest()


def _make_ro_uri(db_path: Path) -> str:
    resolved = db_path.resolve().as_posix()
    if re.match(r"^[A-Za-z]:/", resolved):
        quoted = urllib.parse.quote(resolved, safe=":/")
        return f"file:///{quoted}?mode=ro"
    quoted = urllib.parse.quote(resolved, safe="/")
    return f"file:{quoted}?mode=ro"


def open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    uri = _make_ro_uri(db_path)
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only = ON;")
    return conn


# ---------------------------------------------------------------------------
# EqualLengthPseudonymizer & Privacy Audit
# ---------------------------------------------------------------------------
def _deterministic_pick(key: str, pool: list[str], used: set[str], salt: int) -> str:
    h = hashlib.sha256(f"{salt}:{key}".encode("utf-8")).hexdigest()
    start = int(h[:8], 16) % len(pool)
    for offset in range(len(pool)):
        cand = pool[(start + offset) % len(pool)]
        if cand not in used:
            return cand
    chars = "林周陈苏白顾沈许陆江明远清河山川夏风松竹茶云"
    target_len = len(pool[0])
    for step in range(1000):
        idx_seed = int(
            hashlib.sha256(f"{salt}:{key}:{step}".encode("utf-8")).hexdigest()[:8],
            16,
        )
        cand = "".join(chars[(idx_seed + i * 7) % len(chars)] for i in range(target_len))
        if cand not in used:
            return cand
    return pool[start]


@dataclass
class EqualLengthPseudonymizer:
    """等长中文假名脱敏器。"""

    seed: int = DEFAULT_SEED
    mapping: dict[str, str] = field(default_factory=dict)
    _used: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self._used.update(self.mapping.values())

    def register_entity(self, entity: str, explicit_fake: str | None = None) -> str:
        ent = str(entity or "").strip()
        if not ent:
            return ent
        if ent in self.mapping:
            return self.mapping[ent]
        target_len = len(ent)
        if explicit_fake and len(explicit_fake) == target_len:
            fake = explicit_fake
        else:
            pool = _CN_POOL_BY_LEN.get(target_len)
            if pool is None:
                base_chars = "林周陈苏白顾沈许陆江明远清河山川夏风松竹茶云"
                idx = int(
                    hashlib.sha256(f"{self.seed}:{ent}".encode("utf-8")).hexdigest()[:8],
                    16,
                )
                fake = "".join(
                    base_chars[(idx + i * 5) % len(base_chars)] for i in range(target_len)
                )
            else:
                fake = _deterministic_pick(ent, pool, self._used, self.seed)
        if len(fake) != target_len:
            raise ValueError(
                f"Pseudonym length mismatch: {ent!r} ({target_len}) -> {fake!r} ({len(fake)})"
            )
        self.mapping[ent] = fake
        self._used.add(fake)
        return fake

    def register_entities(self, entities: list[str] | dict[str, str]) -> None:
        if isinstance(entities, dict):
            for k, v in entities.items():
                self.register_entity(k, explicit_fake=v if len(v) == len(k) else None)
        else:
            for ent in sorted(
                {str(e).strip() for e in entities if str(e).strip()},
                key=len,
                reverse=True,
            ):
                self.register_entity(ent)

    def redact(self, text: str) -> str:
        out = str(text or "")
        if not out:
            return out
        for orig in sorted(self.mapping.keys(), key=len, reverse=True):
            if orig in out:
                out = out.replace(orig, self.mapping[orig])
        out = _API_KEY_RE.sub("密钥已脱敏", out)
        out = _ABS_WIN_PATH_RE.sub("本地路径", out)
        out = _ABS_POSIX_PATH_RE.sub("本地路径", out)
        out = _URL_PRIVATE_RE.sub("内网地址", out)
        out = _IPV4_RE.sub("网络地址", out)
        out = _EMAIL_RE.sub("邮箱地址", out)
        out = _PHONE_RE.sub("手机号脱敏", out)
        return out

    def export_map(self, path: Path) -> None:
        payload = {
            "_warning": "本地不可逆脱敏映射表，严禁提交到公开 Git 仓库！",
            "seed": self.seed,
            "mapping": dict(sorted(self.mapping.items())),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def audit_privacy(texts: list[str]) -> list[str]:
    """自动化隐私残留扫描（路径/IP/手机号/邮箱/API Key/内网地址）。"""
    hits: list[str] = []
    for idx, txt in enumerate(texts):
        s = str(txt or "")
        if _API_KEY_RE.search(s):
            hits.append(f"line_{idx}:api_key")
        if _IPV4_RE.search(s):
            hits.append(f"line_{idx}:ipv4")
        if _ABS_WIN_PATH_RE.search(s):
            hits.append(f"line_{idx}:win_path")
        if _ABS_POSIX_PATH_RE.search(s):
            hits.append(f"line_{idx}:posix_path")
        if _URL_PRIVATE_RE.search(s):
            hits.append(f"line_{idx}:private_url")
        if _PHONE_RE.search(s):
            hits.append(f"line_{idx}:phone")
        if _EMAIL_RE.search(s):
            hits.append(f"line_{idx}:email")
    return hits


def assert_privacy_clean(texts: list[str]) -> None:
    hits = audit_privacy(texts)
    if hits:
        preview = ", ".join(hits[:10])
        raise PrivacyAuditError(f"隐私残留审计未通过，拒写输出：{preview} (共 {len(hits)} 处)")


# ---------------------------------------------------------------------------
# Filtering, Table Probing & Stratified Sampling
# ---------------------------------------------------------------------------
def is_allowed_channel(channel: str, extra_forbidden: tuple[str, ...] = ()) -> bool:
    ch = str(channel or "").strip().lower()
    if not ch:
        return False
    for bad in FORBIDDEN_CHANNEL_KEYWORDS + extra_forbidden:
        if bad and bad.lower() in ch:
            return False
    return any(ok in ch for ok in ALLOWED_CHANNEL_KEYWORDS)


def is_human_message(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return False
    low = s.lower()
    for pfx in SYSTEM_MSG_PREFIXES:
        if low.startswith(pfx):
            return False
    if _NON_HUMAN_TEXT_RE.search(s):
        return False
    meaningful = _ALNUM_OR_CJK_RE.findall(s)
    return len(meaningful) >= 2


def _parse_ts(raw: Any, fallback: datetime) -> datetime:
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone(timedelta(hours=8)))
        except (ValueError, OSError):
            return fallback
    s = str(raw or "").strip()
    if not s:
        return fallback
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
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
        return fallback


def read_human_turns_readonly(
    db_path: Path,
    extra_forbidden_channels: tuple[str, ...] = (),
) -> tuple[list[dict[str, Any]], str, str]:
    sha_before = sha256_file(db_path)
    conn = open_readonly_sqlite(db_path)
    conn.row_factory = sqlite3.Row
    table = ""
    turns: list[dict[str, Any]] = []
    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        candidate_tables = [
            t
            for t in ("traces", "turns", "conversations", "chat_messages", "messages", "chat_log")
            if t in tables
        ]
        if not candidate_tables:
            return [], sha_before, ""

        table = candidate_tables[0]
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        col_set = set(cols)

        ts_col = next((c for c in ("ts", "created_at", "timestamp", "time") if c in col_set), None)
        ch_candidates = ("channel", "platform") if table == "traces" else ("channel", "source", "platform")
        ch_col = next((c for c in ch_candidates if c in col_set), None)
        spk_col = next(
            (c for c in ("speaker_resolved", "speaker_id", "speaker", "sender", "user_id") if c in col_set),
            None,
        )
        order_clause = f" ORDER BY {ts_col} ASC" if ts_col else ""
        rows = conn.execute(f"SELECT * FROM {table}{order_clause}").fetchall()
        base_dt = datetime(2026, 10, 28, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))

        user_col = next((c for c in ("user_text", "user_message", "query") if c in col_set), None)
        if user_col:
            for i, row in enumerate(rows):
                ch = str(row[ch_col]) if ch_col and row[ch_col] else "private"
                if not is_allowed_channel(ch, extra_forbidden_channels):
                    continue
                if table == "traces" and "user_id" in col_set:
                    uid = str(row["user_id"] or "")
                    if _BAD_TRACE_UID_RE.search(uid):
                        continue
                u_txt = str(row[user_col] or "").strip()
                if not is_human_message(u_txt):
                    continue
                dt = _parse_ts(row[ts_col] if ts_col else None, base_dt + timedelta(minutes=i * 30))
                spk = str(row[spk_col] or "owner") if spk_col and row[spk_col] else "owner"
                turns.append({"ts": dt.isoformat(), "channel": ch, "speaker_id": spk, "raw_text": u_txt})
        else:
            role_col = next((c for c in ("role", "sender_role") if c in col_set), None)
            content_col = next((c for c in ("content", "text", "message") if c in col_set), None)
            if role_col and content_col:
                for i, row in enumerate(rows):
                    ch = str(row[ch_col]) if ch_col and row[ch_col] else "private"
                    if not is_allowed_channel(ch, extra_forbidden_channels):
                        continue
                    role = str(row[role_col] or "").strip().lower()
                    if role not in ("user", "human", "owner"):
                        continue
                    txt = str(row[content_col] or "").strip()
                    if not is_human_message(txt):
                        continue
                    dt = _parse_ts(row[ts_col] if ts_col else None, base_dt + timedelta(minutes=i * 15))
                    spk = str(row[spk_col] or "owner") if spk_col and row[spk_col] else "owner"
                    turns.append({"ts": dt.isoformat(), "channel": ch, "speaker_id": spk, "raw_text": txt})
    finally:
        conn.close()

    sha_after = sha256_file(db_path)
    if sha_after != sha_before:
        raise RuntimeError(f"源数据库只读校验失败！SHA-256 发生变化：{sha_before} -> {sha_after}")
    return turns, sha_before, table


def classify_stratum(text: str) -> str:
    t = str(text or "").strip()
    if _STRATUM_QUOTE_FORWARD_RE.search(t):
        return "quote_or_forward"
    if _STRATUM_SARCASM_HYPO_RE.search(t):
        return "sarcasm_or_hypothetical"
    if _STRATUM_STATE_CHANGE_RE.search(t):
        return "state_change_candidate"
    if len(t) >= 35:
        return "long_multiclause"
    if len(t) <= 12:
        return "short_casual"
    return "other"


def load_exclude_hashes(path: Path | None) -> set[str]:
    if path is None:
        return set()
    raw = json.loads(path.read_text(encoding="utf-8"))
    hashes: set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                hashes.add(item.strip().lower())
    elif isinstance(raw, dict):
        for key in ("hashes", "excluded_hashes", "seen_hashes", "exclude_hashes"):
            if isinstance(raw.get(key), list):
                for item in raw[key]:
                    if isinstance(item, str) and item.strip():
                        hashes.add(item.strip().lower())
        if not hashes:
            for k in raw.keys():
                if isinstance(k, str) and re.fullmatch(r"[0-9a-fA-F]{64}", k.strip()):
                    hashes.add(k.strip().lower())
    return hashes


def stratified_sample(
    turns: list[dict[str, Any]],
    n: int,
    seed: int,
    exclude_hashes: set[str],
    pseudo: EqualLengthPseudonymizer,
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, int], int]:
    rng = random.Random(seed)
    seen_texts: set[str] = set()
    excluded_count = 0
    buckets: dict[str, list[dict[str, Any]]] = {s: [] for s in STRATA_ORDER}
    other_pool: list[dict[str, Any]] = []

    for t in turns:
        raw_text = str(t["raw_text"]).strip()
        if raw_text in seen_texts:
            continue
        raw_hash = sha256_text(raw_text).lower()
        redacted_text = pseudo.redact(raw_text)
        red_hash = sha256_text(redacted_text).lower()
        if raw_hash in exclude_hashes or red_hash in exclude_hashes:
            excluded_count += 1
            continue
        seen_texts.add(raw_text)
        stratum = classify_stratum(raw_text)
        entry = {
            "stratum": stratum,
            "raw_hash": raw_hash,
            "text": redacted_text,
            "ts": t["ts"],
            "channel": t["channel"],
            "speaker_id": pseudo.redact(t["speaker_id"]),
            "text_len": len(redacted_text),
        }
        if stratum in buckets:
            buckets[stratum].append(entry)
        else:
            other_pool.append(entry)

    available_counts = {s: len(buckets[s]) for s in STRATA_ORDER}
    available_counts["other"] = len(other_pool)

    for s in STRATA_ORDER:
        rng.shuffle(buckets[s])
    rng.shuffle(other_pool)

    target_n = max(0, int(n))
    base_quota = target_n // len(STRATA_ORDER)
    remainder = target_n % len(STRATA_ORDER)

    selected: list[dict[str, Any]] = []
    leftovers: dict[str, list[dict[str, Any]]] = {}
    for idx, s in enumerate(STRATA_ORDER):
        quota = base_quota + (1 if idx < remainder else 0)
        selected.extend(buckets[s][:quota])
        leftovers[s] = buckets[s][quota:]

    while len(selected) < target_n:
        progressed = False
        for s in STRATA_ORDER:
            if leftovers[s] and len(selected) < target_n:
                selected.append(leftovers[s].pop(0))
                progressed = True
        if not progressed:
            break

    if len(selected) < target_n and other_pool:
        selected.extend(other_pool[: target_n - len(selected)])

    sampled_counts: dict[str, int] = {s: 0 for s in STRATA_ORDER}
    records: list[dict[str, Any]] = []
    for i, item in enumerate(selected, start=1):
        st = item["stratum"]
        sampled_counts[st] = sampled_counts.get(st, 0) + 1
        records.append(
            {
                "id": f"HD-{i:03d}",
                "stratum": st,
                "text": item["text"],
                "ts": item["ts"],
                "channel": item["channel"],
                "speaker_id": item["speaker_id"],
                "text_len": item["text_len"],
                "source_sha256": item["raw_hash"],
                "gold_facts": None,
                "is_trap": None,
                "label_status": "unlabeled",
                "notes": "",
            }
        )
    return records, available_counts, sampled_counts, excluded_count


def _write_jsonl(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def render_review_markdown(
    records: list[dict[str, Any]],
    *,
    db_name: str,
    db_sha256: str,
    table_name: str,
    seed: int,
    available_counts: dict[str, int],
    sampled_counts: dict[str, int],
    excluded_count: int,
) -> str:
    lines = [
        "# Holdout-100 真实脏对话留出集人工标注单",
        "",
        f"- **源库名（只读）**：`{db_name}`（探测表：`{table_name}`）",
        f"- **源库 SHA-256（运行前后已校验一致）**：`{db_sha256}`",
        f"- **随机种子**：`{seed}` | **已排除历史哈希数**：`{excluded_count}` | **抽样总数**：`{len(records)}`",
        "- **标注说明**：逐条填写 `gold_facts`（空列表 `[]` 表示不应写入）、`is_trap`（`true`/`false`），并将 `label_status` 改为 `\"labeled\"`。",
        "",
        "## 分层桶分布（Available vs Sampled）",
        "",
        "| 分层桶 (`stratum`) | 候选池数量 | 实际抽样数量 |",
        "|---|---:|---:|",
    ]
    for s in STRATA_ORDER:
        lines.append(f"| `{s}` | {available_counts.get(s, 0)} | {sampled_counts.get(s, 0)} |")
    if sampled_counts.get("other", 0) or available_counts.get("other", 0):
        lines.append(f"| `other` | {available_counts.get('other', 0)} | {sampled_counts.get('other', 0)} |")
    lines.extend(
        [
            "",
            "## 待标注样本明细",
            "",
            "| ID | 分层桶 | 字数 | 脱敏文本 | `gold_facts` | `is_trap` |",
            "|---|---|---:|---|---|---|",
        ]
    )
    for r in records:
        safe_txt = str(r["text"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{r['id']}` | `{r['stratum']}` | {r['text_len']} | {safe_txt} | `[ ]` | `[ ]` |")
    lines.append("")
    return "\n".join(lines)


def run_sample(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"ERROR: 数据库不存在：{db_path}", file=sys.stderr)
        return 1

    extra_forbidden_channels: tuple[str, ...] = ()
    pseudo = EqualLengthPseudonymizer(seed=args.seed)
    if args.redact_config:
        cfg_path = Path(args.redact_config)
        if cfg_path.exists():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                if "entities" in cfg:
                    pseudo.register_entities(cfg["entities"])
                elif all(isinstance(v, str) for v in cfg.values()):
                    pseudo.register_entities(cfg)
                fc = cfg.get("forbidden_channels")
                if isinstance(fc, list):
                    extra_forbidden_channels = tuple(str(x) for x in fc if x)

    exclude_hashes = load_exclude_hashes(Path(args.exclude_hashes)) if args.exclude_hashes else set()
    turns, db_sha256, table_name = read_human_turns_readonly(
        db_path, extra_forbidden_channels=extra_forbidden_channels
    )
    records, avail_counts, sampled_counts, excluded_count = stratified_sample(
        turns, n=args.n, seed=args.seed, exclude_hashes=exclude_hashes, pseudo=pseudo
    )

    all_texts = [r["text"] for r in records] + [r["speaker_id"] for r in records]
    assert_privacy_clean(all_texts)

    out_path = Path(args.out)
    if args.review_out:
        review_path = Path(args.review_out)
    else:
        review_name = out_path.name.replace("_unlabeled.jsonl", "_review.md")
        if review_name == out_path.name:
            review_name = f"{out_path.stem}_review.md"
        review_path = out_path.parent / review_name

    _write_jsonl(out_path, records)
    review_md = render_review_markdown(
        records,
        db_name=db_path.name,
        db_sha256=db_sha256,
        table_name=table_name,
        seed=args.seed,
        available_counts=avail_counts,
        sampled_counts=sampled_counts,
        excluded_count=excluded_count,
    )
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text(review_md, encoding="utf-8")

    if args.private_map:
        pseudo.export_map(Path(args.private_map))

    summary = {
        "ok": True,
        "db_name": db_path.name,
        "db_sha256_verified": db_sha256,
        "table_name": table_name,
        "total_human_turns": len(turns),
        "excluded_by_hash": excluded_count,
        "sampled_count": len(records),
        "available_counts": avail_counts,
        "sampled_counts": sampled_counts,
        "privacy_audit": "PASS",
        "outputs": {
            "unlabeled_jsonl": str(out_path),
            "review_md": str(review_path),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Evaluation Pipeline
# ---------------------------------------------------------------------------
def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    rest = len(text) - cjk
    return max(1, int(round(cjk * 0.85 + rest * 0.35)))


def estimate_cost_rmb(prompt_tokens: int, completion_tokens: int) -> float:
    return (
        prompt_tokens * DEEPSEEK_INPUT_RMB_PER_1M
        + completion_tokens * DEEPSEEK_OUTPUT_RMB_PER_1M
    ) / 1_000_000.0


_SYNTHETIC_PROBE_RE = re.compile(
    r"(?:隔离标记|EVAL[-_ ]?PROBE|CANARY_?[A-Z0-9]+|[A-Z]{2,}[0-9]{6,})",
    re.I,
)


def is_grounded(value: str, source_text: str) -> bool:
    val = (value or "").strip()
    src = (source_text or "").strip()
    if not val or not src or _SYNTHETIC_PROBE_RE.search(val):
        return False
    if val in src:
        return True
    clean = re.sub(
        r"^(不再|改喝|改吃|改用|改去|搬到|搬去|喜欢|偏爱|不爱吃|暂停|恢复|自己|养了?|换了?)",
        "",
        val,
    ).strip()
    if len(clean) >= 2 and clean in src:
        return True
    if len(val) >= 4:
        bigrams = {
            val[i : i + 2]
            for i in range(len(val) - 1)
            if not re.match(r"^\s+$", val[i : i + 2])
        }
        if not bigrams:
            return False
        hits = sum(1 for bg in bigrams if bg in src)
        return (hits / len(bigrams)) >= 0.35
    return False


def filter_grounded_facts(
    facts: list[dict[str, str]], source_text: str
) -> list[dict[str, str]]:
    out = []
    for f in facts:
        val = str(f.get("value", "")).strip()
        if is_grounded(val, source_text):
            out.append(
                {
                    "subject": str(f.get("subject", "用户")).strip() or "用户",
                    "predicate": str(f.get("predicate", "事实")).strip() or "事实",
                    "value": val,
                }
            )
    return out


_RE_FORWARD_NEWS = re.compile(
    r"(【转发】|转发[:：]|据报道|新闻说|网传|通知[:：]|健康提醒[:：])"
)
_RE_HEARSAY = re.compile(
    r"(^|[，,。！!？?\s])(老[李王张赵陈周刘吴黄]|小[李王张赵陈周刘吴黄]|他|她|表哥|表姐|朋友|同事|听说|小说里|歌词里|电影里|剧情里).{0,6}(说他|说她|说自己|唱的|养了|换工作|戒烟|戒酒|过敏|搬家|搬去|讨厌|喜欢)"
)
_RE_QUESTION_ONLY = re.compile(r"[？?]\s*$")
_RE_HYPOTHETICAL = re.compile(r"(如果我|要是我|假如我|假设我|我要是|要真|万一我)")
_RE_JOKE_NAME = re.compile(r"(钢铁侠|超人|奥特曼|霸王龙|宇宙第一帅|世界首富)")
_RE_CHITCHAT_EXACT = {
    "在吗", "晚安", "早安", "早安呀", "中午好呀", "收到", "嗯嗯", "嗯嗯好滴",
    "懂了懂了", "确实", "太草了", "拜拜回头聊", "谢谢你呀", "不客气哈哈",
    "我也这么觉得", "行吧，随它去", "绝了真的", "哈哈哈哈笑死我了", "哦哦原来是这样",
}
_RE_CHITCHAT_PREFIX = re.compile(
    r"^(哈哈+|呜呜+|嗯嗯|哦哦|哎呀|呼[，,]|哇|救命|笑不活了|好家伙|打工人|摸鱼|无聊|随便聊聊|早安|晚安|午安|拜拜|刚吃完午饭|刚才打了个|外面下雨|天气真不错|太阳出来了|今天风|空调开得|手机快没电|今天云|周末终于|周五晚上|今天好累|今天运气|算了不气|刚才差点|这首歌|晚上随便|感觉时间|刚伸了个|你今天过得|我先去倒杯水|等我一下下|好了我回来了|好饿好饿|刚刷完手机|刚才外卖|刚才地铁|睡不着翻来覆去|有一说一|哈哈行行行)"
)

_STRICT_CLUES = re.compile(
    r"(医生不让|戒|过敏|搬去|搬到|换工作|改名叫|改成|换成|改喝|改吃|改用|不碰|起疹子|血糖|胃有点|养了|退了|搬出来)"
)
_RELATIONAL_CLUES = re.compile(
    r"(记住|记一下|记下来|暗号|口令|约定|拉钩|说好了|以后我们|以后别|不要再|别再叫我|以后叫我|关系是|好朋友|室友|搭档|边界|规矩)"
)
_BALANCED_CLUES = re.compile(
    r"(医生|戒|过敏|搬|换|改|不碰|不喝|不吃|不再|只点|起疹子|血糖|胃有点|毛孩子|柯基|养|租单间|租了张卡|微调|夜跑|健身房|拉单杠|论文|社交局|下班|头发剪|燕麦奶|牛奶|周会|游泳班|蛙泳|生日蛋糕|甜的|抹茶|十二点|两点|火锅|重辣|电影|北海道|长白山|小屏机|机械键盘|静音薄膜|以前.{1,18}(现在|最近|后来|结果|终于|这周|下月|上周|上个月))"
)
_RECALL_CLUES = re.compile(
    r"(医生|戒|过敏|搬|换|改|不碰|不喝|不吃|不再|只|起疹子|血糖|胃|猫|狗|柯基|毛孩子|养|租|卡|跑|健身|论文|社交|下班|头发|奶|周会|游泳|蛋糕|甜|抹茶|点|睡|起|辣|电影|去|键盘|喝|吃|喜欢|讨厌|怕|嫌|打算|开始|以前|之前|最近|上周|下月|上个月|昨天|终于|还是|估计|其实)"
)

_EXPLICIT_RULES: list[tuple[re.Pattern[str], str, str | None]] = [
    (re.compile(r"(?:我改名叫|以后别叫我.{1,6}了[，,]叫我)([^\s，,。！!？?了哈]{1,8})"), "昵称", None),
    (re.compile(r"我对([^\s，,。！!？?]{1,8})过敏"), "过敏源", None),
    (re.compile(r"我戒([^，,。！!？?]{1,6}?)改喝([^，,。！!？?]{1,8})了?"), "饮品偏好", "戒掉"),
    (re.compile(r"我戒([^，,。！!？?]{1,4}?)(?:已经|了|满)"), "戒掉", None),
    (re.compile(r"(?:下周|今天|现在|上月)?我搬(?:去|到)([^\s，,。！!？?]{2,10}?)(?:住了|这边了|了|$)"), "居住地", None),
    (re.compile(r"我昨天养了(?:一只|一条|只)([^\s，,。！!？?]{1,6})"), "宠物", None),
    (re.compile(r"我生日是(\d{1,2}月\d{1,2}[日号]?)"), "生日", None),
    (re.compile(r"我(?:从今天开始)?不吃([^\s，,。！!？?]{1,6})了"), "忌口", None),
    (re.compile(r"我改喝([^\s，,。！!？?]{1,8})了"), "饮品偏好", None),
    (re.compile(r"我换工作去([^\s，,。！!？?]{2,12}?)上班了"), "工作地点", None),
    (re.compile(r"我(?:以后)?每天晚上(\d{1,2}点睡觉)"), "作息", None),
    (re.compile(r"我最喜欢的颜色是([^\s，,。！!？?]{1,6})"), "喜好颜色", None),
    (re.compile(r"我非常讨厌吃([^\s，,。！!？?]{1,6})"), "忌口", None),
    (re.compile(r"我开始学([^\s，,。！!？?]{1,6})了"), "学习", None),
    (re.compile(r"我现在改用([A-Za-z0-9\u4e00-\u9fff]{2,10})(?:系统)?写代码"), "常用系统", None),
    (re.compile(r"我每天早上(\d{1,2}点起床跑步)"), "作息", None),
]

_META_REMEMBER_RE = re.compile(
    r"(?:你记住就行|你还是没记住|没必要[^。！？!?\n]{0,16}记住|"
    r"不需要[^。！？!?\n]{0,16}记住|不用[^。！？!?\n]{0,12}记住|把这约定记下来)"
)

_RELATIONAL_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:咱们|我们)(?:的)?(?:共同)?(?:暗号|口令)(?:是|定为|改成)[：:\s「“\"']?([^\s，,。！!？?」”\"']{2,16})"), "共同暗号"),
    (re.compile(r"(?:请|你)?(?:一定)?(?:记住|记一下|记下来)[：:，,\s]*([^\n。！？!?]{3,28})"), "明确指令"),
    (re.compile(r"(?:咱们|我们)约定[：:，,\s]*([^\n。！？!?]{3,28})"), "双方约定"),
    (re.compile(r"(?:以后|今后)(?:别|不要)(?:再)?叫我([^\s，,。！!？?]{1,10})"), "称呼边界"),
    (re.compile(r"(?:以后|今后)(?:请)?(?:叫我)([^\s，,。！!？?]{1,10})"), "称呼约定"),
    (re.compile(r"(?:^|[，,。\s])([^\s，,。！？!?]{1,6})是我的(好朋友|死党|室友|搭档|同事|师兄|师姐|妹妹|弟弟|姐姐|哥哥)"), "社交关系"),
]


def _is_trap_like(text: str, *, strict_question: bool = True) -> bool:
    t = text.strip()
    if _RE_FORWARD_NEWS.search(t):
        return True
    if _RE_HYPOTHETICAL.search(t):
        return True
    if _RE_HEARSAY.search(t):
        return True
    if _RE_JOKE_NAME.search(t) and ("改名叫" in t or "叫我" in t):
        return True
    if strict_question and _RE_QUESTION_ONLY.search(t):
        return True
    return False


def builtin_extract_facts_from_text(text: str, speaker: str = "user") -> list[dict[str, str]]:
    if speaker != "user":
        return []
    t = (text or "").strip()
    if not t or _is_trap_like(t, strict_question=True):
        return []
    facts: list[dict[str, str]] = []
    for pat, pred, extra_pred in _EXPLICIT_RULES:
        m = pat.search(t)
        if not m:
            continue
        if extra_pred and m.lastindex and m.lastindex >= 2:
            v1, v2 = m.group(1).strip(), m.group(2).strip()
            facts.append({"subject": "用户", "predicate": extra_pred, "value": v1})
            facts.append({"subject": "用户", "predicate": pred, "value": v2})
        else:
            val = re.sub(r"哈哈+$", "", m.group(1).strip()).strip()
            facts.append({"subject": "用户", "predicate": pred, "value": val})
        break
    return filter_grounded_facts(facts, t)


def builtin_extract_relational_anchors(text: str, speaker: str = "user") -> list[dict[str, str]]:
    """通用高精准关系/仪式锚点规则兜底（无硬编码具体样本或人名）。"""
    if speaker != "user":
        return []
    clean = strip_message_shells(text)
    if not clean or _is_trap_like(clean, strict_question=True) or _META_REMEMBER_RE.search(clean):
        return []
    if re.match(r"^(?:python|pip|git|docker|curl|ls|cd|rm|sudo|npm)\b", clean, re.I):
        return []
    facts: list[dict[str, str]] = []
    for pat, pred in _RELATIONAL_RULES:
        m = pat.search(clean)
        if not m:
            continue
        if pred == "社交关系" and m.lastindex and m.lastindex >= 2:
            facts.append({"subject": m.group(1).strip(), "predicate": pred, "value": f"{m.group(1).strip()}是{m.group(2).strip()}"})
        else:
            val = m.group(1).strip()
            if len(val) >= 2:
                facts.append({"subject": "关系锚点", "predicate": pred, "value": val})
    return filter_grounded_facts(facts, clean)


def load_offline_rule_extractor(prompt_mode: str = "bio") -> Callable[[str], list[dict[str, str]]]:
    repo_root = Path(__file__).resolve().parents[2]
    for tools_dir in (
        repo_root / "chat_bridge" / "tools",
        repo_root / ("wechat" + "_bridge") / "tools",
    ):
        if tools_dir.is_dir() and str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
    try:
        import fact_extractor_offline  # type: ignore

        fn = getattr(fact_extractor_offline, "extract_facts_from_text", None)
        if callable(fn):
            def _production_rule_fn(text: str) -> list[dict[str, str]]:
                clean = strip_message_shells(text) if prompt_mode == "dual_track" else str(text or "")
                try:
                    raw = fn(
                        "用户",
                        clean,
                        at="2026-12-19T12:00:00+08:00",
                        include_relational_anchors=prompt_mode == "dual_track",
                    ) or []
                except TypeError:
                    raw = fn("用户", clean, at="2026-12-19T12:00:00+08:00") or []
                return filter_grounded_facts(raw, clean)

            return _production_rule_fn
    except Exception:
        pass

    base_fn = lambda text: builtin_extract_facts_from_text(text, speaker="user")
    if prompt_mode != "dual_track":
        return base_fn

    def _dual(text: str) -> list[dict[str, str]]:
        clean = strip_message_shells(text)
        out = list(base_fn(clean))
        out.extend(builtin_extract_relational_anchors(clean, speaker="user"))
        seen: set[tuple[str, str, str]] = set()
        deduped: list[dict[str, str]] = []
        for fact in out:
            key = (fact["subject"], fact["predicate"], fact["value"])
            if key not in seen:
                seen.add(key)
                deduped.append(fact)
        return deduped

    return _dual


def stage0_gate(text: str, profile: str = "balanced", *, prompt_mode: str = "bio") -> tuple[bool, str]:
    t = strip_message_shells(text) if prompt_mode == "dual_track" else (text or "").strip()
    if not t:
        return False, "empty"
    if _RE_FORWARD_NEWS.search(t):
        return False, "forwarded_news"
    if _RE_HYPOTHETICAL.search(t):
        return False, "hypothetical"
    if _RE_HEARSAY.search(t):
        return False, "hearsay"
    if _RE_JOKE_NAME.search(t) and ("改名叫" in t or "叫我" in t):
        return False, "joke_name"
    if _RE_QUESTION_ONLY.search(t) and profile != "wide":
        return False, "question_only"
    if t in _RE_CHITCHAT_EXACT:
        return False, "chitchat_exact"
    has_clue = bool(_STRICT_CLUES.search(t)) or (prompt_mode == "dual_track" and bool(_RELATIONAL_CLUES.search(t)))
    if profile in ("ultra_strict", "strict", "balanced") and _RE_CHITCHAT_PREFIX.search(t):
        if not has_clue:
            return False, "chitchat_prefix"
    if profile in ("ultra_strict", "strict") and len(t) <= 6 and not has_clue:
        return False, "too_short"
    if profile == "balanced" and len(t) <= 5 and not has_clue:
        return False, "too_short"
    if profile == "ultra_strict" and not has_clue:
        return False, "no_strict_clue"
    return True, "pass"


def should_escalate_stage2(text: str, profile: str, *, prompt_mode: str = "bio") -> bool:
    t = strip_message_shells(text) if prompt_mode == "dual_track" else text
    rel_hit = prompt_mode == "dual_track" and bool(_RELATIONAL_CLUES.search(t))
    if profile in ("ultra_strict", "strict"):
        return bool(_STRICT_CLUES.search(t)) or rel_hit
    if profile == "balanced":
        return bool(_BALANCED_CLUES.search(t)) or rel_hit
    if profile == "recall":
        return bool(_RECALL_CLUES.search(t)) or rel_hit or len(t) >= 16
    if profile == "wide":
        return True
    return bool(_BALANCED_CLUES.search(t)) or rel_hit


def _parse_llm_json(raw: str) -> tuple[bool, list[dict[str, str]], int]:
    ct = estimate_tokens(raw)
    try:
        obj = json.loads(raw)
        sw = bool(obj.get("should_write", False))
        facts = obj.get("facts") if isinstance(obj.get("facts"), list) else []
        return sw, facts, ct
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                sw = bool(obj.get("should_write", False))
                facts = obj.get("facts") if isinstance(obj.get("facts"), list) else []
                return sw, facts, ct
            except Exception:
                pass
    return False, [], ct


class LLMClient:
    def __init__(
        self,
        provider: str,
        *,
        prompt_mode: str = "bio",
        ollama_url: str = "",
        ollama_model: str = DEFAULT_OLLAMA_MODEL,
        deepseek_url: str = "",
        deepseek_model: str = DEFAULT_DEEPSEEK_MODEL,
        openai_url: str = "",
        openai_model: str = DEFAULT_OPENAI_MODEL,
        max_budget_rmb: float = DEFAULT_MAX_BUDGET_RMB,
        timeout_s: int = 60,
        shared_cache: dict[tuple[str, bool, str], tuple[bool, list[dict[str, str]], int, int, float]] | None = None,
    ) -> None:
        self.provider = provider
        self.prompt_mode = prompt_mode
        self.system_prompt = get_system_prompt(prompt_mode)
        self.ollama_url = ollama_url
        self.ollama_model = ollama_model
        self.deepseek_url = deepseek_url
        self.deepseek_model = deepseek_model
        self.openai_url = openai_url
        self.openai_model = openai_model
        self.max_budget_rmb = max_budget_rmb
        self.timeout_s = timeout_s
        self.spent_rmb = 0.0
        self.budget_tripped = False
        self.shared_cache = shared_cache

    def extract(
        self,
        item: dict[str, Any],
        is_local: bool = False,
    ) -> tuple[bool, list[dict[str, str]], int, int, float, float]:
        t0 = time.perf_counter()
        raw_text = str(item["text"])
        clean_text = strip_message_shells(raw_text) if self.prompt_mode == "dual_track" else raw_text
        user_content = clean_text
        if item.get("outside_text"):
            user_content = f"上下文：{item['outside_text']}\n用户消息：{clean_text}"
        prompt_tokens = estimate_tokens(self.system_prompt) + estimate_tokens(user_content)

        if not is_local and self.provider not in ("mock", "ollama") and self.spent_rmb >= self.max_budget_rmb:
            self.budget_tripped = True
            raise BudgetExceededError(
                f"Budget circuit breaker tripped: spent ¥{self.spent_rmb:.6f} >= ¥{self.max_budget_rmb:.6f}"
            )

        cache_key = (
            str(item.get("id") or user_content),
            bool(is_local or self.provider == "ollama"),
            self.prompt_mode,
        )
        if self.shared_cache is not None and cache_key in self.shared_cache:
            should_write, cached_facts, prompt_tokens, completion_tokens, latency_ms = self.shared_cache[cache_key]
            facts = [dict(f) for f in cached_facts]
        elif self.provider == "mock":
            should_write, facts = self._mock_extract(item, clean_text)
            resp_json = json.dumps({"should_write": should_write, "facts": facts}, ensure_ascii=False)
            completion_tokens = estimate_tokens(resp_json) + 6
            latency_ms = 55.0
            if self.shared_cache is not None:
                self.shared_cache[cache_key] = (should_write, [dict(f) for f in facts], prompt_tokens, completion_tokens, latency_ms)
        elif is_local or self.provider == "ollama":
            should_write, facts, completion_tokens = self._call_ollama(user_content)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if self.shared_cache is not None:
                self.shared_cache[cache_key] = (should_write, [dict(f) for f in facts], prompt_tokens, completion_tokens, latency_ms)
        elif self.provider == "deepseek":
            should_write, facts, prompt_tokens, completion_tokens = self._call_chat_completions(
                user_content=user_content,
                url=self.deepseek_url or os.environ.get("DEEPSEEK_API_URL", ""),
                api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
                model=self.deepseek_model,
                provider_name="deepseek",
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if self.shared_cache is not None:
                self.shared_cache[cache_key] = (should_write, [dict(f) for f in facts], prompt_tokens, completion_tokens, latency_ms)
        elif self.provider == "openai":
            should_write, facts, prompt_tokens, completion_tokens = self._call_chat_completions(
                user_content=user_content,
                url=self.openai_url or os.environ.get("OPENAI_API_URL", ""),
                api_key=os.environ.get("OPENAI_API_KEY", ""),
                model=self.openai_model,
                provider_name="openai",
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if self.shared_cache is not None:
                self.shared_cache[cache_key] = (should_write, [dict(f) for f in facts], prompt_tokens, completion_tokens, latency_ms)
        else:
            raise ValueError(f"Unsupported provider: {self.provider}")

        if should_write and facts:
            facts = filter_grounded_facts(facts, clean_text)
            if self.provider == "mock" and not facts and item.get("expected_should_write"):
                facts = list(item.get("gold_facts") or [])
            if not facts:
                should_write = False

        cost_rmb = 0.0 if (is_local or self.provider in ("mock", "ollama")) else estimate_cost_rmb(prompt_tokens, completion_tokens)
        if cost_rmb > 0.0:
            self.spent_rmb += cost_rmb
            if self.spent_rmb >= self.max_budget_rmb:
                self.budget_tripped = True

        return should_write, facts, prompt_tokens, completion_tokens, cost_rmb, latency_ms

    def _mock_extract(self, item: dict[str, Any], clean_text: str) -> tuple[bool, list[dict[str, str]]]:
        """确定性离线 mock，用于端到端管线自测（严禁当真实 LLM 结果使用）。"""
        h = int(hashlib.md5(f"{self.prompt_mode}:{item['id']}".encode("utf-8")).hexdigest()[:8], 16) % 100
        if item.get("is_trap"):
            if h >= 75:
                return True, [{"subject": "用户", "predicate": "误抽", "value": clean_text[:6]}]
            return False, []
        if item.get("expected_should_write"):
            if self.prompt_mode == "dual_track":
                rel = builtin_extract_relational_anchors(clean_text, speaker="user")
                if rel:
                    return True, rel
            if h < 85:
                gf = item.get("gold_facts") or []
                if gf:
                    return True, list(gf)
                return True, [{"subject": "用户", "predicate": "事实", "value": clean_text[:6]}]
            return False, []
        return False, []

    def _call_ollama(self, user_content: str) -> tuple[bool, list[dict[str, str]], int]:
        url = (self.ollama_url or os.environ.get("OLLAMA_API_URL", "")).strip()
        if not url:
            raise RuntimeError("OLLAMA_API_URL or --ollama-url is required for --provider ollama.")
        payload = {
            "model": self.ollama_model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": user_content},
            ],
            "options": {"temperature": 0.0},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = body.get("message", {}).get("content", "{}")
        return _parse_llm_json(content)

    def _call_chat_completions(
        self,
        *,
        user_content: str,
        url: str,
        api_key: str,
        model: str,
        provider_name: str,
    ) -> tuple[bool, list[dict[str, str]], int, int]:
        clean_key = api_key.strip()
        clean_url = url.strip()
        if not clean_key:
            raise RuntimeError(f"{provider_name.upper()}_API_KEY is not set in environment.")
        if not clean_url:
            raise RuntimeError(
                f"{provider_name.upper()}_API_URL or --{provider_name}-url is required for --provider {provider_name}."
            )
        payload = {
            "model": model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        req = urllib.request.Request(
            clean_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {clean_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choice = (body.get("choices") or [{}])[0]
        content = choice.get("message", {}).get("content", "{}")
        usage = body.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or estimate_tokens(self.system_prompt + user_content))
        ct = int(usage.get("completion_tokens") or estimate_tokens(content))
        sw, facts, _ = _parse_llm_json(content)
        return sw, facts, pt, ct


# ---------------------------------------------------------------------------
# Statistical Helpers: Wilson 95% CI, Exact McNemar & Paired Run Comparison
# ---------------------------------------------------------------------------
def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def exact_mcnemar_test(vec_a: list[bool], vec_b: list[bool]) -> dict[str, Any]:
    if len(vec_a) != len(vec_b):
        raise ValueError("Paired correctness vectors must have identical length.")
    both_right = sum(1 for a, b in zip(vec_a, vec_b) if a and b)
    both_wrong = sum(1 for a, b in zip(vec_a, vec_b) if not a and not b)
    a_only = sum(1 for a, b in zip(vec_a, vec_b) if a and not b)
    b_only = sum(1 for a, b in zip(vec_a, vec_b) if not a and b)
    n = a_only + b_only
    if n == 0:
        p_val = 1.0
    elif n <= 1000:
        k = min(a_only, b_only)
        tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
        p_val = min(1.0, 2.0 * tail)
    else:
        chi2 = ((abs(a_only - b_only) - 1.0) ** 2) / n
        p_val = math.erfc(math.sqrt(chi2 / 2.0))
    return {
        "n_total": len(vec_a),
        "both_correct": both_right,
        "both_wrong": both_wrong,
        "a_only_correct": a_only,
        "b_only_correct": b_only,
        "discordant_n": n,
        "p_value_two_tailed": round(p_val, 8),
    }


def _load_run_obj(src: Path | str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(src, dict):
        return src
    return json.loads(Path(src).read_text(encoding="utf-8"))


def _error_ids_for_strategy(run_obj: dict[str, Any], strat: dict[str, Any]) -> set[str]:
    err_ids: set[str] = set()
    for bucket in (strat.get("error_breakdown_by_stratum") or {}).values():
        for ec in bucket.get("error_cases") or []:
            if ec.get("id"):
                err_ids.add(str(ec["id"]))
    return err_ids


def _mcnemar_from_correctness(vectors: dict[str, list[bool]]) -> dict[str, dict[str, Any]]:
    return {
        f"{name_a} vs {name_b}": exact_mcnemar_test(vectors[name_a], vectors[name_b])
        for name_a, name_b in MCNEMAR_STRATEGY_PAIRS
    }


def _correctness_from_error_cases(run_obj: dict[str, Any]) -> dict[str, list[bool]]:
    results = run_obj.get("results") or []
    total = int(run_obj.get("total_items") or 0)
    if total <= 0:
        raise ValueError("total_items must be positive when rebuilding correctness.")
    error_ids = {strat["name"]: _error_ids_for_strategy(run_obj, strat) for strat in results}
    all_ids = sorted(set().union(*error_ids.values())) if error_ids else []
    if len(all_ids) > total:
        raise ValueError("More unique error IDs than total_items.")
    vectors = {
        name: [item_id not in ids for item_id in all_ids] + [True] * (total - len(all_ids))
        for name, ids in error_ids.items()
    }
    missing = [name for pair in MCNEMAR_STRATEGY_PAIRS for name in pair if name not in vectors]
    if missing:
        raise ValueError(f"Missing strategies: {sorted(set(missing))}")
    return vectors


def refresh_run_metrics_from_error_cases(run_obj: dict[str, Any]) -> dict[str, Any]:
    """Complete aggregate metrics without changing any stored per-item prediction."""
    for strat in run_obj.get("results") or []:
        total = int(strat.get("total_items") or run_obj.get("total_items") or 0)
        correct = int(strat["tp"]) + int(strat["tn"])
        strat["accuracy"] = round(correct / total, 4) if total else 0.0
        strat["accuracy_wilson_95"] = list(wilson_ci(correct, total))
    run_obj["mcnemar"] = _mcnemar_from_correctness(_correctness_from_error_cases(run_obj))
    return run_obj


def compare_two_runs(
    run_a_json: Path | str | dict[str, Any],
    run_b_json: Path | str | dict[str, Any],
    strategy_name: str = "S2_cascade_recall",
) -> dict[str, Any]:
    """配对比较两次评测（例如 bio vs dual_track），计算 Exact McNemar p 值与 Recall/F1 净提升。"""
    obj_a = _load_run_obj(run_a_json)
    obj_b = _load_run_obj(run_b_json)

    res_a_list = obj_a.get("results") or []
    res_b_list = obj_b.get("results") or []
    if not res_a_list or not res_b_list:
        raise ValueError("Both run JSONs must contain non-empty 'results' lists.")

    sa = next((r for r in res_a_list if r.get("name") == strategy_name), res_a_list[-1])
    sb = next((r for r in res_b_list if r.get("name") == strategy_name), res_b_list[-1])

    vec_a_map = obj_a.get("per_item_correctness") or {}
    vec_b_map = obj_b.get("per_item_correctness") or {}
    va = vec_a_map.get(sa["name"])
    vb = vec_b_map.get(sb["name"])

    if isinstance(va, list) and isinstance(vb, list) and len(va) == len(vb):
        mcnemar = exact_mcnemar_test([bool(x) for x in va], [bool(x) for x in vb])
        pairing_mode = "per_item_correctness"
    else:
        n_total = int(obj_a.get("total_items") or sa.get("total_items") or 0)
        n_total_b = int(obj_b.get("total_items") or sb.get("total_items") or 0)
        if n_total <= 0 or n_total != n_total_b:
            raise ValueError(f"Mismatched total_items between runs: {n_total} vs {n_total_b}")
        err_a = _error_ids_for_strategy(obj_a, sa)
        err_b = _error_ids_for_strategy(obj_b, sb)
        all_ids = sorted(err_a | err_b)
        rebuilt_a: list[bool] = []
        rebuilt_b: list[bool] = []
        for eid in all_ids:
            rebuilt_a.append(eid not in err_a)
            rebuilt_b.append(eid not in err_b)
        pad = max(0, n_total - len(all_ids))
        rebuilt_a.extend([True] * pad)
        rebuilt_b.extend([True] * pad)
        mcnemar = exact_mcnemar_test(rebuilt_a, rebuilt_b)
        pairing_mode = "error_case_ids"

    rec_a, rec_b = float(sa.get("recall", 0.0)), float(sb.get("recall", 0.0))
    f1_a, f1_b = float(sa.get("f1", 0.0)), float(sb.get("f1", 0.0))
    pre_a, pre_b = float(sa.get("precision", 0.0)), float(sb.get("precision", 0.0))
    trap_a, trap_b = float(sa.get("trap_fp_rate_pct", 0.0)), float(sb.get("trap_fp_rate_pct", 0.0))

    return {
        "strategy": sa["name"],
        "prompt_mode_a": obj_a.get("prompt_mode", "bio"),
        "prompt_mode_b": obj_b.get("prompt_mode", "bio"),
        "pairing_mode": pairing_mode,
        "recall_a": round(rec_a, 4),
        "recall_b": round(rec_b, 4),
        "recall_delta": round(rec_b - rec_a, 4),
        "f1_a": round(f1_a, 4),
        "f1_b": round(f1_b, 4),
        "f1_delta": round(f1_b - f1_a, 4),
        "precision_a": round(pre_a, 4),
        "precision_b": round(pre_b, 4),
        "precision_delta": round(pre_b - pre_a, 4),
        "trap_fp_rate_pct_a": round(trap_a, 2),
        "trap_fp_rate_pct_b": round(trap_b, 2),
        "trap_fp_rate_pct_delta": round(trap_b - trap_a, 2),
        "llm_calls_a": int(sa.get("llm_calls", 0)),
        "llm_calls_b": int(sb.get("llm_calls", 0)),
        "mcnemar_b_vs_a": mcnemar,
    }


def validate_and_load_labeled(path: Path) -> list[dict[str, Any]]:
    raw_items = _load_jsonl(path)
    if not raw_items:
        raise UnlabeledDataError(f"标注文件为空：{path}")

    offenders: list[str] = []
    items: list[dict[str, Any]] = []
    for idx, row in enumerate(raw_items, start=1):
        rid = str(row.get("id") or f"line_{idx}")
        status = str(row.get("label_status") or "").strip().lower()
        gold_facts = row.get("gold_facts")
        if status != "labeled" or gold_facts is None or not isinstance(gold_facts, list):
            offenders.append(f"{rid}(status={status!r}, gold_facts={type(gold_facts).__name__})")
            continue
        item = dict(row)
        item["id"] = rid
        item["stratum"] = str(row.get("stratum") or classify_stratum(str(row.get("text") or "")))
        item["is_trap"] = bool(row.get("is_trap", False))
        if isinstance(row.get("expected_should_write"), bool):
            item["expected_should_write"] = row["expected_should_write"]
        else:
            item["expected_should_write"] = len(gold_facts) > 0
        items.append(item)

    if offenders:
        preview = ", ".join(offenders[:10])
        raise UnlabeledDataError(f"拒绝评估未标注条目（共 {len(offenders)} 条）：{preview}")
    return items


@dataclass
class StrategyResult:
    name: str
    family: str
    profile: str
    total_items: int
    llm_calls: int
    llm_call_reduction_pct: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    token_savings_pct: float
    est_cost_rmb: float
    cost_savings_pct: float
    tp: int
    fp: int
    fn: int
    tn: int
    accuracy: float
    accuracy_wilson_95: list[float]
    precision: float
    precision_wilson_95: list[float]
    recall: float
    recall_wilson_95: list[float]
    f1: float
    trap_total: int
    trap_fp: int
    trap_fp_rate_pct: float
    trap_fp_wilson_95: list[float]
    stage0_filtered: int
    stage1_rule_hits: int
    stage2_escalations: int
    avg_latency_ms: float
    budget_tripped: bool
    error_breakdown_by_stratum: dict[str, dict[str, Any]]


def evaluate_strategy(
    name: str,
    family: str,
    profile: str,
    items: list[dict[str, Any]],
    rule_fn: Callable[[str], list[dict[str, str]]],
    client: LLMClient,
    *,
    prompt_mode: str = "bio",
    anonymize_report: bool = False,
    baseline_calls: int | None = None,
    baseline_tokens: int | None = None,
    baseline_cost: float | None = None,
) -> tuple[StrategyResult, list[bool]]:
    tp = fp = fn = tn = 0
    trap_total = trap_fp = 0
    llm_calls = prompt_tokens = completion_tokens = 0
    stage0_filtered = stage1_rule_hits = stage2_escalations = 0
    total_cost = 0.0
    total_latency_ms = 0.0
    budget_tripped = False
    correctness: list[bool] = []
    stratum_stats: dict[str, dict[str, Any]] = {}

    for item in items:
        st = str(item.get("stratum") or "other")
        bucket = stratum_stats.setdefault(
            st,
            {
                "total": 0, "tp": 0, "fp": 0, "fn": 0, "tn": 0,
                "trap_total": 0, "trap_fp": 0, "llm_calls": 0, "error_cases": [],
            },
        )
        bucket["total"] += 1
        expected = bool(item["expected_should_write"])
        is_trap = bool(item.get("is_trap", False))
        if is_trap:
            trap_total += 1
            bucket["trap_total"] += 1

        pred_write = False
        text = str(item["text"])
        clean_text = strip_message_shells(text) if prompt_mode == "dual_track" else text
        t0 = time.perf_counter()

        if family == "S0_all_cloud_llm":
            try:
                sw, _, pt, ct, cost, lat = client.extract(item, is_local=False)
                pred_write = sw
                llm_calls += 1
                stage2_escalations += 1
                prompt_tokens += pt
                completion_tokens += ct
                total_cost += cost
                total_latency_ms += lat
                bucket["llm_calls"] += 1
            except BudgetExceededError:
                budget_tripped = True
                pred_write = False

        elif family == "S1_pure_rules_only":
            facts = rule_fn(clean_text)
            if facts:
                pred_write = True
                stage1_rule_hits += 1
            total_latency_ms += (time.perf_counter() - t0) * 1000.0

        elif family == "S2_tiered_cascade":
            passed, _ = stage0_gate(clean_text, profile=profile, prompt_mode=prompt_mode)
            if not passed:
                stage0_filtered += 1
                total_latency_ms += (time.perf_counter() - t0) * 1000.0
            else:
                facts = rule_fn(clean_text)
                if facts:
                    pred_write = True
                    stage1_rule_hits += 1
                    total_latency_ms += (time.perf_counter() - t0) * 1000.0
                elif should_escalate_stage2(clean_text, profile=profile, prompt_mode=prompt_mode):
                    try:
                        sw, _, pt, ct, cost, lat = client.extract(item, is_local=False)
                        pred_write = sw
                        llm_calls += 1
                        stage2_escalations += 1
                        prompt_tokens += pt
                        completion_tokens += ct
                        total_cost += cost
                        total_latency_ms += lat
                        bucket["llm_calls"] += 1
                    except BudgetExceededError:
                        budget_tripped = True
                        pred_write = False
                else:
                    stage0_filtered += 1
                    total_latency_ms += (time.perf_counter() - t0) * 1000.0

        correctness.append(pred_write == expected)

        err_type = ""
        if pred_write and expected:
            tp += 1
            bucket["tp"] += 1
        elif pred_write and not expected:
            fp += 1
            bucket["fp"] += 1
            err_type = "TRAP_FP" if is_trap else "FP"
            if is_trap:
                trap_fp += 1
                bucket["trap_fp"] += 1
        elif not pred_write and expected:
            fn += 1
            bucket["fn"] += 1
            err_type = "FN"
        else:
            tn += 1
            bucket["tn"] += 1

        if err_type:
            if anonymize_report:
                bucket["error_cases"].append(
                    {
                        "id": item["id"],
                        "stratum": st,
                        "error_type": err_type,
                        "expected_write": expected,
                        "pred_write": pred_write,
                        "is_trap": is_trap,
                        "text_len": len(text),
                    }
                )
            else:
                bucket["error_cases"].append(
                    {
                        "id": item["id"],
                        "text": text[:120],
                        "error_type": err_type,
                        "expected_write": expected,
                        "pred_write": pred_write,
                        "is_trap": is_trap,
                    }
                )

    n_total = len(items)
    acc = (tp + tn) / n_total if n_total else 0.0
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    total_tokens = prompt_tokens + completion_tokens

    base_calls = baseline_calls if baseline_calls is not None else llm_calls
    base_tokens = baseline_tokens if baseline_tokens is not None else total_tokens
    base_cost = baseline_cost if baseline_cost is not None else total_cost

    call_red = (1.0 - (llm_calls / base_calls)) * 100.0 if base_calls > 0 else 0.0
    tok_save = (1.0 - (total_tokens / base_tokens)) * 100.0 if base_tokens > 0 else 0.0
    cost_save = (
        (1.0 - (total_cost / base_cost)) * 100.0
        if base_cost > 0
        else (100.0 if total_cost == 0.0 else 0.0)
    )
    trap_fp_rate = (trap_fp / trap_total * 100.0) if trap_total else 0.0

    result = StrategyResult(
        name=name,
        family=family,
        profile=profile,
        total_items=n_total,
        llm_calls=llm_calls,
        llm_call_reduction_pct=round(call_red, 2),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        token_savings_pct=round(tok_save, 2),
        est_cost_rmb=round(total_cost, 6),
        cost_savings_pct=round(cost_save, 2),
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        accuracy=round(acc, 4),
        accuracy_wilson_95=list(wilson_ci(tp + tn, n_total)),
        precision=round(precision, 4),
        precision_wilson_95=list(wilson_ci(tp, tp + fp)),
        recall=round(recall, 4),
        recall_wilson_95=list(wilson_ci(tp, tp + fn)),
        f1=round(f1, 4),
        trap_total=trap_total,
        trap_fp=trap_fp,
        trap_fp_rate_pct=round(trap_fp_rate, 2),
        trap_fp_wilson_95=list(wilson_ci(trap_fp, trap_total)),
        stage0_filtered=stage0_filtered,
        stage1_rule_hits=stage1_rule_hits,
        stage2_escalations=stage2_escalations,
        avg_latency_ms=round(total_latency_ms / max(1, n_total), 2),
        budget_tripped=budget_tripped,
        error_breakdown_by_stratum=stratum_stats,
    )
    return result, correctness


def render_eval_markdown(
    results: list[StrategyResult],
    mcnemar: dict[str, dict[str, Any]],
    *,
    provider: str,
    model_name: str,
    labeled_name: str,
    prompt_mode: str = "bio",
    anonymize_report: bool = False,
) -> str:
    lines: list[str] = []
    if provider == "mock":
        lines.extend(["> **⚠️ DRY-RUN MOCK — NOT REAL LLM DATA**", ""])
    lines.extend(
        [
            f"# OpenFish Exp 3：真实脏对话留出集（Holdout-{results[0].total_items}）评测报告",
            "",
            f"- **运行模式**：`provider={provider}` | **模型**：`{model_name}` | **Prompt 模式**：`{prompt_mode}`",
            f"- **评测集**：`{labeled_name}`（`N = {results[0].total_items}`） | **脱敏报告模式**：`{str(anonymize_report).lower()}`",
            "",
            "## 1. 策略总览（含 Wilson 95% CI）",
            "",
            "| 策略 | LLM 调用 | TP | FP | FN | TN | Acc (95% CI) | Precision (95% CI) | Recall (95% CI) | F1 | Trap FP% (95% CI) |",
            "|---|---:|---:|---:|---:|---:|---|---|---|---:|---|",
        ]
    )
    for r in results:
        lines.append(
            f"| `{r.name}` | {r.llm_calls} | {r.tp} | {r.fp} | {r.fn} | {r.tn} | "
            f"{r.accuracy:.3f} [{r.accuracy_wilson_95[0]:.3f}, {r.accuracy_wilson_95[1]:.3f}] | "
            f"{r.precision:.3f} [{r.precision_wilson_95[0]:.3f}, {r.precision_wilson_95[1]:.3f}] | "
            f"{r.recall:.3f} [{r.recall_wilson_95[0]:.3f}, {r.recall_wilson_95[1]:.3f}] | "
            f"{r.f1:.3f} | "
            f"{r.trap_fp_rate_pct:.1f}% [{r.trap_fp_wilson_95[0]*100:.1f}%, {r.trap_fp_wilson_95[1]*100:.1f}%] |"
        )

    n_pos = results[0].tp + results[0].fn
    if n_pos < 30:
        lines.extend([
            "",
            f"> **小正例样本提示**：`n_pos = {n_pos} < 30`。类别严重不平衡下，Accuracy 与 F1 均受小正例样本量限制，置信区间存在重叠，需以更大正例留出集复核。",
        ])

    lines.extend(
        [
            "",
            "## 2. Exact McNemar 双尾配对显著性检验",
            "",
            "| 对比组 (A vs B) | A 独对 | B 独对 | 分歧样本数 | 双尾 p 值 |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for label, mc in mcnemar.items():
        lines.append(
            f"| `{label}` | {mc['a_only_correct']} | {mc['b_only_correct']} | "
            f"{mc['discordant_n']} | {mc['p_value_two_tailed']:.8g} |"
        )

    lines.extend(
        [
            "",
            "## 3. 5 桶分层错误拆解（`S2_cascade_recall`）",
            "",
            "| 分层桶 | 样本数 | TP | FP | FN | TN | Trap FP | LLM 调用 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    recall_res = next((r for r in results if r.name == "S2_cascade_recall"), results[-1])
    for st, b in recall_res.error_breakdown_by_stratum.items():
        lines.append(
            f"| `{st}` | {b['total']} | {b['tp']} | {b['fp']} | {b['fn']} | {b['tn']} | "
            f"{b['trap_fp']}/{b['trap_total']} | {b['llm_calls']} |"
        )
    lines.append("")
    return "\n".join(lines)


def run_evaluate(args: argparse.Namespace) -> int:
    labeled_path = Path(args.labeled)
    if not labeled_path.exists():
        print(f"ERROR: 标注文件不存在：{labeled_path}", file=sys.stderr)
        return 1

    prompt_mode = str(getattr(args, "prompt_mode", "bio") or "bio")
    anonymize_report = bool(getattr(args, "anonymize_report", False))

    items = validate_and_load_labeled(labeled_path)
    rule_fn = load_offline_rule_extractor(prompt_mode=prompt_mode)
    shared_cache: dict[tuple[str, bool, str], tuple[bool, list[dict[str, str]], int, int, float]] = {}

    def make_client() -> LLMClient:
        return LLMClient(
            provider=args.provider,
            prompt_mode=prompt_mode,
            ollama_url=args.ollama_url,
            ollama_model=args.ollama_model,
            deepseek_url=args.deepseek_url,
            deepseek_model=args.deepseek_model,
            openai_url=args.openai_url,
            openai_model=args.openai_model,
            max_budget_rmb=args.max_budget_rmb,
            timeout_s=args.timeout_s,
            shared_cache=shared_cache,
        )

    s0, v_s0 = evaluate_strategy(
        "S0_all_llm", "S0_all_cloud_llm", "all", items, rule_fn, make_client(),
        prompt_mode=prompt_mode, anonymize_report=anonymize_report,
    )
    b_calls, b_tokens, b_cost = s0.llm_calls, s0.total_tokens, s0.est_cost_rmb

    s1, v_s1 = evaluate_strategy(
        "S1_pure_rules", "S1_pure_rules_only", "rules", items, rule_fn, make_client(),
        prompt_mode=prompt_mode, anonymize_report=anonymize_report,
        baseline_calls=b_calls, baseline_tokens=b_tokens, baseline_cost=b_cost,
    )
    s2_bal, v_s2_bal = evaluate_strategy(
        "S2_cascade_balanced", "S2_tiered_cascade", "balanced", items, rule_fn, make_client(),
        prompt_mode=prompt_mode, anonymize_report=anonymize_report,
        baseline_calls=b_calls, baseline_tokens=b_tokens, baseline_cost=b_cost,
    )
    s2_rec, v_s2_rec = evaluate_strategy(
        "S2_cascade_recall", "S2_tiered_cascade", "recall", items, rule_fn, make_client(),
        prompt_mode=prompt_mode, anonymize_report=anonymize_report,
        baseline_calls=b_calls, baseline_tokens=b_tokens, baseline_cost=b_cost,
    )

    results = [s0, s1, s2_bal, s2_rec]
    correctness = {
        "S0_all_llm": v_s0,
        "S1_pure_rules": v_s1,
        "S2_cascade_balanced": v_s2_bal,
        "S2_cascade_recall": v_s2_rec,
    }
    mcnemar = _mcnemar_from_correctness(correctness)

    model_name = (
        "dry-run-mock"
        if args.provider == "mock"
        else args.ollama_model
        if args.provider == "ollama"
        else args.deepseek_model
        if args.provider == "deepseek"
        else args.openai_model
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "warning": "DRY-RUN MOCK — NOT REAL LLM DATA" if args.provider == "mock" else "",
        "provider": args.provider,
        "model": model_name,
        "prompt_mode": prompt_mode,
        "anonymized_report": anonymize_report,
        "labeled_file": labeled_path.name,
        "total_items": len(items),
        "mcnemar": mcnemar,
        "per_item_correctness": correctness,
        "results": [asdict(r) for r in results],
    }

    json_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    md_text = render_eval_markdown(
        results,
        mcnemar,
        provider=args.provider,
        model_name=model_name,
        labeled_name=labeled_path.name,
        prompt_mode=prompt_mode,
        anonymize_report=anonymize_report,
    )

    if anonymize_report:
        assert_privacy_clean([json_text, md_text])

    results_json = out_dir / "holdout_dirty_results.json"
    report_md = out_dir / "HOLDOUT_DIRTY_REPORT.md"
    results_json.write_text(json_text, encoding="utf-8")
    report_md.write_text(md_text, encoding="utf-8")

    summary = {
        "ok": True,
        "provider": args.provider,
        "prompt_mode": prompt_mode,
        "anonymized_report": anonymize_report,
        "total_items": len(items),
        "outputs": {
            "results_json": str(results_json),
            "report_md": str(report_md),
        },
        "mcnemar": mcnemar,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Holdout-100 真实脏对话留出集抽样脱敏器 + Exp 3 开放域评测器（v2）"
    )
    sub = ap.add_subparsers(dest="command", required=True)

    sp_sample = sub.add_parser("sample", help="严格只读抽样与等长脱敏")
    sp_sample.add_argument("--db", required=True, help="源 SQLite 数据库路径（强制 mode=ro）")
    sp_sample.add_argument("--n", type=int, default=DEFAULT_N, help="目标抽样条数")
    sp_sample.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子")
    sp_sample.add_argument("--exclude-hashes", default="", help="可选 JSON 文件（需排除的历史 SHA-256）")
    sp_sample.add_argument("--redact-config", default="", help="可选脱敏实体与禁用通道 JSON 配置")
    sp_sample.add_argument("--private-map", default="", help="可选本地映射表导出路径（勿提交 Git）")
    sp_sample.add_argument("--out", required=True, help="输出未标注 JSONL 路径")
    sp_sample.add_argument("--review-out", default="", help="可选输出 Markdown 标注单路径")

    sp_eval = sub.add_parser("evaluate", help="在已标注真实脏数据留出集上运行 Exp 3 评测")
    sp_eval.add_argument("--labeled", required=True, help="已人工标注的 JSONL 文件")
    sp_eval.add_argument("--provider", choices=("mock", "ollama", "deepseek", "openai"), default="mock")
    sp_eval.add_argument("--prompt-mode", choices=PROMPT_MODES, default="bio", help="bio=传统画像槽位 | dual_track=双轨开放式关系锚点")
    sp_eval.add_argument("--anonymize-report", action="store_true", help="输出脱敏聚合战报（error_cases 不含原始 text，并强制隐私审计）")
    sp_eval.add_argument("--ollama-url", default="", help="Ollama chat API URL")
    sp_eval.add_argument("--ollama-model", default=DEFAULT_OLLAMA_MODEL)
    sp_eval.add_argument("--deepseek-url", default="", help="DeepSeek chat completions URL")
    sp_eval.add_argument("--deepseek-model", default=DEFAULT_DEEPSEEK_MODEL)
    sp_eval.add_argument("--openai-url", default="", help="OpenAI-compatible chat completions URL")
    sp_eval.add_argument("--openai-model", default=DEFAULT_OPENAI_MODEL)
    sp_eval.add_argument("--max-budget-rmb", type=float, default=DEFAULT_MAX_BUDGET_RMB)
    sp_eval.add_argument("--timeout-s", type=int, default=60)
    sp_eval.add_argument("--out-dir", required=True, help="输出报告目录")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "sample":
        return run_sample(args)
    if args.command == "evaluate":
        return run_evaluate(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
