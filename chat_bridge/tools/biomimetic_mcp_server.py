#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖标准 MCP stdio JSON-RPC 2.0 Server（biomimetic_mcp_server.py）。

直插 OpenClaw / OpenFish / Cursor / Antigravity / Claude Desktop：
- 严格通过 sys.stdin / sys.stdout 传输 JSON-RPC 2.0 行协议；
- 所有诊断日志严格输出到 sys.stderr，绝不污染 stdout 流；
- 暴露 6 个工具：
  1. biomimetic_before_reply
  2. biomimetic_after_reply
  3. biomimetic_soft_forget
  4. biomimetic_inspect
  5. biomimetic_sleep_consolidate
  6. biomimetic_enqueue_redaction
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from biomimetic_sdk import (  # noqa: E402
    BiomimeticMemoryEngine,
    to_mcp_tool_schemas,
)

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "biomimetic-memory-engine"
SERVER_VERSION = "1.0.0"


def _log(msg: str) -> None:
    sys.stderr.write("[biomimetic-mcp] " + str(msg) + "\n")
    sys.stderr.flush()


def _try_import(name: str) -> Any:
    try:
        return __import__(name)
    except Exception:  # noqa: BLE001
        return None


_memory_governance = _try_import("memory_governance")


def get_tool_schemas() -> list[dict[str, Any]]:
    """复用 biomimetic_sdk.to_mcp_tool_schemas() 并补齐治理工具 schema。"""
    base = list(to_mcp_tool_schemas())
    existing = {t.get("name") for t in base}

    extra: list[dict[str, Any]] = [
        {
            "name": "biomimetic_soft_forget",
            "description": "对指定记忆/主题执行透明软遗忘（默认 dry_run=True 预览，apply=True 实际执行并联动清理边）。",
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
            "description": "只读返回当前记忆快照：双时态当前有效事实、情绪余波与可用文件状态。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "default": "", "description": "可选：按主体过滤双时态事实"},
                    "limit": {"type": "integer", "default": 20},
                },
            },
        },
    ]
    for tool in extra:
        if tool["name"] not in existing:
            base.append(tool)
    return base


