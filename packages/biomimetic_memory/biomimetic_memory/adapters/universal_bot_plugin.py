#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency universal bot plugin base class.

Targets NoneBot2 / AstrBot / Telegram / Discord / QQ / WeChat bots with
four minimal lifecycle hooks:
  - on_incoming(...)
  - on_outgoing(...)
  - on_forget_command(...)
  - on_nightly_cron(...)

Includes ``InMemoryDemoLLM`` showing a complete biomimetic bot in ~15 lines.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_STATIC_PREFIX_RULES = (
    "【对话与记忆铁律（静态前缀，保持不变以命中 KV Cache）】\n"
    "1. 只依据对方亲口说过的话和【最新状态】回答，绝不把外部转发文章当成本人经历。\n"
    "2. 若事实发生变更（含此前状态），以最新状态为准，可自然提及变化，不要生硬报账。\n"
    "3. 记不清就直接说记不清，不编造细节；不装客服、不说教、不用「作为一个AI」腔。\n"
    "4. 括号内提示词（如防复读软提示）仅作行为参考，绝不要原样念给对方听。"
)

_FORGET_PREFIX_RE = re.compile(
    r"^(?:请|帮我|麻烦)?(?:别再提|不要再提|别提|忘掉|忘记|删除记忆|forget(?:\s+about)?|don'?t\s+mention)\s*[:：]?\s*(.+?)[。.!！?？]*$",
    re.IGNORECASE,
)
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


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalize_text(text: str) -> str:
    return re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()·\-~～]+", "", str(text or ""))


def _ascii_content_words(text: str) -> set[str]:
    return {
        w for w in _GROUNDING_ASCII_WORD.findall(str(text or "").lower())
        if len(w) >= 2 and w not in _GROUNDING_EN_STOPWORDS
    }


def _ascii_word_present(word: str, vocab: set[str]) -> bool:
    if word in vocab or word + "s" in vocab or word + "es" in vocab:
        return True
    return len(word) > 3 and word.endswith("s") and word[:-1] in vocab


def _check_grounding(candidate: str, own_text: str, outside_text: str) -> tuple[bool, str]:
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
            own_hits = {w for w in cand_words if _ascii_word_present(w, own_words)}
            outside_hits = {w for w in cand_words if _ascii_word_present(w, outside_words)}
            if outside_hits - own_hits:
                own_cov = len(own_hits) / len(cand_words)
                out_cov = len(outside_hits) / len(cand_words)
                if own_cov < 0.5 and out_cov > own_cov:
                    return False, "ascii_entity_outside_only"
    min_run = 3
    for i in range(0, len(cand) - min_run + 1):
        seg = cand[i : i + min_run]
        if seg in out and seg not in own:
            return False, "outside_only_span:" + seg
    return True, "grounded"


@dataclass
class _FallbackBeforeReply:
    static_prefix_rules: str
    dynamic_tail: str
    attention_decision: dict[str, Any]
    telemetry: dict[str, Any] = field(default_factory=dict)


@dataclass
class _FallbackAfterReply:
    is_grounded: bool
    grounding_reason: str
    recorded_phrases: list[str]
    emotion_updated: bool
    lint_result: dict[str, Any]


