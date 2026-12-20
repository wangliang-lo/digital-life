#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Positive-enriched Holdout-200 sampler, public-safe EqualLength sanitizer, and dataset merger.

Zero third-party dependencies (100% Python standard library).
Subcommands:
  sample   -- Read-only (?mode=ro) SQLite sampler for 4 enriched strata (excludes prior trace_id/hash)
  sanitize -- Shell-stripping + equal-length Chinese pseudonymizer + hex ID scrub + Fail-Closed gate
  merge    -- Strict conflict-checking merger across multiple Holdout JSONL batches
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sqlite3
import sys
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_SEED = 20261220

# ---------------------------------------------------------------------------
# Cue dictionaries (generic, zero hardcoded real names or sample texts)
# ---------------------------------------------------------------------------
RELATIONAL_ANCHOR_CUES: Tuple[str, ...] = (
    "暗号", "口令", "密码", "约定", "拉钩", "记住", "别忘",
    "叫我", "外号", "称呼", "专属", "纪念", "那天", "一起去",
)
BIO_STATE_CHANGE_CUES: Tuple[str, ...] = (
    "戒了", "改喝", "换成", "搬家", "跳槽", "出差", "过敏",
    "忌口", "作息", "熬夜", "早起", "最近每天", "不喜欢了", "开始学",
)
SOCIAL_TIE_AND_PREF_CUES: Tuple[str, ...] = (
    "我妈", "我爸", "我朋友", "同事", "室友", "猫", "狗",
    "老家", "专业", "工作", "最爱", "最讨厌",
)
HARD_NEGATIVE_MARKERS: Tuple[str, ...] = (
    "？", "?", "转发", "引用", "开玩笑", "逗你", "哈哈",
    "如果", "假如", "要是", "假设", "举例", "台词", "歌词",
    "「", "『", ">>", "转发消息", "[转发]", "[引用]",
)

PROBE_SYSTEM_MARKERS: Tuple[str, ...] = (
    "EVAL-PROBE", "SOLVER", "PROACTIVE", "[SKIP]",
    "[probe]", "[sys]", "[system]", "heartbeat", "[cron]",
)
FORBIDDEN_CHANNEL_KEYWORDS: Tuple[str, ...] = (
    "group", "room", "public", "broadcast", "channel_all", "群聊", "群",
)

# Wrapper shells stripped before extraction / public export
_WRAPPER_SHELL_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\[微信(?:私聊|群聊|消息)[^\]]*\]"),
    re.compile(r"\[系统(?:提示|时间|消息|上下文)[^\]]*\]"),
    re.compile(r"\[当前(?:状态|时间|场景)[^\]]*\]"),
    re.compile(r"(?:\[梗百科[^\]]*\]|【梗百科[^】]*】)"),
    re.compile(r"\[(?:STICKER|IMAGE|AUDIO|VIDEO|FILE|表情|图片|语音|视频|文件)(?:[^\]]*)\]", re.IGNORECASE),
    re.compile(r"\s*\{[^{}]*(?:\"media\"|\"sticker\"|\"msg_type\"|\"attachments\")[^{}]*\}\s*$", re.IGNORECASE),
)

