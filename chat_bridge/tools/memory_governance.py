#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""记忆透明化与可控遗忘治理引擎（纯 Python 标准库，0 外部 API 成本）。

功能：
1. inspect_memory_timeline：全程 ?mode=ro 只读打开，动态探查 PRAGMA table_info(books)；
2. soft_forget / restore_forgotten：默认 dry_run=True 预览，只做软标记 status='suppressed'，
   绝不 DELETE / VACUUM / REINDEX，并把 prev_status 写入只追加的 governance_audit.jsonl；
3. build_transparency_report：汇总 books、her_opinions.jsonl、relationship_ledger.json、
   hippocampus_retention.json 与最近 5 条审计记录，输出 (dict, markdown)；
4. CLI 支持：--inspect / --forget --ids ... [--apply] / --restore --ids ... / --report。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
AUDIT_FILENAME = "governance_audit.jsonl"
MAX_EXCERPT_CHARS = 120


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    p = Path(db_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"数据库不存在: {p}")
    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def _probe_books_cols(con: sqlite3.Connection) -> dict[str, str | None]:
    cols = {row[1] for row in con.execute("PRAGMA table_info(books)").fetchall()}
    if not cols:
        return {}

    def pick(*names: str) -> str | None:
        for nm in names:
            if nm in cols:
                return nm
        return None

    return {
        "id": pick("id", "rowid"),
        "text": pick("content", "text", "body", "summary", "memory", "title"),
        "created_at": pick("created_at", "at", "ts", "updated_at"),
        "status": pick("status", "state"),
        "source": pick("source", "origin", "channel"),
        "mv": pick("mv", "importance", "weight", "salience"),
    }


def _append_audit(audit_dir: Path, entry: dict[str, Any]) -> None:
    d = Path(audit_dir)
    d.mkdir(parents=True, exist_ok=True)
    audit_path = d / AUDIT_FILENAME
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _read_audit(audit_dir: Path) -> list[dict[str, Any]]:
    audit_path = Path(audit_dir) / AUDIT_FILENAME
    if not audit_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in audit_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                rows.append(obj)
        except json.JSONDecodeError:
            continue
    return rows


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_redaction_entries(data_dir: Path) -> list[dict[str, Any]]:
    path = Path(data_dir) / "redact_queue.jsonl"
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def enqueue_redaction(
    data_dir: Path,
    book_ids: list[int] | None = None,
    keywords: list[str] | None = None,
    reason: str = "user_request",
    now: datetime | None = None,
) -> dict[str, Any]:
    """只追加待抹除队列，不打开数据库，也不触碰当前热库。"""
    ids: set[int] = set()
    for value in book_ids or []:
        try:
            book_id = int(value)
        except (TypeError, ValueError):
            continue
        if book_id > 0:
            ids.add(book_id)
    words: list[str] = []
    seen_words: set[str] = set()
    for value in keywords or []:
        word = str(value or "").strip()
        if word and word not in seen_words:
            words.append(word)
            seen_words.add(word)
    row = {
        "queue_id": uuid.uuid4().hex,
        "enqueued_at": _now_local(now).isoformat(timespec="seconds"),
        "book_ids": sorted(ids),
        "keywords": words,
        "reason": str(reason or "user_request"),
        "status": "pending",
    }
    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "redact_queue.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return row


def list_pending_redactions(data_dir: Path) -> list[dict[str, Any]]:
    return [row for row in _read_redaction_entries(data_dir) if row.get("status") == "pending"]


