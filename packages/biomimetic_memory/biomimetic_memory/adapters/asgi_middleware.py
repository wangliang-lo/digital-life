#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pure-stdlib zero-dependency ASGI 3.0 middleware for biomimetic memory.

Drop directly into FastAPI / Starlette / Quart with 1 line:

    from adapters.asgi_middleware import BiomimeticASGIMiddleware
    app.add_middleware(BiomimeticASGIMiddleware, data_dir="./agent_data")

Non-target routes pass through with zero body buffering or parsing overhead.
Target JSON POST routes get KV-Cache-friendly prompt injection plus response
headers ``X-Biomimetic-Tail-Chars`` and ``X-Biomimetic-Latency-Ms``.
"""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

DEFAULT_STATIC_PREFIX_RULES = (
    "【对话与记忆铁律（静态前缀，保持不变以命中 KV Cache）】\n"
    "1. 只依据对方亲口说过的话和【最新状态】回答，绝不把外部转发文章当成本人经历。\n"
    "2. 若事实发生变更（含此前状态），以最新状态为准，可自然提及变化，不要生硬报账。\n"
    "3. 记不清就直接说记不清，不编造细节；不装客服、不说教、不用「作为一个AI」腔。\n"
    "4. 括号内提示词（如防复读软提示）仅作行为参考，绝不要原样念给对方听。"
)


@dataclass
class _FallbackBeforeReply:
    static_prefix_rules: str
    dynamic_tail: str
    attention_decision: dict[str, Any] = field(default_factory=dict)
    telemetry: dict[str, Any] = field(default_factory=dict)


class _FallbackASGIEngine:
    def __init__(
        self,
        data_dir: Path | str,
        max_budget_chars: int = 450,
        attention_shadow: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.max_budget_chars = int(max_budget_chars)
        self.attention_shadow = bool(attention_shadow)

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
                    w = str(word).strip().casefold()
                    if w:
                        keywords.append(w)
        return keywords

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
        _ = (message, channel, outside_text)
        tail = ""
        facts_db = self.data_dir / "bitemporal_facts.db"
        if is_owner and facts_db.exists() and self.max_budget_chars > 0:
            con = sqlite3.connect(f"file:{facts_db.resolve().as_posix()}?mode=ro", uri=True)
            try:
                cols = {r[1] for r in con.execute("PRAGMA table_info(facts)").fetchall()}
                if cols:
                    rows = con.execute(
                        "SELECT predicate, value FROM facts "
                        "WHERE valid_to IS NULL AND subject = ? "
                        "ORDER BY valid_from DESC, id DESC LIMIT 10",
                        (speaker or user_id,),
                    ).fetchall()
                    keywords = self._pending_keywords()
                    lines = ["【最新状态】"]
                    total = len(lines[0])
                    for pred, val in rows:
                        line = f"- {pred}: {val}"
                        if keywords and any(k in line.casefold() for k in keywords):
                            continue
                        if total + len(line) + 1 > self.max_budget_chars:
                            break
                        lines.append(line)
                        total += len(line) + 1
                    if len(lines) > 1:
                        tail = "\n".join(lines)
            except sqlite3.Error:
                tail = ""
            finally:
                con.close()
        return _FallbackBeforeReply(
            static_prefix_rules=DEFAULT_STATIC_PREFIX_RULES,
            dynamic_tail=tail,
            attention_decision={"decision": "llm", "effective": "llm", "shadow": self.attention_shadow},
            telemetry={"total_chars": len(tail), "budget_chars": self.max_budget_chars, "mode": "asgi_fallback"},
        )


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
    return _FallbackASGIEngine(
        data_dir=target_dir,
        max_budget_chars=max_budget_chars,
        attention_shadow=enable_shadow_gate,
    )


def _headers_to_dict(raw_headers: list[tuple[bytes, bytes]] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in raw_headers or []:
        try:
            out[k.decode("latin-1").lower()] = v.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
    return out


def _replace_header(
    raw_headers: list[tuple[bytes, bytes]],
    name: bytes,
    value: bytes,
) -> list[tuple[bytes, bytes]]:
    lower = name.lower()
    kept = [(k, v) for k, v in raw_headers if k.lower() != lower]
    kept.append((lower, value))
    return kept


def _inject_messages(
    messages: list[dict[str, Any]],
    static_prefix_rules: str,
    dynamic_tail: str,
    max_budget_chars: int,
) -> tuple[list[dict[str, Any]], int]:
    sys_parts: list[str] = []
    dialogue: list[dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role") or "")
        content = msg.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if role == "system":
            if text.strip():
                sys_parts.append(text.strip())
        else:
            dialogue.append(dict(msg))
    if static_prefix_rules.strip():
        sys_parts.append(static_prefix_rules.strip())
    static_prefix = "\n\n".join(sys_parts)
    capped_tail = str(dynamic_tail or "").strip()
    if max_budget_chars >= 0 and len(capped_tail) > max_budget_chars:
        capped_tail = capped_tail[:max_budget_chars].rstrip()

    out: list[dict[str, Any]] = []
    if static_prefix:
        out.append({"role": "system", "content": static_prefix})
    if dialogue and str(dialogue[-1].get("role")) == "user":
        out.extend(dialogue[:-1])
        if capped_tail:
            out.append({"role": "system", "content": capped_tail})
        out.append(dialogue[-1])
    else:
        out.extend(dialogue)
        if capped_tail:
            out.append({"role": "system", "content": capped_tail})
    return out, len(capped_tail)


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if str(msg.get("role")) == "user":
            content = msg.get("content")
            return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return ""


def _parse_bool(value: str, default: bool = True) -> bool:
    cleaned = str(value or "").strip().lower()
    if not cleaned:
        return default
    return cleaned not in ("0", "false", "no", "off")


ASGIApp = Callable[
    [dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], Callable[[dict[str, Any]], Awaitable[None]]],
    Awaitable[None],
]


class BiomimeticASGIMiddleware:
    """Zero-dependency ASGI 3.0 middleware injecting biomimetic memory on target POST routes."""

    def __init__(
        self,
        app: ASGIApp,
        engine: Any | None = None,
        data_dir: Path | str | None = None,
        target_path: str = "/v1/chat/completions",
        max_budget_chars: int = 450,
        enable_shadow_gate: bool = False,
    ) -> None:
        self.app = app
        self.target_path = str(target_path or "/v1/chat/completions")
        self.max_budget_chars = int(max_budget_chars)
        self._engine = _resolve_engine(
            engine=engine,
            data_dir=data_dir,
            max_budget_chars=self.max_budget_chars,
            enable_shadow_gate=enable_shadow_gate,
        )

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if (
            scope.get("type") != "http"
            or str(scope.get("method", "")).upper() != "POST"
            or str(scope.get("path", "")) != self.target_path
        ):
            await self.app(scope, receive, send)
            return

        t0 = time.perf_counter()
        chunks: list[bytes] = []
        while True:
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "http.disconnect":
                return
            body_part = message.get("body", b"")
            if body_part:
                chunks.append(body_part)
            if not message.get("more_body", False):
                break
        raw_body = b"".join(chunks)

        modified_body = raw_body
        tail_chars = 0
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = None

        if isinstance(payload, dict) and isinstance(payload.get("messages"), list):
            req_headers = _headers_to_dict(scope.get("headers"))
            user_id = req_headers.get("x-biomimetic-user") or "default"
            speaker = req_headers.get("x-biomimetic-speaker") or user_id
            channel = req_headers.get("x-biomimetic-channel") or "private"
            is_owner = _parse_bool(req_headers.get("x-biomimetic-owner", "true"), default=True)
            outside_text = req_headers.get("x-biomimetic-outside-text") or ""

            user_msg = _last_user_text(payload["messages"])
            pre = self._engine.before_reply(
                user_id,
                speaker,
                user_msg,
                channel=channel,
                is_owner=is_owner,
                outside_text=outside_text,
            )
            new_messages, tail_chars = _inject_messages(
                payload["messages"],
                static_prefix_rules=str(getattr(pre, "static_prefix_rules", DEFAULT_STATIC_PREFIX_RULES)),
                dynamic_tail=str(getattr(pre, "dynamic_tail", "")),
                max_budget_chars=self.max_budget_chars,
            )
            payload["messages"] = new_messages
            modified_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        new_scope = dict(scope)
        scope_headers = list(scope.get("headers") or [])
        scope_headers = _replace_header(scope_headers, b"content-length", str(len(modified_body)).encode("ascii"))
        new_scope["headers"] = scope_headers

        body_sent = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": modified_body, "more_body": False}
            return {"type": "http.disconnect"}

        async def wrapped_send(event: dict[str, Any]) -> None:
            if event.get("type") == "http.response.start":
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                headers = list(event.get("headers") or [])
                headers = _replace_header(headers, b"x-biomimetic-tail-chars", str(tail_chars).encode("ascii"))
                headers = _replace_header(headers, b"x-biomimetic-latency-ms", f"{elapsed_ms:.2f}".encode("ascii"))
                event = dict(event)
                event["headers"] = headers
            await send(event)

        await self.app(new_scope, replay_receive, wrapped_send)