def _read_current_facts_ro(facts_db: Path, subject: str = "", limit: int = 20) -> list[dict[str, Any]]:
    if not facts_db.exists():
        return []
    uri = "file:" + facts_db.resolve().as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(facts)").fetchall()}
        if not cols:
            return []
        if subject.strip():
            rows = con.execute(
                "SELECT id, subject, predicate, value, valid_from, source_quote "
                "FROM facts WHERE valid_to IS NULL AND subject = ? "
                "ORDER BY valid_from DESC, id DESC LIMIT ?",
                (subject.strip(), max(1, int(limit))),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT id, subject, predicate, value, valid_from, source_quote "
                "FROM facts WHERE valid_to IS NULL "
                "ORDER BY valid_from DESC, id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _read_json_safe(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:  # noqa: BLE001
        return default


def _handle_soft_forget(engine: BiomimeticMemoryEngine, args: dict[str, Any]) -> dict[str, Any]:
    target_id = str(args.get("target_id") or "").strip()
    if not target_id:
        return {"ok": False, "error": "target_id is required"}
    reason = str(args.get("reason") or "user_requested")
    do_apply = bool(args.get("apply", False))
    dry_run = bool(args.get("dry_run", not do_apply))
    if do_apply:
        dry_run = False

    if (
        _memory_governance is not None
        and hasattr(_memory_governance, "soft_forget")
        and engine.db_path is not None
        and engine.db_path.exists()
        and target_id.isdigit()
    ):
        try:
            res = _memory_governance.soft_forget(
                engine.db_path,
                [int(target_id)],
                reason=reason,
                data_dir=engine.data_dir,
                dry_run=dry_run,
            )
            if isinstance(res, dict):
                return {"ok": True, "dry_run": dry_run, "result": res}
        except Exception as exc:  # noqa: BLE001
            _log("memory_governance.soft_forget fallback: " + str(exc))

    # 纯标准库兜底软遗忘：预览/清理 bitemporal_facts.db + memory_links.jsonl 命中项
    facts_db = engine.data_dir / "bitemporal_facts.db"
    links_path = engine.data_dir / "memory_links.jsonl"
    matched_fact_ids: list[int] = []
    if facts_db.exists():
        con = sqlite3.connect(facts_db)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(facts)").fetchall()}
            if cols:
                rows = con.execute(
                    "SELECT id, subject, predicate, value FROM facts WHERE valid_to IS NULL"
                ).fetchall()
                for rid, subj, pred, val in rows:
                    if target_id == str(rid) or target_id in f"{subj} {pred} {val}":
                        matched_fact_ids.append(int(rid))
                if not dry_run and matched_fact_ids:
                    placeholders = ",".join("?" for _ in matched_fact_ids)
                    con.execute(
                        "UPDATE facts SET valid_to = 'forgotten' WHERE id IN (" + placeholders + ")",
                        matched_fact_ids,
                    )
                    con.commit()
        finally:
            con.close()

    matched_links = 0
    if links_path.exists():
        lines = links_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        kept_lines: list[str] = []
        for ln in lines:
            if not ln.strip():
                continue
            if target_id in ln:
                matched_links += 1
            else:
                kept_lines.append(ln)
        if not dry_run and matched_links > 0:
            tmp = links_path.with_suffix(".jsonl.tmp")
            tmp.write_text(("\n".join(kept_lines) + "\n") if kept_lines else "", encoding="utf-8")
            tmp.replace(links_path)

    return {
        "ok": True,
        "dry_run": dry_run,
        "target_id": target_id,
        "reason": reason,
        "matched_fact_ids": matched_fact_ids,
        "removed_links" if not dry_run else "matched_links": matched_links,
    }


def _handle_inspect(engine: BiomimeticMemoryEngine, args: dict[str, Any]) -> dict[str, Any]:
    subject = str(args.get("subject") or "")
    limit = max(1, min(100, int(args.get("limit", 20))))
    facts = _read_current_facts_ro(engine.data_dir / "bitemporal_facts.db", subject=subject, limit=limit)
    residue = _read_json_safe(engine.data_dir / "emotional_residue.json", {})
    impressions = _read_json_safe(engine.data_dir / "social_impressions.json", {})
    weekly = _read_json_safe(engine.data_dir / "weekly_milestones" / "latest.json", {})
    return {
        "ok": True,
        "data_dir": str(engine.data_dir),
        "current_facts_count": len(facts),
        "current_facts": facts,
        "emotional_residue": residue.get("items", {}) if isinstance(residue, dict) else {},
        "social_contacts": list((impressions.get("contacts") or {}).keys()) if isinstance(impressions, dict) else [],
        "latest_week_id": weekly.get("week_id", "") if isinstance(weekly, dict) else "",
    }


def call_tool(engine: BiomimeticMemoryEngine, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    args = arguments if isinstance(arguments, dict) else {}
    if name == "biomimetic_before_reply":
        res = engine.before_reply(
            user_id=str(args.get("user_id") or "default"),
            speaker=str(args.get("speaker") or "user"),
            message=str(args.get("message") or ""),
            channel=str(args.get("channel") or "private"),
            is_owner=bool(args.get("is_owner", True)),
            outside_text=str(args.get("outside_text") or ""),
            prior_memory_texts=args.get("prior_memory_texts"),
        )
        return {
            "static_prefix_rules": res.static_prefix_rules,
            "dynamic_tail": res.dynamic_tail,
            "attention_decision": res.attention_decision,
            "telemetry": res.telemetry,
        }
    if name == "biomimetic_after_reply":
        res = engine.after_reply(
            user_id=str(args.get("user_id") or "default"),
            speaker=str(args.get("speaker") or "user"),
            user_message=str(args.get("user_message") or ""),
            bot_reply=str(args.get("bot_reply") or ""),
            outside_text=str(args.get("outside_text") or ""),
            channel=str(args.get("channel") or "private"),
        )
        return {
            "is_grounded": res.is_grounded,
            "grounding_reason": res.grounding_reason,
            "recorded_phrases": res.recorded_phrases,
            "emotion_updated": res.emotion_updated,
            "lint_result": res.lint_result,
        }
    if name == "biomimetic_enqueue_redaction":
        return engine.enqueue_redaction(
            book_ids=args.get("book_ids"),
            keywords=args.get("keywords"),
            reason=str(args.get("reason") or "user_request"),
        )
    if name == "biomimetic_soft_forget":
        return _handle_soft_forget(engine, args)
    if name == "biomimetic_inspect":
        return _handle_inspect(engine, args)
    if name == "biomimetic_sleep_consolidate":
        return engine.sleep_consolidate(
            sleep_hours=float(args.get("sleep_hours", 7.5)),
            use_ollama=bool(args.get("use_ollama", False)),
        )
    raise KeyError("Unknown tool: " + str(name))


def handle_jsonrpc_message(
    engine: BiomimeticMemoryEngine,
    msg: dict[str, Any],
) -> dict[str, Any] | None:
    """处理单条 JSON-RPC 2.0 消息；通知类消息（无 id）返回 None。"""
    msg_id = msg.get("id")
    method = str(msg.get("method") or "")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    # 通知消息无需回复
    if method == "notifications/initialized" or msg_id is None:
        return None

    try:
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"tools": get_tool_schemas()},
            }
        if method == "tools/call":
            t_name = str(params.get("name") or "")
            t_args = params.get("arguments")
            payload = call_tool(engine, t_name, t_args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
                    ],
                    "isError": False,
                },
            }
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": "Method not found: " + method},
        }
    except KeyError as exc:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32602, "message": str(exc)},
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32603, "message": str(exc)},
        }


def serve_stdio(engine: BiomimeticMemoryEngine) -> int:
    _log("MCP stdio server started, data_dir=" + str(engine.data_dir))
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error: " + str(exc)},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(msg, dict):
            continue
        resp = handle_jsonrpc_message(engine, msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Biomimetic Memory Engine MCP stdio Server")
    parser.add_argument("--data-dir", required=True, help="数据目录路径")
    parser.add_argument("--db-path", default="", help="可选：SQLite 主库路径")
    parser.add_argument("--max-budget-chars", type=int, default=450, help="动态尾块最大字数预算")
    args = parser.parse_args(argv)

    engine = BiomimeticMemoryEngine(
        data_dir=Path(args.data_dir),
        db_path=Path(args.db_path) if args.db_path else None,
        config={"max_budget_chars": int(args.max_budget_chars)},
    )
    return serve_stdio(engine)


if __name__ == "__main__":
    sys.exit(main())