def flush_redaction_queue(
    db_path: Path,
    data_dir: Path,
    *,
    dry_run: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """预览或统一执行延迟抹除；只有显式 dry_run=False 才写库和队列。"""
    entries = _read_redaction_entries(data_dir)
    pending = [row for row in entries if row.get("status") == "pending"]
    ids = sorted({
        int(book_id)
        for row in pending
        for book_id in (row.get("book_ids") or [])
        if str(book_id).isdigit() and int(book_id) > 0
    })
    keyword_only = [row for row in pending if not row.get("book_ids")]
    result: dict[str, Any] = {
        "dry_run": bool(dry_run),
        "pending_count": len(pending),
        "flushed_count": 0,
        "book_ids": ids,
        "keyword_only_count": len(keyword_only),
    }
    if dry_run or not pending:
        return result

    ref_now = _now_local(now)
    stamp = ref_now.isoformat(timespec="seconds")
    soft_result = soft_forget(
        Path(db_path), Path(data_dir), ids,
        reason="redact_queue", dry_run=False, now=ref_now,
    ) if ids else {"matched": 0, "updated": 0, "records": []}
    for row in pending:
        row["flushed_at"] = stamp
        if row.get("book_ids"):
            row["status"] = "flushed"
            action = "redact_queue_flush"
        else:
            row["status"] = "flushed_keyword_only"
            action = "redact_keyword_only"
        _append_audit(Path(data_dir), {
            "at": stamp,
            "action": action,
            "queue_id": str(row.get("queue_id") or ""),
            "book_ids": row.get("book_ids") or [],
            "keywords": row.get("keywords") or [],
            "reason": str(row.get("reason") or "user_request"),
        })
    _atomic_write_text(
        Path(data_dir) / "redact_queue.jsonl",
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in entries),
    )
    result.update({
        "flushed_count": len(pending),
        "matched_count": int(soft_result.get("matched") or 0),
        "updated_count": int(soft_result.get("updated") or 0),
        "soft_forget": soft_result,
    })
    return result


def _cleanup_forgotten_sidecars(audit_dir: Path, forgotten_ids: list[int]) -> dict[str, Any]:
    """软遗忘后清理 memory_links.jsonl 与 hippocampus_retention.json 中的僵尸引用。

    两个副产物各自独立 try/except；文件不存在或只读时静默跳过，不影响软遗忘主流程。
    """
    result: dict[str, Any] = {"links_removed": 0, "retention_removed": 0, "errors": []}
    forgotten = {int(x) for x in forgotten_ids}
    if not forgotten:
        return result
    base = Path(audit_dir)

    links_path = base / "memory_links.jsonl"
    if links_path.exists():
        try:
            kept_lines: list[str] = []
            removed = 0
            for line in links_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    kept_lines.append(s)
                    continue
                if isinstance(obj, dict):
                    try:
                        u = int(obj.get("src_id"))
                        v = int(obj.get("dst_id"))
                    except (TypeError, ValueError):
                        kept_lines.append(s)
                        continue
                    if u in forgotten or v in forgotten:
                        removed += 1
                        continue
                kept_lines.append(s)
            if removed:
                _atomic_write_text(
                    links_path,
                    ("\n".join(kept_lines) + "\n") if kept_lines else "",
                )
            result["links_removed"] = removed
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"memory_links:{type(exc).__name__}")

    retention_path = base / "hippocampus_retention.json"
    if retention_path.exists():
        try:
            payload = json.loads(retention_path.read_text(encoding="utf-8", errors="ignore"))
            items = payload.get("items") if isinstance(payload, dict) else None
            if isinstance(items, dict):
                removed_ids: list[int] = []
                for mid in forgotten:
                    key = str(mid)
                    if key in items:
                        del items[key]
                        removed_ids.append(mid)
                if removed_ids:
                    counts = {"vivid": 0, "fading": 0, "dormant": 0}
                    for info in items.values():
                        tier = str(info.get("tier") or "") if isinstance(info, dict) else ""
                        if tier in counts:
                            counts[tier] += 1
                    payload["summary"] = counts
                    payload["total"] = len(items)
                    _atomic_write_text(
                        retention_path,
                        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    )
                result["retention_removed"] = len(removed_ids)
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"hippocampus_retention:{type(exc).__name__}")
    return result


def _count_jsonl_safe(path: Path) -> int:
    if not path.exists():
        return 0
    count = 0
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip():
                count += 1
    except OSError:
        return 0
    return count


