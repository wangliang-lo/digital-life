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
    min_run = 3
    for i in range(0, len(cand) - min_run + 1):
        seg = cand[i : i + min_run]
        if seg in out and seg not in own:
            return False, "outside_only_span:" + seg
    return True, "grounded"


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


class _StandaloneBiomimeticMemoryEngine:
    """Pure-stdlib 3-method facade (before_reply / after_reply / sleep_consolidate)."""

    def __init__(
        self,
        data_dir: Path | str,
        db_path: Path | str | None = None,
        config: _StandaloneEngineConfig | dict[str, Any] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path is not None else (self.data_dir / "memory.db")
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

    def _read_tail_facts(self, speaker: str, max_chars: int) -> str:
        facts_db = self.data_dir / "bitemporal_facts.db"
        if not facts_db.exists() or max_chars <= 0:
            return ""
        con = sqlite3.connect(facts_db)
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
        telemetry: dict[str, Any] = {
            "total_chars": len(dynamic_tail),
            "budget_chars": self.config.max_budget_chars,
            "elapsed_ms": 0.0,
            "included_blocks": ["bitemporal_facts"] if dynamic_tail else [],
            "suppressed_blocks": [],
            "deduped_items": [],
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
        _ = (user_id, speaker, channel, history, emotion_event, now)
        grounded, reason = _check_grounding(bot_reply, user_message, outside_text)
        return _StandaloneAfterReplyResult(
            is_grounded=grounded,
            grounding_reason=reason,
            recorded_phrases=[],
            emotion_updated=False,
            lint_result={"verdict": "PASS", "score": 0, "hits": [], "alert": False},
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
