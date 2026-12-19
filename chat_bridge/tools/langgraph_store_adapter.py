#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LangGraph BaseStore 兼容鸭子类型适配器（langgraph_store_adapter.py）。

无需 import langgraph，纯 Python 标准库实现：
- put / get / search / delete / list_namespaces
- before_node / after_node 节点钩子
将 namespace 映射到 (user_id, speaker)，底层接入 SQLite + BiomimeticMemoryEngine
双时态事实账本、防污染守卫与软遗忘。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from biomimetic_sdk import (  # noqa: E402
    BiomimeticMemoryEngine,
    _check_grounding,
)


def _now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now().astimezone()
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="seconds")


def _ns_to_str(namespace: tuple[str, ...]) -> str:
    return "/".join(str(x).strip() for x in namespace if str(x).strip())


def _str_to_ns(ns_str: str) -> tuple[str, ...]:
    if not ns_str:
        return ()
    return tuple(p for p in ns_str.split("/") if p)


def _ns_to_identity(namespace: tuple[str, ...]) -> tuple[str, str]:
    parts = [str(x).strip() for x in namespace if str(x).strip()]
    if not parts:
        return "default", "default"
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], parts[1]


@dataclass
class StoreItem:
    """兼容 LangGraph Item 的轻量鸭子类型数据对象。"""

    namespace: tuple[str, ...]
    key: str
    value: dict[str, Any]
    created_at: str
    updated_at: str


class BiomimeticLangGraphStore:
    """兼容 LangGraph BaseStore 的零依赖 SQLite + 仿生护栏存储适配器。"""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        db_path: Path | str | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.engine = BiomimeticMemoryEngine(data_dir=data_dir, db_path=db_path, config=config)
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
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_kv_ns_deleted ON kv_store(namespace, deleted)"
            )
            con.commit()
        finally:
            con.close()

    def _sync_fact_if_present(
        self,
        subject: str,
        key: str,
        value: dict[str, Any],
        now_iso: str,
    ) -> None:
        """若 value 含 predicate/text 字段，同步写入 bitemporal_facts.db（自动封口旧值）。"""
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
    ) -> StoreItem | None:
        """写入键值对；若提供 outside_text 则执行防污染校验，污染项拒绝写入返回 None。"""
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
        return StoreItem(
            namespace=tuple(namespace),
            key=k,
            value=val_dict,
            created_at=created_at,
            updated_at=now_iso,
        )

    def get(self, namespace: tuple[str, ...], key: str) -> StoreItem | None:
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
        return StoreItem(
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
    ) -> list[StoreItem]:
        prefix = _ns_to_str(namespace_prefix)
        con = sqlite3.connect(self.store_db)
        try:
            if prefix:
                rows = con.execute(
                    "SELECT namespace, key, value_json, created_at, updated_at FROM kv_store "
                    "WHERE deleted = 0 AND (namespace = ? OR namespace LIKE ?) "
                    "ORDER BY updated_at DESC",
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
        out: list[StoreItem] = []
        for ns_s, k, v_json, c_at, u_at in rows:
            if q and (q not in k) and (q not in v_json):
                continue
            out.append(StoreItem(
                namespace=_str_to_ns(str(ns_s)),
                key=str(k),
                value=json.loads(v_json),
                created_at=str(c_at),
                updated_at=str(u_at),
            ))
            if len(out) >= max(1, int(limit)):
                break
        return out

    def delete(self, namespace: tuple[str, ...], key: str) -> bool:
        """软删除（deleted=1），并同步将关联的活跃双时态事实封口为 forgotten。"""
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

    # ---- LangGraph Node 钩子 ----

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