def inspect_memory_timeline(
    db_path: Path,
    *,
    keyword: str = "",
    source: str = "",
    include_suppressed: bool = False,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """只读浏览 books 记忆时间线，支持关键词/来源过滤与隐藏 suppressed。"""
    if limit <= 0:
        return []
    con = _connect_ro(db_path)
    try:
        cmap = _probe_books_cols(con)
        if not cmap or not cmap["text"]:
            return []

        c_id = cmap["id"] or "rowid"
        c_text = cmap["text"]
        c_at = cmap["created_at"] or "''"
        c_status = cmap["status"]
        c_src = cmap["source"]
        c_mv = cmap["mv"]

        where: list[str] = []
        params: list[Any] = []

        if c_status and not include_suppressed:
            where.append(f"COALESCE({c_status}, 'active') != 'suppressed'")
        if keyword.strip():
            where.append(f"{c_text} LIKE ?")
            params.append(f"%{keyword.strip()}%")
        if source.strip() and c_src:
            where.append(f"{c_src} = ?")
            params.append(source.strip())

        status_expr = c_status if c_status else "'active'"
        src_expr = c_src if c_src else "''"
        mv_expr = c_mv if c_mv else "0"
        sql = (
            f"SELECT {c_id} AS _id, {c_at} AS _created_at, "
            f"{status_expr} AS _status, "
            f"{src_expr} AS _source, "
            f"{mv_expr} AS _mv, "
            f"{c_text} AS _text FROM books"
        )
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY _id DESC LIMIT ?"
        params.append(int(limit))

        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()

    results: list[dict[str, Any]] = []
    for r in rows:
        raw_text = str(r["_text"] or "").strip().replace("\n", " ")
        excerpt = raw_text if len(raw_text) <= MAX_EXCERPT_CHARS else (raw_text[: MAX_EXCERPT_CHARS - 1] + "…")
        results.append({
            "id": int(r["_id"]),
            "created_at": str(r["_created_at"] or ""),
            "status": str(r["_status"] or "active"),
            "source": str(r["_source"] or ""),
            "mv": float(r["_mv"] or 0.0),
            "excerpt": excerpt,
        })
    return results


def soft_forget(
    db_path: Path,
    audit_dir: Path,
    memory_ids: list[int],
    *,
    reason: str = "user_requested",
    dry_run: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """安全可控遗忘：默认 dry_run=True 预览；apply 时仅将 status 设为 'suppressed'。"""
    ids = sorted({int(x) for x in memory_ids})
    ref_now = _now_local(now)
    stamp = ref_now.isoformat(timespec="seconds")

    if not ids:
        return {"dry_run": dry_run, "matched": 0, "updated": 0, "records": []}

    p = Path(db_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"数据库不存在: {p}")

    placeholders = ",".join("?" for _ in ids)
    if dry_run:
        con = _connect_ro(p)
        try:
            cmap = _probe_books_cols(con)
            if not cmap or not cmap["text"]:
                return {"dry_run": True, "matched": 0, "updated": 0, "records": []}
            c_id = cmap["id"] or "rowid"
            c_status = cmap["status"]
            c_text = cmap["text"]
            status_expr = c_status if c_status else "'active'"
            sql = (
                f"SELECT {c_id} AS _id, "
                f"{status_expr} AS _status, "
                f"{c_text} AS _text FROM books WHERE {c_id} IN ({placeholders})"
            )
            rows = con.execute(sql, ids).fetchall()
        finally:
            con.close()

        preview = [
            {
                "id": int(r["_id"]),
                "prev_status": str(r["_status"] or "active"),
                "target_status": "suppressed",
                "excerpt": str(r["_text"] or "").strip()[:60],
            }
            for r in rows
        ]
        return {"dry_run": True, "matched": len(preview), "updated": 0, "records": preview}

    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    try:
        cmap = _probe_books_cols(con)
        if not cmap or not cmap["status"]:
            raise RuntimeError("books 表缺少 status/state 列，拒绝执行软遗忘")
        c_id = cmap["id"] or "rowid"
        c_status = cmap["status"]
        c_text = cmap["text"] or "''"

        rows = con.execute(
            f"SELECT {c_id} AS _id, COALESCE({c_status}, 'active') AS _status, {c_text} AS _text "
            f"FROM books WHERE {c_id} IN ({placeholders})",
            ids,
        ).fetchall()

        audit_entries: list[dict[str, Any]] = []
        updated = 0
        for r in rows:
            mid = int(r["_id"])
            prev_status = str(r["_status"] or "active")
            if prev_status == "suppressed":
                continue
            con.execute(
                f"UPDATE books SET {c_status} = 'suppressed' WHERE {c_id} = ?",
                (mid,),
            )
            updated += 1
            entry = {
                "at": stamp,
                "action": "soft_forget",
                "memory_id": mid,
                "prev_status": prev_status,
                "new_status": "suppressed",
                "reason": str(reason or "user_requested"),
                "excerpt": str(r["_text"] or "").strip()[:60],
            }
            audit_entries.append(entry)
        con.commit()
    finally:
        con.close()

    for entry in audit_entries:
        _append_audit(audit_dir, entry)

    # 软遗忘联动清理副产物：斩断 memory_links 引用与 retention 僵尸条目
    sidecar_cleanup = _cleanup_forgotten_sidecars(
        audit_dir, [int(e["memory_id"]) for e in audit_entries]
    )
    return {
        "dry_run": False,
        "matched": len(rows),
        "updated": updated,
        "records": audit_entries,
        "sidecar_cleanup": sidecar_cleanup,
    }


def restore_forgotten(
    db_path: Path,
    audit_dir: Path,
    memory_ids: list[int],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """从 governance_audit.jsonl 查回 prev_status（默认 'active'）并还原。"""
    ids = sorted({int(x) for x in memory_ids})
    ref_now = _now_local(now)
    stamp = ref_now.isoformat(timespec="seconds")
    if not ids:
        return {"restored": 0, "records": []}

    # 查找每条记忆最近一次 soft_forget 时的 prev_status
    prev_map: dict[int, str] = {}
    for row in _read_audit(audit_dir):
        if row.get("action") == "soft_forget" and row.get("memory_id") is not None:
            try:
                prev_map[int(row["memory_id"])] = str(row.get("prev_status") or "active")
            except (TypeError, ValueError):
                continue

    p = Path(db_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"数据库不存在: {p}")

    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    try:
        cmap = _probe_books_cols(con)
        if not cmap or not cmap["status"]:
            raise RuntimeError("books 表缺少 status/state 列，无法执行恢复")
        c_id = cmap["id"] or "rowid"
        c_status = cmap["status"]

        audit_entries: list[dict[str, Any]] = []
        restored = 0
        for mid in ids:
            target_status = prev_map.get(mid, "active")
            cur = con.execute(
                f"SELECT COALESCE({c_status}, 'active') AS _status FROM books WHERE {c_id} = ?",
                (mid,),
            ).fetchone()
            if cur is None:
                continue
            current_status = str(cur["_status"] or "active")
            con.execute(
                f"UPDATE books SET {c_status} = ? WHERE {c_id} = ?",
                (target_status, mid),
            )
            restored += 1
            audit_entries.append({
                "at": stamp,
                "action": "restore",
                "memory_id": mid,
                "prev_status": current_status,
                "new_status": target_status,
                "reason": "user_restore",
            })
        con.commit()
    finally:
        con.close()

    for entry in audit_entries:
        _append_audit(audit_dir, entry)

    return {"restored": restored, "records": audit_entries}


def build_transparency_report(
    db_path: Path,
    data_dir: Path,
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any], str]:
    """全程只读生成记忆透明度总览报表（结构化 dict + Markdown）。"""
    ref_now = _now_local(now)
    cutoff_30d = (ref_now - timedelta(days=30)).date().isoformat()
    base = Path(data_dir)

    total_books = 0
    by_status: dict[str, int] = {}
    recent_30d = 0

    if Path(db_path).exists():
        con = _connect_ro(db_path)
        try:
            cmap = _probe_books_cols(con)
            if cmap:
                c_status = cmap["status"]
                c_at = cmap["created_at"]
                total_books = int(con.execute("SELECT COUNT(*) FROM books").fetchone()[0] or 0)
                if c_status:
                    for st, cnt in con.execute(
                        f"SELECT COALESCE({c_status}, 'active'), COUNT(*) FROM books GROUP BY 1"
                    ).fetchall():
                        by_status[str(st)] = int(cnt or 0)
                else:
                    by_status = {"active": total_books}
                if c_at:
                    recent_30d = int(
                        con.execute(
                            f"SELECT COUNT(*) FROM books WHERE substr({c_at}, 1, 10) >= ?",
                            (cutoff_30d,),
                        ).fetchone()[0]
                        or 0
                    )
        finally:
            con.close()

    opinions_count = _count_jsonl_safe(base / "her_opinions.jsonl")
    rel_ledger = _read_json_safe(base / "relationship_ledger.json")
    people_count = len(rel_ledger.get("people") or {}) if isinstance(rel_ledger.get("people"), dict) else 0

    retention_snap = _read_json_safe(base / "hippocampus_retention.json")
    retention_summary = retention_snap.get("summary") if isinstance(retention_snap.get("summary"), dict) else {}

    audits = _read_audit(base)
    recent_audits = audits[-5:]

    report = {
        "generated_at": ref_now.isoformat(timespec="seconds"),
        "books_total": total_books,
        "books_by_status": by_status,
        "books_recent_30d": recent_30d,
        "opinions_count": opinions_count,
        "relationship_people_count": people_count,
        "retention_summary": retention_summary,
        "recent_audits": recent_audits,
    }

    status_str = " / ".join(f"{k}: {v}" for k, v in sorted(by_status.items())) or "无数据"
    ret_str = (
        f"vivid={retention_summary.get('vivid', 0)}, "
        f"fading={retention_summary.get('fading', 0)}, "
        f"dormant={retention_summary.get('dormant', 0)}"
        if retention_summary
        else "尚未生成快照"
    )
    lines = [
        "# 小鱼记忆透明度总览报表",
        f"- 生成时间：{report['generated_at']}",
        f"- 主记忆库（books）总数：{total_books}（近 30 天新增 {recent_30d} 条）",
        f"- 状态分布：{status_str}",
        f"- 原话观点账本（her_opinions.jsonl）：{opinions_count} 条",
        f"- 非数值关系账本（relationship_ledger.json）：{people_count} 位联系人",
        f"- 海马体保留率分层：{ret_str}",
        "",
        "## 最近治理审计（最多 5 条）",
    ]
    if recent_audits:
        for a in recent_audits:
            lines.append(
                f"- [{a.get('at', '')}] {a.get('action', '')} id={a.get('memory_id', '')} "
                f"({a.get('prev_status', '')} → {a.get('new_status', '')}) {a.get('reason', '')}"
            )
    else:
        lines.append("- （暂无软遗忘/恢复操作记录）")

    return report, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="记忆透明化与可控遗忘治理引擎")
    parser.add_argument("--db", default=str(DEFAULT_DATA_DIR / "xiaoyu.db"))
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--keyword", default="")
    parser.add_argument("--source", default="")
    parser.add_argument("--include-suppressed", action="store_true")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--forget", action="store_true")
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--ids", type=int, nargs="*", default=[])
    parser.add_argument("--reason", default="user_requested")
    parser.add_argument("--apply", action="store_true", help="真正执行软遗忘（默认 dry-run）")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    data_dir = Path(args.data_dir)

    if args.inspect:
        items = inspect_memory_timeline(
            db_path,
            keyword=args.keyword,
            source=args.source,
            include_suppressed=args.include_suppressed,
            limit=args.limit,
        )
        print(json.dumps(items, ensure_ascii=False, indent=2))
    elif args.forget:
        res = soft_forget(db_path, data_dir, args.ids, reason=args.reason, dry_run=not args.apply)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.restore:
        res = restore_forgotten(db_path, data_dir, args.ids)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _, md = build_transparency_report(db_path, data_dir)
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