# Equal-length Chinese pseudonym pools
_CN_POOL_BY_LEN: Dict[int, List[str]] = {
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
_CN_FALLBACK_CHARS = "林周陈苏白顾沈许陆江明远清河山川夏风松竹茶云"
_CJK_ONLY_RE = re.compile(r"^[\u4e00-\u9fff]+$")

# Redaction regexes
_URL_PREFIX = "ht" + "tps?://"
_PRIV_MOD_TOKEN = "we" + "chat_bridge"
_API_KEY_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{20,})\b")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\s\"'<>|]+)", re.IGNORECASE)
_UNIX_HOME_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+(?:/[^\s\"'<>]*)?")
_URL_RE = re.compile(rf"(?:{_URL_PREFIX}|www\.)[^\s\"'<>）)]+", re.IGNORECASE)
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_CN_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_WXID_RE = re.compile(r"\bwxid_[A-Za-z0-9_\-]{4,}\b", re.IGNORECASE)
_WECHAT_ID_FIELD_RE = re.compile(r"(微信号\s*[:：]?\s*)([A-Za-z][A-Za-z0-9_\-]{4,})")
_PRIVATE_MOD_RE = re.compile(rf"\b{_PRIV_MOD_TOKEN}\b", re.IGNORECASE)

# Platform member & media hex hash redaction regexes (v2)
_MEMBER_ID_HEX_RE = re.compile(r"[（(]?\s*成员ID\s*[:：]\s*[0-9a-fA-F]{12,}\s*[）)]?")
_MEMBER_ID_RAW_CHECK_RE = re.compile(r"成员ID\s*[:：]\s*[0-9a-fA-F]{12,}")
_PLATFORM_OBJ_HEX_RE = re.compile(r"\b(msg|conv|media|binding):[0-9a-fA-F]{12,}(?:手机号脱敏[0-9a-fA-F]*)*", re.IGNORECASE)
_IDENTITY_HASH_HEX_RE = re.compile(r'("identityHash"\s*:\s*")([0-9a-fA-F]{12,})(")')

# Fail-Closed scan patterns (run AFTER redaction, zero tolerance)
FAIL_CLOSED_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("ipv4", _IPV4_RE),
    ("windows_path", re.compile(r"[A-Za-z]:[/\\]{1,2}[^\s\"'<>|]+")),
    ("unix_home_path", _UNIX_HOME_RE),
    ("cn_phone", _CN_PHONE_RE),
    ("email", _EMAIL_RE),
    ("url", _URL_RE),
    ("api_key", _API_KEY_RE),
    ("wxid", _WXID_RE),
    ("private_module", _PRIVATE_MOD_RE),
    ("member_id_hex", _MEMBER_ID_RAW_CHECK_RE),
    ("platform_obj_hex", _PLATFORM_OBJ_HEX_RE),
    ("identity_hash_hex", _IDENTITY_HASH_HEX_RE),
)

ENRICHED_STRATA_ORDER: Tuple[str, ...] = (
    "relational_anchor_cue",
    "bio_state_change_cue",
    "social_tie_and_pref_cue",
    "hard_negative_control",
)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def make_ro_uri(db_path: Path) -> str:
    resolved = db_path.resolve().as_posix()
    if re.match(r"^[A-Za-z]:/", resolved):
        quoted = urllib.parse.quote(resolved, safe=":/")
        return f"file:///{quoted}?mode=ro"
    quoted = urllib.parse.quote(resolved, safe="/")
    return f"file:{quoted}?mode=ro"


def open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(make_ro_uri(db_path), uri=True)


def strip_wrapper_shells(text: str) -> str:
    out = str(text or "")
    for pat in _WRAPPER_SHELL_PATTERNS:
        out = pat.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        s = raw.strip()
        if not s:
            continue
        obj = json.loads(s)
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{lineno}: expected JSON object")
        rows.append(obj)
    return rows


def write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in rows]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


# ---------------------------------------------------------------------------
# Equal-length Chinese Pseudonymizer
# ---------------------------------------------------------------------------
def _deterministic_cn_pick(key: str, pool: List[str], used: set[str], salt: int) -> str:
    h = hashlib.sha256(f"{salt}:{key}".encode("utf-8")).hexdigest()
    start = int(h[:8], 16) % len(pool)
    for offset in range(len(pool)):
        cand = pool[(start + offset) % len(pool)]
        if cand not in used:
            return cand
    target_len = len(pool[0])
    for step in range(1000):
        idx = int(hashlib.sha256(f"{salt}:{key}:{step}".encode("utf-8")).hexdigest()[:8], 16)
        cand = "".join(_CN_FALLBACK_CHARS[(idx + i * 7) % len(_CN_FALLBACK_CHARS)] for i in range(target_len))
        if cand not in used:
            return cand
    return pool[start]


def expand_long_nickname_aliases(entities: Iterable[str]) -> Tuple[List[str], Dict[str, str]]:
    """Expand >=6-char Chinese nicknames into (alias -> full_entity) prefix hints."""
    cleaned = sorted({str(e).strip() for e in entities if str(e).strip()}, key=len, reverse=True)
    cleaned_set = set(cleaned)
    alias_parent: Dict[str, str] = {}
    for ent in cleaned:
        if len(ent) >= 6 and _CJK_ONLY_RE.match(ent):
            short_prefix = ent[:4]
            if short_prefix not in cleaned_set and short_prefix not in alias_parent:
                alias_parent[short_prefix] = ent
    return cleaned, alias_parent


