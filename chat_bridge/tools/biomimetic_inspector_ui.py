#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline zero-dependency interactive Biomimetic Memory Inspector UI.

Single-file Python stdlib HTTP server (ThreadingHTTPServer) serving a modern,
adaptive dark/light HTML/CSS/JS sandbox with zero external CDN dependencies.
Runs strictly inside an isolated temporary or user-specified sandbox directory
and never touches any production database.

Endpoints:
  GET  /
  GET  /api/health
  POST /api/demo/grounding
  POST /api/demo/lint
  POST /api/demo/turn
  POST /api/demo/enqueue-redact
  POST /api/demo/reset
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


UI_VERSION = "1.0.0"
MAX_BODY_BYTES = 1 * 1024 * 1024
DEFAULT_BUDGET_CHARS = 450
HERE = Path(__file__).resolve().parent

DEFAULT_STATIC_PREFIX_RULES = (
    "【对话与记忆铁律（静态前缀，保持不变以命中 KV Cache）】\n"
    "1. 只依据对方亲口说过的话和【最新状态】回答，绝不把外部转发文章当成本人经历。\n"
    "2. 若事实发生变更（含此前状态），以最新状态为准，可自然提及变化，不要生硬报账。\n"
    "3. 记不清就直接说记不清，不编造细节；不装客服、不说教、不用「作为一个AI」腔。\n"
    "4. 括号内提示词（如防复读软提示）仅作行为参考，绝不要原样念给对方听。"
)

_GROUNDING_CJK = re.compile(r"[\u4e00-\u9fff]")
_GROUNDING_ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_+#-]*")
_GROUNDING_FORWARD = re.compile(r"(转发|转帖|文章|链接|网页|新闻|标题|帖子|看到一篇|书评|推荐一篇|blog|article|forwarded|post)")
_GROUNDING_CONFIRM = re.compile(r"(我确实|我亲口|我自己|我已经|我就是|我现在|我也爱|我改喝|戒了|确认|确实在用|really|myself|i switched|i use|i drink)")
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

_FALLBACK_LINT_RULES: List[Tuple[str, str, re.Pattern[str], int]] = [
    ("S01", "service", re.compile(r"作为(一个|一名)?(AI|人工智能|语言模型|大模型|智能助手|聊天助手|聊天机器人|虚拟助手|数字助手)", re.I), 3),
    ("S02", "service", re.compile(r"当然(可以|没问题)[！!，,]?\s*(以下|下面|这是|我来|让我)", re.I), 3),
    ("S03", "service", re.compile(r"(以下|下面)(是|为)(你|您)?(整理|准备|规划|列出|提供|生成|撰写|写好|总结|翻译|推荐)的?", re.I), 3),
    ("S05", "service", re.compile(r"(有什么|有啥|有没有什么)(我)?(可以|能|需要)(帮|为)(你|您)(做|忙|的|吗)", re.I), 3),
    ("S07", "service", re.compile(r"希望(这|以上|这些|这个|我的回答|我的建议|能)(对你|对您|能够|可以)?有(所)?帮助", re.I), 3),
    ("S08", "service", re.compile(r"如果(你|您)(还有|有)(其他|其它|任何|更多)(问题|需要|想法|要求)", re.I), 2),
    ("S17", "service", re.compile(r"抱歉|对不起|不好意思"), 1),
    ("S23", "service", re.compile(r"^\s*(?:THOUGHT|思考)\s*[:：]", re.M | re.I), 3),
    ("T01", "therapist", re.compile(r"我(能|可以)?理解你的(感受|心情|想法|处境)|没关系我理解你"), 3),
    ("T02", "therapist", re.compile(r"你的(感受|情绪|心情|这种想法)是(完全)?(合理|正常|可以理解|值得被看见)的"), 3),
    ("T07", "therapist", re.compile(r"建议你|不妨(试试|考虑)|试着(去)?(放松|接纳|调整)|可以尝试"), 1),
    ("L01", "structured", re.compile(r"^\s*(\d+[.、)）]|[一二三四五六七八九十]+[、.])\s*\S", re.M), 2),
    ("L02", "structured", re.compile(r"^\s*[-*•]\s+\S", re.M), 2),
    ("L04", "structured", re.compile(r"总结如下|综上所述|总而言之|总的来说|归纳如下|小结[:：]"), 3),
    ("L05", "structured", re.compile(r"首先[，,]|其次[，,]|再次[，,]|最后[，,](我想|我们|建议)"), 2),
    ("P05", "performative", re.compile(r"虽然我(只是|是|运行在|基于|依赖|不是).{0,20}(AI|程序|代码|模型|语言模型).{0,20}但", re.I), 3),
]

_SENT_SPLIT = re.compile(r"[。！？!?\n]+")
_CLAUSE_SPLIT = re.compile(r"[，,、；;。！？!?\n]+")
_LIST_LINE = re.compile(r"^\s*(\d+[.、)）]|[一二三四五六七八九十]+[、.]|[-*•])\s*\S", re.M)


def _sha256_prefix(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _normalize_grounding(text: str) -> str:
    s = str(text or "").lower()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)


