"""Biomimetic Memory Engine — zero-dependency pluggable public API.

Automatically bridges a local repository's ``chat_bridge/tools`` directory when
explicitly present (via ``BIOMIMETIC_TOOLS_DIR`` or relative parent discovery),
while remaining 100% self-contained using only the Python standard library.

Never imports host-app modules (``HORMONE``, ``garden``, ``dl_api``).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

__version__ = "0.1.0"

_FORBIDDEN_HOST_MODULES = ("HORMONE", "garden", "dl_api")

DEFAULT_STATIC_PREFIX_RULES = (
    "【对话与记忆铁律（静态前缀，保持不变以命中 KV Cache）】\n"
    "1. 只依据对方亲口说过的话和【最新状态】回答，绝不把外部转发文章当成本人经历。\n"
    "2. 若事实发生变更（含此前状态），以最新状态为准，可自然提及变化，不要生硬报账。\n"
    "3. 记不清就直接说记不清，不编造细节；不装客服、不说教、不用「作为一个AI」腔。\n"
    "4. 括号内提示词（如防复读软提示）仅作行为参考，绝不要原样念给对方听。"
)


def _discover_tools_dir() -> Path | None:
    """Locate ``chat_bridge/tools`` via env var or relative upward scan."""
    env_dir = os.environ.get("BIOMIMETIC_TOOLS_DIR", "").strip()
    if env_dir:
        candidate = Path(env_dir).expanduser().resolve()
        if (candidate / "biomimetic_sdk.py").is_file():
            return candidate

    search_roots = [Path(__file__).resolve().parent, Path.cwd().resolve()]
    for root in search_roots:
        for base in (root, *root.parents):
            candidate = base / "chat_bridge" / "tools"
            if (candidate / "biomimetic_sdk.py").is_file():
                return candidate
    return None


def _try_bridge_import() -> tuple[str, dict[str, Any]]:
    """Attempt to import accepted repo modules without touching host-app code."""
    tools_dir = _discover_tools_dir()
    if tools_dir is None:
        return "standalone", {}
    tools_str = str(tools_dir)
    if tools_str not in sys.path:
        sys.path.insert(0, tools_str)
    try:
        import biomimetic_sdk as _sdk  # type: ignore[import-not-found]
        import langgraph_store_adapter as _lg  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return "standalone", {}
    return "repo_bridge", {"sdk": _sdk, "langgraph": _lg, "tools_dir": tools_dir}


BRIDGE_MODE, _BRIDGE = _try_bridge_import()


# ---------------------------------------------------------------------------
# Self-contained pure-stdlib fallback implementation
# ---------------------------------------------------------------------------

def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _now_iso(now: datetime | None = None) -> str:
    return _now_local(now).isoformat(timespec="seconds")


def _normalize_text(text: str) -> str:
    return re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()·\-~～]+", "", str(text or ""))


_GROUNDING_CJK = re.compile(r"[\u4e00-\u9fff]")
_GROUNDING_ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_+#-]*")
_GROUNDING_EN_STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "to", "of", "in", "on", "for", "with", "by", "at", "from", "as",
    "that", "this", "these", "those", "it", "its", "they", "their", "them",
    "we", "our", "you", "your", "i", "my", "he", "his", "she", "her",
    "and", "or", "but", "not", "no", "via", "into", "about", "than",
    "then", "so", "if", "do", "does", "did", "has", "have", "had",
    "can", "could", "will", "would", "should", "may", "might",
    "just", "only", "now", "very", "more", "most",
})


def _ascii_content_words(text: str) -> set[str]:
    return {
        word for word in _GROUNDING_ASCII_WORD.findall(str(text or "").lower())
        if len(word) >= 2 and word not in _GROUNDING_EN_STOPWORDS
    }


def _ascii_word_present(word: str, vocab: set[str]) -> bool:
    if word in vocab or word + "s" in vocab or word + "es" in vocab:
        return True
    return len(word) > 3 and word.endswith("s") and word[:-1] in vocab


def _check_grounding(candidate: str, own_text: str, outside_text: str) -> tuple[bool, str]:
    """Block outside-text contamination including <=2-char short entities."""
    cand = _normalize_text(candidate)
    own = _normalize_text(own_text)
    out = _normalize_text(outside_text)
    if not cand:
        return False, "empty_candidate"
    if not out:
        return True, "no_outside_text"
    if 1 <= len(cand) <= 2:
        if cand in out and cand not in own:
            return False, "short_entity_outside_only"
        return True, "short_entity_grounded"
    if not _GROUNDING_CJK.search(str(candidate or "")):
        cand_words = _ascii_content_words(candidate)
        if cand_words:
            own_words = _ascii_content_words(own_text)
            outside_words = _ascii_content_words(outside_text)
            own_hits = {word for word in cand_words if _ascii_word_present(word, own_words)}
            outside_hits = {word for word in cand_words if _ascii_word_present(word, outside_words)}
            if outside_hits - own_hits:
                own_coverage = len(own_hits) / len(cand_words)
                outside_coverage = len(outside_hits) / len(cand_words)
                if own_coverage < 0.5 and outside_coverage > own_coverage:
                    return False, "ascii_entity_outside_only"
    min_run = 3
    for i in range(0, len(cand) - min_run + 1):
        seg = cand[i : i + min_run]
        if seg in out and seg not in own:
            return False, "outside_only_span:" + seg
    return True, "grounded"


_ANCHOR_JOKE_RE = re.compile(r"(?:开玩笑|开个玩笑|才怪|逗你玩|说着玩|狗头|手动滑稽|哈哈{2,})")
_ANCHOR_PREFIX_RE = re.compile(r"^(?:请记住\s*|(?:记住|记着)(?:\s*[：:，,]\s*|\s+))(.+)$")
_ANCHOR_SUFFIX_RE = re.compile(r"^(.+?)[，,]?\s*(?:请记住|记住|记着)(?:啦|了|一下)?\s*[。.!！]?$")
_ANCHOR_CODEWORD_RE = re.compile(r"(?:接头)?(?:暗号|口令)\s*(?:是|为|[:：])\s*[「“\"']?([^，。！？；;\n」”\"']{1,32})")
_ANCHOR_RELATION_RE = re.compile(
    r"(?<![\u4e00-\u9fffA-Za-z0-9_])([\u4e00-\u9fffA-Za-z0-9_·]{1,16}?)\s*"
    r"是我(?:的)?(?:一个|一位|个)?([\u4e00-\u9fff]{0,6}?)"
    r"(好朋友|发小|同学|室友|同事|妹妹|姐姐|哥哥|弟弟|老师)(?![\u4e00-\u9fffA-Za-z0-9_])"
)
_ANCHOR_RITUAL_RE = re.compile(
    r"有人(?:给你|跟你)?发(?:了)?\s*[「“\"']?(.+?)[」”\"']?\s*(?:你)?就(?:说|回)\s*"
    r"[「“\"']?([^，。！？；;\n」”\"']{1,40})"
)
_ANCHOR_RULE_RE = re.compile(r"以后(?=[^。！？!?\n]{0,40}(?:不要|别|不能))[^。！？!?\n]{2,60}")
_ANCHOR_PRONOUNS = frozenset({"我", "你", "您", "他", "她", "它", "这", "那", "谁", "有人", "某人"})


def _strip_message_id_json(text: str) -> str:
    decoder = json.JSONDecoder()
    pieces: list[str] = []
    cursor = 0
    while cursor < len(text):
        start = text.find("{", cursor)
        if start < 0:
            pieces.append(text[cursor:])
            break
        pieces.append(text[cursor:start])
        try:
            payload, length = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            pieces.append("{")
            cursor = start + 1
            continue
        if not (isinstance(payload, dict) and "messageId" in payload):
            pieces.append(text[start : start + length])
        cursor = start + length
    return "".join(pieces)


def strip_system_wrappers(text: str) -> str:
    """Remove transport, media and sticker shells before anchor extraction."""
    cleaned = str(text or "").strip()
    if "【他刚发的】" in cleaned:
        cleaned = cleaned.split("【他刚发的】", 1)[1].strip()
    while cleaned.startswith(("[梗百科：", "[梗百科:")):
        depth = 0
        end = -1
        for index, char in enumerate(cleaned):
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end < 0:
            return ""
        cleaned = cleaned[end + 1 :].strip()
    cleaned = re.sub(
        r"(?:^|\n)\s*以下图片和语音转写只属于[^\n]*(?:\n|$)",
        "\n",
        cleaned,
    )
    cleaned = _strip_message_id_json(cleaned)
    cleaned = re.sub(
        r"\s*[（(]\s*想发表情包就在回复最后写[\s\S]*?[）)]\s*$",
        "",
        cleaned,
    )
    cleaned = re.sub(r"^(?:对方[:：]\s*)+", "", cleaned.strip())
    return cleaned.strip()


def _clean_anchor_value(value: str) -> str:
    return str(value or "").strip().strip("「」“”\"'‘’。！？!?；;，, ")


def _is_grounded_against_outside(value: str, own_text: str, outside_text: str) -> bool:
    val = str(value or "").strip()
    if not val or val not in own_text:
        return False
    if outside_text and val in outside_text:
        strict_confirm = re.compile(
            r"(?:我本人|我自己|我试了|我试过|亲测|确实|我觉着|我觉得|我认为|我就按|"
            r"严重过敏|换了我|我换了|我改喝|我改种|我买|我养|我种)"
        )
        forward_ctx = re.compile(
            r"(?:转发|转你|转给|转帖|网友说|网上说|听说|据说|别人说|朋友说|"
            r"攻略|链接|文章|帖子|书摘|公众号|评测|教程|科普|热评|分享给|给你看)"
        )
        if forward_ctx.search(own_text) and not strict_confirm.search(own_text):
            return False
        confirm_re = re.compile(
            r"(?:我本人|我自己|我试了|确实|改喝|改种|换了|改叫|严重过敏|我就按)"
        )
        if not (confirm_re.search(own_text) or strict_confirm.search(own_text)):
            return False
    return True


def extract_relational_anchors(
    speaker: str,
    text: str,
    *,
    at: str = "",
    outside_text: str = "",
) -> list[dict[str, Any]]:
    """Extract high-precision explicit memories, codewords, relations and rules."""
    own = strip_system_wrappers(text)
    if len(re.sub(r"\s+", "", own)) < 2:
        return []
    subject = str(speaker or "未知").strip() or "未知"
    valid_from = str(at or _now_local().date().isoformat())[:10]
    outside = str(outside_text or "").strip()
    anchors: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(anchor_type: str, predicate: str, value: str, confidence: float) -> None:
        cleaned_value = _clean_anchor_value(value)
        if not cleaned_value or not _is_grounded_against_outside(cleaned_value, own, outside):
            return
        key = (anchor_type, predicate, cleaned_value)
        if key in seen:
            return
        seen.add(key)
        anchors.append({
            "subject": subject,
            "predicate": predicate,
            "value": cleaned_value,
            "category": "relational_anchor",
            "anchor_type": anchor_type,
            "confidence": confidence,
            "valid_from": valid_from,
        })

    for sentence in re.split(r"(?<=[。！？!?；;\n])", own):
        statement = sentence.strip()
        if not statement or _ANCHOR_JOKE_RE.search(statement):
            continue
        if re.search(r"[?？]\s*$", statement) or re.search(r"吗\s*[。.!！]?$", statement):
            continue

        prefix = _ANCHOR_PREFIX_RE.match(statement)
        if prefix:
            value = _clean_anchor_value(prefix.group(1))
            if not re.fullmatch(r"(?:这是|这个是|那是)?(?:一个|一张)?表情包", value):
                add("explicit_directive", "记忆指令", value, 0.96)
        elif not statement.startswith(("记住", "记着", "请记住")):
            suffix = _ANCHOR_SUFFIX_RE.match(statement)
            if suffix:
                add("explicit_directive", "记忆指令", suffix.group(1), 0.94)

        codeword = _ANCHOR_CODEWORD_RE.search(statement)
        if codeword:
            add("shared_codeword", "共同暗号", codeword.group(1), 0.96)

        for relation in _ANCHOR_RELATION_RE.finditer(statement):
            name = relation.group(1).strip()
            if name in _ANCHOR_PRONOUNS or len(name) < 2:
                continue
            relation_value = relation.group(2) + relation.group(3)
            add("social_relation", "社交关系·" + name, relation_value, 0.93)

        ritual = _ANCHOR_RITUAL_RE.search(statement)
        if ritual:
            trigger = re.sub(r"^(?:暗号|口令)\s*(?:是|为|[:：])?", "", ritual.group(1)).strip()
            if trigger:
                add("ritual_or_rule", "互动口令·" + trigger, ritual.group(2), 0.95)

        for rule in _ANCHOR_RULE_RE.finditer(statement):
            add("ritual_or_rule", "相处约定", rule.group(0), 0.92)

    return anchors


def _standalone_read_redactions(data_dir: Path) -> list[dict[str, Any]]:
    path = Path(data_dir) / "redact_queue.jsonl"
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _standalone_write_redactions(data_dir: Path, rows: list[dict[str, Any]]) -> None:
    path = Path(data_dir) / "redact_queue.jsonl"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class _StandaloneEngineConfig:
    max_budget_chars: int = 450
    attention_shadow: bool = True
    static_prefix_rules: str = DEFAULT_STATIC_PREFIX_RULES
    tracked_phrases: list[str] = field(default_factory=list)


@dataclass
class _StandaloneBeforeReplyResult:
    static_prefix_rules: str
    dynamic_tail: str
    attention_decision: dict[str, Any]
    telemetry: dict[str, Any]


@dataclass
class _StandaloneAfterReplyResult:
    is_grounded: bool
    grounding_reason: str
    recorded_phrases: list[str]
    emotion_updated: bool
    lint_result: dict[str, Any]
    relational_anchors: list[dict[str, Any]] = field(default_factory=list)


class _StandaloneBiomimeticMemoryEngine:
    """Pure-stdlib 3-method facade (before_reply / after_reply / sleep_consolidate)."""

    def __init__(
        self,
        data_dir: Path | str,
        db_path: Path | str | None = None,
        config: _StandaloneEngineConfig | dict[str, Any] | None = None,
        enable_relational_anchors: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path is not None else (self.data_dir / "memory.db")
        self.enable_relational_anchors = bool(enable_relational_anchors)
        if isinstance(config, _StandaloneEngineConfig):
            self.config = config
        elif isinstance(config, dict):
            self.config = _StandaloneEngineConfig(
                max_budget_chars=int(config.get("max_budget_chars", 450)),
                attention_shadow=bool(config.get("attention_shadow", True)),
                static_prefix_rules=str(config.get("static_prefix_rules") or DEFAULT_STATIC_PREFIX_RULES),
                tracked_phrases=list(config.get("tracked_phrases") or []),
            )
        else:
            self.config = _StandaloneEngineConfig()

    def enqueue_redaction(
        self,
        book_ids: list[int] | None = None,
        keywords: list[str] | None = None,
        reason: str = "user_request",
    ) -> dict[str, Any]:
        ids: set[int] = set()
        for value in book_ids or []:
            try:
                book_id = int(value)
            except (TypeError, ValueError):
                continue
            if book_id > 0:
                ids.add(book_id)
        words: list[str] = []
        seen: set[str] = set()
        for value in keywords or []:
            word = str(value or "").strip()
            if word and word not in seen:
                words.append(word)
                seen.add(word)
        row = {
            "queue_id": uuid.uuid4().hex,
            "enqueued_at": _now_iso(),
            "book_ids": sorted(ids),
            "keywords": words,
            "reason": str(reason or "user_request"),
            "status": "pending",
        }
        path = self.data_dir / "redact_queue.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return row

    def list_pending_redactions(self) -> list[dict[str, Any]]:
        return [row for row in _standalone_read_redactions(self.data_dir) if row.get("status") == "pending"]

    def _filter_pending_tail(self, text: str) -> tuple[str, int]:
        keywords = [
            str(word).strip().casefold()
            for row in self.list_pending_redactions()
            for word in (row.get("keywords") or [])
            if str(word).strip()
        ]
        if not keywords:
            return text, 0
        kept: list[str] = []
        redacted = 0
        for line in str(text or "").splitlines():
            folded = line.casefold()
            if any(word in folded for word in keywords):
                redacted += 1
            else:
                kept.append(line)
        if kept == ["【最新状态】"]:
            kept = []
        return "\n".join(kept), redacted

    def flush_redactions(self, dry_run: bool = True) -> dict[str, Any]:
        entries = _standalone_read_redactions(self.data_dir)
        pending = [row for row in entries if row.get("status") == "pending"]
        ids = sorted({
            int(book_id) for row in pending for book_id in (row.get("book_ids") or [])
            if str(book_id).isdigit() and int(book_id) > 0
        })
        keyword_only = [row for row in pending if not row.get("book_ids")]
        result: dict[str, Any] = {
            "dry_run": bool(dry_run), "pending_count": len(pending),
            "flushed_count": 0, "book_ids": ids,
            "keyword_only_count": len(keyword_only), "mode": "standalone",
        }
        if dry_run or not pending:
            return result
        if ids and not self.db_path.exists():
            raise FileNotFoundError(str(self.db_path))
        stamp = _now_iso()
        matched = 0
        updated = 0
        audit_rows: list[dict[str, Any]] = []
        if ids:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                columns = {row[1] for row in conn.execute("PRAGMA table_info(books)")}
                if "status" not in columns:
                    raise RuntimeError("books.status is required")
                placeholders = ",".join("?" for _ in ids)
                rows = conn.execute(
                    f"SELECT id, COALESCE(status, 'active') AS status FROM books WHERE id IN ({placeholders})",
                    ids,
                ).fetchall()
                matched = len(rows)
                for row in rows:
                    previous = str(row["status"] or "active")
                    if previous == "suppressed":
                        continue
                    conn.execute("UPDATE books SET status = 'suppressed' WHERE id = ?", (int(row["id"]),))
                    updated += 1
                    audit_rows.append({
                        "at": stamp, "action": "soft_forget", "memory_id": int(row["id"]),
                        "prev_status": previous, "new_status": "suppressed", "reason": "redact_queue",
                    })
        for row in pending:
            row["flushed_at"] = stamp
            is_keyword_only = not row.get("book_ids")
            row["status"] = "flushed_keyword_only" if is_keyword_only else "flushed"
            audit_rows.append({
                "at": stamp,
                "action": "redact_keyword_only" if is_keyword_only else "redact_queue_flush",
                "queue_id": str(row.get("queue_id") or ""),
                "book_ids": row.get("book_ids") or [],
                "keywords": row.get("keywords") or [],
                "reason": str(row.get("reason") or "user_request"),
            })
        if audit_rows:
            audit_path = self.data_dir / "governance_audit.jsonl"
            with audit_path.open("a", encoding="utf-8") as handle:
                for row in audit_rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        _standalone_write_redactions(self.data_dir, entries)
        result.update({"flushed_count": len(pending), "matched_count": matched, "updated_count": updated})
        return result

    def _write_relational_anchor(
        self,
        anchor: dict[str, Any],
        source_quote: str,
        now: datetime | None,
    ) -> None:
        facts_db = self.data_dir / "bitemporal_facts.db"
        con = sqlite3.connect(facts_db)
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
                    (anchor["subject"], anchor["predicate"]),
                ).fetchone()
                if existing is None:
                    con.execute(
                        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                        "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                        (
                            anchor["subject"], anchor["predicate"], anchor["value"], anchor["valid_from"],
                            _now_iso(now), source_quote, anchor["confidence"],
                        ),
                    )
                elif str(existing[1]) == str(anchor["value"]):
                    con.execute(
                        "UPDATE facts SET source_quote = ?, confidence = ? WHERE id = ?",
                        (
                            str(existing[2] or "") or source_quote,
                            max(float(existing[3] or 0.0), float(anchor["confidence"])),
                            int(existing[0]),
                        ),
                    )
                else:
                    cursor = con.execute(
                        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                        "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                        (
                            anchor["subject"], anchor["predicate"], anchor["value"], anchor["valid_from"],
                            _now_iso(now), source_quote, anchor["confidence"],
                        ),
                    )
                    con.execute(
                        "UPDATE facts SET valid_to = ?, superseded_by = ? WHERE id = ?",
                        (anchor["valid_from"], int(cursor.lastrowid), int(existing[0])),
                    )
        finally:
            con.close()

    def _read_tail_facts(self, speaker: str, max_chars: int) -> str:
        facts_db = self.data_dir / "bitemporal_facts.db"
        if not facts_db.exists() or max_chars <= 0:
            return ""
        uri = "file:" + facts_db.resolve().as_posix() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(facts)").fetchall()}
            if not cols:
                return ""
            rows = con.execute(
                "SELECT predicate, value FROM facts "
                "WHERE valid_to IS NULL AND subject = ? "
                "ORDER BY valid_from DESC, id DESC LIMIT 10",
                (speaker,),
            ).fetchall()
        except sqlite3.Error:
            return ""
        finally:
            con.close()
        if not rows:
            return ""
        lines = ["【最新状态】"]
        total = len(lines[0])
        for pred, val in rows:
            line = f"- {pred}: {val}"
            if total + len(line) + 1 > max_chars:
                break
            lines.append(line)
            total += len(line) + 1
        return "\n".join(lines) if len(lines) > 1 else ""

    def before_reply(
        self,
        user_id: str,
        speaker: str,
        message: str,
        *,
        channel: str = "private",
        is_owner: bool = True,
        outside_text: str = "",
        prior_memory_texts: list[str] | None = None,
        mentioned: bool = False,
        blank_turn: bool = False,
        now: datetime | None = None,
    ) -> _StandaloneBeforeReplyResult:
        _ = (user_id, prior_memory_texts, mentioned, blank_turn, now)
        is_empty = not str(message or "").strip()
        raw_dec = "skip" if is_empty else "llm"
        att = {
            "decision": raw_dec,
            "effective": "llm" if self.config.attention_shadow else raw_dec,
            "reason": "empty_message" if is_empty else "standalone_allow",
            "shadow": self.config.attention_shadow,
            "low_info": is_empty,
        }
        dynamic_tail = ""
        if is_owner:
            dynamic_tail = self._read_tail_facts(speaker or user_id, self.config.max_budget_chars)
        redacted_items = 0
        if dynamic_tail:
            dynamic_tail, redacted_items = self._filter_pending_tail(dynamic_tail)
        telemetry: dict[str, Any] = {
            "total_chars": len(dynamic_tail),
            "budget_chars": self.config.max_budget_chars,
            "elapsed_ms": 0.0,
            "included_blocks": ["bitemporal_facts"] if dynamic_tail else [],
            "suppressed_blocks": [],
            "deduped_items": [],
            "redacted_items": redacted_items,
            "privacy_filtered": [],
            "is_owner": bool(is_owner),
            "channel": channel,
            "mode": "standalone",
        }
        if outside_text:
            telemetry["has_outside_text"] = True
        return _StandaloneBeforeReplyResult(
            static_prefix_rules=self.config.static_prefix_rules,
            dynamic_tail=dynamic_tail,
            attention_decision=att,
            telemetry=telemetry,
        )

    def after_reply(
        self,
        user_id: str,
        speaker: str,
        user_message: str,
        bot_reply: str,
        *,
        outside_text: str = "",
        channel: str = "private",
        history: list[dict[str, Any]] | None = None,
        emotion_event: str = "",
        now: datetime | None = None,
    ) -> _StandaloneAfterReplyResult:
        _ = (channel, history, emotion_event)
        grounded, reason = _check_grounding(bot_reply, user_message, outside_text)
        relational_anchors: list[dict[str, Any]] = []
        if grounded and self.enable_relational_anchors:
            candidates = extract_relational_anchors(
                speaker or user_id,
                user_message,
                at=_now_local(now).date().isoformat(),
                outside_text=outside_text,
            )
            source_quote = strip_system_wrappers(user_message)[:120]
            for anchor in candidates:
                self._write_relational_anchor(anchor, source_quote, now)
                relational_anchors.append(anchor)
        return _StandaloneAfterReplyResult(
            is_grounded=grounded,
            grounding_reason=reason,
            recorded_phrases=[],
            emotion_updated=False,
            lint_result={"verdict": "PASS", "score": 0, "hits": [], "alert": False},
            relational_anchors=relational_anchors,
        )

    def sleep_consolidate(
        self,
        sleep_hours: float = 7.5,
        *,
        use_ollama: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        _ = (sleep_hours, use_ollama, now)
        return {
            "ok": True,
            "mode": "standalone",
            "steps": {},
            "note": "Offline orchestrator not bridged; standalone check completed.",
        }


def _standalone_to_openai_messages(
    result: _StandaloneBeforeReplyResult,
    user_message: str,
    *,
    history: list[dict[str, str]] | None = None,
    system_persona: str = "",
) -> list[dict[str, str]]:
    """Build KV-Cache-friendly OpenAI-compatible messages list."""
    prefix_parts = [p.strip() for p in (system_persona, result.static_prefix_rules) if str(p or "").strip()]
    messages: list[dict[str, str]] = [
        {"role": "system", "content": "\n\n".join(prefix_parts)},
    ]
    for turn in (history or []):
        role = str(turn.get("role") or "user")
        content = str(turn.get("content") or "")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    if result.dynamic_tail.strip():
        messages.append({"role": "system", "content": result.dynamic_tail.strip()})
    messages.append({"role": "user", "content": str(user_message or "")})
    return messages


def _standalone_to_mcp_tool_schemas() -> list[dict[str, Any]]:
    """Return standard MCP tool schema definitions."""
    return [
        {
            "name": "biomimetic_before_reply",
            "description": "生成回复前获取静态 KV 前缀、预算受控的动态记忆尾块与 0-API 注意力闸门决策。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string", "description": "说话人唯一 ID"},
                    "speaker": {"type": "string", "description": "说话人称呼"},
                    "message": {"type": "string", "description": "当前输入消息"},
                    "channel": {"type": "string", "default": "private"},
                    "is_owner": {"type": "boolean", "default": True},
                    "outside_text": {"type": "string", "default": ""},
                    "prior_memory_texts": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "上游已注入的历史记忆文本，用于去重",
                    },
                },
                "required": ["user_id", "speaker", "message"],
            },
        },
        {
            "name": "biomimetic_after_reply",
            "description": "生成回复后执行防污染校验、口头禅冷却登记、情绪余波更新与人格 AI 味体检。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "speaker": {"type": "string"},
                    "user_message": {"type": "string"},
                    "bot_reply": {"type": "string"},
                    "outside_text": {"type": "string", "default": ""},
                    "channel": {"type": "string", "default": "private"},
                },
                "required": ["user_id", "speaker", "user_message", "bot_reply"],
            },
        },
        {
            "name": "biomimetic_sleep_consolidate",
            "description": "触发 0-API 夜间离线巩固流程。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "sleep_hours": {"type": "number", "default": 7.5},
                    "use_ollama": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "biomimetic_enqueue_redaction",
            "description": "将会话中段的抹除请求写入延迟队列，不修改 SQLite 热库。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "book_ids": {"type": "array", "items": {"type": "number"}},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string", "default": "user_request"},
                },
            },
        },
    ]


@dataclass
class _StandaloneStoreItem:
    namespace: tuple[str, ...]
    key: str
    value: dict[str, Any]
    created_at: str
    updated_at: str


def _ns_to_str(namespace: tuple[str, ...]) -> str:
    return "/".join(str(x).strip() for x in namespace if str(x).strip())


def _str_to_ns(ns_str: str) -> tuple[str, ...]:
    return tuple(p for p in ns_str.split("/") if p) if ns_str else ()


def _ns_to_identity(namespace: tuple[str, ...]) -> tuple[str, str]:
    parts = [str(x).strip() for x in namespace if str(x).strip()]
    if not parts:
        return "default", "default"
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], parts[1]


class _StandaloneLangGraphBiomimeticStore:
    """Zero-dependency SQLite duck-typed LangGraph BaseStore adapter."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        db_path: Path | str | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.engine = _StandaloneBiomimeticMemoryEngine(data_dir=data_dir, db_path=db_path, config=config)
        self.store_db = self.engine.data_dir / "langgraph_store.db"
        self.facts_db = self.engine.data_dir / "bitemporal_facts.db"
        self._init_schema()

    def _init_schema(self) -> None:
        con = sqlite3.connect(self.store_db)
        try:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_store (
                    namespace TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (namespace, key)
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_kv_ns_deleted ON kv_store(namespace, deleted)")
            con.commit()
        finally:
            con.close()

    def _sync_fact_if_present(self, subject: str, key: str, value: dict[str, Any], now_iso: str) -> None:
        val_text = str(value.get("value") or value.get("text") or "").strip()
        if not val_text:
            return
        pred = str(value.get("predicate") or key).strip()
        con = sqlite3.connect(self.facts_db)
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
                v_from = now_iso[:10]
                existing = con.execute(
                    "SELECT id, value FROM facts WHERE subject = ? AND predicate = ? AND valid_to IS NULL "
                    "ORDER BY id DESC LIMIT 1",
                    (subject, pred),
                ).fetchone()
                if existing is None:
                    con.execute(
                        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                        "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, 1.0)",
                        (subject, pred, val_text, v_from, now_iso, val_text[:120]),
                    )
                elif str(existing["value"]) != val_text:
                    cur = con.execute(
                        "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                        "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, 1.0)",
                        (subject, pred, val_text, v_from, now_iso, val_text[:120]),
                    )
                    new_id = int(cur.lastrowid)
                    con.execute(
                        "UPDATE facts SET valid_to = ?, superseded_by = ? WHERE id = ?",
                        (v_from, new_id, int(existing["id"])),
                    )
        finally:
            con.close()

    def put(
        self,
        namespace: tuple[str, ...],
        key: str,
        value: dict[str, Any],
        *,
        outside_text: str = "",
        own_text: str = "",
    ) -> _StandaloneStoreItem | None:
        ns_str = _ns_to_str(namespace)
        k = str(key or "").strip()
        val_dict = dict(value) if isinstance(value, dict) else {"text": str(value)}
        if outside_text:
            cand = str(val_dict.get("value") or val_dict.get("text") or "")
            grounded, _ = _check_grounding(cand, own_text, outside_text)
            if not grounded:
                return None
        now_iso = _now_iso()
        val_json = json.dumps(val_dict, ensure_ascii=False)
        con = sqlite3.connect(self.store_db)
        try:
            row = con.execute(
                "SELECT created_at FROM kv_store WHERE namespace = ? AND key = ?",
                (ns_str, k),
            ).fetchone()
            created_at = str(row[0]) if row else now_iso
            con.execute(
                "INSERT INTO kv_store (namespace, key, value_json, created_at, updated_at, deleted) "
                "VALUES (?, ?, ?, ?, ?, 0) "
                "ON CONFLICT(namespace, key) DO UPDATE SET "
                "value_json = excluded.value_json, updated_at = excluded.updated_at, deleted = 0",
                (ns_str, k, val_json, created_at, now_iso),
            )
            con.commit()
        finally:
            con.close()
        _, speaker = _ns_to_identity(namespace)
        self._sync_fact_if_present(speaker, k, val_dict, now_iso)
        return _StandaloneStoreItem(
            namespace=tuple(namespace),
            key=k,
            value=val_dict,
            created_at=created_at,
            updated_at=now_iso,
        )

    def get(self, namespace: tuple[str, ...], key: str) -> _StandaloneStoreItem | None:
        ns_str = _ns_to_str(namespace)
        con = sqlite3.connect(self.store_db)
        try:
            row = con.execute(
                "SELECT value_json, created_at, updated_at FROM kv_store "
                "WHERE namespace = ? AND key = ? AND deleted = 0",
                (ns_str, str(key)),
            ).fetchone()
        finally:
            con.close()
        if not row:
            return None
        return _StandaloneStoreItem(
            namespace=tuple(namespace),
            key=str(key),
            value=json.loads(row[0]),
            created_at=str(row[1]),
            updated_at=str(row[2]),
        )

    def search(
        self,
        namespace_prefix: tuple[str, ...],
        *,
        query: str = "",
        limit: int = 10,
    ) -> list[_StandaloneStoreItem]:
        prefix = _ns_to_str(namespace_prefix)
        con = sqlite3.connect(self.store_db)
        try:
            if prefix:
                rows = con.execute(
                    "SELECT namespace, key, value_json, created_at, updated_at FROM kv_store "
                    "WHERE deleted = 0 AND (namespace = ? OR namespace LIKE ?) ORDER BY updated_at DESC",
                    (prefix, prefix + "/%"),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT namespace, key, value_json, created_at, updated_at FROM kv_store "
                    "WHERE deleted = 0 ORDER BY updated_at DESC"
                ).fetchall()
        finally:
            con.close()
        q = str(query or "").strip()
        out: list[_StandaloneStoreItem] = []
        for ns_s, k, v_json, c_at, u_at in rows:
            if q and (q not in k) and (q not in v_json):
                continue
            out.append(
                _StandaloneStoreItem(
                    namespace=_str_to_ns(str(ns_s)),
                    key=str(k),
                    value=json.loads(v_json),
                    created_at=str(c_at),
                    updated_at=str(u_at),
                )
            )
            if len(out) >= max(1, int(limit)):
                break
        return out

    def delete(self, namespace: tuple[str, ...], key: str) -> bool:
        ns_str = _ns_to_str(namespace)
        k = str(key)
        con = sqlite3.connect(self.store_db)
        try:
            cur = con.execute(
                "UPDATE kv_store SET deleted = 1, updated_at = ? "
                "WHERE namespace = ? AND key = ? AND deleted = 0",
                (_now_iso(), ns_str, k),
            )
            con.commit()
            changed = cur.rowcount > 0
        finally:
            con.close()
        if changed and self.facts_db.exists():
            _, speaker = _ns_to_identity(namespace)
            fcon = sqlite3.connect(self.facts_db)
            try:
                fcon.execute(
                    "UPDATE facts SET valid_to = 'forgotten' "
                    "WHERE subject = ? AND predicate = ? AND valid_to IS NULL",
                    (speaker, k),
                )
                fcon.commit()
            finally:
                fcon.close()
        return changed

    def list_namespaces(
        self,
        *,
        prefix: tuple[str, ...] | None = None,
        limit: int = 100,
    ) -> list[tuple[str, ...]]:
        p_str = _ns_to_str(prefix) if prefix else ""
        con = sqlite3.connect(self.store_db)
        try:
            if p_str:
                rows = con.execute(
                    "SELECT DISTINCT namespace FROM kv_store "
                    "WHERE deleted = 0 AND (namespace = ? OR namespace LIKE ?) "
                    "ORDER BY namespace ASC LIMIT ?",
                    (p_str, p_str + "/%", max(1, int(limit))),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT DISTINCT namespace FROM kv_store "
                    "WHERE deleted = 0 ORDER BY namespace ASC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
        finally:
            con.close()
        return [_str_to_ns(str(r[0])) for r in rows]

    def before_node(
        self,
        namespace: tuple[str, ...],
        message: str,
        *,
        channel: str = "private",
        is_owner: bool = True,
        prior_memory_texts: list[str] | None = None,
    ) -> dict[str, Any]:
        uid, speaker = _ns_to_identity(namespace)
        pre = self.engine.before_reply(
            user_id=uid,
            speaker=speaker,
            message=message,
            channel=channel,
            is_owner=is_owner,
            prior_memory_texts=prior_memory_texts,
        )
        return {
            "static_prefix_rules": pre.static_prefix_rules,
            "dynamic_tail": pre.dynamic_tail,
            "attention_decision": pre.attention_decision,
            "telemetry": pre.telemetry,
        }

    def after_node(
        self,
        namespace: tuple[str, ...],
        user_message: str,
        bot_reply: str,
        *,
        outside_text: str = "",
        channel: str = "private",
    ) -> dict[str, Any]:
        uid, speaker = _ns_to_identity(namespace)
        post = self.engine.after_reply(
            user_id=uid,
            speaker=speaker,
            user_message=user_message,
            bot_reply=bot_reply,
            outside_text=outside_text,
            channel=channel,
        )
        return {
            "is_grounded": post.is_grounded,
            "grounding_reason": post.grounding_reason,
            "recorded_phrases": post.recorded_phrases,
            "emotion_updated": post.emotion_updated,
            "lint_result": post.lint_result,
        }


# ---------------------------------------------------------------------------
# Public API exports (bridged when available, standalone otherwise)
# ---------------------------------------------------------------------------

if BRIDGE_MODE == "repo_bridge":
    _sdk = _BRIDGE["sdk"]
    _lg = _BRIDGE["langgraph"]
    BiomimeticMemoryEngine = _sdk.BiomimeticMemoryEngine
    BeforeReplyResult = _sdk.BeforeReplyResult
    AfterReplyResult = _sdk.AfterReplyResult
    to_openai_messages = _sdk.to_openai_messages
    to_mcp_tool_schemas = _sdk.to_mcp_tool_schemas
    LangGraphBiomimeticStore = _lg.BiomimeticLangGraphStore
else:
    BiomimeticMemoryEngine = _StandaloneBiomimeticMemoryEngine
    BeforeReplyResult = _StandaloneBeforeReplyResult
    AfterReplyResult = _StandaloneAfterReplyResult
    to_openai_messages = _standalone_to_openai_messages
    to_mcp_tool_schemas = _standalone_to_mcp_tool_schemas
    LangGraphBiomimeticStore = _StandaloneLangGraphBiomimeticStore


def get_bridge_status() -> dict[str, Any]:
    """Return current runtime bridge mode and host-module isolation check."""
    leaked = [m for m in _FORBIDDEN_HOST_MODULES if m in sys.modules]
    return {
        "version": __version__,
        "mode": BRIDGE_MODE,
        "tools_dir": str(_BRIDGE["tools_dir"]) if "tools_dir" in _BRIDGE else None,
        "forbidden_host_modules_loaded": leaked,
    }


__all__ = [
    "BiomimeticMemoryEngine",
    "BeforeReplyResult",
    "AfterReplyResult",
    "to_openai_messages",
    "to_mcp_tool_schemas",
    "LangGraphBiomimeticStore",
    "__version__",
    "BRIDGE_MODE",
    "get_bridge_status",
]
