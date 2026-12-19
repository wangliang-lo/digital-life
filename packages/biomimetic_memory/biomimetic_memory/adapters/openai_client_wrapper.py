#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency duck-typed OpenAI-compatible client wrapper.

Wraps any OpenAI / DeepSeek / Ollama / OneAPI compatible client in 2 lines
without installing ``openai`` or any third-party package:

    from adapters.openai_client_wrapper import BiomimeticOpenAIWrapper
    client = BiomimeticOpenAIWrapper(raw_client, data_dir="./agent_data")
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Hello"}],
        biomimetic_user="u1",
        biomimetic_speaker="Alice",
    )
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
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
        word for word in _GROUNDING_ASCII_WORD.findall(str(text or "").lower())
        if len(word) >= 2 and word not in _GROUNDING_EN_STOPWORDS
    }


def _ascii_word_present(word: str, vocab: set[str]) -> bool:
    if word in vocab or word + "s" in vocab or word + "es" in vocab:
        return True
    return len(word) > 3 and word.endswith("s") and word[:-1] in vocab


def _check_grounding(candidate: str, own_text: str, outside_text: str) -> tuple[bool, str]:
    """Block outside-text contamination including short CJK and ASCII entities."""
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


class _FallbackEngine:
    """Minimal pure-stdlib fallback when biomimetic_memory/sdk is absent."""

    def __init__(
        self,
        data_dir: Path | str,
        max_budget_chars: int = 450,
        attention_shadow: bool = True,
        static_prefix_rules: str = DEFAULT_STATIC_PREFIX_RULES,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.max_budget_chars = int(max_budget_chars)
        self.attention_shadow = bool(attention_shadow)
        self.static_prefix_rules = static_prefix_rules

    def _pending_keywords(self) -> list[str]:
        path = self.data_dir / "redact_queue.jsonl"
        if not path.exists():
            return []
        keywords: list[str] = []
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("status") == "pending":
                for word in row.get("keywords") or []:
                    cleaned = str(word).strip().casefold()
                    if cleaned:
                        keywords.append(cleaned)
        return keywords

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
        redacted = 0
        total = len(lines[0])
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
    ) -> _FallbackBeforeReply:
        is_empty = not str(message or "").strip()
        raw_dec = "skip" if is_empty else "llm"
        att = {
            "decision": raw_dec,
            "effective": "llm" if self.attention_shadow else raw_dec,
            "reason": "empty_message" if is_empty else "fallback_allow",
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
            "mode": "adapter_fallback",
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
    ) -> _FallbackAfterReply:
        _ = (user_id, speaker, channel, history)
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
        row = {
            "queue_id": uuid.uuid4().hex,
            "enqueued_at": _now_iso(),
            "book_ids": sorted({int(x) for x in (book_ids or []) if str(x).isdigit() and int(x) > 0}),
            "keywords": [str(w).strip() for w in (keywords or []) if str(w).strip()],
            "reason": str(reason or "user_request"),
            "status": "pending",
        }
        path = self.data_dir / "redact_queue.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return row


def _resolve_engine(
    engine: Any | None,
    data_dir: Path | str | None,
    max_budget_chars: int,
    enable_shadow_gate: bool,
) -> Any:
    if engine is not None:
        return engine
    target_dir = Path(data_dir) if data_dir is not None else (Path.cwd() / "biomimetic_data")
    cfg = {
        "max_budget_chars": int(max_budget_chars),
        "attention_shadow": bool(enable_shadow_gate),
    }
    for mod_name in ("biomimetic_memory", "biomimetic_sdk"):
        try:
            mod = __import__(mod_name)
            cls = getattr(mod, "BiomimeticMemoryEngine", None)
            if cls is not None:
                return cls(target_dir, config=cfg)
        except Exception:  # noqa: BLE001
            continue
    return _FallbackEngine(
        data_dir=target_dir,
        max_budget_chars=max_budget_chars,
        attention_shadow=enable_shadow_gate,
    )


def _extract_reply_text(response: Any) -> str:
    """Safely extract reply text from OpenAI-style objects, dicts, or strings."""
    if response is None:
        return ""
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        choices = response.get("choices") or []
        if choices:
            first = choices[0]
            if isinstance(first, dict):
                msg = first.get("message")
                if isinstance(msg, dict):
                    return str(msg.get("content") or "")
                return str(first.get("text") or "")
        return str(response.get("content") or "")
    choices = getattr(response, "choices", None)
    if choices:
        first = choices[0]
        msg = getattr(first, "message", None)
        if msg is not None:
            content = getattr(msg, "content", None)
            if content is not None:
                return str(content)
        text = getattr(first, "text", None)
        if text is not None:
            return str(text)
    return str(getattr(response, "content", "") or "")


def _split_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], str]:
    """Split incoming OpenAI messages into (system_persona, history, last_user_text)."""
    system_parts: list[str] = []
    dialogue: list[dict[str, Any]] = []
    for msg in messages or []:
        role = str(msg.get("role") or "")
        content = msg.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if role == "system":
            if text.strip():
                system_parts.append(text.strip())
        elif role in ("user", "assistant", "tool"):
            dialogue.append(dict(msg))
    last_user_text = ""
    history = dialogue
    if dialogue and str(dialogue[-1].get("role")) == "user":
        raw_last = dialogue[-1].get("content")
        last_user_text = raw_last if isinstance(raw_last, str) else json.dumps(raw_last, ensure_ascii=False)
        history = dialogue[:-1]
    else:
        for item in reversed(dialogue):
            if str(item.get("role")) == "user":
                raw_last = item.get("content")
                last_user_text = raw_last if isinstance(raw_last, str) else json.dumps(raw_last, ensure_ascii=False)
                break
    return "\n\n".join(system_parts), history, last_user_text


