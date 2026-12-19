#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖 OpenAI-Compatible Memory Proxy（biomimetic_openai_proxy.py）。

基于纯标准库 http.server.ThreadingHTTPServer，零代码插入 SillyTavern & 任意聊天 Bot：
- GET  /health
- POST /v1/chat/completions（保 KV Cache 静态前缀重排 + 450 字动态尾块 + 透传 Authorization + after_reply 体检）
- POST /v1/biomimetic/sleep
- GET  /v1/biomimetic/stats
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from biomimetic_sdk import (  # noqa: E402
    BiomimeticMemoryEngine,
    to_openai_messages,
)


class ProxyState:
    """线程安全的代理运行指标统计。"""

    def __init__(self, engine: BiomimeticMemoryEngine, upstream_url: str, *, shadow_gate: bool = True) -> None:
        self.engine = engine
        self.upstream_url = upstream_url.rstrip("/")
        self.shadow_gate = bool(shadow_gate)
        self._lock = threading.Lock()
        self.total_requests = 0
        self.skipped_requests = 0
        self.prefix_stable_count = 0
        self.last_static_prefix: str | None = None
        self.lint_verdicts: dict[str, int] = {"PASS": 0, "WARN": 0, "FAIL": 0}
        self.cooldown_suppressed_count = 0

    def record_before(self, static_prefix: str, telemetry: dict[str, Any], skipped: bool) -> None:
        with self._lock:
            self.total_requests += 1
            if skipped:
                self.skipped_requests += 1
            if self.last_static_prefix is None or self.last_static_prefix == static_prefix:
                self.prefix_stable_count += 1
            self.last_static_prefix = static_prefix
            for s in (telemetry.get("suppressed_blocks") or []):
                if "cooldown_suppress:" in str(s.get("reason") or ""):
                    self.cooldown_suppressed_count += 1

    def record_after(self, verdict: str) -> None:
        v = str(verdict or "PASS").upper()
        with self._lock:
            self.lint_verdicts[v] = self.lint_verdicts.get(v, 0) + 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = self.total_requests
            stable_rate = round(self.prefix_stable_count / total, 4) if total else 1.0
            return {
                "ok": True,
                "total_requests": total,
                "skipped_requests": self.skipped_requests,
                "static_prefix_stable_rate": stable_rate,
                "lint_verdicts": dict(self.lint_verdicts),
                "cooldown_suppressed_count": self.cooldown_suppressed_count,
                "data_dir": str(self.engine.data_dir),
            }


def _extract_user_and_persona(messages: list[dict[str, Any]]) -> tuple[str, str, list[dict[str, str]]]:
    persona_parts: list[str] = []
    history: list[dict[str, str]] = []
    last_user_msg = ""
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "")
        content = str(m.get("content") or "")
        if role == "system":
            if content.strip():
                persona_parts.append(content.strip())
        elif role in ("user", "assistant"):
            history.append({"role": role, "content": content})
    if history and history[-1]["role"] == "user":
        last_user_msg = history.pop()["content"]
    return "\n\n".join(persona_parts), last_user_msg, history


def _extract_assistant_text(resp_body: dict[str, Any]) -> str:
    choices = resp_body.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    msg = choices[0].get("message") or {}
    if isinstance(msg, dict) and msg.get("content") is not None:
        return str(msg.get("content"))
    return str(choices[0].get("text") or "")