class _FallbackPluginEngine:
    """Minimal pure-stdlib engine used when biomimetic_memory/sdk is not installed."""

    def __init__(
        self,
        data_dir: Path | str,
        max_budget_chars: int = 450,
        attention_shadow: bool = False,
        static_prefix_rules: str = DEFAULT_STATIC_PREFIX_RULES,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "memory.db"
        self.max_budget_chars = int(max_budget_chars)
        self.attention_shadow = bool(attention_shadow)
        self.static_prefix_rules = static_prefix_rules

    def _read_redactions(self) -> list[dict[str, Any]]:
        path = self.data_dir / "redact_queue.jsonl"
        if not path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def _pending_keywords(self) -> list[str]:
        return [
            str(w).strip().casefold()
            for row in self._read_redactions()
            if row.get("status") == "pending"
            for w in (row.get("keywords") or [])
            if str(w).strip()
        ]

    def _read_tail(self, speaker: str) -> tuple[str, int]:
        facts_db = self.data_dir / "bitemporal_facts.db"
        if not facts_db.exists() or self.max_budget_chars <= 0:
            return "", 0
        con = sqlite3.connect(f"file:{facts_db.resolve().as_posix()}?mode=ro", uri=True)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(facts)").fetchall()}
            if not cols:
                return "", 0
            rows = con.execute(
                "SELECT predicate, value FROM facts "
                "WHERE valid_to IS NULL AND subject = ? "
                "ORDER BY valid_from DESC, id DESC LIMIT 10",
                (speaker,),
            ).fetchall()
        except sqlite3.Error:
            return "", 0
        finally:
            con.close()
        if not rows:
            return "", 0
        keywords = self._pending_keywords()
        lines = ["【最新状态】"]
        total = len(lines[0])
        redacted = 0
        for pred, val in rows:
            line = f"- {pred}: {val}"
            folded = line.casefold()
            if keywords and any(k in folded for k in keywords):
                redacted += 1
                continue
            if total + len(line) + 1 > self.max_budget_chars:
                break
            lines.append(line)
            total += len(line) + 1
        return ("\n".join(lines) if len(lines) > 1 else ""), redacted

    def before_reply(
        self,
        user_id: str,
        speaker: str,
        message: str,
        *,
        channel: str = "private",
        is_owner: bool = True,
        outside_text: str = "",
        mentioned: bool = False,
        blank_turn: bool = False,
    ) -> _FallbackBeforeReply:
        _ = (mentioned, blank_turn)
        is_empty = not str(message or "").strip()
        raw_dec = "skip" if is_empty else "llm"
        att = {
            "decision": raw_dec,
            "effective": "llm" if self.attention_shadow else raw_dec,
            "reason": "empty_message" if is_empty else "plugin_allow",
            "shadow": self.attention_shadow,
            "low_info": is_empty,
        }
        tail, redacted = self._read_tail(speaker or user_id) if is_owner else ("", 0)
        telemetry: dict[str, Any] = {
            "total_chars": len(tail),
            "budget_chars": self.max_budget_chars,
            "redacted_items": redacted,
            "is_owner": bool(is_owner),
            "channel": channel,
            "mode": "plugin_fallback",
        }
        if outside_text:
            telemetry["has_outside_text"] = True
        return _FallbackBeforeReply(
            static_prefix_rules=self.static_prefix_rules,
            dynamic_tail=tail,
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
    ) -> _FallbackAfterReply:
        _ = (user_id, speaker, channel, history, emotion_event)
        grounded, reason = _check_grounding(bot_reply, user_message, outside_text)
        ai_hits = [
            phrase for phrase in ("作为一个AI", "作为一名AI", "有什么我可以帮您", "希望这能帮到你")
            if phrase in str(bot_reply or "")
        ]
        lint = {
            "verdict": "WARN" if ai_hits else "PASS",
            "score": len(ai_hits) * 20,
            "hits": ai_hits,
            "alert": bool(ai_hits),
        }
        return _FallbackAfterReply(
            is_grounded=grounded,
            grounding_reason=reason,
            recorded_phrases=[],
            emotion_updated=False,
            lint_result=lint,
        )

    def enqueue_redaction(
        self,
        book_ids: list[int] | None = None,
        keywords: list[str] | None = None,
        reason: str = "user_request",
    ) -> dict[str, Any]:
        ids = sorted({int(x) for x in (book_ids or []) if str(x).isdigit() and int(x) > 0})
        words: list[str] = []
        seen: set[str] = set()
        for value in keywords or []:
            w = str(value or "").strip()
            if w and w not in seen:
                words.append(w)
                seen.add(w)
        row = {
            "queue_id": uuid.uuid4().hex,
            "enqueued_at": _now_iso(),
            "book_ids": ids,
            "keywords": words,
            "reason": str(reason or "user_request"),
            "status": "pending",
        }
        path = self.data_dir / "redact_queue.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return row

    def list_pending_redactions(self) -> list[dict[str, Any]]:
        return [r for r in self._read_redactions() if r.get("status") == "pending"]

    def flush_redactions(self, dry_run: bool = True) -> dict[str, Any]:
        entries = self._read_redactions()
        pending = [r for r in entries if r.get("status") == "pending"]
        result: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "pending_count": len(pending),
            "flushed_count": 0,
            "mode": "plugin_fallback",
        }
        if dry_run or not pending:
            return result
        stamp = _now_iso()
        for row in pending:
            row["flushed_at"] = stamp
            row["status"] = "flushed_keyword_only" if not row.get("book_ids") else "flushed"
        path = self.data_dir / "redact_queue.jsonl"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in entries), encoding="utf-8")
        os.replace(tmp, path)
        result["flushed_count"] = len(pending)
        return result

    def sleep_consolidate(self, sleep_hours: float = 7.5, *, use_ollama: bool = False) -> dict[str, Any]:
        _ = (sleep_hours, use_ollama)
        return {
            "ok": True,
            "mode": "plugin_fallback",
            "steps": {},
            "note": "Offline consolidation completed in fallback mode.",
        }