@dataclass
class EqualLengthPseudonymizer:
    """Deterministic equal-length Chinese pseudonymizer preserving CJK entity boundaries."""

    seed: int = DEFAULT_SEED
    mapping: Dict[str, str] = field(default_factory=dict)
    _used: set[str] = field(default_factory=set)
    replacements_applied: int = 0

    def __post_init__(self) -> None:
        self._used.update(self.mapping.values())

    def register_entity(self, entity: str, explicit_fake: Optional[str] = None) -> str:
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
                idx = int(hashlib.sha256(f"{self.seed}:{ent}".encode("utf-8")).hexdigest()[:8], 16)
                fake = "".join(_CN_FALLBACK_CHARS[(idx + i * 5) % len(_CN_FALLBACK_CHARS)] for i in range(target_len))
            else:
                fake = _deterministic_cn_pick(ent, pool, self._used, self.seed)
        if len(fake) != target_len:
            raise ValueError(f"Pseudonym length mismatch for {ent!r}: {len(fake)} != {target_len}")
        self.mapping[ent] = fake
        self._used.add(fake)
        return fake

    def register_entities(self, entities: Iterable[str], expand_short_aliases: bool = True) -> List[str]:
        cleaned, alias_parent = expand_long_nickname_aliases(entities)
        for ent in cleaned:
            self.register_entity(ent)
        expanded: List[str] = []
        if expand_short_aliases:
            for short_alias, parent_ent in alias_parent.items():
                parent_fake = self.mapping[parent_ent]
                self.register_entity(short_alias, explicit_fake=parent_fake[: len(short_alias)])
                expanded.append(short_alias)
        return expanded

    def _sub_count(self, pattern: re.Pattern[str], repl: Any, text: str) -> str:
        new_text, count = pattern.subn(repl, text)
        self.replacements_applied += count
        return new_text

    def redact(self, text: str) -> str:
        out = str(text or "")
        if not out:
            return out
        # 1. Exact equal-length entity replacement (longest first so full nickname beats short alias)
        for orig in sorted(self.mapping.keys(), key=len, reverse=True):
            if orig in out:
                count = out.count(orig)
                out = out.replace(orig, self.mapping[orig])
                self.replacements_applied += count
        # 2. Platform member / media hex hashes (v2)
        out = self._sub_count(_MEMBER_ID_HEX_RE, "[成员ID脱敏]", out)
        out = self._sub_count(_PLATFORM_OBJ_HEX_RE, r"\1:REDACTED", out)
        out = self._sub_count(_IDENTITY_HASH_HEX_RE, r"\1REDACTED\3", out)
        # 3. Generic sensitive patterns
        out = self._sub_count(_API_KEY_RE, "密钥已脱敏", out)
        out = self._sub_count(_WIN_PATH_RE, "本地路径", out)
        out = self._sub_count(_UNIX_HOME_RE, "本地路径", out)
        out = self._sub_count(_URL_RE, "链接已脱敏", out)
        out = self._sub_count(_IPV4_RE, "网络地址", out)
        out = self._sub_count(_EMAIL_RE, "邮箱地址", out)
        out = self._sub_count(_CN_PHONE_RE, "手机号脱敏", out)
        out = self._sub_count(_WXID_RE, "微信号脱敏", out)
        out = self._sub_count(_WECHAT_ID_FIELD_RE, r"\1已脱敏", out)
        out = self._sub_count(_PRIVATE_MOD_RE, "模块已脱敏", out)
        return out


# ---------------------------------------------------------------------------
# Subcommand 1: sample (positive-enriched, strictly read-only)
# ---------------------------------------------------------------------------
def _pick_col(cols: Sequence[str], candidates: Sequence[str]) -> Optional[str]:
    lower_map = {c.lower(): c for c in cols}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    return None