def _norm_plain(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _ngrams(text: str, n: int = 2) -> set[str]:
    if len(text) < n:
        return {text} if text else set()
    return {text[i : i + n] for i in range(len(text) - n + 1)}


def _ascii_content_words(text: str) -> set[str]:
    return {
        w for w in _GROUNDING_ASCII_WORD.findall(str(text or "").lower())
        if len(w) >= 2 and w not in _GROUNDING_EN_STOPWORDS
    }


def _ascii_word_present(word: str, vocab: set[str]) -> bool:
    if word in vocab or word + "s" in vocab or word + "es" in vocab:
        return True
    return len(word) > 3 and word.endswith("s") and word[:-1] in vocab


def _fallback_is_grounded(candidate: str, own_text: str, outside_text: str = "") -> Tuple[bool, str]:
    if not str(outside_text or "").strip():
        return True, "no_outside_text"
    cand_norm = _normalize_grounding(candidate)
    if not cand_norm:
        return True, "empty_candidate"
    out_norm = _normalize_grounding(outside_text)
    if not out_norm:
        return True, "no_outside_text"
    own_norm = _normalize_grounding(own_text)

    if 1 <= len(cand_norm) <= 2 and cand_norm in out_norm and cand_norm not in own_norm:
        return False, "short_entity_outside_only"

    if not _GROUNDING_CJK.search(str(candidate or "")):
        cand_words = _ascii_content_words(candidate)
        if cand_words:
            own_words = _ascii_content_words(own_text)
            out_words = _ascii_content_words(outside_text)
            own_hits = {w for w in cand_words if _ascii_word_present(w, own_words)}
            out_hits = {w for w in cand_words if _ascii_word_present(w, out_words)}
            if out_hits - own_hits:
                own_wcov = len(own_hits) / len(cand_words)
                out_wcov = len(out_hits) / len(cand_words)
                if own_wcov < 0.5 and out_wcov > own_wcov:
                    return False, "ascii_entity_outside_only"

    # Mixed CN+EN or short ASCII token appearing only in outside_text
    own_low = str(own_text or "").lower()
    out_low = str(outside_text or "").lower()
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9_+#-]{1,12}", str(candidate or "")):
        t = tok.lower()
        if t in _GROUNDING_EN_STOPWORDS:
            continue
        in_out = re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", out_low) is not None
        in_own = re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", own_low) is not None
        if in_out and not in_own:
            return False, f"outside_only_token:{tok}"

    min_run = 3
    for i in range(0, len(cand_norm) - min_run + 1):
        seg = cand_norm[i : i + min_run]
        if seg in out_norm and seg not in own_norm:
            return False, f"outside_only_span:{seg}"

    forwarding = bool(_GROUNDING_FORWARD.search(str(own_text or "").lower()))
    confirmed = bool(_GROUNDING_CONFIRM.search(str(own_text or "").lower()))
    c_bg = _ngrams(cand_norm, 2)
    if c_bg:
        own_cov = len(c_bg & _ngrams(own_norm, 2)) / len(c_bg)
        out_cov = len(c_bg & _ngrams(out_norm, 2)) / len(c_bg)
        if forwarding and not confirmed and out_cov >= own_cov and out_cov > 0:
            return False, "forwarding_unconfirmed_outside_dominant"
        if out_cov >= 0.5 and out_cov > own_cov + 0.15 and own_cov < 0.85:
            return False, "outside_coverage_dominant"

    return True, "grounded_in_own_text"


def _split_bubbles(reply: str) -> List[str]:
    text = str(reply or "")
    bubbles: List[str] = []
    for chunk in text.split("|||"):
        for para in re.split(r"\r?\n\s*\r?\n+", chunk):
            cleaned = para.strip()
            if cleaned:
                bubbles.append(cleaned)
    return bubbles


def _fallback_lint_reply(reply: str, channel: str = "private") -> Dict[str, Any]:
    bubbles = _split_bubbles(reply)
    if not bubbles:
        return {
            "verdict": "PASS",
            "score": 0,
            "hits": [],
            "bubbles": [],
            "metrics": {
                "bubble_count": 0,
                "bubble_chars": [],
                "chars": 0,
                "max_bubble_chars": 0,
                "questions": 0,
                "list_lines": 0,
            },
        }

    turn_text = "\n".join(bubbles)
    hits: List[Dict[str, Any]] = []
    score = 0
    for rid, cat, pat, w in _FALLBACK_LINT_RULES:
        m = pat.search(turn_text)
        if m:
            score += w
            hits.append({"rule": rid, "category": cat, "detail": m.group(0)[:30], "weight": w})

    warn_lim = 30 if "group" in channel else 35
    max_lim = 40 if "group" in channel else 50
    bubble_lens = [len(_norm_plain(b)) for b in bubbles]
    max_len = max(bubble_lens)
    list_lines = len(_LIST_LINE.findall(turn_text))
    questions = len(re.findall(r"[？?]", turn_text))
    max_sents = max((len([s for s in _SENT_SPLIT.split(b) if _norm_plain(s)]) for b in bubbles), default=0)
    max_clauses = max((len([s for s in _CLAUSE_SPLIT.split(b) if _norm_plain(s)]) for b in bubbles), default=0)

    if max_len > max_lim:
        score += 2
        hits.append({"rule": "Q01", "category": "length", "detail": f"单气泡 {max_len} 字 > {max_lim}", "weight": 2})
    elif max_len > warn_lim:
        score += 1
        hits.append({"rule": "Q01", "category": "length", "detail": f"单气泡 {max_len} 字 > {warn_lim}", "weight": 1})

    if len(bubbles) > 4:
        score += 2
        hits.append({"rule": "Q07", "category": "length", "detail": f"单轮 {len(bubbles)} 个气泡 > 4", "weight": 2})
    if max_sents > 3:
        score += 2
        hits.append({"rule": "Q03", "category": "length", "detail": f"单气泡 {max_sents} 句 > 3", "weight": 2})
    if max_clauses > 5:
        score += 1
        hits.append({"rule": "Q04", "category": "length", "detail": f"单气泡 {max_clauses} 个分句 > 5", "weight": 1})
    if questions > 1:
        score += 1
        hits.append({"rule": "Q05", "category": "interview", "detail": f"单轮 {questions} 个问句", "weight": 1})
    if list_lines >= 2:
        score += 3
        hits.append({"rule": "Q06", "category": "structured", "detail": f"{list_lines} 行列表/编号", "weight": 3})

    if score >= 3 or any(h["rule"] in ("S01", "S23", "Q06") for h in hits):
        verdict = "FAIL"
    elif score >= 1:
        verdict = "WARN"
    else:
        verdict = "PASS"

    return {
        "verdict": verdict,
        "score": score,
        "hits": hits,
        "bubbles": bubbles,
        "metrics": {
            "bubble_count": len(bubbles),
            "bubble_chars": bubble_lens,
            "chars": sum(bubble_lens),
            "max_bubble_chars": max_len,
            "questions": questions,
            "list_lines": list_lines,
        },
    }


def _discover_repo_root(explicit_dir: Optional[str] = None) -> Optional[Path]:
    candidates: List[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir).expanduser().resolve())
    env_dir = os.environ.get("BIOMIMETIC_REPO_DIR")
    if env_dir:
        candidates.append(Path(env_dir).expanduser().resolve())

    cur = HERE
    for _ in range(6):
        candidates.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent

    seen: set[Path] = set()
    for cand in candidates:
        if cand in seen or not cand.is_dir():
            continue
        seen.add(cand)
        if (cand / "memory.py").is_file() or (cand / "chat_bridge" / "tools" / "persona_lint.py").is_file():
            return cand
    return None


