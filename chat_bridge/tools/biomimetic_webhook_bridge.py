#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency cross-language HTTP Webhook Memory Bridge.

100% Python standard library (ThreadingHTTPServer). Uses relative path discovery
(Path(__file__).resolve()) to prefer the repository's BiomimeticMemoryEngine,
with a clean standalone SQLite-backed fallback when run outside the repo.

Endpoints:
  GET  /health
  POST /v1/hook/before-reply
  POST /v1/hook/after-reply
  POST /v1/hook/forget
  POST /v1/hook/sleep
  GET  /v1/hook/stats
"""
from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


BRIDGE_VERSION = "0.1.0"
MAX_BODY_BYTES = 1 * 1024 * 1024  # 1 MiB hard cap -> HTTP 413
HERE = Path(__file__).resolve().parent

DEFAULT_STATIC_PREFIX_RULES = (
    "【对话与记忆铁律（静态前缀，保持不变以命中 KV Cache）】\n"
    "1. 只依据对方亲口说过的话和【最新状态】回答，绝不把外部转发文章当成本人经历。\n"
    "2. 若事实发生变更，以最新状态为准，可自然提及变化，不要生硬报账。\n"
    "3. 记不清就直接说记不清，不编造细节；不装客服、不说教、不用「作为一个AI」腔。\n"
    "4. 括号内提示词仅作行为参考，绝不要原样念给对方听。"
)

_AI_TASTE_PATTERNS = (
    (re.compile(r"作为一个\s*(?:AI|人工智能|语言模型)", re.I), "ai_self_disclosure"),
    (re.compile(r"有什么我可以帮(?:您|你)", re.I), "customer_service_cliche"),
    (re.compile(r"THOUGHT\s*[:：]|\[THOUGHT\]", re.I), "thought_leak"),
    (re.compile(r"\bas an ai(?:\s+language model)?\b", re.I), "ai_self_disclosure_en"),
)

_EN_WORD_RE = re.compile(r"[A-Za-z0-9_+#.-]+")


def _normalize_text(text: str) -> str:
    return re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()·\-~～]+", "", str(text or ""))


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return float(ordered[lo])
    return float(ordered[lo] + (rank - lo) * (ordered[hi] - ordered[lo]))


def _discover_tools_dir(explicit_dir: Optional[str] = None) -> Optional[Path]:
    candidates: List[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir).expanduser().resolve())
    env_dir = os.environ.get("BIOMIMETIC_TOOLS_DIR")
    if env_dir:
        candidates.append(Path(env_dir).expanduser().resolve())

    cur = HERE
    for _ in range(6):
        candidates.append(cur / "chat_bridge" / "tools")
        candidates.append(cur / "tools")
        candidates.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent

    seen: set[Path] = set()
    for cand in candidates:
        if cand in seen or not cand.is_dir():
            continue
        seen.add(cand)
        if (cand / "biomimetic_sdk.py").is_file():
            return cand
    return None


def check_grounding(candidate: str, own_text: str, outside_text: str) -> Tuple[bool, str]:
    """External-text anti-pollution guard blocking <=2 char CN & <=4 char EN leaks."""
    cand_raw = str(candidate or "").strip()
    own_raw = str(own_text or "").strip()
    out_raw = str(outside_text or "").strip()

    cand = _normalize_text(cand_raw)
    own = _normalize_text(own_raw)
    out = _normalize_text(out_raw)

    if not cand:
        return False, "empty_candidate"
    if not out:
        return True, "no_outside_text"

    # 1. Exact short CJK entity (1-2 chars) appearing only in outside_text
    if 1 <= len(cand) <= 2:
        if cand in out and cand not in own:
            return False, "short_entity_outside_only"
        return True, "short_entity_grounded"

    # 2. ASCII short entity tokens (1-4 chars, word-boundary safe, e.g. Go, K8s, Vue)
    own_low = own_raw.lower()
    out_low = out_raw.lower()
    for tok in _EN_WORD_RE.findall(cand_raw):
        t = tok.lower().strip(".,;:!?\"'()[]{}")
        if 1 <= len(t) <= 4 and re.fullmatch(r"[a-z][a-z0-9_+#.-]*", t):
            in_out = re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", out_low) is not None
            in_own = re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", own_low) is not None
            if in_out and not in_own:
                return False, f"short_ascii_entity_outside_only:{t}"

    # 3. Any >=3 char contiguous span found in outside_text but absent from own_text
    min_run = 3
    for i in range(0, len(cand) - min_run + 1):
        seg = cand[i : i + min_run]
        if seg in out and seg not in own:
            return False, "outside_only_span:" + seg

    return True, "grounded"


def run_persona_lint(text: str) -> Dict[str, Any]:
    """Deterministic zero-API persona & AI-taste linter."""
    s = str(text or "")
    hits: List[str] = []
    for pat, label in _AI_TASTE_PATTERNS:
        if pat.search(s):
            hits.append(label)
    if "thought_leak" in hits:
        verdict = "FAIL"
        score = 100
    elif hits:
        verdict = "WARN"
        score = min(90, 40 * len(hits))
    else:
        verdict = "PASS"
        score = 0
    return {
        "verdict": verdict,
        "score": score,
        "hits": hits,
        "alert": verdict in ("WARN", "FAIL"),
    }


# ---------------------------------------------------------------------------
# Lightweight standalone SQLite fallback engine
# ---------------------------------------------------------------------------

class StandaloneMemoryEngine:
    """Zero-dependency SQLite-backed fallback matching BiomimeticMemoryEngine."""

    def __init__(self, data_dir: Path, db_path: Optional[Path] = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path else (self.data_dir / "webhook_memory.db")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._cooldown: Dict[str, float] = {}
        self.static_prefix_rules = DEFAULT_STATIC_PREFIX_RULES

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    speaker TEXT NOT NULL,
                    content TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'private',
                    is_owner INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'active',
                    valid_to TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS forget_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_ids TEXT NOT NULL,
                    keywords TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def before_reply(
        self,
        user_id: str,
        speaker: str,
        text: str,
        *,
        channel: str = "private",
        is_owner: bool = True,
        max_budget_chars: int = 450,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        msg = str(text or "").strip()
        low_info = not msg
        gate_decision = {
            "decision": "skip" if low_info else "llm",
            "effective": "skip" if low_info else "llm",
            "reason": "empty_message" if low_info else "allow",
            "low_info": low_info,
        }

        privacy_filtered: List[str] = []
        with self._lock:
            if is_owner:
                rows = self._conn.execute(
                    "SELECT id, content, user_id, is_owner FROM books "
                    "WHERE status='active' AND valid_to='' ORDER BY id DESC LIMIT 12"
                ).fetchall()
            else:
                # Strict guest isolation: never expose owner private memories to guests
                rows = self._conn.execute(
                    "SELECT id, content, user_id, is_owner FROM books "
                    "WHERE status='active' AND valid_to='' AND user_id=? AND is_owner=0 "
                    "ORDER BY id DESC LIMIT 12",
                    (user_id,),
                ).fetchall()
                privacy_filtered.append("owner_private_memories_isolated")

        lines: List[str] = []
        used = 0
        for row in rows:
            line = f"- {row['content']}"
            if used + len(line) + 1 > max_budget_chars:
                break
            lines.append(line)
            used += len(line) + 1

        tail = ("【动态记忆】\n" + "\n".join(lines)) if lines else ""
        if len(tail) > max_budget_chars:
            tail = tail[:max_budget_chars]

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "should_reply": not low_info,
            "gate_decision": gate_decision,
            "static_prefix_rules": self.static_prefix_rules,
            "dynamic_memory_tail": tail,
            "telemetry": {
                "total_chars": len(tail),
                "budget_chars": int(max_budget_chars),
                "is_owner": bool(is_owner),
                "channel": channel,
                "speaker": speaker or user_id,
                "privacy_filtered": privacy_filtered,
                "matched_count": len(lines),
            },
            "latency_ms": elapsed_ms,
        }

    def after_reply(
        self,
        user_id: str,
        speaker: str,
        user_text: str,
        assistant_reply: str,
        *,
        outside_text: str = "",
        channel: str = "private",
        is_owner: bool = True,
    ) -> Dict[str, Any]:
        grounded, reason = check_grounding(assistant_reply, user_text, outside_text)
        lint_result = run_persona_lint(assistant_reply)

        stored_count = 0
        if grounded and str(user_text or "").strip():
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with self._lock:
                self._conn.execute(
                    "INSERT INTO books (user_id, speaker, content, channel, is_owner, status, valid_to, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 'active', '', ?)",
                    (user_id, speaker or user_id, str(user_text).strip(), channel, 1 if is_owner else 0, now_iso),
                )
                self._conn.commit()
                stored_count = 1

        norm_reply = _normalize_text(assistant_reply)
        cooldown_recorded = False
        if norm_reply:
            now_ts = time.time()
            with self._lock:
                self._cooldown[norm_reply] = now_ts
            cooldown_recorded = True

        return {
            "is_grounded": grounded,
            "grounding_reason": reason,
            "lint_result": lint_result,
            "stored_facts_count": stored_count,
            "cooldown_recorded": cooldown_recorded,
        }

    def forget(
        self,
        book_ids: Sequence[int],
        keywords: Sequence[str],
        reason: str,
        apply: bool = False,
    ) -> Dict[str, Any]:
        ids = [int(x) for x in book_ids if str(x).isdigit()]
        kws = [str(k).strip() for k in keywords if str(k).strip()]
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

        with self._lock:
            matched_ids: set[int] = set()
            if ids:
                placeholders = ",".join("?" for _ in ids)
                for row in self._conn.execute(
                    f"SELECT id FROM books WHERE status='active' AND id IN ({placeholders})",
                    ids,
                ).fetchall():
                    matched_ids.add(int(row["id"]))
            for kw in kws:
                for row in self._conn.execute(
                    "SELECT id FROM books WHERE status='active' AND content LIKE ?",
                    (f"%{kw}%",),
                ).fetchall():
                    matched_ids.add(int(row["id"]))

            target_ids = sorted(matched_ids)
            if not apply:
                self._conn.execute(
                    "INSERT INTO forget_queue (book_ids, keywords, reason, created_at) VALUES (?, ?, ?, ?)",
                    (json.dumps(ids), json.dumps(kws, ensure_ascii=False), reason, now_iso),
                )
                self._conn.commit()
                return {
                    "ok": True,
                    "applied": False,
                    "mode": "preview_queued",
                    "matched_book_ids": target_ids,
                    "matched_count": len(target_ids),
                    "reason": reason,
                }

            for bid in target_ids:
                self._conn.execute(
                    "UPDATE books SET status='suppressed', valid_to='forgotten' WHERE id=?",
                    (bid,),
                )
            self._conn.commit()
            return {
                "ok": True,
                "applied": True,
                "mode": "soft_forget_applied",
                "suppressed_book_ids": target_ids,
                "suppressed_count": len(target_ids),
                "reason": reason,
            }

    def sleep(self, sleep_hours: float = 7.5, use_ollama: bool = False) -> Dict[str, Any]:
        with self._lock:
            active_count = int(
                self._conn.execute("SELECT COUNT(*) FROM books WHERE status='active'").fetchone()[0]
            )
            suppressed_count = int(
                self._conn.execute("SELECT COUNT(*) FROM books WHERE status='suppressed'").fetchone()[0]
            )
            queued_count = int(
                self._conn.execute("SELECT COUNT(*) FROM forget_queue").fetchone()[0]
            )
            cutoff = time.time() - 6 * 3600
            expired_keys = [k for k, ts in self._cooldown.items() if ts < cutoff]
            for k in expired_keys:
                del self._cooldown[k]

        return {
            "ok": True,
            "mode": "standalone_fallback",
            "sleep_hours": float(sleep_hours),
            "use_ollama": bool(use_ollama),
            "steps": {
                "active_memories_checked": active_count,
                "suppressed_memories_isolated": suppressed_count,
                "forget_queue_pending": queued_count,
                "cooldown_entries_pruned": len(expired_keys),
            },
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# ---------------------------------------------------------------------------
# Unified engine wrapper & bridge state
# ---------------------------------------------------------------------------

class BridgeState:
    def __init__(
        self,
        data_dir: Path,
        *,
        tools_dir: Optional[str] = None,
        api_key: str = "",
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.api_key = str(api_key or "")
        self.lock = threading.Lock()
        self.total_requests = 0
        self.auth_rejected_count = 0
        self.grounding_blocked_count = 0
        self.lint_alert_count = 0
        self.latencies_ms: List[float] = []

        self.fallback = StandaloneMemoryEngine(self.data_dir)
        self.repo_engine: Any = None
        self.engine_mode = "standalone_fallback"
        self.tools_dir_used: Optional[str] = None

        found_tools = _discover_tools_dir(tools_dir)
        if found_tools is not None:
            tools_str = str(found_tools)
            if tools_str not in sys.path:
                sys.path.insert(0, tools_str)
            try:
                sdk = __import__("biomimetic_sdk")
                cls = getattr(sdk, "BiomimeticMemoryEngine")
                self.repo_engine = cls(self.data_dir)
                self.engine_mode = "repo"
                self.tools_dir_used = tools_str
            except Exception:
                self.repo_engine = None

    def record_request(self, latency_ms: float) -> None:
        with self.lock:
            self.total_requests += 1
            self.latencies_ms.append(float(latency_ms))
            if len(self.latencies_ms) > 2000:
                self.latencies_ms = self.latencies_ms[-2000:]

    def record_auth_reject(self) -> None:
        with self.lock:
            self.auth_rejected_count += 1

    def record_after_flags(self, is_grounded: bool, lint_alert: bool) -> None:
        with self.lock:
            if not is_grounded:
                self.grounding_blocked_count += 1
            if lint_alert:
                self.lint_alert_count += 1

    def before_reply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        user_id = str(payload.get("user_id") or "default").strip() or "default"
        speaker = str(payload.get("speaker") or user_id).strip() or user_id
        text = str(payload.get("text") if payload.get("text") is not None else payload.get("message") or "")
        channel = str(payload.get("channel") or "private").strip() or "private"
        is_owner = bool(payload.get("is_owner", True))
        max_budget = int(payload.get("max_budget_chars", 450))

        if self.repo_engine is not None:
            t0 = time.perf_counter()
            res = self.repo_engine.before_reply(
                user_id=user_id,
                speaker=speaker,
                message=text,
                channel=channel,
                is_owner=is_owner,
            )
            tail = str(res.dynamic_tail or "")
            if max_budget > 0 and len(tail) > max_budget:
                tail = tail[:max_budget]
            att = dict(res.attention_decision or {})
            should_reply = str(att.get("effective") or "llm") != "skip"
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return {
                "should_reply": should_reply,
                "gate_decision": att,
                "static_prefix_rules": str(res.static_prefix_rules or DEFAULT_STATIC_PREFIX_RULES),
                "dynamic_memory_tail": tail,
                "telemetry": dict(res.telemetry or {}),
                "latency_ms": elapsed_ms,
            }

        return self.fallback.before_reply(
            user_id=user_id,
            speaker=speaker,
            text=text,
            channel=channel,
            is_owner=is_owner,
            max_budget_chars=max_budget,
        )

    def after_reply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        user_id = str(payload.get("user_id") or "default").strip() or "default"
        speaker = str(payload.get("speaker") or user_id).strip() or user_id
        user_text = str(payload.get("user_text") if payload.get("user_text") is not None else payload.get("user_message") or "")
        assistant_reply = str(
            payload.get("assistant_reply")
            if payload.get("assistant_reply") is not None
            else payload.get("bot_reply") or ""
        )
        outside_text = str(payload.get("outside_text") or "")
        channel = str(payload.get("channel") or "private").strip() or "private"
        is_owner = bool(payload.get("is_owner", True))

        if self.repo_engine is not None:
            res = self.repo_engine.after_reply(
                user_id=user_id,
                speaker=speaker,
                user_message=user_text,
                bot_reply=assistant_reply,
                outside_text=outside_text,
                channel=channel,
            )
            grounded = bool(res.is_grounded)
            reason = str(res.grounding_reason or "")
            # Extra defense-in-depth for short ASCII entities (e.g. Go, K8s)
            if grounded and outside_text:
                ascii_ok, ascii_reason = check_grounding(assistant_reply, user_text, outside_text)
                if not ascii_ok:
                    grounded = False
                    reason = ascii_reason
            lint_res = dict(res.lint_result or {})
            if not lint_res.get("alert"):
                local_lint = run_persona_lint(assistant_reply)
                if local_lint["alert"]:
                    lint_res = local_lint
            self.record_after_flags(grounded, bool(lint_res.get("alert")))
            return {
                "is_grounded": grounded,
                "grounding_reason": reason,
                "lint_result": lint_res,
                "stored_facts_count": 1 if grounded and user_text.strip() else 0,
                "cooldown_recorded": bool(res.recorded_phrases) or bool(assistant_reply.strip()),
            }

        out = self.fallback.after_reply(
            user_id=user_id,
            speaker=speaker,
            user_text=user_text,
            assistant_reply=assistant_reply,
            outside_text=outside_text,
            channel=channel,
            is_owner=is_owner,
        )
        self.record_after_flags(bool(out["is_grounded"]), bool(out["lint_result"].get("alert")))
        return out

    def forget(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        book_ids = payload.get("book_ids") or []
        keywords = payload.get("keywords") or []
        reason = str(payload.get("reason") or "webhook_request")
        apply = bool(payload.get("apply", False))
        if not isinstance(book_ids, list) or not isinstance(keywords, list):
            raise ValueError("book_ids and keywords must be lists")
        return self.fallback.forget(book_ids=book_ids, keywords=keywords, reason=reason, apply=apply)

    def sleep(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        sleep_hours = float(payload.get("sleep_hours", 7.5))
        use_ollama = bool(payload.get("use_ollama", False))
        if self.repo_engine is not None:
            res = self.repo_engine.sleep_consolidate(sleep_hours=sleep_hours, use_ollama=use_ollama)
            if isinstance(res, dict) and res.get("ok"):
                return res
        return self.fallback.sleep(sleep_hours=sleep_hours, use_ollama=use_ollama)

    def stats_snapshot(self) -> Dict[str, Any]:
        with self.lock:
            lats = list(self.latencies_ms)
            avg_ms = round(sum(lats) / len(lats), 3) if lats else 0.0
            p95_ms = round(_percentile(lats, 95.0), 3) if lats else 0.0
            return {
                "ok": True,
                "service": "biomimetic-webhook-bridge",
                "version": BRIDGE_VERSION,
                "engine_mode": self.engine_mode,
                "total_requests": self.total_requests,
                "avg_latency_ms": avg_ms,
                "p95_latency_ms": p95_ms,
                "grounding_blocked_count": self.grounding_blocked_count,
                "lint_alert_count": self.lint_alert_count,
                "auth_rejected_count": self.auth_rejected_count,
            }

    def close(self) -> None:
        self.fallback.close()


# ---------------------------------------------------------------------------
# HTTP handler & server factory
# ---------------------------------------------------------------------------

def make_handler(state: BridgeState) -> type[BaseHTTPRequestHandler]:
    class WebhookBridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            sys.stderr.write("[biomimetic-webhook] " + (format % args) + "\n")
            sys.stderr.flush()

        def _send_json(self, code: int, obj: Dict[str, Any], *, close: bool = False) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if close or code == 413:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self) -> bool:
            if not state.api_key:
                return True
            provided = str(self.headers.get("X-Biomimetic-Key") or "")
            if hmac.compare_digest(provided, state.api_key):
                return True
            state.record_auth_reject()
            self._send_json(401, {"ok": False, "error": "unauthorized", "detail": "Invalid or missing X-Biomimetic-Key"})
            return False

        def _read_json(self) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, str]]]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None or str(raw_len).strip() == "":
                return {}, None
            try:
                length = int(raw_len)
            except ValueError:
                return None, (400, "invalid_content_length")
            if length < 0:
                return None, (400, "invalid_content_length")
            if length > MAX_BODY_BYTES:
                # Drain up to 4 MiB so HTTP/1.1 clients reliably read the 413 JSON response
                drain_limit = 4 * MAX_BODY_BYTES
                remaining = min(length, drain_limit)
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 65536))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                return None, (413, "payload_too_large")
            if length == 0:
                return {}, None
            data = self.rfile.read(length)
            try:
                obj = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None, (400, "invalid_json")
            if not isinstance(obj, dict):
                return None, (400, "json_body_must_be_object")
            return obj, None

        def do_GET(self) -> None:  # noqa: N802
            t0 = time.perf_counter()
            path = self.path.split("?", 1)[0]
            if path == "/health":
                check_t0 = time.perf_counter()
                _ = state.fallback.before_reply("health", "health", "", is_owner=False)
                self_ms = round((time.perf_counter() - check_t0) * 1000.0, 3)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "biomimetic-webhook-bridge",
                        "version": BRIDGE_VERSION,
                        "engine_mode": state.engine_mode,
                        "self_check_latency_ms": self_ms,
                    },
                )
                return

            if path == "/v1/hook/stats":
                if not self._check_auth():
                    return
                snap = state.stats_snapshot()
                state.record_request((time.perf_counter() - t0) * 1000.0)
                self._send_json(200, snap)
                return

            self._send_json(404, {"ok": False, "error": "not_found", "path": path})

        def do_POST(self) -> None:  # noqa: N802
            t0 = time.perf_counter()
            path = self.path.split("?", 1)[0]
            known = {
                "/v1/hook/before-reply",
                "/v1/hook/after-reply",
                "/v1/hook/forget",
                "/v1/hook/sleep",
            }
            if path not in known:
                self._send_json(404, {"ok": False, "error": "not_found", "path": path})
                return

            if not self._check_auth():
                return

            payload, err = self._read_json()
            if err is not None:
                code, msg = err
                self._send_json(code, {"ok": False, "error": msg})
                return
            assert payload is not None

            try:
                if path == "/v1/hook/before-reply":
                    result = state.before_reply(payload)
                elif path == "/v1/hook/after-reply":
                    result = state.after_reply(payload)
                elif path == "/v1/hook/forget":
                    result = state.forget(payload)
                else:
                    result = state.sleep(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": "bad_request", "detail": str(exc)})
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"ok": False, "error": "internal_error", "detail": str(exc)})
                return

            state.record_request((time.perf_counter() - t0) * 1000.0)
            self._send_json(200, result)

    return WebhookBridgeHandler


def create_server(
    host: str,
    port: int,
    data_dir: Path,
    *,
    tools_dir: Optional[str] = None,
    api_key: str = "",
) -> Tuple[ThreadingHTTPServer, BridgeState]:
    state = BridgeState(data_dir=data_dir, tools_dir=tools_dir, api_key=api_key)
    server = ThreadingHTTPServer((host, port), make_handler(state))
    return server, state


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Zero-dependency cross-language HTTP Webhook bridge for Biomimetic Memory Engine."
    )
    parser.add_argument("--host", default=os.environ.get("BIOMIMETIC_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("BIOMIMETIC_PORT", "8788")))
    parser.add_argument("--data-dir", default=os.environ.get("BIOMIMETIC_DATA_DIR", "./data"))
    parser.add_argument("--tools-dir", default=os.environ.get("BIOMIMETIC_TOOLS_DIR"))
    parser.add_argument("--api-key", default=os.environ.get("BIOMIMETIC_API_KEY", ""))
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    server, state = create_server(
        host=args.host,
        port=args.port,
        data_dir=Path(args.data_dir),
        tools_dir=args.tools_dir,
        api_key=args.api_key,
    )
    print(
        f"[biomimetic-webhook] listening on {args.host}:{args.port} "
        f"mode={state.engine_mode} auth={'on' if bool(state.api_key) else 'off'}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