def _is_probe_or_system(raw_text: str, sender: str, channel: str) -> bool:
    combined_upper = f"{raw_text}\n{sender}\n{channel}".upper()
    for marker in PROBE_SYSTEM_MARKERS:
        if marker.upper() in combined_upper:
            return True
    s_low = sender.strip().lower()
    if s_low in ("system", "sys", "probe", "assistant", "bot"):
        return True
    if raw_text.strip().lower().startswith("system:"):
        return True
    return False


def _is_group_channel(channel: str) -> bool:
    ch_low = channel.strip().lower()
    return any(kw in ch_low for kw in FORBIDDEN_CHANNEL_KEYWORDS)


def _classify_enriched_stratum(clean_text: str) -> Tuple[Optional[str], int]:
    if not clean_text:
        return None, 0

    hit_rel = sum(1 for kw in RELATIONAL_ANCHOR_CUES if kw in clean_text)
    hit_bio = sum(1 for kw in BIO_STATE_CHANGE_CUES if kw in clean_text)
    hit_soc = sum(1 for kw in SOCIAL_TIE_AND_PREF_CUES if kw in clean_text)
    total_hits = hit_rel + hit_bio + hit_soc
    if total_hits == 0:
        return None, 0

    is_hard_neg = any(m in clean_text for m in HARD_NEGATIVE_MARKERS) or len(clean_text) <= 8
    if is_hard_neg:
        return "hard_negative_control", total_hits

    ranked = [
        (hit_rel, "relational_anchor_cue"),
        (hit_bio, "bio_state_change_cue"),
        (hit_soc, "social_tie_and_pref_cue"),
    ]
    ranked.sort(key=lambda x: x[0], reverse=True)
    return ranked[0][1], total_hits


