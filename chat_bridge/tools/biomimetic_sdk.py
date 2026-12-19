#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可插拔 0-API 仿生记忆引擎 SDK 原型（biomimetic_sdk.py）。

设计目标：
- 纯 Python 标准库、零外部依赖、零云端 LLM 成本；
- 极简 3 方法门面：before_reply / after_reply / sleep_consolidate；
- 严格切分「KV Cache 静态前缀」与「450 字动态记忆尾块」，可直接插入任意第三方
  Agent / 聊天框架（OpenClaw / LangGraph / SillyTavern / 微信&QQ Bot / MCP）；
- 内置防污染（含 <=2 字短实体绕过修补）、6 小时冷却防复读、persona_lint 人格体检。
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _try_import(name: str) -> Any:
    try:
        return __import__(name)
    except Exception:  # noqa: BLE001
        return None


_orchestrator = _try_import("biomimetic_orchestrator")
_persona_lint = _try_import("persona_lint")
_attention_gate = _try_import("attention_gate")
_emotional_residue = _try_import("emotional_residue")
_memory_governance = _try_import("memory_governance")
_fact_extractor = _try_import("fact_extractor_offline")

DEFAULT_STATIC_PREFIX_RULES = (
    "【对话与记忆铁律（静态前缀，保持不变以命中 KV Cache）】\n"
    "1. 只依据对方亲口说过的话和【最新状态】回答，绝不把外部转发文章当成本人经历。\n"
    "2. 若事实发生变更（含此前状态），以最新状态为准，可自然提及变化，不要生硬报账。\n"
    "3. 记不清就直接说记不清，不编造细节；不装客服、不说教、不用「作为一个AI」腔。\n"
    "4. 括号内提示词（如防复读软提示）仅作行为参考，绝不要原样念给对方听。"
)


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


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
    """外部文本防污染判定（修复 <=2 字纯外部实体绕过漏洞）。"""
    cand = _normalize_text(candidate)
    own = _normalize_text(own_text)
    out = _normalize_text(outside_text)
    if not cand:
        return False, "empty_candidate"
    if not out:
        return True, "no_outside_text"

    # 1. 修复 <=2 字短实体漏洞：若仅出现在外部文本、从未出现在本人原话，直接拦截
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

    # 2. 任意长度 >=3 的纯外部独有连续子串（至少 3 字），拦截污染
    min_run = 3
    for i in range(0, len(cand) - min_run + 1):
        seg = cand[i : i + min_run]
        if seg in out and seg not in own:
            return False, "outside_only_span:" + seg

    return True, "grounded"


@dataclass
class EngineConfig:
    max_budget_chars: int = 450
    attention_shadow: bool = True
    static_prefix_rules: str = DEFAULT_STATIC_PREFIX_RULES
    tracked_phrases: list[str] = field(default_factory=list)


@dataclass
class BeforeReplyResult:
    static_prefix_rules: str
    dynamic_tail: str
    attention_decision: dict[str, Any]
    telemetry: dict[str, Any]


@dataclass
class AfterReplyResult:
    is_grounded: bool
    grounding_reason: str
    recorded_phrases: list[str]
    emotion_updated: bool
    lint_result: dict[str, Any]
    relational_anchors: list[dict[str, Any]] = field(default_factory=list)