def _extract_bitemporal_hint(text: str) -> Optional[Tuple[str, str, str]]:
    s = str(text or "").strip()
    if not s:
        return None
    if ("改喝" in s or "戒了" in s) and ("大麦茶" in s):
        return ("用户", "早上饮品", "热大麦茶")
    if ("冰美式" in s) and ("戒了" not in s and "改喝" not in s):
        return ("用户", "早上饮品", "冰美式")
    m = re.search(r"改(?:喝|用|吃)([^\s，。！？!?,.;；]{1,12})", s)
    if m:
        return ("用户", "当前偏好", m.group(1))
    return None


# ---------------------------------------------------------------------------
# Isolated Inspector Engine
# ---------------------------------------------------------------------------

class InspectorState:
    def __init__(
        self,
        data_dir: Path,
        *,
        repo_dir: Optional[str] = None,
        max_budget_chars: int = DEFAULT_BUDGET_CHARS,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.max_budget_chars = int(max_budget_chars)
        self.lock = threading.Lock()
        self.db_path = self.data_dir / "inspector_sandbox.db"
        self.facts_db_path = self.data_dir / "inspector_bitemporal.db"
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

        self._repo_root = _discover_repo_root(repo_dir)
        self._mod_memory: Any = None
        self._mod_lint: Any = None
        self._mod_bitemp: Any = None
        self.static_prefix_rules = DEFAULT_STATIC_PREFIX_RULES
        self.engine_mode = "standalone_fallback"
        self._load_repo_modules()
        self.static_prefix_hash = _sha256_prefix(self.static_prefix_rules)

    def _load_repo_modules(self) -> None:
        if self._repo_root is None:
            return
        root_str = str(self._repo_root)
        tools_dir = self._repo_root / "chat_bridge" / "tools"
        tools_str = str(tools_dir)
        if tools_dir.is_dir() and tools_str not in sys.path:
            sys.path.insert(0, tools_str)
        if root_str not in sys.path:
            sys.path.insert(0, root_str)

        loaded = 0
        try:
            mem = __import__("memory")
            if hasattr(mem, "is_grounded"):
                self._mod_memory = mem
                loaded += 1
        except Exception:
            self._mod_memory = None

        try:
            pl = __import__("persona_lint")
            if hasattr(pl, "lint_reply"):
                self._mod_lint = pl
                loaded += 1
        except Exception:
            self._mod_lint = None

        try:
            bt = __import__("bitemporal_facts")
            if hasattr(bt, "upsert_fact") and hasattr(bt, "query_fact_history"):
                self._mod_bitemp = bt
                loaded += 1
        except Exception:
            self._mod_bitemp = None

        try:
            sdk = __import__("biomimetic_sdk")
            rules = getattr(sdk, "DEFAULT_STATIC_PREFIX_RULES", None)
            if rules:
                self.static_prefix_rules = str(rules)
        except Exception:
            pass

        if loaded > 0:
            self.engine_mode = "repo"

    def _init_db(self) -> None:
        with self.lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_text TEXT NOT NULL,
                    assistant_reply TEXT NOT NULL,
                    outside_text TEXT NOT NULL DEFAULT '',
                    is_grounded INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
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
                    source_quote TEXT DEFAULT ''
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS redact_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    keyword TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def health(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "service": "biomimetic-inspector-ui",
            "version": UI_VERSION,
            "engine_mode": self.engine_mode,
            "modules": {
                "memory_is_grounded": self._mod_memory is not None,
                "persona_lint": self._mod_lint is not None,
                "bitemporal_facts": self._mod_bitemp is not None,
            },
            "isolated_sandbox": True,
            "static_prefix_hash": self.static_prefix_hash[:16],
            "static_prefix_sha256": self.static_prefix_hash,
            "max_budget_chars": self.max_budget_chars,
        }

    def check_grounding(self, candidate: str, own_text: str, outside_text: str) -> Dict[str, Any]:
        t0 = time.perf_counter()
        used = "standalone_fallback"
        if self._mod_memory is not None:
            try:
                ok = bool(self._mod_memory.is_grounded(candidate, own_text, outside_text))
                used = "repo:memory.is_grounded"
                reason = "grounded_in_own_text" if ok else "blocked_by_memory_is_grounded"
            except Exception:
                ok, reason = _fallback_is_grounded(candidate, own_text, outside_text)
        else:
            ok, reason = _fallback_is_grounded(candidate, own_text, outside_text)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "ok": True,
            "is_grounded": ok,
            "decision": "ALLOW" if ok else "BLOCK",
            "reason": reason,
            "backend": used,
            "latency_ms": elapsed_ms,
            "candidate": candidate,
            "own_text": own_text,
            "outside_text": outside_text,
        }

    def lint_reply(self, reply: str, channel: str = "private") -> Dict[str, Any]:
        t0 = time.perf_counter()
        used = "standalone_fallback"
        if self._mod_lint is not None:
            try:
                lr = self._mod_lint.lint_reply(reply, channel=channel)
                bubbles = _split_bubbles(reply)
                if hasattr(self._mod_lint, "strip_internal_markup"):
                    try:
                        bubbles = list(self._mod_lint.strip_internal_markup(reply))
                    except Exception:
                        pass
                res = {
                    "verdict": str(lr.verdict),
                    "score": int(lr.score),
                    "hits": list(lr.hits),
                    "bubbles": bubbles,
                    "metrics": dict(lr.metrics),
                }
                used = "repo:persona_lint.lint_reply"
            except Exception:
                res = _fallback_lint_reply(reply, channel=channel)
        else:
            res = _fallback_lint_reply(reply, channel=channel)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "ok": True,
            "backend": used,
            "latency_ms": elapsed_ms,
            **res,
        }

    def _upsert_fact(self, subject: str, predicate: str, value: str, quote: str) -> Dict[str, Any]:
        now_iso = self._now_iso()
        today = now_iso[:10]
        if self._mod_bitemp is not None:
            try:
                return dict(
                    self._mod_bitemp.upsert_fact(
                        self.facts_db_path,
                        subject,
                        predicate,
                        value,
                        valid_from=today,
                        source_quote=quote,
                        ingested_at=now_iso,
                    )
                )
            except Exception:
                pass

        with self.lock:
            existing = self._conn.execute(
                "SELECT * FROM facts WHERE subject=? AND predicate=? AND valid_to IS NULL ORDER BY id DESC LIMIT 1",
                (subject, predicate),
            ).fetchone()
            if existing is None:
                cur = self._conn.execute(
                    "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, superseded_by, source_quote) "
                    "VALUES (?, ?, ?, ?, NULL, ?, NULL, ?)",
                    (subject, predicate, value, today, now_iso, quote),
                )
                self._conn.commit()
                return {"action": "inserted", "old_id": None, "new_id": int(cur.lastrowid), "old_value": None, "new_value": value}

            old_id = int(existing["id"])
            old_val = str(existing["value"])
            if old_val == value:
                return {"action": "unchanged", "old_id": old_id, "new_id": old_id, "old_value": old_val, "new_value": value}

            cur = self._conn.execute(
                "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, superseded_by, source_quote) "
                "VALUES (?, ?, ?, ?, NULL, ?, NULL, ?)",
                (subject, predicate, value, today, now_iso, quote),
            )
            new_id = int(cur.lastrowid)
            self._conn.execute(
                "UPDATE facts SET valid_to=?, superseded_by=? WHERE id=?",
                (today, new_id, old_id),
            )
            self._conn.commit()
            return {"action": "superseded", "old_id": old_id, "new_id": new_id, "old_value": old_val, "new_value": value}

    def _list_facts(self) -> List[Dict[str, Any]]:
        if self._mod_bitemp is not None and self.facts_db_path.exists():
            try:
                con = sqlite3.connect(str(self.facts_db_path))
                con.row_factory = sqlite3.Row
                try:
                    rows = con.execute("SELECT * FROM facts ORDER BY id ASC").fetchall()
                finally:
                    con.close()
                out: List[Dict[str, Any]] = []
                for r in rows:
                    v_to = r["valid_to"]
                    out.append({
                        "id": int(r["id"]),
                        "subject": str(r["subject"]),
                        "predicate": str(r["predicate"]),
                        "value": str(r["value"]),
                        "valid_from": str(r["valid_from"]),
                        "valid_to": str(v_to) if v_to is not None else None,
                        "ingested_at": str(r["ingested_at"]),
                        "superseded_by": int(r["superseded_by"]) if r["superseded_by"] is not None else None,
                        "source_quote": str(r["source_quote"] or ""),
                        "status": "active" if v_to is None else "superseded",
                    })
                return out
            except Exception:
                pass

        with self.lock:
            rows = self._conn.execute("SELECT * FROM facts ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            v_to = r["valid_to"]
            out.append({
                "id": int(r["id"]),
                "subject": str(r["subject"]),
                "predicate": str(r["predicate"]),
                "value": str(r["value"]),
                "valid_from": str(r["valid_from"]),
                "valid_to": str(v_to) if v_to is not None else None,
                "ingested_at": str(r["ingested_at"]),
                "superseded_by": int(r["superseded_by"]) if r["superseded_by"] is not None else None,
                "source_quote": str(r["source_quote"] or ""),
                "status": "active" if v_to is None else "superseded",
            })
        return out

    def _list_redact_queue(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self._conn.execute("SELECT id, keyword, reason, created_at FROM redact_queue ORDER BY id ASC").fetchall()
        return [
            {
                "id": int(r["id"]),
                "keyword": str(r["keyword"]),
                "reason": str(r["reason"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def _build_dynamic_tail(self) -> Tuple[str, int, int]:
        queue = self._list_redact_queue()
        redacted_kws = [q["keyword"].lower() for q in queue if q["keyword"].strip()]
        facts = self._list_facts()
        with self.lock:
            turns = self._conn.execute(
                "SELECT id, user_text FROM turns WHERE is_grounded=1 ORDER BY id DESC LIMIT 12"
            ).fetchall()

        lines: List[str] = []
        hidden_count = 0

        # Active bitemporal facts first (latest truth)
        for f in reversed(facts):
            if f["status"] != "active":
                continue
            line = f"- 【最新状态】{f['subject']}·{f['predicate']}: {f['value']}"
            if any(kw in line.lower() for kw in redacted_kws):
                hidden_count += 1
                continue
            lines.append(line)

        # Grounded recent turns
        for t in turns:
            content = str(t["user_text"]).strip()
            if not content:
                continue
            line = f"- {content}"
            if any(kw in line.lower() for kw in redacted_kws):
                hidden_count += 1
                continue
            if line not in lines:
                lines.append(line)

        chosen: List[str] = []
        header = "【动态记忆】\n"
        used = len(header)
        for line in lines:
            if used + len(line) + 1 > self.max_budget_chars:
                break
            chosen.append(line)
            used += len(line) + 1

        tail = (header + "\n".join(chosen)) if chosen else ""
        if len(tail) > self.max_budget_chars:
            tail = tail[: self.max_budget_chars]
        return tail, len(tail), hidden_count

    def snapshot(self) -> Dict[str, Any]:
        tail, tail_chars, hidden_count = self._build_dynamic_tail()
        return {
            "static_prefix_rules": self.static_prefix_rules,
            "static_prefix_hash": self.static_prefix_hash[:16],
            "static_prefix_sha256": self.static_prefix_hash,
            "dynamic_memory_tail": tail,
            "tail_chars": tail_chars,
            "max_budget_chars": self.max_budget_chars,
            "hidden_count": hidden_count,
            "facts": self._list_facts(),
            "redact_queue": self._list_redact_queue(),
        }

    def run_turn(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        user_text = str(payload.get("user_text") or payload.get("text") or "").strip()
        assistant_reply = str(payload.get("assistant_reply") or payload.get("reply") or "").strip()
        outside_text = str(payload.get("outside_text") or "").strip()
        candidate = str(payload.get("candidate") or assistant_reply or user_text).strip()
        channel = str(payload.get("channel") or "private").strip() or "private"

        grounding = self.check_grounding(candidate, user_text, outside_text)
        lint = self.lint_reply(assistant_reply, channel=channel) if assistant_reply else {
            "ok": True,
            "verdict": "PASS",
            "score": 0,
            "hits": [],
            "bubbles": [],
            "metrics": {"bubble_count": 0, "bubble_chars": [], "chars": 0, "max_bubble_chars": 0, "questions": 0, "list_lines": 0},
        }

        if user_text or assistant_reply:
            with self.lock:
                self._conn.execute(
                    "INSERT INTO turns (user_text, assistant_reply, outside_text, is_grounded, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user_text, assistant_reply, outside_text, 1 if grounding["is_grounded"] else 0, self._now_iso()),
                )
                self._conn.commit()

        fact_event: Optional[Dict[str, Any]] = None
        if grounding["is_grounded"]:
            subj = str(payload.get("fact_subject") or "").strip()
            pred = str(payload.get("fact_predicate") or "").strip()
            val = str(payload.get("fact_value") or "").strip()
            if subj and pred and val:
                fact_event = self._upsert_fact(subj, pred, val, user_text)
            else:
                hint = _extract_bitemporal_hint(user_text)
                if hint is not None:
                    fact_event = self._upsert_fact(hint[0], hint[1], hint[2], user_text)

        snap = self.snapshot()
        return {
            "ok": True,
            "engine_mode": self.engine_mode,
            "grounding": grounding,
            "lint": lint,
            "fact_event": fact_event,
            **snap,
        }

    def enqueue_redact(self, keyword: str, reason: str = "demo_session_forget") -> Dict[str, Any]:
        kw = str(keyword or "").strip()
        if not kw:
            raise ValueError("keyword cannot be empty")
        with self.lock:
            existing = self._conn.execute(
                "SELECT id FROM redact_queue WHERE lower(keyword)=lower(?)",
                (kw,),
            ).fetchone()
            if existing is None:
                self._conn.execute(
                    "INSERT INTO redact_queue (keyword, reason, created_at) VALUES (?, ?, ?)",
                    (kw, str(reason or "demo_session_forget"), self._now_iso()),
                )
                self._conn.commit()
        snap = self.snapshot()
        return {
            "ok": True,
            "queued_keyword": kw,
            "mode": "deferred_redact_queued",
            **snap,
        }

    def reset(self) -> Dict[str, Any]:
        with self.lock:
            self._conn.execute("DELETE FROM turns")
            self._conn.execute("DELETE FROM facts")
            self._conn.execute("DELETE FROM redact_queue")
            self._conn.commit()
        if self.facts_db_path.exists():
            try:
                self.facts_db_path.unlink()
            except OSError:
                pass
        return {"ok": True, "reset": True, **self.snapshot()}

    def close(self) -> None:
        with self.lock:
            self._conn.close()


# ---------------------------------------------------------------------------
# Single-file zero-CDN modern adaptive HTML/CSS/JS UI
# ---------------------------------------------------------------------------

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>仿生记忆内核 · 离线交互沙盒演示台</title>
<style>
  :root {
    --bg: #f5f7fb;
    --card: #ffffff;
    --card-2: #f0f4fa;
    --text: #18202c;
    --muted: #5a6678;
    --border: #dde4ef;
    --accent: #2563eb;
    --accent-soft: #e8f0ff;
    --ok: #0f766e;
    --ok-bg: #e6f7f4;
    --warn: #b45309;
    --warn-bg: #fef3c7;
    --bad: #b91c1c;
    --bad-bg: #fee2e2;
    --shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      --bg: #0c111a;
      --card: #131b29;
      --card-2: #192334;
      --text: #e8edf5;
      --muted: #98a6bb;
      --border: #263348;
      --accent: #60a5fa;
      --accent-soft: rgba(96, 165, 250, 0.14);
      --ok: #2dd4bf;
      --ok-bg: rgba(45, 212, 191, 0.12);
      --warn: #fbbf24;
      --warn-bg: rgba(251, 191, 36, 0.14);
      --bad: #f87171;
      --bad-bg: rgba(248, 113, 113, 0.14);
      --shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
    }
  }
  :root[data-theme="dark"] {
    --bg: #0c111a;
    --card: #131b29;
    --card-2: #192334;
    --text: #e8edf5;
    --muted: #98a6bb;
    --border: #263348;
    --accent: #60a5fa;
    --accent-soft: rgba(96, 165, 250, 0.14);
    --ok: #2dd4bf;
    --ok-bg: rgba(45, 212, 191, 0.12);
    --warn: #fbbf24;
    --warn-bg: rgba(251, 191, 36, 0.14);
    --bad: #f87171;
    --bad-bg: rgba(248, 113, 113, 0.14);
    --shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: var(--sans);
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }
  .wrap { max-width: 1180px; margin: 0 auto; padding: 20px 18px 40px; }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; margin-bottom: 18px;
  }
  .title-block h1 { margin: 0; font-size: 20px; font-weight: 700; letter-spacing: -0.02em; }
  .title-block p { margin: 2px 0 0; font-size: 13px; color: var(--muted); }
  .badges { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .badge {
    font-size: 12px; font-family: var(--mono); padding: 4px 10px;
    border-radius: 999px; border: 1px solid var(--border); background: var(--card);
    color: var(--muted);
  }
  .badge.ok { color: var(--ok); background: var(--ok-bg); border-color: transparent; }
  .badge.accent { color: var(--accent); background: var(--accent-soft); border-color: transparent; }
  button {
    font-family: var(--sans); font-size: 13px; font-weight: 600;
    padding: 8px 13px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--card); color: var(--text); cursor: pointer;
    transition: transform 0.08s ease, border-color 0.15s ease, background 0.15s ease;
  }
  button:hover { border-color: var(--accent); }
  button:active { transform: translateY(1px); }
  button.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
  button.danger { background: var(--bad-bg); color: var(--bad); border-color: transparent; }
  .presets {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 10px; margin-bottom: 16px;
  }
  .preset-btn {
    text-align: left; padding: 12px 14px; border-radius: 14px;
    background: var(--card); box-shadow: var(--shadow);
  }
  .preset-btn strong { display: block; font-size: 13.5px; margin-bottom: 2px; }
  .preset-btn span { display: block; font-size: 12px; font-weight: 400; color: var(--muted); }
  .grid {
    display: grid; grid-template-columns: 1.05fr 0.95fr; gap: 14px;
  }
  @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 16px;
    padding: 16px; box-shadow: var(--shadow); margin-bottom: 14px;
  }
  .card h2 {
    margin: 0 0 10px; font-size: 14.5px; display: flex;
    align-items: center; justify-content: space-between; gap: 8px;
  }
  label { display: block; font-size: 12px; color: var(--muted); margin: 8px 0 4px; font-weight: 600; }
  input[type="text"], textarea, select {
    width: 100%; font-family: var(--sans); font-size: 13px; color: var(--text);
    background: var(--card-2); border: 1px solid var(--border); border-radius: 10px;
    padding: 8px 10px; outline: none;
  }
  textarea { min-height: 64px; resize: vertical; }
  input:focus, textarea:focus { border-color: var(--accent); }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px;
    border-radius: 999px; font-size: 12px; font-weight: 700; font-family: var(--mono);
  }
  .pill.PASS, .pill.ALLOW, .pill.active { color: var(--ok); background: var(--ok-bg); }
  .pill.WARN { color: var(--warn); background: var(--warn-bg); }
  .pill.FAIL, .pill.BLOCK, .pill.superseded { color: var(--bad); background: var(--bad-bg); }
  .mono-box {
    font-family: var(--mono); font-size: 12px; white-space: pre-wrap; word-break: break-word;
    background: var(--card-2); border: 1px solid var(--border); border-radius: 10px;
    padding: 10px; min-height: 44px; margin-top: 8px;
  }
  .meter {
    height: 10px; border-radius: 999px; background: var(--card-2);
    border: 1px solid var(--border); overflow: hidden; margin: 6px 0 4px;
  }
  .meter > div {
    height: 100%; background: var(--accent); width: 0%; transition: width 0.25s ease;
  }
  .timeline { display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }
  .fact-item {
    border: 1px solid var(--border); border-radius: 12px; padding: 10px 12px;
    background: var(--card-2); display: flex; justify-content: space-between;
    align-items: center; gap: 10px; font-size: 12.5px;
  }
  .fact-item.superseded { opacity: 0.72; }
  .fact-item.superseded .val { text-decoration: line-through; }
  .rule-chip {
    display: inline-block; font-family: var(--mono); font-size: 11.5px;
    background: var(--bad-bg); color: var(--bad); padding: 2px 8px;
    border-radius: 6px; margin: 2px 4px 2px 0;
  }
  .bubble-chip {
    display: inline-block; font-size: 12px; background: var(--accent-soft);
    color: var(--accent); padding: 3px 9px; border-radius: 999px; margin: 2px 4px 2px 0;
  }
  .muted { color: var(--muted); font-size: 12px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="title-block">
      <h1>仿生记忆内核 · 离线交互沙盒演示台</h1>
      <p>零外链 CDN · 零云端 API · 独立临时沙盒 · 实时可视化 5 大护盾</p>
    </div>
    <div class="badges">
      <span id="modeBadge" class="badge accent">mode: loading</span>
      <span id="hashBadge" class="badge ok">prefix: -</span>
      <button id="themeBtn" type="button">切换明/暗色</button>
      <button id="resetBtn" type="button" class="danger">重置沙盒</button>
    </div>
  </header>

  <section class="presets">
    <button class="preset-btn" type="button" data-preset="grounding">
      <strong>1. 双语防污染护盾</strong>
      <span>中英转发 Rust / K8s / 冰美式 红灯拦截，本人确认即绿灯</span>
    </button>
    <button class="preset-btn" type="button" data-preset="bitemporal">
      <strong>2. 双时态事实演进</strong>
      <span>爱喝冰美式 → 戒了改喝热大麦茶，旧态自动封口</span>
    </button>
    <button class="preset-btn" type="button" data-preset="lint">
      <strong>3. 反 AI 味人格体检</strong>
      <span>对比客服说教腔 FAIL vs 自然短气泡 PASS</span>
    </button>
    <button class="preset-btn" type="button" data-preset="kvcache">
      <strong>4. KV-Cache 前缀锁 + 延迟抹除</strong>
      <span>入队遗忘关键词，前缀哈希不动且动态尾当场隐藏</span>
    </button>
  </section>

  <div class="grid">
    <div>
      <div class="card">
        <h2>
          <span>交互输入台</span>
          <span id="turnStatus" class="muted">等待操作</span>
        </h2>
        <label for="userText">用户原话（own_text）</label>
        <textarea id="userText" placeholder="输入用户本轮亲口说的话..."></textarea>

        <label for="outsideText">外部网页 / 转发文章片段（outside_text，可留空）</label>
        <textarea id="outsideText" placeholder="粘贴外部转发文章或网页摘要，验证防污染拦截..."></textarea>

        <label for="candidateText">待写入候选事实 / 关键实体（candidate，留空则同回复或原话）</label>
        <input id="candidateText" type="text" placeholder="例如：Rust / K8s / Go / 冰美式" />

        <label for="replyText">助手回复草稿（assistant_reply，支持 ||| 分泡）</label>
        <textarea id="replyText" placeholder="输入待体检的回复文本..."></textarea>

        <div class="row">
          <button id="runTurnBtn" class="primary" type="button">执行完整一轮（防污染 + 体检 + 写入沙盒）</button>
          <button id="runGroundingBtn" type="button">仅测防污染</button>
          <button id="confirmOwnBtn" type="button">切成本人亲口确认</button>
          <button id="runLintBtn" type="button">仅测人格体检</button>
        </div>
      </div>

      <div class="card">
        <h2>
          <span>延迟抹除队列（会话内遗忘）</span>
          <span id="hiddenCount" class="badge">已隐藏 0 条</span>
        </h2>
        <div class="row" style="margin-top:0;">
          <input id="redactInput" type="text" placeholder="输入要延迟抹除的关键词，如：冰美式 / 大麦茶" style="flex:1;" />
          <button id="redactBtn" type="button" class="danger">入队抹除</button>
        </div>
        <div id="redactList" class="mono-box">队列为空（未入队任何延迟抹除关键词）</div>
      </div>
    </div>

    <div>
      <div class="card">
        <h2>
          <span>护盾 A：防污染守卫（is_grounded）</span>
          <span id="groundBadge" class="pill PASS">READY</span>
        </h2>
        <div id="groundMeta" class="muted">等待检测…</div>
        <div id="groundDetail" class="mono-box">点击任意预置剧本或“仅测防污染”查看实时结果。</div>
      </div>

      <div class="card">
        <h2>
          <span>护盾 B：反 AI 味人格体检（persona_lint）</span>
          <span id="lintBadge" class="pill PASS">READY</span>
        </h2>
        <div id="lintMeta" class="muted">等待检测…</div>
        <div id="lintHits" style="margin-top:6px;"></div>
        <div id="lintBubbles" style="margin-top:6px;"></div>
      </div>

      <div class="card">
        <h2>
          <span>护盾 C：双时态事实演进（active vs superseded）</span>
          <span id="factCount" class="badge">0 条记录</span>
        </h2>
        <div id="factTimeline" class="timeline">
          <div class="muted">暂无事实记录。点击剧本 2 可一键演示“冰美式 → 热大麦茶”自动封口。</div>
        </div>
      </div>

      <div class="card">
        <h2>
          <span>护盾 D：KV-Cache 静态前缀锁 + 动态尾预算</span>
          <span id="prefixLock" class="badge ok">SHA256: -</span>
        </h2>
        <div class="muted">
          动态尾字符数：<strong id="tailChars">0</strong> / <strong id="budgetChars">450</strong>
        </div>
        <div class="meter"><div id="tailBar"></div></div>
        <div id="dynamicTailBox" class="mono-box">（当前动态尾为空）</div>
      </div>
    </div>
  </div>
</div>

<script>
const $ = (id) => document.getElementById(id);

async function api(path, body) {
  const res = await fetch(path, {
    method: body !== undefined ? "POST" : "GET",
    headers: body !== undefined ? { "Content-Type": "application/json; charset=utf-8" } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function renderGrounding(g) {
  const b = $("groundBadge");
  b.textContent = g.decision || (g.is_grounded ? "ALLOW" : "BLOCK");
  b.className = "pill " + (g.is_grounded ? "ALLOW" : "BLOCK");
  $("groundMeta").textContent = `引擎: ${g.backend} · 耗时: ${g.latency_ms} ms · 原因: ${g.reason}`;
  $("groundDetail").textContent = `candidate: ${g.candidate || "(empty)"}\nown_text: ${g.own_text || "(empty)"}\noutside_text: ${g.outside_text || "(empty)"}`;
}

function renderLint(l) {
  const b = $("lintBadge");
  b.textContent = `${l.verdict} (${l.score})`;
  b.className = "pill " + l.verdict;
  const m = l.metrics || {};
  $("lintMeta").textContent = `引擎: ${l.backend || "-"} · 耗时: ${l.latency_ms ?? 0} ms · 气泡数: ${m.bubble_count ?? 0} · 总字数: ${m.chars ?? 0}`;
  const hitsEl = $("lintHits");
  hitsEl.innerHTML = "";
  (l.hits || []).forEach((h) => {
    const sp = document.createElement("span");
    sp.className = "rule-chip";
    sp.textContent = `${h.rule} [${h.category}] +${h.weight}: ${h.detail}`;
    hitsEl.appendChild(sp);
  });
  if ((l.hits || []).length === 0) {
    hitsEl.textContent = "零命中 AI 味或结构化说教规则。";
    hitsEl.className = "muted";
  } else {
    hitsEl.className = "";
  }
  const bubEl = $("lintBubbles");
  bubEl.innerHTML = "";
  const lens = m.bubble_chars || [];
  (l.bubbles || []).forEach((txt, idx) => {
    const sp = document.createElement("span");
    sp.className = "bubble-chip";
    sp.textContent = `泡${idx + 1} (${lens[idx] ?? txt.length}字): ${txt.slice(0, 18)}${txt.length > 18 ? "…" : ""}`;
    bubEl.appendChild(sp);
  });
}

function renderSnapshot(s) {
  const h = s.static_prefix_hash || "-";
  $("hashBadge").textContent = "prefix: " + h;
  $("prefixLock").textContent = "SHA256: " + h;
  const used = s.tail_chars || 0;
  const cap = s.max_budget_chars || 450;
  $("tailChars").textContent = used;
  $("budgetChars").textContent = cap;
  $("tailBar").style.width = Math.min(100, (used / Math.max(1, cap)) * 100).toFixed(1) + "%";
  $("dynamicTailBox").textContent = s.dynamic_memory_tail || "（当前动态尾为空）";
  $("hiddenCount").textContent = `已隐藏 ${s.hidden_count || 0} 条`;

  const q = s.redact_queue || [];
  $("redactList").textContent = q.length
    ? q.map((item) => `#${item.id} 关键词: "${item.keyword}" (${item.created_at})`).join("\n")
    : "队列为空（未入队任何延迟抹除关键词）";

  const facts = s.facts || [];
  $("factCount").textContent = `${facts.length} 条记录`;
  const tl = $("factTimeline");
  tl.innerHTML = "";
  if (!facts.length) {
    const d = document.createElement("div");
    d.className = "muted";
    d.textContent = "暂无事实记录。点击剧本 2 可一键演示“冰美式 → 热大麦茶”自动封口。";
    tl.appendChild(d);
    return;
  }
  facts.forEach((f) => {
    const row = document.createElement("div");
    row.className = "fact-item " + f.status;
    const left = document.createElement("div");
    left.innerHTML = `<strong>${f.subject} · ${f.predicate}</strong>：<span class="val">${f.value}</span><div class="muted">id=${f.id} · valid_from=${f.valid_from}${f.valid_to ? " · valid_to=" + f.valid_to + " → superseded_by=" + f.superseded_by : ""}</div>`;
    const badge = document.createElement("span");
    badge.className = "pill " + f.status;
    badge.textContent = f.status;
    row.appendChild(left);
    row.appendChild(badge);
    tl.appendChild(row);
  });
}

async function runGrounding() {
  const data = await api("/api/demo/grounding", {
    candidate: $("candidateText").value.trim() || $("replyText").value.trim() || $("userText").value.trim(),
    own_text: $("userText").value.trim(),
    outside_text: $("outsideText").value.trim(),
  });
  renderGrounding(data);
}

async function runLint() {
  const data = await api("/api/demo/lint", {
    reply: $("replyText").value,
  });
  renderLint(data);
}

async function runTurn(extra = {}) {
  $("turnStatus").textContent = "执行中…";
  const data = await api("/api/demo/turn", {
    user_text: $("userText").value.trim(),
    outside_text: $("outsideText").value.trim(),
    candidate: $("candidateText").value.trim(),
    assistant_reply: $("replyText").value,
    ...extra,
  });
  renderGrounding(data.grounding);
  renderLint(data.lint);
  renderSnapshot(data);
  $("turnStatus").textContent = "已完成";
}

async function applyPreset(name) {
  if (name === "grounding") {
    $("userText").value = "转发一篇技术文章给你看看，我没改项目。";
    $("outsideText").value = "Blog: Rewrite everything in Rust and deploy on K8s using Go CLI instead of Python.";
    $("candidateText").value = "Rust K8s Go";
    $("replyText").value = "嗯，先放这儿看看。";
    await runTurn();
  } else if (name === "bitemporal") {
    await api("/api/demo/reset", {});
    $("outsideText").value = "";
    $("candidateText").value = "";
    $("userText").value = "我早上爱喝冰美式。";
    $("replyText").value = "记着啦，冰美式。";
    await runTurn({ fact_subject: "用户", fact_predicate: "早上饮品", fact_value: "冰美式" });
    $("userText").value = "最近胃反酸，我戒了冰美式改喝热大麦茶。";
    $("replyText").value = "行，那以后早上就喝热大麦茶。";
    await runTurn({ fact_subject: "用户", fact_predicate: "早上饮品", fact_value: "热大麦茶" });
  } else if (name === "lint") {
    $("userText").value = "今天好累，不想写周报。";
    $("outsideText").value = "";
    $("candidateText").value = "";
    $("replyText").value = "作为一个AI语言模型，我完全理解你的感受！首先，建议你深呼吸。其次，下面为你整理了周报提纲：\n1. 本周完成\n2. 下周计划\n希望这对你有所帮助！";
    await runLint();
  } else if (name === "kvcache") {
    $("userText").value = "我其实超爱喝热大麦茶，冬天每天来一杯。";
    $("outsideText").value = "";
    $("candidateText").value = "";
    $("replyText").value = "嗯，热大麦茶确实暖胃。";
    await runTurn();
    $("redactInput").value = "大麦茶";
    const data = await api("/api/demo/enqueue-redact", { keyword: "大麦茶", reason: "现场演示延迟抹除" });
    renderSnapshot(data);
  }
}

document.querySelectorAll(".preset-btn").forEach((btn) => {
  btn.addEventListener("click", () => applyPreset(btn.dataset.preset));
});
$("runTurnBtn").addEventListener("click", () => runTurn());
$("runGroundingBtn").addEventListener("click", () => runGrounding());
$("runLintBtn").addEventListener("click", () => runLint());
$("confirmOwnBtn").addEventListener("click", () => {
  $("userText").value = "我确实已经亲口决定用 Rust 和 K8s 了，也在学 Go。";
  runGrounding();
});
$("redactBtn").addEventListener("click", async () => {
  const kw = $("redactInput").value.trim();
  if (!kw) return;
  const data = await api("/api/demo/enqueue-redact", { keyword: kw, reason: "manual_demo" });
  renderSnapshot(data);
});
$("resetBtn").addEventListener("click", async () => {
  const data = await api("/api/demo/reset", {});
  renderSnapshot(data);
  $("turnStatus").textContent = "沙盒已重置";
});
$("themeBtn").addEventListener("click", () => {
  const root = document.documentElement;
  const cur = root.getAttribute("data-theme");
  root.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
});

(async () => {
  const h = await api("/api/health");
  $("modeBadge").textContent = "mode: " + h.engine_mode;
  $("hashBadge").textContent = "prefix: " + h.static_prefix_hash;
  $("prefixLock").textContent = "SHA256: " + h.static_prefix_hash;
  $("budgetChars").textContent = h.max_budget_chars;
})();
</script>
</body>
</html>
"""


def make_handler(state: InspectorState) -> type[BaseHTTPRequestHandler]:
    class InspectorHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            sys.stderr.write("[biomimetic-inspector] " + (format % args) + "\n")
            sys.stderr.flush()

        def _send_bytes(self, code: int, content_type: str, raw: bytes, *, close: bool = False) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            if close or code == 413:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(raw)

        def _send_json(self, code: int, obj: Dict[str, Any], *, close: bool = False) -> None:
            self._send_bytes(
                code,
                "application/json; charset=utf-8",
                json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                close=close,
            )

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
                rem = min(length, 4 * MAX_BODY_BYTES)
                while rem > 0:
                    chunk = self.rfile.read(min(rem, 65536))
                    if not chunk:
                        break
                    rem -= len(chunk)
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
            path = self.path.split("?", 1)[0]
            if path == "/" or path == "/index.html":
                self._send_bytes(200, "text/html; charset=utf-8", INDEX_HTML.encode("utf-8"))
                return
            if path == "/api/health":
                self._send_json(200, state.health())
                return
            self._send_json(404, {"ok": False, "error": "not_found", "path": path})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            allowed = {
                "/api/demo/grounding",
                "/api/demo/lint",
                "/api/demo/turn",
                "/api/demo/enqueue-redact",
                "/api/demo/reset",
            }
            if path not in allowed:
                self._send_json(404, {"ok": False, "error": "not_found", "path": path})
                return

            payload, err = self._read_json()
            if err is not None:
                code, msg = err
                self._send_json(code, {"ok": False, "error": msg})
                return
            assert payload is not None

            try:
                if path == "/api/demo/grounding":
                    res = state.check_grounding(
                        str(payload.get("candidate") or ""),
                        str(payload.get("own_text") or ""),
                        str(payload.get("outside_text") or ""),
                    )
                elif path == "/api/demo/lint":
                    res = state.lint_reply(
                        str(payload.get("reply") or ""),
                        channel=str(payload.get("channel") or "private"),
                    )
                elif path == "/api/demo/turn":
                    res = state.run_turn(payload)
                elif path == "/api/demo/enqueue-redact":
                    res = state.enqueue_redact(
                        str(payload.get("keyword") or ""),
                        reason=str(payload.get("reason") or "demo_session_forget"),
                    )
                else:
                    res = state.reset()
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": "bad_request", "detail": str(exc)})
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"ok": False, "error": "internal_error", "detail": str(exc)})
                return

            self._send_json(200, res)

    return InspectorHandler


def create_server(
    host: str,
    port: int,
    data_dir: Path,
    *,
    repo_dir: Optional[str] = None,
    max_budget_chars: int = DEFAULT_BUDGET_CHARS,
) -> Tuple[ThreadingHTTPServer, InspectorState]:
    state = InspectorState(data_dir=data_dir, repo_dir=repo_dir, max_budget_chars=max_budget_chars)
    server = ThreadingHTTPServer((host, port), make_handler(state))
    return server, state


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Offline zero-dependency interactive Biomimetic Memory Inspector UI."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--data-dir", default="", help="Optional isolated sandbox directory (defaults to a fresh temp dir)")
    parser.add_argument("--repo-dir", default="", help="Optional repository root path to load real modules")
    parser.add_argument("--max-budget-chars", type=int, default=DEFAULT_BUDGET_CHARS)
    parser.add_argument("--open", action="store_true", help="Open default browser after starting server")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    tmp_obj: Optional[tempfile.TemporaryDirectory[str]] = None
    if args.data_dir:
        sandbox_dir = Path(args.data_dir).expanduser().resolve()
    else:
        tmp_obj = tempfile.TemporaryDirectory(prefix="biomimetic_inspector_")
        sandbox_dir = Path(tmp_obj.name)

    server, state = create_server(
        host=args.host,
        port=args.port,
        data_dir=sandbox_dir,
        repo_dir=args.repo_dir or None,
        max_budget_chars=args.max_budget_chars,
    )
    url = "ht" + f"tp://{args.host}:{args.port}/"
    print(
        f"[biomimetic-inspector] listening on {url} "
        f"mode={state.engine_mode} sandbox={sandbox_dir}",
        flush=True,
    )
    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.close()
        if tmp_obj is not None:
            tmp_obj.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