def _forward_upstream(
    upstream_url: str,
    payload: dict[str, Any],
    auth_header: str,
    timeout: float = 60.0,
) -> tuple[int, dict[str, Any]]:
    target = upstream_url
    if not target.endswith("/chat/completions"):
        if target.endswith("/v1"):
            target = target + "/chat/completions"
        else:
            target = target + "/v1/chat/completions"

    headers = {"Content-Type": "application/json"}
    if auth_header:
        headers["Authorization"] = auth_header

    req = urllib.request.Request(
        target,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            return int(resp.status), json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            err_obj = json.loads(raw)
        except json.JSONDecodeError:
            err_obj = {"error": raw or str(exc)}
        return int(exc.code), err_obj


def make_handler(state: ProxyState) -> type[BaseHTTPRequestHandler]:
    class BiomimeticProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            sys.stderr.write("[biomimetic-proxy] " + (format % args) + "\n")
            sys.stderr.flush()

        def _send_json(self, code: int, obj: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, str(v))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="ignore")
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {}

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {
                    "ok": True,
                    "service": "biomimetic-openai-proxy",
                    "data_dir": str(state.engine.data_dir),
                })
                return
            if path == "/v1/biomimetic/stats":
                self._send_json(200, state.snapshot())
                return
            self._send_json(404, {"error": "not_found", "path": path})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/v1/biomimetic/sleep":
                body = self._read_json_body()
                res = state.engine.sleep_consolidate(
                    sleep_hours=float(body.get("sleep_hours", 7.5)),
                    use_ollama=bool(body.get("use_ollama", False)),
                )
                self._send_json(200, res)
                return

            if path != "/v1/chat/completions":
                self._send_json(404, {"error": "not_found", "path": path})
                return

            t0 = time.perf_counter()
            try:
                body = self._read_json_body()
            except json.JSONDecodeError as exc:
                self._send_json(400, {"error": "invalid_json", "detail": str(exc)})
                return

            raw_messages = body.get("messages")
            if not isinstance(raw_messages, list):
                self._send_json(400, {"error": "messages must be a list"})
                return

            import urllib.parse as _urlparse  # noqa: PLC0415

            meta = body.get("biomimetic") if isinstance(body.get("biomimetic"), dict) else {}
            user_id = _urlparse.unquote(str(self.headers.get("X-Biomimetic-User") or meta.get("user_id") or body.get("user") or "default")).strip()
            speaker = _urlparse.unquote(str(self.headers.get("X-Biomimetic-Speaker") or meta.get("speaker") or user_id)).strip()
            channel = _urlparse.unquote(str(self.headers.get("X-Biomimetic-Channel") or meta.get("channel") or "private")).strip()
            owner_raw = self.headers.get("X-Biomimetic-Owner")
            if owner_raw is not None:
                is_owner = str(owner_raw).strip().lower() not in ("0", "false", "no")
            elif "is_owner" in meta:
                is_owner = bool(meta["is_owner"])
            else:
                is_owner = True

            system_persona, last_user_msg, history = _extract_user_and_persona(raw_messages)

            pre = state.engine.before_reply(
                user_id=user_id,
                speaker=speaker,
                message=last_user_msg,
                channel=channel,
                is_owner=is_owner,
            )

            eff = str(pre.attention_decision.get("effective") or "llm")
            if (not state.shadow_gate) and eff == "skip":
                state.record_before(pre.static_prefix_rules, pre.telemetry, skipped=True)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                self._send_json(
                    200,
                    {
                        "id": "biomimetic-skip",
                        "object": "chat.completion",
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": ""}, "finish_reason": "stop"}
                        ],
                        "biomimetic_skipped": True,
                    },
                    extra_headers={
                        "X-Biomimetic-Tail-Chars": "0",
                        "X-Biomimetic-Lint-Verdict": "SKIP",
                        "X-Biomimetic-Latency-Ms": str(elapsed_ms),
                    },
                )
                return

            state.record_before(pre.static_prefix_rules, pre.telemetry, skipped=False)

            # 保 KV Cache 注入：静态前缀始终置顶，dynamic_tail 紧贴 user 消息前
            rewritten = to_openai_messages(
                pre,
                last_user_msg,
                history=history,
                system_persona=system_persona,
            )
            upstream_payload = dict(body)
            upstream_payload["messages"] = rewritten
            upstream_payload["stream"] = False

            auth = str(self.headers.get("Authorization") or "")
            status_code, upstream_resp = _forward_upstream(
                state.upstream_url,
                upstream_payload,
                auth_header=auth,
            )

            lint_verdict = "PASS"
            if status_code == 200:
                reply_text = _extract_assistant_text(upstream_resp)
                post = state.engine.after_reply(
                    user_id=user_id,
                    speaker=speaker,
                    user_message=last_user_msg,
                    bot_reply=reply_text,
                    channel=channel,
                )
                lint_verdict = str(post.lint_result.get("verdict") or "PASS")
                state.record_after(lint_verdict)

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._send_json(
                status_code,
                upstream_resp,
                extra_headers={
                    "X-Biomimetic-Tail-Chars": str(pre.telemetry.get("total_chars", 0)),
                    "X-Biomimetic-Lint-Verdict": lint_verdict,
                    "X-Biomimetic-Latency-Ms": str(elapsed_ms),
                },
            )

    return BiomimeticProxyHandler


def create_proxy_server(
    host: str,
    port: int,
    *,
    data_dir: Path,
    upstream_url: str,
    max_budget_chars: int = 450,
    shadow_gate: bool = True,
) -> ThreadingHTTPServer:
    engine = BiomimeticMemoryEngine(
        data_dir=Path(data_dir),
        config={
            "max_budget_chars": int(max_budget_chars),
            "attention_shadow": bool(shadow_gate),
        },
    )
    state = ProxyState(engine, upstream_url=upstream_url, shadow_gate=shadow_gate)
    return ThreadingHTTPServer((host, int(port)), make_handler(state))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Biomimetic OpenAI-Compatible Memory Proxy")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8765, help="监听端口")
    parser.add_argument("--data-dir", required=True, help="数据目录路径")
    parser.add_argument("--upstream", required=True, help="上游 OpenAI-Compatible 服务地址")
    parser.add_argument("--max-budget-chars", type=int, default=450, help="动态尾块预算字数")
    parser.add_argument("--active-gate", action="store_true", help="启用主动沉默闸门（默认 shadow）")
    args = parser.parse_args(argv)

    srv = create_proxy_server(
        args.host,
        args.port,
        data_dir=Path(args.data_dir),
        upstream_url=args.upstream,
        max_budget_chars=args.max_budget_chars,
        shadow_gate=not args.active_gate,
    )
    sys.stderr.write(
        "[biomimetic-proxy] listening on " + args.host + ":" + str(args.port) + "\n"
    )
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