def _assemble_messages(
    system_persona: str,
    static_prefix_rules: str,
    history: list[dict[str, Any]],
    dynamic_tail: str,
    original_messages: list[dict[str, Any]],
    max_budget_chars: int,
) -> tuple[list[dict[str, Any]], str, str]:
    """Build KV-Cache-friendly messages: byte-stable system prefix + capped tail."""
    prefix_parts = [p.strip() for p in (system_persona, static_prefix_rules) if str(p or "").strip()]
    static_prefix = "\n\n".join(prefix_parts)
    capped_tail = str(dynamic_tail or "").strip()
    if max_budget_chars >= 0 and len(capped_tail) > max_budget_chars:
        capped_tail = capped_tail[:max_budget_chars].rstrip()

    assembled: list[dict[str, Any]] = []
    if static_prefix:
        assembled.append({"role": "system", "content": static_prefix})
    for turn in history:
        assembled.append(dict(turn))
    if capped_tail:
        assembled.append({"role": "system", "content": capped_tail})

    if original_messages and str(original_messages[-1].get("role")) == "user":
        assembled.append(dict(original_messages[-1]))
    elif not history:
        for msg in original_messages:
            if str(msg.get("role")) != "system":
                assembled.append(dict(msg))
    return assembled, static_prefix, capped_tail


class _CompletionsProxy:
    def __init__(self, wrapper: "BiomimeticOpenAIWrapper") -> None:
        self._wrapper = wrapper

    def create(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        biomimetic_user: str = "default",
        biomimetic_speaker: str | None = None,
        biomimetic_channel: str = "private",
        is_owner: bool = True,
        outside_text: str = "",
        **kwargs: Any,
    ) -> Any:
        t0 = time.perf_counter()
        speaker = biomimetic_speaker if biomimetic_speaker is not None else biomimetic_user
        system_persona, history, last_user_text = _split_messages(messages)

        pre = self._wrapper._engine.before_reply(
            biomimetic_user,
            speaker,
            last_user_text,
            channel=biomimetic_channel,
            is_owner=is_owner,
            outside_text=outside_text,
        )

        assembled, static_prefix, capped_tail = _assemble_messages(
            system_persona=system_persona,
            static_prefix_rules=getattr(pre, "static_prefix_rules", DEFAULT_STATIC_PREFIX_RULES),
            history=history,
            dynamic_tail=getattr(pre, "dynamic_tail", ""),
            original_messages=messages,
            max_budget_chars=self._wrapper.max_budget_chars,
        )

        response = self._wrapper._client.chat.completions.create(
            model=model,
            messages=assembled,
            **kwargs,
        )

        reply_text = _extract_reply_text(response)
        post = self._wrapper._engine.after_reply(
            biomimetic_user,
            speaker,
            last_user_text,
            reply_text,
            outside_text=outside_text,
            channel=biomimetic_channel,
            history=history,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        before_tel = dict(getattr(pre, "telemetry", {}) or {})
        self._wrapper.last_telemetry = {
            "model": model,
            "user_id": biomimetic_user,
            "speaker": speaker,
            "channel": biomimetic_channel,
            "is_owner": bool(is_owner),
            "static_prefix_chars": len(static_prefix),
            "static_prefix_sha256": hashlib.sha256(static_prefix.encode("utf-8")).hexdigest(),
            "dynamic_tail_chars": len(capped_tail),
            "budget_chars": self._wrapper.max_budget_chars,
            "attention_decision": dict(getattr(pre, "attention_decision", {}) or {}),
            "is_grounded": bool(getattr(post, "is_grounded", True)),
            "grounding_reason": str(getattr(post, "grounding_reason", "")),
            "recorded_phrases": list(getattr(post, "recorded_phrases", []) or []),
            "emotion_updated": bool(getattr(post, "emotion_updated", False)),
            "lint_result": dict(getattr(post, "lint_result", {}) or {}),
            "elapsed_ms": elapsed_ms,
            "before_telemetry": before_tel,
            "mode": str(before_tel.get("mode", "engine")),
        }
        return response


class _ChatProxy:
    def __init__(self, wrapper: "BiomimeticOpenAIWrapper") -> None:
        self.completions = _CompletionsProxy(wrapper)


class BiomimeticOpenAIWrapper:
    """Drop-in zero-dependency wrapper adding biomimetic memory to any OpenAI-like client."""

    def __init__(
        self,
        client: Any,
        engine: Any | None = None,
        data_dir: Path | str | None = None,
        max_budget_chars: int = 450,
        enable_shadow_gate: bool = False,
    ) -> None:
        self._client = client
        self.max_budget_chars = int(max_budget_chars)
        self.enable_shadow_gate = bool(enable_shadow_gate)
        self._engine = _resolve_engine(
            engine=engine,
            data_dir=data_dir,
            max_budget_chars=self.max_budget_chars,
            enable_shadow_gate=self.enable_shadow_gate,
        )
        self.chat = _ChatProxy(self)
        self.last_telemetry: dict[str, Any] = {}
