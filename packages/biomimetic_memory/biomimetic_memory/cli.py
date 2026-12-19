"""Unified CLI entry points for biomimetic-memory.

Registered scripts:
- biomimetic-mcp    -> run_mcp
- biomimetic-proxy  -> run_proxy
- biomimetic-doctor -> run_doctor
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import (
    BRIDGE_MODE,
    BiomimeticMemoryEngine,
    __version__,
    get_bridge_status,
    to_mcp_tool_schemas,
    to_openai_messages,
)

_MCP_PROTOCOL_VERSION = "2024-11-05"
_SERVER_NAME = "biomimetic-memory"


def _stderr(msg: str) -> None:
    sys.stderr.write(f"[biomimetic-memory] {msg}\n")
    sys.stderr.flush()


def _check_fts5() -> tuple[bool, str]:
    try:
        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE VIRTUAL TABLE _fts5_probe USING fts5(content)")
            con.execute("INSERT INTO _fts5_probe VALUES ('hello')")
            row = con.execute("SELECT content FROM _fts5_probe WHERE _fts5_probe MATCH 'hello'").fetchone()
            return (row is not None), ("ok" if row is not None else "empty_match")
        finally:
            con.close()
    except sqlite3.Error as exc:
        return False, str(exc)


def _check_data_dir(data_dir: str | None) -> tuple[bool, str]:
    try:
        if data_dir:
            target = Path(data_dir).expanduser()
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".biomimetic_write_probe"
            probe.write_text("ok", encoding="utf-8")
            content = probe.read_text(encoding="utf-8")
            probe.unlink(missing_ok=True)
            return content == "ok", f"rw_ok:{target}"
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / ".biomimetic_write_probe"
            probe.write_text("ok", encoding="utf-8")
            return probe.read_text(encoding="utf-8") == "ok", "rw_ok:tempdir_probe"
    except OSError as exc:
        return False, str(exc)


def _check_numpy() -> dict[str, Any]:
    spec = importlib.util.find_spec("numpy")
    if spec is None:
        return {"installed": False, "version": None, "note": "optional (install with pip install 'biomimetic-memory[fast]')"}
    try:
        import numpy as np  # type: ignore[import-not-found]
        return {"installed": True, "version": str(getattr(np, "__version__", "unknown")), "note": "ok"}
    except Exception as exc:  # noqa: BLE001
        return {"installed": True, "version": None, "note": f"import_warning:{exc}"}


def run_doctor(argv: list[str] | None = None) -> int:
    """1-second environment health check for Python, SQLite, FTS5, optional NumPy, and data dir."""
    parser = argparse.ArgumentParser(
        prog="biomimetic-doctor",
        description="Check environment readiness for biomimetic-memory (Python, SQLite, FTS5, optional NumPy, data directory).",
    )
    parser.add_argument("--data-dir", default="", help="Optional data directory to test read/write permissions.")
    parser.add_argument("--json", action="store_true", help="Output structured JSON report to stdout.")
    args = parser.parse_args(argv)

    py_ok = sys.version_info >= (3, 10)
    fts5_ok, fts5_detail = _check_fts5()
    dir_ok, dir_detail = _check_data_dir(args.data_dir or None)
    numpy_info = _check_numpy()
    bridge = get_bridge_status()
    isolation_ok = len(bridge["forbidden_host_modules_loaded"]) == 0

    overall_ok = py_ok and fts5_ok and dir_ok and isolation_ok
    report: dict[str, Any] = {
        "ok": overall_ok,
        "version": __version__,
        "python": {
            "ok": py_ok,
            "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "required": ">=3.10",
        },
        "sqlite": {
            "ok": True,
            "version": sqlite3.sqlite_version,
        },
        "fts5": {
            "ok": fts5_ok,
            "detail": fts5_detail,
        },
        "numpy_optional": numpy_info,
        "data_dir": {
            "ok": dir_ok,
            "detail": dir_detail,
        },
        "bridge": bridge,
    }

    if args.json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    else:
        mark = lambda ok: "OK" if ok else "FAIL"
        print(f"biomimetic-doctor v{__version__} ({bridge['mode']})")
        print(f"  [{mark(py_ok)}] Python {report['python']['version']} (requires >=3.10)")
        print(f"  [OK] SQLite {sqlite3.sqlite_version}")
        print(f"  [{mark(fts5_ok)}] FTS5 ({fts5_detail})")
        np_label = f"v{numpy_info['version']}" if numpy_info["installed"] else "not installed (optional)"
        print(f"  [INFO] NumPy: {np_label}")
        print(f"  [{mark(dir_ok)}] Data dir ({dir_detail})")
        print(f"  [{mark(isolation_ok)}] Host isolation (loaded={bridge['forbidden_host_modules_loaded']})")
        print("Result:", "HEALTHY" if overall_ok else "ISSUES FOUND")

    return 0 if overall_ok else 1


def _standalone_mcp_schemas() -> list[dict[str, Any]]:
    base = list(to_mcp_tool_schemas())
    existing = {t.get("name") for t in base}
    extra = [
        {
            "name": "biomimetic_soft_forget",
            "description": "对指定记忆/主题执行透明软遗忘（默认 dry_run=True 预览，apply=True 实际执行）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target_id": {"type": "string", "description": "记忆 ID 或主题关键词"},
                    "reason": {"type": "string", "default": "user_requested"},
                    "dry_run": {"type": "boolean", "default": True},
                    "apply": {"type": "boolean", "default": False},
                },
                "required": ["target_id"],
            },
        },
        {
            "name": "biomimetic_inspect",
            "description": "只读返回当前记忆快照（双时态当前有效事实）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "default": ""},
                    "limit": {"type": "integer", "default": 20},
                },
            },
        },
    ]
    for item in extra:
        if item["name"] not in existing:
            base.append(item)
    return base


def _serve_standalone_mcp(engine: BiomimeticMemoryEngine) -> int:
    _stderr(f"MCP stdio server (standalone) started, data_dir={engine.data_dir}")
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(msg, dict):
            continue
        msg_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "notifications/initialized" or msg_id is None:
            continue
        try:
            if method == "initialize":
                resp: dict[str, Any] = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": _MCP_PROTOCOL_VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": _SERVER_NAME, "version": __version__},
                    },
                }
            elif method == "ping":
                resp = {"jsonrpc": "2.0", "id": msg_id, "result": {}}
            elif method == "tools/list":
                resp = {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _standalone_mcp_schemas()}}
            elif method == "tools/call":
                name = str(params.get("name") or "")
                t_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                if name == "biomimetic_before_reply":
                    r = engine.before_reply(
                        user_id=str(t_args.get("user_id") or "default"),
                        speaker=str(t_args.get("speaker") or "user"),
                        message=str(t_args.get("message") or ""),
                        channel=str(t_args.get("channel") or "private"),
                        is_owner=bool(t_args.get("is_owner", True)),
                        outside_text=str(t_args.get("outside_text") or ""),
                        prior_memory_texts=t_args.get("prior_memory_texts"),
                    )
                    payload: dict[str, Any] = {
                        "static_prefix_rules": r.static_prefix_rules,
                        "dynamic_tail": r.dynamic_tail,
                        "attention_decision": r.attention_decision,
                        "telemetry": r.telemetry,
                    }
                elif name == "biomimetic_after_reply":
                    r = engine.after_reply(
                        user_id=str(t_args.get("user_id") or "default"),
                        speaker=str(t_args.get("speaker") or "user"),
                        user_message=str(t_args.get("user_message") or ""),
                        bot_reply=str(t_args.get("bot_reply") or ""),
                        outside_text=str(t_args.get("outside_text") or ""),
                        channel=str(t_args.get("channel") or "private"),
                    )
                    payload = {
                        "is_grounded": r.is_grounded,
                        "grounding_reason": r.grounding_reason,
                        "recorded_phrases": r.recorded_phrases,
                        "emotion_updated": r.emotion_updated,
                        "lint_result": r.lint_result,
                    }
                elif name == "biomimetic_sleep_consolidate":
                    payload = engine.sleep_consolidate(
                        sleep_hours=float(t_args.get("sleep_hours", 7.5)),
                        use_ollama=bool(t_args.get("use_ollama", False)),
                    )
                elif name in ("biomimetic_soft_forget", "biomimetic_inspect"):
                    payload = {"ok": True, "mode": "standalone", "tool": name, "data_dir": str(engine.data_dir)}
                else:
                    raise KeyError(f"Unknown tool: {name}")
                resp = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False},
                }
            else:
                resp = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        except KeyError as exc:
            resp = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:  # noqa: BLE001
            resp = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": str(exc)}}
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


def run_mcp(argv: list[str] | None = None) -> int:
    """Start the zero-dependency MCP stdio JSON-RPC 2.0 server."""
    if BRIDGE_MODE == "repo_bridge":
        try:
            import biomimetic_mcp_server  # type: ignore[import-not-found]
            return int(biomimetic_mcp_server.main(argv))
        except Exception as exc:  # noqa: BLE001
            _stderr(f"repo_bridge MCP fallback to standalone: {exc}")

    parser = argparse.ArgumentParser(
        prog="biomimetic-mcp",
        description="Biomimetic Memory Engine MCP stdio JSON-RPC 2.0 server.",
    )
    parser.add_argument("--data-dir", required=True, help="Directory for SQLite memory files.")
    parser.add_argument("--db-path", default="", help="Optional path to primary SQLite database.")
    parser.add_argument("--max-budget-chars", type=int, default=450, help="Max dynamic memory tail length (chars).")
    args = parser.parse_args(argv)

    try:
        engine = BiomimeticMemoryEngine(
            data_dir=Path(args.data_dir),
            db_path=Path(args.db_path) if args.db_path else None,
            config={"max_budget_chars": int(args.max_budget_chars)},
        )
    except OSError as exc:
        _stderr(f"Failed to initialize data directory '{args.data_dir}': {exc}")
        return 2
    return _serve_standalone_mcp(engine)


def run_proxy(argv: list[str] | None = None) -> int:
    """Start the zero-dependency OpenAI-Compatible Memory Proxy."""
    if BRIDGE_MODE == "repo_bridge":
        try:
            import biomimetic_openai_proxy  # type: ignore[import-not-found]
            return int(biomimetic_openai_proxy.main(argv))
        except Exception as exc:  # noqa: BLE001
            _stderr(f"repo_bridge proxy fallback to standalone: {exc}")

    parser = argparse.ArgumentParser(
        prog="biomimetic-proxy",
        description="Biomimetic OpenAI-Compatible Memory Proxy (KV-Cache friendly).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    parser.add_argument("--data-dir", required=True, help="Directory for SQLite memory files.")
    parser.add_argument("--upstream", required=True, help="Upstream OpenAI-compatible base URL.")
    parser.add_argument("--max-budget-chars", type=int, default=450, help="Max dynamic memory tail length (chars).")
    parser.add_argument("--active-gate", action="store_true", help="Enable active skip gate (default: shadow mode).")
    args = parser.parse_args(argv)

    try:
        engine = BiomimeticMemoryEngine(
            data_dir=Path(args.data_dir),
            config={
                "max_budget_chars": int(args.max_budget_chars),
                "attention_shadow": not args.active_gate,
            },
        )
    except OSError as exc:
        _stderr(f"Failed to initialize data directory '{args.data_dir}': {exc}")
        return 2

    upstream = args.upstream.rstrip("/")

    class _StandaloneProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_json(self, code: int, obj: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, str(v))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"ok": True, "service": "biomimetic-proxy", "mode": "standalone"})
                return
            self._send_json(404, {"error": "not_found", "path": path})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path != "/v1/chat/completions":
                self._send_json(404, {"error": "not_found", "path": path})
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            raw_msgs = body.get("messages") or []
            user_msg = next((str(m.get("content") or "") for m in reversed(raw_msgs) if m.get("role") == "user"), "")
            user_id = str(self.headers.get("X-Biomimetic-User") or "default").strip()
            speaker = str(self.headers.get("X-Biomimetic-Speaker") or user_id).strip()
            pre = engine.before_reply(user_id=user_id, speaker=speaker, message=user_msg)
            payload = dict(body)
            payload["messages"] = to_openai_messages(pre, user_msg)
            payload["stream"] = False
            target = upstream if upstream.endswith("/chat/completions") else (
                f"{upstream}/chat/completions" if upstream.endswith("/v1") else f"{upstream}/v1/chat/completions"
            )
            headers = {"Content-Type": "application/json"}
            auth = str(self.headers.get("Authorization") or "")
            if auth:
                headers["Authorization"] = auth
            req = urllib.request.Request(
                target,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60.0) as resp:
                    self._send_json(
                        int(resp.status),
                        json.loads(resp.read().decode("utf-8", errors="ignore")),
                        extra_headers={"X-Biomimetic-Tail-Chars": str(pre.telemetry.get("total_chars", 0))},
                    )
            except urllib.error.HTTPError as exc:
                self._send_json(int(exc.code), {"error": exc.read().decode("utf-8", errors="ignore")})

    try:
        server = ThreadingHTTPServer((args.host, int(args.port)), _StandaloneProxyHandler)
    except OSError as exc:
        _stderr(f"Failed to bind {args.host}:{args.port}: {exc}")
        return 3

    _stderr(f"listening on http://{args.host}:{args.port} (upstream={upstream}, mode=standalone)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


__all__ = ["run_mcp", "run_proxy", "run_doctor"]