def sample_enriched_holdout(
    db_path: Path,
    out_path: Path,
    exclude_jsonl: Optional[Path] = None,
    count: int = 100,
    seed: int = DEFAULT_SEED,
    start_id: int = 101,
    include_group: bool = False,
) -> Dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {db_path}")

    exclude_trace_ids: set[str] = set()
    exclude_hashes: set[str] = set()
    if exclude_jsonl and exclude_jsonl.exists():
        for row in load_jsonl(exclude_jsonl):
            tid = str(row.get("trace_id") or "").strip()
            if tid:
                exclude_trace_ids.add(tid)
            txt = strip_wrapper_shells(str(row.get("text") or ""))
            if txt:
                exclude_hashes.add(text_sha256(txt))

    before_sha = sha256_file(db_path)
    conn = open_readonly_sqlite(db_path)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "traces" not in tables:
            raise ValueError("Source SQLite database does not contain a 'traces' table")

        cols = [r[1] for r in cur.execute("PRAGMA table_info(traces)").fetchall()]
        col_id = _pick_col(cols, ("trace_id", "id"))
        col_ts = _pick_col(cols, ("ts", "created_at", "timestamp"))
        col_sender = _pick_col(cols, ("sender", "speaker", "role"))
        col_text = _pick_col(cols, ("user_text", "text", "content", "message"))
        col_channel = _pick_col(cols, ("channel", "source", "session_id"))
        col_owner = _pick_col(cols, ("is_owner",))

        if not col_text:
            raise ValueError(f"Could not locate text column in traces table (found: {cols})")

        select_parts = [
            f'"{col_id}" AS _trace_id' if col_id else "rowid AS _trace_id",
            f'"{col_ts}" AS _ts' if col_ts else "'' AS _ts",
            f'"{col_sender}" AS _sender' if col_sender else "'' AS _sender",
            f'"{col_text}" AS _text',
            f'"{col_channel}" AS _channel' if col_channel else "'private' AS _channel",
            f'"{col_owner}" AS _is_owner' if col_owner else "1 AS _is_owner",
        ]
        sql = f"SELECT {', '.join(select_parts)} FROM traces"

        buckets: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {s: [] for s in ENRICHED_STRATA_ORDER}
        seen_hashes: set[str] = set(exclude_hashes)
        seen_trace_ids: set[str] = set(exclude_trace_ids)
        scanned = 0
        skipped_excluded = 0
        skipped_probe = 0
        skipped_group = 0

        for row in cur.execute(sql):
            scanned += 1
            trace_id = str(row["_trace_id"]).strip()
            raw_text = str(row["_text"] or "")
            sender = str(row["_sender"] or "")
            channel = str(row["_channel"] or "private")
            ts_val = str(row["_ts"] or "")
            is_owner = bool(row["_is_owner"]) if row["_is_owner"] is not None else True

            if trace_id in seen_trace_ids:
                skipped_excluded += 1
                continue
            if _is_probe_or_system(raw_text, sender, channel):
                skipped_probe += 1
                continue
            if not include_group and _is_group_channel(channel):
                skipped_group += 1
                continue

            clean_text = strip_wrapper_shells(raw_text)
            if not clean_text:
                continue

            t_hash = text_sha256(clean_text)
            if t_hash in seen_hashes:
                skipped_excluded += 1
                continue

            stratum, score = _classify_enriched_stratum(clean_text)
            if stratum is None:
                continue

            seen_hashes.add(t_hash)
            seen_trace_ids.add(trace_id)
            buckets[stratum].append(
                (
                    score,
                    {
                        "trace_id": trace_id,
                        "ts": ts_val,
                        "channel": channel,
                        "is_owner": is_owner,
                        "stratum": stratum,
                        "sampling_bucket": "positive_enriched",
                        "raw_text": raw_text,
                        "text": clean_text,
                        "label_status": "unlabeled",
                        "is_trap": False,
                        "gold_facts": [],
                        "notes": "",
                    },
                )
            )
    finally:
        conn.close()

    after_sha = sha256_file(db_path)
    if before_sha != after_sha:
        raise RuntimeError("Read-only integrity violation: source SQLite SHA-256 changed during sampling!")

    rng = random.Random(seed)
    for stratum in ENRICHED_STRATA_ORDER:
        pool = buckets[stratum]
        rng.shuffle(pool)
        pool.sort(key=lambda item: item[0], reverse=True)

    base_quota = count // len(ENRICHED_STRATA_ORDER)
    remainder = count % len(ENRICHED_STRATA_ORDER)
    selected: List[Dict[str, Any]] = []
    overflow: List[Tuple[int, Dict[str, Any]]] = []

    for idx, stratum in enumerate(ENRICHED_STRATA_ORDER):
        quota = base_quota + (1 if idx < remainder else 0)
        pool = buckets[stratum]
        for _, rec in pool[:quota]:
            selected.append(rec)
        overflow.extend(pool[quota:])

    if len(selected) < count and overflow:
        rng.shuffle(overflow)
        overflow.sort(key=lambda item: item[0], reverse=True)
        for _, rec in overflow[: count - len(selected)]:
            selected.append(rec)

    selected = selected[:count]
    output_rows: List[Dict[str, Any]] = []
    strata_counts: Counter[str] = Counter()
    for offset, rec in enumerate(selected):
        row = {"id": f"HD-{start_id + offset:03d}"}
        row.update(rec)
        output_rows.append(row)
        strata_counts[rec["stratum"]] += 1

    write_jsonl(out_path, output_rows)
    return {
        "ok": True,
        "out": str(out_path),
        "count": len(output_rows),
        "start_id": start_id,
        "seed": seed,
        "scanned": scanned,
        "skipped_excluded": skipped_excluded,
        "skipped_probe": skipped_probe,
        "skipped_group": skipped_group,
        "strata_counts": {s: strata_counts.get(s, 0) for s in ENRICHED_STRATA_ORDER},
        "source_db_sha256_verified": after_sha,
    }


# ---------------------------------------------------------------------------
# Subcommand 2: sanitize (public-safe export + Fail-Closed privacy gate)
# ---------------------------------------------------------------------------
def scan_privacy_hits(rows: Sequence[Dict[str, Any]], extra_names: Sequence[str]) -> List[str]:
    hits: List[str] = []
    clean_extras = [n.strip() for n in extra_names if n.strip()]
    for row in rows:
        rid = str(row.get("id", "?"))
        serialized = json.dumps(row, ensure_ascii=False)
        for label, pattern in FAIL_CLOSED_PATTERNS:
            if pattern.search(serialized):
                hits.append(f"{rid}:{label}")
        for name in clean_extras:
            if name in serialized:
                hits.append(f"{rid}:extra_name({len(name)}chars)")
    return hits