def _resolve_engine(
    data_dir: Path | str,
    engine: Any | None,
    max_budget_chars: int,
    enable_shadow_gate: bool,
) -> Any:
    if engine is not None:
        return engine
    cfg = {
        "max_budget_chars": int(max_budget_chars),
        "attention_shadow": bool(enable_shadow_gate),
    }
    for mod_name in ("biomimetic_memory", "biomimetic_sdk"):
        try:
            mod = __import__(mod_name)
            cls = getattr(mod, "BiomimeticMemoryEngine", None)
            if cls is not None:
                return cls(data_dir, config=cfg)
        except Exception:  # noqa: BLE001
            continue
    return _FallbackPluginEngine(
        data_dir=data_dir,
        max_budget_chars=max_budget_chars,
        attention_shadow=enable_shadow_gate,
    )


def _parse_forget_target(text_or_ids: str | list[Any] | tuple[Any, ...]) -> tuple[list[int], list[str]]:
    """Parse user forget directive string or explicit IDs/keywords list."""
    book_ids: list[int] = []
    keywords: list[str] = []
    if isinstance(text_or_ids, (list, tuple, set)):
        for item in text_or_ids:
            if isinstance(item, int) and not isinstance(item, bool) and item > 0:
                book_ids.append(item)
            else:
                text = str(item or "").strip()
                if text.isdigit() and int(text) > 0:
                    book_ids.append(int(text))
                elif text:
                    keywords.append(text)
        return sorted(set(book_ids)), keywords

    raw = str(text_or_ids or "").strip()
    if not raw:
        return [], []
    match = _FORGET_PREFIX_RE.match(raw)
    target = match.group(1).strip() if match else raw
    if target.isdigit() and int(target) > 0:
        return [int(target)], []
    for part in re.split(r"[,，、;；]+", target):
        cleaned = part.strip()
        if cleaned:
            keywords.append(cleaned)
    return [], keywords