class BiomimeticMemoryEngine:
    """可插拔仿生记忆引擎 3 方法门面类。"""

    def __init__(
        self,
        data_dir: Path | str,
        db_path: Path | str | None = None,
        config: EngineConfig | dict[str, Any] | None = None,
        enable_relational_anchors: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path is not None else (self.data_dir / "xiaoyu.db")
        self.enable_relational_anchors = bool(enable_relational_anchors)
        if isinstance(config, EngineConfig):
            self.config = config
        elif isinstance(config, dict):
            self.config = EngineConfig(
                max_budget_chars=int(config.get("max_budget_chars", 450)),
                attention_shadow=bool(config.get("attention_shadow", True)),
                static_prefix_rules=str(config.get("static_prefix_rules") or DEFAULT_STATIC_PREFIX_RULES),
                tracked_phrases=list(config.get("tracked_phrases") or []),
            )
        else:
            self.config = EngineConfig()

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
    ) -> BeforeReplyResult:
        """生成回复前调用：返回静态 KV 前缀 + 动态预算尾块 + 注意力闸门决策。"""
        ref_now = _now_local(now)

        # 1. 0-API 注意力闸门（默认 shadow=True 只观测不拦）
        if _attention_gate is not None and hasattr(_attention_gate, "evaluate_attention_gate"):
            att = _attention_gate.evaluate_attention_gate(
                message,
                channel=channel,
                mentioned=mentioned,
                hour=ref_now.hour,
                shadow=self.config.attention_shadow,
            )
        else:
            is_empty = not str(message or "").strip()
            raw_dec = "skip" if is_empty else "llm"
            att = {
                "decision": raw_dec,
                "effective": "llm" if self.config.attention_shadow else raw_dec,
                "reason": "empty_message" if is_empty else "fallback_allow",
                "shadow": self.config.attention_shadow,
                "low_info": is_empty,
            }

        # 2. 动态尾块（严格预算 + 行级冷却 + 软提示 + 去重 + 隐私隔离）
        if _orchestrator is not None and hasattr(_orchestrator, "compose_dynamic_memory_tail"):
            dynamic_tail, telemetry = _orchestrator.compose_dynamic_memory_tail(
                query=message,
                data_dir=self.data_dir,
                speaker=speaker or user_id,
                contact_id="" if is_owner else user_id,
                is_owner=is_owner,
                channel=channel,
                blank_turn=blank_turn,
                max_budget_chars=self.config.max_budget_chars,
                prior_memory_texts=prior_memory_texts,
                now=ref_now,
            )
        else:
            dynamic_tail = ""
            telemetry = {
                "total_chars": 0,
                "budget_chars": self.config.max_budget_chars,
                "elapsed_ms": 0.0,
                "included_blocks": [],
                "suppressed_blocks": [],
                "deduped_items": [],
                "privacy_filtered": [],
                "is_owner": bool(is_owner),
                "channel": channel,
            }

        if outside_text:
            telemetry["has_outside_text"] = True

        return BeforeReplyResult(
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
    ) -> AfterReplyResult:
        """生成回复后调用：防污染校验 + 口头禅冷却登记 + 情绪余波更新 + 人格体检。"""
        ref_now = _now_local(now)

        # 1. 防污染校验（阻断外部文本包括 <=2 字实体偷渡）
        grounded, reason = _check_grounding(bot_reply, user_message, outside_text)

        # 2. 口头禅冷却登记
        recorded: list[str] = []
        if _attention_gate is not None and hasattr(_attention_gate, "record_spoken_phrases"):
            tracked = self.config.tracked_phrases if self.config.tracked_phrases else None
            try:
                recorded = list(
                    _attention_gate.record_spoken_phrases(
                        self.data_dir,
                        bot_reply,
                        tracked_phrases=tracked,
                        now=ref_now,
                    )
                )
            except Exception:  # noqa: BLE001
                recorded = []

        # 3. 可选情绪余波更新
        emotion_updated = False
        if emotion_event and _emotional_residue is not None and hasattr(_emotional_residue, "record_emotion"):
            try:
                _emotional_residue.record_emotion(
                    self.data_dir,
                    emotion_event,
                    trigger=f"{speaker or user_id}:{channel}",
                    now=ref_now,
                )
                emotion_updated = True
            except Exception:  # noqa: BLE001
                emotion_updated = False

        # 4. 人格体检（AI 味 / 复读 / 内部 THOUGHT 泄漏告警）
        lint_dict: dict[str, Any] = {"verdict": "PASS", "score": 0, "hits": [], "alert": False}
        if _persona_lint is not None and hasattr(_persona_lint, "lint_reply"):
            try:
                lr = _persona_lint.lint_reply(
                    bot_reply,
                    history=history,
                    now=ref_now,
                    channel=channel,
                )
                lint_dict = {
                    "verdict": lr.verdict,
                    "score": lr.score,
                    "hits": list(lr.hits),
                    "alert": lr.verdict in ("WARN", "FAIL"),
                }
            except Exception as exc:  # noqa: BLE001
                lint_dict = {"verdict": "ERROR", "score": 0, "hits": [], "alert": False, "error": str(exc)}

        relational_anchors: list[dict[str, Any]] = []
        if grounded and self.enable_relational_anchors and _fact_extractor is not None:
            try:
                candidates = _fact_extractor.extract_relational_anchors(
                    speaker or user_id,
                    user_message,
                    at=ref_now.date().isoformat(),
                    outside_text=outside_text,
                )
                source_quote = _fact_extractor.strip_system_wrappers(user_message)[:120]
                for anchor in candidates:
                    _fact_extractor._standalone_upsert_fact(
                        self.data_dir / "bitemporal_facts.db",
                        str(anchor["subject"]),
                        str(anchor["predicate"]),
                        str(anchor["value"]),
                        valid_from=str(anchor["valid_from"]),
                        source_quote=source_quote,
                        confidence=float(anchor["confidence"]),
                        ingested_at=ref_now.isoformat(timespec="seconds"),
                    )
                    relational_anchors.append(anchor)
            except Exception:  # noqa: BLE001
                pass

        return AfterReplyResult(
            is_grounded=grounded,
            grounding_reason=reason,
            recorded_phrases=recorded,
            emotion_updated=emotion_updated,
            lint_result=lint_dict,
            relational_anchors=relational_anchors,
        )

    def enqueue_redaction(
        self,
        book_ids: list[int] | None = None,
        keywords: list[str] | None = None,
        reason: str = "user_request",
    ) -> dict[str, Any]:
        if _memory_governance is None:
            raise RuntimeError("memory_governance unavailable")
        return _memory_governance.enqueue_redaction(
            self.data_dir, book_ids=book_ids, keywords=keywords, reason=reason,
        )

    def list_pending_redactions(self) -> list[dict[str, Any]]:
        if _memory_governance is None:
            return []
        return _memory_governance.list_pending_redactions(self.data_dir)

    def flush_redactions(self, dry_run: bool = True) -> dict[str, Any]:
        if _memory_governance is None:
            raise RuntimeError("memory_governance unavailable")
        return _memory_governance.flush_redaction_queue(
            self.db_path, self.data_dir, dry_run=dry_run,
        )

    def sleep_consolidate(
        self,
        sleep_hours: float = 7.5,
        *,
        use_ollama: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """一键触发 0-API 夜间 7 步离线巩固。"""
        if _orchestrator is not None and hasattr(_orchestrator, "run_nightly_biomimetic_cycle"):
            return _orchestrator.run_nightly_biomimetic_cycle(
                self.db_path,
                self.data_dir,
                sleep_hours=sleep_hours,
                use_ollama=use_ollama,
                now=now,
            )
        return {"ok": False, "error": "biomimetic_orchestrator unavailable", "steps": {}}


# ---------------------------------------------------------------------------
# 轻量 Adapter 示例：OpenAI-Compatible Messages & MCP Tool Schemas
# ---------------------------------------------------------------------------

def to_openai_messages(
    result: BeforeReplyResult,
    user_message: str,
    *,
    history: list[dict[str, str]] | None = None,
    system_persona: str = "",
) -> list[dict[str, str]]:
    """拼装保 KV Cache 的 OpenAI-Compatible messages 列表。

    静态前缀始终置顶于首条 system 消息中（不随每轮变化）；
    dynamic_tail 单独作为紧贴本轮 user 消息前的临时上下文块，绝不污染前缀缓存。
    """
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


def to_mcp_tool_schemas() -> list[dict[str, Any]]:
    """返回标准 MCP 工具定义 JSON（一行接入任何支持 MCP 的 Agent 平台）。"""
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
                        "description": "上游已注入的历史记忆文本，用于 2-gram 去重",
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
            "description": "触发 0-API 夜间 7 步离线巩固（事实同步、海马体整理、余波重置、冷却遗忘、周报、日报、社交印象刷新）。",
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