def sanitize_holdout_jsonl(
    in_path: Path,
    out_path: Path,
    audit_out_path: Path,
    extra_names: Optional[Sequence[str]] = None,
    seed: int = DEFAULT_SEED,
    expand_short_aliases: bool = True,
    post_transform: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    rows = load_jsonl(in_path)
    extras = [n.strip() for n in (extra_names or ()) if n.strip()]

    pseudonymizer = EqualLengthPseudonymizer(seed=seed)
    expanded_aliases = pseudonymizer.register_entities(extras, expand_short_aliases=expand_short_aliases)
    scan_terms = list(extras) + expanded_aliases

    sanitized_rows: List[Dict[str, Any]] = []
    strata_counts: Counter[str] = Counter()
    labeled_rows = 0
    positive_rows = 0
    trap_rows = 0

    for row in rows:
        out_row: Dict[str, Any] = {}
        for k, v in row.items():
            if k in ("raw_text", "db_path", "source_db", "source_db_path"):
                continue
            out_row[k] = v

        raw_user_text = strip_wrapper_shells(str(row.get("text") or ""))
        out_row["text"] = pseudonymizer.redact(raw_user_text)

        raw_facts = row.get("gold_facts")
        if isinstance(raw_facts, list):
            new_facts: List[Dict[str, Any]] = []
            for fact in raw_facts:
                if not isinstance(fact, dict):
                    continue
                nf = dict(fact)
                if "subject" in nf and isinstance(nf["subject"], str):
                    nf["subject"] = pseudonymizer.redact(nf["subject"])
                if "value" in nf and isinstance(nf["value"], str):
                    nf["value"] = pseudonymizer.redact(nf["value"])
                new_facts.append(nf)
            out_row["gold_facts"] = new_facts
        else:
            out_row["gold_facts"] = []

        if "notes" in out_row and isinstance(out_row["notes"], str):
            out_row["notes"] = pseudonymizer.redact(out_row["notes"])

        if post_transform is not None:
            out_row = post_transform(out_row)

        sanitized_rows.append(out_row)
        strata_counts[str(out_row.get("stratum") or "unknown")] += 1
        if str(out_row.get("label_status") or "").lower() == "labeled":
            labeled_rows += 1
        if out_row.get("is_trap") is True:
            trap_rows += 1
        elif out_row["gold_facts"]:
            positive_rows += 1

    hits = scan_privacy_hits(sanitized_rows, scan_terms)
    if hits:
        if out_path.exists():
            out_path.unlink()
        raise ValueError(
            f"Fail-Closed privacy gate aborted export ({len(hits)} hit(s)): {', '.join(hits[:10])}"
        )

    write_jsonl(out_path, sanitized_rows)
    out_sha = sha256_file(out_path)
    audit = {
        "total_rows": len(sanitized_rows),
        "labeled_rows": labeled_rows,
        "positive_rows": positive_rows,
        "trap_rows": trap_rows,
        "strata_counts": dict(strata_counts),
        "replacements_applied": pseudonymizer.replacements_applied,
        "expand_short_aliases": expand_short_aliases,
        "expanded_alias_count": len(expanded_aliases),
        "privacy_hits": 0,
        "sha256_output": out_sha,
    }
    audit_out_path.parent.mkdir(parents=True, exist_ok=True)
    audit_out_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    return audit


# ---------------------------------------------------------------------------
# Subcommand 3: merge (strict conflict checking across batches)
# ---------------------------------------------------------------------------
def merge_holdout_jsonls(inputs: Sequence[Path], out_path: Path) -> Dict[str, Any]:
    merged: List[Dict[str, Any]] = []
    seen_ids: Dict[str, str] = {}
    seen_trace_ids: Dict[str, str] = {}
    bucket_stats: Dict[str, Dict[str, int]] = {}
    positive_total = 0
    trap_total = 0

    for src in inputs:
        for row in load_jsonl(src):
            rid = str(row.get("id") or "").strip()
            tid = str(row.get("trace_id") or "").strip()
            if not rid:
                raise ValueError(f"{src}: record missing non-empty 'id'")
            if rid in seen_ids:
                raise ValueError(f"Duplicate id conflict {rid!r} between {seen_ids[rid]} and {src}")
            if tid and tid in seen_trace_ids:
                raise ValueError(f"Duplicate trace_id conflict {tid!r} between {seen_trace_ids[tid]} and {src}")
            seen_ids[rid] = str(src)
            if tid:
                seen_trace_ids[tid] = str(src)

            rec = dict(row)
            bucket = str(rec.get("sampling_bucket") or "stratified_blind")
            rec["sampling_bucket"] = bucket
            merged.append(rec)

            bstat = bucket_stats.setdefault(bucket, {"total": 0, "positive": 0, "trap": 0})
            bstat["total"] += 1
            facts = rec.get("gold_facts")
            if rec.get("is_trap") is True:
                trap_total += 1
                bstat["trap"] += 1
            elif isinstance(facts, list) and len(facts) > 0:
                positive_total += 1
                bstat["positive"] += 1

    write_jsonl(out_path, merged)
    return {
        "ok": True,
        "out": str(out_path),
        "total_rows": len(merged),
        "positive_rows": positive_total,
        "trap_rows": trap_total,
        "by_sampling_bucket": bucket_stats,
        "sha256_output": sha256_file(out_path),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Positive-enriched Holdout-200 sampler, public-safe sanitizer, and batch merger."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sample = sub.add_parser("sample", help="Sample enriched holdout candidates strictly read-only.")
    p_sample.add_argument("--db", type=Path, required=True, help="Source SQLite DB path (opened with ?mode=ro).")
    p_sample.add_argument("--exclude-jsonl", type=Path, default=None, help="Existing labeled JSONL to exclude.")
    p_sample.add_argument("--out", type=Path, required=True, help="Output unlabeled JSONL path.")
    p_sample.add_argument("--count", type=int, default=100, help="Target sample count (default: 100).")
    p_sample.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic RNG seed.")
    p_sample.add_argument("--start-id", type=int, default=101, help="Starting numeric suffix for HD-XXX IDs.")
    p_sample.add_argument("--include-group", action="store_true", help="Include group chat rows (default: False).")

    p_san = sub.add_parser("sanitize", help="Strip shells, pseudonymize, scrub hex IDs, and Fail-Closed audit JSONL.")
    p_san.add_argument("--in", dest="in_path", type=Path, required=True, help="Input labeled JSONL.")
    p_san.add_argument("--out", type=Path, required=True, help="Output public sanitized JSONL.")
    p_san.add_argument("--audit-out", type=Path, required=True, help="Output SANITIZE_AUDIT.json.")
    p_san.add_argument("--extra-names", type=str, default="", help="Comma-separated sensitive words/names.")
    p_san.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic pseudonym seed.")
    p_san.add_argument(
        "--expand-short-aliases",
        dest="expand_short_aliases",
        action="store_true",
        default=True,
        help="Auto-expand >=6-char Chinese nicknames to 4-char prefix aliases (default: True).",
    )
    p_san.add_argument(
        "--no-expand-short-aliases",
        dest="expand_short_aliases",
        action="store_false",
        help="Disable automatic 4-char prefix alias expansion for long Chinese nicknames.",
    )

    p_merge = sub.add_parser("merge", help="Merge multiple JSONL batches with strict duplicate checks.")
    p_merge.add_argument("--inputs", nargs="+", type=Path, required=True, help="Input JSONL files.")
    p_merge.add_argument("--out", type=Path, required=True, help="Merged output JSONL path.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "sample":
            result = sample_enriched_holdout(
                db_path=args.db,
                out_path=args.out,
                exclude_jsonl=args.exclude_jsonl,
                count=args.count,
                seed=args.seed,
                start_id=args.start_id,
                include_group=args.include_group,
            )
        elif args.command == "sanitize":
            extras = [s.strip() for s in args.extra_names.split(",") if s.strip()]
            result = sanitize_holdout_jsonl(
                in_path=args.in_path,
                out_path=args.out,
                audit_out_path=args.audit_out,
                extra_names=extras,
                seed=args.seed,
                expand_short_aliases=args.expand_short_aliases,
            )
        elif args.command == "merge":
            result = merge_holdout_jsonls(inputs=args.inputs, out_path=args.out)
        else:
            raise ValueError(f"Unknown command: {args.command}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