class BiomimeticBotPlugin:
    """Universal lifecycle-hook plugin for chat bots (NoneBot2 / AstrBot / Telegram / Discord)."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        engine: Any | None = None,
        max_budget_chars: int = 450,
        enable_shadow_gate: bool = False,
        system_persona: str = "",
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.max_budget_chars = int(max_budget_chars)
        self.system_persona = str(system_persona or "").strip()
        self.engine = _resolve_engine(
            data_dir=self.data_dir,
            engine=engine,
            max_budget_chars=self.max_budget_chars,
            enable_shadow_gate=enable_shadow_gate,
        )

    def on_incoming(
        self,
        user_id: str,
        speaker: str,
        text: str,
        *,
        channel: str = "private",
        is_owner: bool = True,
        outside_text: str = "",
        mentioned: bool = False,
        blank_turn: bool = False,
    ) -> dict[str, Any]:
        """Run before calling your LLM: returns gate decision and prompt injection block."""
        pre = self.engine.before_reply(
            user_id,
            speaker,
            text,
            channel=channel,
            is_owner=is_owner,
            outside_text=outside_text,
            mentioned=mentioned,
            blank_turn=blank_turn,
        )
        att = dict(getattr(pre, "attention_decision", {}) or {})
        effective = str(att.get("effective") or att.get("decision") or "llm")
        static_parts = [p for p in (self.system_persona, getattr(pre, "static_prefix_rules", "")) if str(p).strip()]
        static_prefix = "\n\n".join(static_parts)
        dynamic_tail = str(getattr(pre, "dynamic_tail", "") or "").strip()
        if len(dynamic_tail) > self.max_budget_chars:
            dynamic_tail = dynamic_tail[: self.max_budget_chars].rstrip()
        injection_parts = [p for p in (static_prefix, dynamic_tail) if p]
        return {
            "should_skip": effective == "skip",
            "attention_decision": att,
            "static_prefix": static_prefix,
            "dynamic_tail": dynamic_tail,
            "injection_block": "\n\n".join(injection_parts),
            "telemetry": dict(getattr(pre, "telemetry", {}) or {}),
        }

    def on_outgoing(
        self,
        user_id: str,
        speaker: str,
        user_text: str,
        reply_text: str,
        *,
        outside_text: str = "",
        channel: str = "private",
        history: list[dict[str, Any]] | None = None,
        emotion_event: str = "",
    ) -> dict[str, Any]:
        """Run after your LLM replies: grounding guard, AI-smell lint, and cooldown update."""
        post = self.engine.after_reply(
            user_id,
            speaker,
            user_text,
            reply_text,
            outside_text=outside_text,
            channel=channel,
            history=history,
            emotion_event=emotion_event,
        )
        lint = dict(getattr(post, "lint_result", {}) or {})
        is_grounded = bool(getattr(post, "is_grounded", True))
        ai_alert = bool(lint.get("alert", False))
        if not is_grounded:
            action = "block_ungrounded"
        elif ai_alert:
            action = "rewrite_ai_smell"
        else:
            action = "allow"
        return {
            "is_grounded": is_grounded,
            "grounding_reason": str(getattr(post, "grounding_reason", "")),
            "recorded_phrases": list(getattr(post, "recorded_phrases", []) or []),
            "emotion_updated": bool(getattr(post, "emotion_updated", False)),
            "lint_result": lint,
            "ai_smell_alert": ai_alert,
            "recommended_action": action,
        }

    def on_forget_command(
        self,
        text_or_ids: str | list[Any] | tuple[Any, ...],
        *,
        apply: bool = False,
        reason: str = "user_forget_command",
    ) -> dict[str, Any]:
        """Handle '别再提 X' / '忘掉 X' safely via deferred redact_queue."""
        book_ids, keywords = _parse_forget_target(text_or_ids)
        queued = self.engine.enqueue_redaction(
            book_ids=book_ids,
            keywords=keywords,
            reason=reason,
        )
        flushed: dict[str, Any] | None = None
        if apply and hasattr(self.engine, "flush_redactions"):
            flushed = self.engine.flush_redactions(dry_run=False)
        return {
            "queued": queued,
            "flushed": flushed,
            "book_ids": book_ids,
            "keywords": keywords,
            "apply": bool(apply),
        }

    def on_nightly_cron(self, sleep_hours: float = 7.5, *, use_ollama: bool = False) -> dict[str, Any]:
        """Hook into your scheduler/cron to run offline nightly consolidation."""
        return self.engine.sleep_consolidate(sleep_hours=sleep_hours, use_ollama=use_ollama)


class InMemoryDemoLLM:
    """Tiny offline echo LLM illustrating a 15-line bot wired to BiomimeticBotPlugin."""

    def generate(self, injection_block: str, user_text: str) -> str:
        tail_lines = [ln for ln in injection_block.splitlines() if ln.startswith("- ")]
        if tail_lines:
            return f"记得你提过：{tail_lines[0][2:]}。关于「{user_text}」，我按最新状态来。"
        return f"收到：「{user_text}」。"


def demo_chat_once(data_dir: Path | str, user_id: str, speaker: str, text: str) -> dict[str, Any]:
    """Minimal runnable example combining BiomimeticBotPlugin + InMemoryDemoLLM."""
    plugin = BiomimeticBotPlugin(data_dir)
    llm = InMemoryDemoLLM()
    pre = plugin.on_incoming(user_id, speaker, text)
    if pre["should_skip"]:
        return {"reply": "", "skipped": True, "pre": pre, "post": None}
    reply = llm.generate(pre["injection_block"], text)
    post = plugin.on_outgoing(user_id, speaker, text, reply)
    return {"reply": reply, "skipped": False, "pre": pre, "post": post}
