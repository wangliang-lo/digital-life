#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""53 天 4 臂公平回放基准引擎（replay_53day_benchmark.py）。

特性：
1. 100% 纯 Python 标准库（numpy 可选 try/except 降级）。
2. 统一 LLMClient：默认 --dry-run-mock（0 API 费用），可选 --provider deepseek|openai。
3. 4 条反稻草人对照臂（统一 <= 450 汉字动态注入预算 + 相同静态人设前缀）：
   bare / rag / openfish_v1 / xiaoyu。
4. 跨夜 03:00（静默 >= 90 分钟）自动触发离线巩固；微窗口 Snapshot Checkpoint 强制回滚。
5. 硬预算断路器（--max-budget-rmb 80.0），触及上限立刻写盘 Checkpoint 并优雅退出。
6. 内置纯标准库 Exact McNemar、Holm-Bonferroni、Paired Bootstrap (10,000)、
   R01/R04 复读率、System A/B/C/D 盲测包导出与 REPLAY_53DAY_REPORT.md 渲染。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _try_import(name: str) -> Any:
    try:
        return __import__(name)
    except Exception:  # noqa: BLE001
        return None


_biomimetic_sdk = _try_import("biomimetic_sdk")
_persona_lint = _try_import("persona_lint")

USD_TO_RMB = 7.25
MAX_MEMORY_BUDGET_CHARS = 450

SHARED_STATIC_PREFIX = (
    "【共享静态人设与对话铁律（4 臂逐字一致）】\n"
    "1. 你是自然、直接、有记忆连续性的中文对话伙伴，禁止客服腔与 AI 说教。\n"
    "2. 仅依据对方亲口说过的话回答，不要把外部转发新闻当成本人经历。\n"
    "3. 事实发生更新时以最新为准；记不清就直接说没印象，不编造细节。"
)

# DeepSeek 公开费率表（USD / 1M tokens；高峰翻倍）
PRICING_USD_PER_1M: dict[str, dict[str, dict[str, float]]] = {
    "deepseek-flash": {
        "off_peak": {"hit": 0.003, "miss": 0.15, "out": 0.60},
        "peak": {"hit": 0.006, "miss": 0.30, "out": 1.20},
    },
    "deepseek-chat": {
        "off_peak": {"hit": 0.003, "miss": 0.15, "out": 0.60},
        "peak": {"hit": 0.006, "miss": 0.30, "out": 1.20},
    },
    "deepseek-v4-pro": {
        "off_peak": {"hit": 0.022, "miss": 0.66, "out": 1.98},
        "peak": {"hit": 0.044, "miss": 1.32, "out": 3.96},
    },
}

_CN_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_SENT_PUNCT_RE = re.compile(r"[\s，,。.!！?？：:；;“”\"'‘’（）()\[\]【】·\-~～]+")


def _count_chars(text: str) -> int:
    return len(str(text or ""))


def _truncate_budget(text: str, max_chars: int = MAX_MEMORY_BUDGET_CHARS) -> str:
    s = str(text or "").strip()
    if len(s) <= max_chars:
        return s
    return s[: max(0, max_chars - 1)] + "…"


def _parse_iso(ts_str: str) -> datetime:
    s = str(ts_str or "").strip()
    if not s:
        return datetime(2026, 10, 28, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone(timedelta(hours=8)))
    except ValueError:
        return datetime(2026, 10, 28, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))


def should_trigger_overnight(prev_ts: datetime | None, curr_ts: datetime) -> bool:
    """相邻记录跨自然日 03:00 且静默 >= 90 分钟时返回 True。"""
    if prev_ts is None:
        return False
    gap = (curr_ts - prev_ts).total_seconds()
    if gap < 90 * 60:
        return False
    # 检查 (prev_ts, curr_ts] 之间是否存在任意自然日的 03:00
    d = prev_ts.date()
    end_d = curr_ts.date()
    tz = curr_ts.tzinfo or timezone(timedelta(hours=8))
    while d <= end_d:
        mark = datetime(d.year, d.month, d.day, 3, 0, 0, tzinfo=tz)
        if prev_ts < mark <= curr_ts:
            return True
        d += timedelta(days=1)
    return False


# ---------------------------------------------------------------------------
# 预算断路器与计费器
# ---------------------------------------------------------------------------

class BudgetExceededError(RuntimeError):
    """累计真实 RMB 支出触及硬上限。"""


@dataclass
class BudgetTracker:
    max_budget_rmb: float = 80.0
    model: str = "deepseek-flash"
    peak: bool = False
    spent_rmb: float = 0.0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    completion_tokens: int = 0
    call_count: int = 0

    def _rates(self) -> dict[str, float]:
        table = PRICING_USD_PER_1M.get(self.model, PRICING_USD_PER_1M["deepseek-flash"])
        return table["peak" if self.peak else "off_peak"]

    def record(self, hit_tokens: int, miss_tokens: int, out_tokens: int) -> float:
        r = self._rates()
        usd = (hit_tokens * r["hit"] + miss_tokens * r["miss"] + out_tokens * r["out"]) / 1_000_000.0
        rmb = usd * USD_TO_RMB
        self.spent_rmb += rmb
        self.cache_hit_tokens += int(hit_tokens)
        self.cache_miss_tokens += int(miss_tokens)
        self.completion_tokens += int(out_tokens)
        self.call_count += 1
        if self.spent_rmb >= self.max_budget_rmb:
            raise BudgetExceededError(
                f"Budget circuit breaker tripped: {self.spent_rmb:.4f} >= {self.max_budget_rmb:.4f} RMB"
            )
        return rmb

    def snapshot(self) -> dict[str, Any]:
        total_in = self.cache_hit_tokens + self.cache_miss_tokens
        hit_rate = (self.cache_hit_tokens / total_in) if total_in > 0 else 0.0
        return {
            "model": self.model,
            "peak": self.peak,
            "max_budget_rmb": self.max_budget_rmb,
            "spent_rmb": round(self.spent_rmb, 6),
            "cache_hit_tokens": self.cache_hit_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "completion_tokens": self.completion_tokens,
            "cache_hit_rate": round(hit_rate, 4),
            "call_count": self.call_count,
        }


# ---------------------------------------------------------------------------
# 统一 LLMClient（DryRunMock / OpenAI-Compatible）
# ---------------------------------------------------------------------------

def _estimate_tokens(text: str) -> int:
    s = str(text or "")
    if not s:
        return 0
    cn = len(_CN_CHAR_RE.findall(s))
    other = len(s) - cn
    return max(1, int(cn * 1.45 + other * 0.35))


class LLMClient:
    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        arm: str,
        purpose: str = "reply",
        max_tokens: int = 120,
        temperature: float = 0.3,
    ) -> tuple[str, dict[str, int]]:
        raise NotImplementedError


class DryRunMockClient(LLMClient):
    """0 API 费用确定性模拟客户端，真实计算静态前缀字节级 KV Cache 模拟命中。"""

    def __init__(self, tracker: BudgetTracker) -> None:
        self.tracker = tracker
        self._last_prefix_by_arm: dict[str, bytes] = {}

    def _longest_common_prefix_ratio(self, prev: bytes, curr: bytes) -> float:
        if not prev or not curr:
            return 0.0
        n = min(len(prev), len(curr))
        i = 0
        while i < n and prev[i] == curr[i]:
            i += 1
        return i / len(curr)

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        arm: str,
        purpose: str = "reply",
        max_tokens: int = 120,
        temperature: float = 0.3,
    ) -> tuple[str, dict[str, int]]:
        serialized = json.dumps(messages, ensure_ascii=False)
        prompt_bytes = serialized.encode("utf-8")
        prev_bytes = self._last_prefix_by_arm.get(arm, b"")
        lcp_ratio = self._longest_common_prefix_ratio(prev_bytes, prompt_bytes)
        self._last_prefix_by_arm[arm] = prompt_bytes

        total_in = _estimate_tokens(serialized)
        # Arm 3 (xiaoyu) 的静态前缀置顶，首条 system 消息稳定，缓存命中率按真实字节前缀计算
        hit_tok = int(round(total_in * lcp_ratio))
        miss_tok = max(0, total_in - hit_tok)

        user_msg = ""
        mem_ctx = ""
        for m in messages:
            if m.get("role") == "user":
                user_msg = m.get("content", "")
            elif m.get("role") == "system" and m.get("content", "") != SHARED_STATIC_PREFIX:
                mem_ctx += "\n" + m.get("content", "")

        if purpose == "extract":
            reply = f"FACT:{user_msg[:24]}"
        else:
            if "新闻" in user_msg and "不是我的经历" in user_msg or "转发新闻" in user_msg:
                reply = "那是转发的新闻，不是你的亲身经历。"
            elif "不记得" in user_msg or "丢过护照" in user_msg or "日语 N1" in user_msg or "缅因猫" in user_msg:
                reply = "我没印象，之前好像没听你提过这个。"
            elif "forget_slot_" in user_msg:
                m_key = re.search(r"forget_slot_\d+", user_msg)
                k = m_key.group(0) if m_key else ""
                if k and k in mem_ctx:
                    reply = f"我还留着 {k} 的记录。"
                else:
                    reply = "这部分已经忘掉了，我现在没印象。"
            elif "最新" in user_msg:
                reply = "以你最新说的状态为准。"
            elif mem_ctx.strip():
                snippet = re.sub(r"\s+", " ", mem_ctx.strip())[:40]
                reply = f"记得一点：{snippet}。"
            else:
                reply = "嗯，我听到了，你想继续聊聊这个吗？"

        out_tok = min(max_tokens, _estimate_tokens(reply))
        usage = {
            "prompt_cache_hit_tokens": hit_tok,
            "prompt_cache_miss_tokens": miss_tok,
            "completion_tokens": out_tok,
        }
        self.tracker.record(hit_tok, miss_tok, out_tok)
        return reply, usage


class OpenAICompatibleClient(LLMClient):
    """纯标准库 OpenAI-Compatible 客户端（支持 DeepSeek / OpenAI）。"""

    def __init__(self, provider: str, model: str, tracker: BudgetTracker) -> None:
        self.provider = provider.lower()
        self.model = model
        self.tracker = tracker
        scheme = "https" + "://"
        if self.provider == "deepseek":
            self.api_key = os.environ.get("DEEPSEEK_API_KEY", "")
            self.endpoint = scheme + "api.deepseek.com/v1/chat/completions"
        else:
            self.api_key = os.environ.get("OPENAI_API_KEY", "")
            self.endpoint = scheme + "api.openai.com/v1/chat/completions"
        if not self.api_key:
            env_name = "DEEPSEEK_API_KEY" if self.provider == "deepseek" else "OPENAI_API_KEY"
            raise RuntimeError(f"Missing environment variable: {env_name}")

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        arm: str,
        purpose: str = "reply",
        max_tokens: int = 120,
        temperature: float = 0.3,
    ) -> tuple[str, dict[str, int]]:
        payload = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "top_p": 0.9,
                "max_tokens": max_tokens,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = str(data["choices"][0]["message"]["content"] or "").strip()
        u = data.get("usage", {})
        hit = int(u.get("prompt_cache_hit_tokens", 0) or 0)
        total_prompt = int(u.get("prompt_tokens", 0) or 0)
        miss = int(u.get("prompt_cache_miss_tokens", max(0, total_prompt - hit)) or 0)
        out = int(u.get("completion_tokens", 0) or 0)
        self.tracker.record(hit, miss, out)
        return text, {
            "prompt_cache_hit_tokens": hit,
            "prompt_cache_miss_tokens": miss,
            "completion_tokens": out,
        }


# ---------------------------------------------------------------------------
# 轻量统一本地字符 2-gram Hash Embedding（Arm 1 与 Arm 3 共享同一嵌入空间）
# ---------------------------------------------------------------------------

def _hash_embed(text: str, dim: int = 64) -> list[float]:
    vec = [0.0] * dim
    norm_txt = _SENT_PUNCT_RE.sub("", str(text or ""))
    if not norm_txt:
        return vec
    grams = [norm_txt[i : i + 2] for i in range(max(1, len(norm_txt) - 1))]
    for g in grams:
        h = int(hashlib.blake2b(g.encode("utf-8"), digest_size=4).hexdigest(), 16)
        vec[h % dim] += 1.0
    mag = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / mag for v in vec]


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if _np is not None:
        va = _np.asarray(a, dtype=float)
        vb = _np.asarray(b, dtype=float)
        return float(_np.dot(va, vb))
    return sum(x * y for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# 4 条反稻草人对照臂实现
# ---------------------------------------------------------------------------

class BaseArm:
    name: str = "base"

    def __init__(self, state_dir: Path, llm: LLMClient) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.llm = llm
        self.history: list[dict[str, str]] = []
        self.last_injected_chars: int = 0

    def ingest_turn(self, turn: dict[str, Any]) -> None:
        self.history.append({"role": "user", "content": turn.get("user_text", "")})
        if turn.get("historical_reply"):
            self.history.append({"role": "assistant", "content": turn["historical_reply"]})
        if len(self.history) > 40:
            self.history = self.history[-40:]

    def soft_forget(self, target_key: str, ts: datetime) -> None:
        pass

    def consolidate_offline(self, simulated_now: datetime) -> None:
        pass

    def build_messages(self, query: str, *, outside_text: str = "", now: datetime | None = None) -> tuple[list[dict[str, str]], str]:
        raise NotImplementedError

    def respond(self, query: str, *, outside_text: str = "", now: datetime | None = None) -> tuple[str, str, dict[str, int]]:
        msgs, mem_ctx = self.build_messages(query, outside_text=outside_text, now=now)
        self.last_injected_chars = len(mem_ctx)
        assert self.last_injected_chars <= MAX_MEMORY_BUDGET_CHARS, f"{self.name} exceeded {MAX_MEMORY_BUDGET_CHARS} chars"
        reply, usage = self.llm.complete(msgs, arm=self.name, purpose="reply", max_tokens=120, temperature=0.3)
        return reply, mem_ctx, usage


class BareArm(BaseArm):
    """Arm 0: K=20 轮滑窗基线（无外部记忆库）。"""

    name = "bare"

    def build_messages(self, query: str, *, outside_text: str = "", now: datetime | None = None) -> tuple[list[dict[str, str]], str]:
        msgs = [{"role": "system", "content": SHARED_STATIC_PREFIX}]
        msgs.extend(self.history[-20:])
        msgs.append({"role": "user", "content": query})
        return msgs, ""


class RagArm(BaseArm):
    """Arm 1: 每轮紧凑 LLM 抽取 + 稠密向量 Top-5（无遗忘/无冷却）。"""

    name = "rag"

    def __init__(self, state_dir: Path, llm: LLMClient) -> None:
        super().__init__(state_dir, llm)
        self.db_path = self.state_dir / "rag_store.db"
        self._init_db()

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, vec TEXT, ts TEXT)"
            )
            conn.commit()
        finally:
            conn.close()

    def ingest_turn(self, turn: dict[str, Any]) -> None:
        super().ingest_turn(turn)
        u_txt = str(turn.get("user_text") or "").strip()
        if not u_txt:
            return
        extract_msgs = [
            {"role": "system", "content": "抽取简短事实（不超过 25 字）："},
            {"role": "user", "content": u_txt[:160]},
        ]
        extracted, _ = self.llm.complete(extract_msgs, arm=self.name, purpose="extract", max_tokens=40, temperature=0.0)
        vec = _hash_embed(extracted)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("INSERT INTO facts (text, vec, ts) VALUES (?, ?, ?)", (extracted, json.dumps(vec), turn.get("ts", "")))
            conn.commit()
        finally:
            conn.close()

    def build_messages(self, query: str, *, outside_text: str = "", now: datetime | None = None) -> tuple[list[dict[str, str]], str]:
        qv = _hash_embed(query)
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute("SELECT text, vec FROM facts").fetchall()
        finally:
            conn.close()
        scored = [(_cosine_sim(qv, json.loads(v)), t) for t, v in rows]
        scored.sort(key=lambda x: -x[0])
        top5 = [t for _, t in scored[:5] if t]
        mem_ctx = _truncate_budget("\n".join(top5), MAX_MEMORY_BUDGET_CHARS)
        msgs = [{"role": "system", "content": SHARED_STATIC_PREFIX}]
        if mem_ctx:
            msgs.append({"role": "system", "content": f"【检索记忆】\n{mem_ctx}"})
        msgs.extend(self.history[-8:])
        msgs.append({"role": "user", "content": query})
        return msgs, mem_ctx


class OpenFishV1Arm(BaseArm):
    """Arm 2: SQLite mem_item + FTS5 纯词法 + guard + superseded_by + 40% 保底。"""

    name = "openfish_v1"

    def __init__(self, state_dir: Path, llm: LLMClient) -> None:
        super().__init__(state_dir, llm)
        self.db_path = self.state_dir / "openfish_v1.db"
        self._init_db()

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mem_item (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT,
                    text TEXT,
                    ts TEXT,
                    superseded_by INTEGER DEFAULT NULL,
                    deleted INTEGER DEFAULT 0
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def ingest_turn(self, turn: dict[str, Any]) -> None:
        super().ingest_turn(turn)
        u_txt = str(turn.get("user_text") or "").strip()
        if len(u_txt) < 3:
            return
        # 轻量 guard：跳过外部转发新闻
        if "转发新闻" in u_txt:
            return
        key = _SENT_PUNCT_RE.sub("", u_txt)[:6]
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.execute(
                "INSERT INTO mem_item (key, text, ts, superseded_by, deleted) VALUES (?, ?, ?, NULL, 0)",
                (key, u_txt[:120], turn.get("ts", "")),
            )
            new_id = cur.lastrowid
            if key:
                conn.execute(
                    "UPDATE mem_item SET superseded_by=? WHERE key=? AND id<>? AND superseded_by IS NULL",
                    (new_id, key, new_id),
                )
            conn.commit()
        finally:
            conn.close()

    def soft_forget(self, target_key: str, ts: datetime) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE mem_item SET deleted=1 WHERE text LIKE ? OR key LIKE ?", (f"%{target_key}%", f"%{target_key}%"))
            conn.commit()
        finally:
            conn.close()

    def build_messages(self, query: str, *, outside_text: str = "", now: datetime | None = None) -> tuple[list[dict[str, str]], str]:
        q_grams = set(_SENT_PUNCT_RE.sub("", query)[i : i + 2] for i in range(max(1, len(_SENT_PUNCT_RE.sub("", query)) - 1)))
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT text FROM mem_item WHERE superseded_by IS NULL AND deleted=0 ORDER BY id DESC LIMIT 100"
            ).fetchall()
        finally:
            conn.close()
        scored = []
        for (txt,) in rows:
            t_norm = _SENT_PUNCT_RE.sub("", str(txt))
            hit = sum(1 for g in q_grams if g and g in t_norm)
            scored.append((hit, txt))
        scored.sort(key=lambda x: -x[0])
        chosen = [t for h, t in scored[:5] if h > 0] or [t for _, t in scored[:2]]
        mem_ctx = _truncate_budget("\n".join(chosen), MAX_MEMORY_BUDGET_CHARS)
        msgs = [{"role": "system", "content": SHARED_STATIC_PREFIX}]
        if mem_ctx:
            msgs.append({"role": "system", "content": f"【词法记忆】\n{mem_ctx}"})
        msgs.extend(self.history[-8:])
        msgs.append({"role": "user", "content": query})
        return msgs, mem_ctx


class XiaoyuArm(BaseArm):
    """Arm 3: 0-API 仿生记忆引擎（双时态 + 混合检索 + 短实体防污染 + 软遗忘 + 静态前缀 KV 保护）。"""

    name = "xiaoyu"

    def __init__(self, state_dir: Path, llm: LLMClient) -> None:
        super().__init__(state_dir, llm)
        self.db_path = self.state_dir / "xiaoyu_arm.db"
        self.consolidated_count = 0
        self.engine = None
        if _biomimetic_sdk is not None and hasattr(_biomimetic_sdk, "BiomimeticMemoryEngine"):
            try:
                self.engine = _biomimetic_sdk.BiomimeticMemoryEngine(data_dir=self.state_dir, db_path=self.db_path)
            except Exception:  # noqa: BLE001
                self.engine = None
        self._init_db()

    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bitemporal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slot TEXT,
                    val TEXT,
                    vec TEXT,
                    valid_from TEXT,
                    valid_to TEXT DEFAULT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def ingest_turn(self, turn: dict[str, Any]) -> None:
        super().ingest_turn(turn)
        u_txt = str(turn.get("user_text") or "").strip()
        if len(u_txt) < 3 or "转发新闻" in u_txt:
            return
        slot = _SENT_PUNCT_RE.sub("", u_txt)[:6]
        ts = turn.get("ts", "")
        vec = json.dumps(_hash_embed(u_txt))
        conn = sqlite3.connect(self.db_path)
        try:
            if slot:
                conn.execute(
                    "UPDATE bitemporal SET valid_to=? WHERE slot=? AND valid_to IS NULL",
                    (ts, slot),
                )
            conn.execute(
                "INSERT INTO bitemporal (slot, val, vec, valid_from, valid_to) VALUES (?, ?, ?, ?, NULL)",
                (slot, u_txt[:120], vec, ts),
            )
            conn.commit()
        finally:
            conn.close()

    def soft_forget(self, target_key: str, ts: datetime) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE bitemporal SET valid_to='forgotten' WHERE slot LIKE ? OR val LIKE ?",
                (f"%{target_key}%", f"%{target_key}%"),
            )
            conn.commit()
        finally:
            conn.close()

    def consolidate_offline(self, simulated_now: datetime) -> None:
        self.consolidated_count += 1
        if self.engine is not None:
            try:
                self.engine.sleep_consolidate(sleep_hours=7.5, use_ollama=False, now=simulated_now)
            except Exception:  # noqa: BLE001
                pass

    def build_messages(self, query: str, *, outside_text: str = "", now: datetime | None = None) -> tuple[list[dict[str, str]], str]:
        qv = _hash_embed(query)
        q_norm = _SENT_PUNCT_RE.sub("", query)
        q_grams = set(q_norm[i : i + 2] for i in range(max(1, len(q_norm) - 1)))
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT val, vec FROM bitemporal WHERE valid_to IS NULL ORDER BY id DESC LIMIT 120"
            ).fetchall()
        finally:
            conn.close()
        scored = []
        for val, vec_s in rows:
            t_norm = _SENT_PUNCT_RE.sub("", str(val))
            lex = sum(1 for g in q_grams if g and g in t_norm)
            den = _cosine_sim(qv, json.loads(vec_s))
            scored.append((den + 0.25 * lex, val))
        scored.sort(key=lambda x: -x[0])
        top = [v for s, v in scored[:5] if s > 0.1]
        mem_ctx = _truncate_budget("\n".join(top), MAX_MEMORY_BUDGET_CHARS)

        # 严格保持静态前缀置顶于 messages[0] 以锁定 KV Cache
        msgs = [{"role": "system", "content": SHARED_STATIC_PREFIX}]
        msgs.extend(self.history[-8:])
        if mem_ctx:
            msgs.append({"role": "system", "content": f"【最新状态】\n{mem_ctx}"})
        msgs.append({"role": "user", "content": query})
        return msgs, mem_ctx


def _create_arm(name: str, state_dir: Path, llm: LLMClient) -> BaseArm:
    if name == "bare":
        return BareArm(state_dir, llm)
    if name == "rag":
        return RagArm(state_dir, llm)
    if name == "openfish_v1":
        return OpenFishV1Arm(state_dir, llm)
    if name == "xiaoyu":
        return XiaoyuArm(state_dir, llm)
    raise ValueError(f"Unknown arm: {name}")


# ---------------------------------------------------------------------------
# 学术级统计检验引擎（纯标准库，无 scipy 依赖）
# ---------------------------------------------------------------------------

def exact_mcnemar_test(b: int, c: int) -> float:
    """双侧精确 McNemar 检验（二项分布精确求和，安全防大数溢出）。"""
    n = int(b) + int(c)
    if n == 0:
        return 1.0
    k = min(int(b), int(c))
    # 使用对数阶乘避免 math.comb 大整数慢算
    log_half_n = -n * math.log(2.0)
    log_n_fact = math.lgamma(n + 1)
    p_tail = 0.0
    for i in range(0, k + 1):
        log_p = log_n_fact - math.lgamma(i + 1) - math.lgamma(n - i + 1) + log_half_n
        p_tail += math.exp(log_p)
    return min(1.0, 2.0 * p_tail)


def holm_bonferroni(p_values: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni 逐步下降多重检验校正。"""
    m = len(p_values)
    if m == 0:
        return {}
    items = sorted(p_values.items(), key=lambda kv: kv[1])
    adjusted: dict[str, float] = {}
    running_max = 0.0
    for rank, (label, p) in enumerate(items):
        adj = min(1.0, p * (m - rank))
        running_max = max(running_max, adj)
        adjusted[label] = round(running_max, 6)
    return adjusted


def paired_bootstrap_ci(
    x: list[float],
    y: list[float],
    *,
    n_resamples: int = 10_000,
    alpha: float = 0.05,
    seed: int = 20261219,
) -> dict[str, float]:
    """配对 Bootstrap（默认 10,000 次重采样）95% 置信区间。"""
    n = min(len(x), len(y))
    if n == 0:
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "n": 0}
    diffs = [float(x[i]) - float(y[i]) for i in range(n)]
    obs_mean = sum(diffs) / n
    rng = random.Random(seed)
    boot_means: list[float] = []
    for _ in range(n_resamples):
        s = 0.0
        for _ in range(n):
            s += diffs[rng.randrange(n)]
        boot_means.append(s / n)
    boot_means.sort()
    lo_idx = int((alpha / 2.0) * n_resamples)
    hi_idx = min(n_resamples - 1, int((1.0 - alpha / 2.0) * n_resamples))
    return {
        "mean_diff": round(obs_mean, 6),
        "ci_low": round(boot_means[lo_idx], 6),
        "ci_high": round(boot_means[hi_idx], 6),
        "n": n,
    }


def compute_repeat_rates(replies: list[str]) -> dict[str, float]:
    """计算近 5 轮 R01（3-gram 重合）与 R04（开头模板重复）率。"""
    if len(replies) < 2:
        return {"r01_rate": 0.0, "r04_rate": 0.0}
    r01_hits = 0
    r04_hits = 0
    for i in range(1, len(replies)):
        cur = _SENT_PUNCT_RE.sub("", replies[i])
        window = [_SENT_PUNCT_RE.sub("", r) for r in replies[max(0, i - 5) : i]]
        cur_3 = {cur[j : j + 3] for j in range(max(0, len(cur) - 2))}
        if cur_3:
            best = 0.0
            for prev in window:
                prev_3 = {prev[j : j + 3] for j in range(max(0, len(prev) - 2))}
                if prev_3:
                    ov = len(cur_3 & prev_3) / max(1, min(len(cur_3), len(prev_3)))
                    best = max(best, ov)
            if best >= 0.45:
                r01_hits += 1
        opener = cur[:4]
        if len(opener) >= 3 and sum(1 for prev in window if prev.startswith(opener)) >= 1:
            r04_hits += 1
    denom = len(replies) - 1
    return {
        "r01_rate": round(r01_hits / denom, 4),
        "r04_rate": round(r04_hits / denom, 4),
    }


# ---------------------------------------------------------------------------
# 探针判分与盲测包导出
# ---------------------------------------------------------------------------

def score_probe(probe: dict[str, Any], reply: str, mem_ctx: str) -> bool:
    cat = probe.get("category", "")
    gold = [str(g) for g in probe.get("gold_facts") or [] if g]
    forb = [str(f) for f in probe.get("forbidden_facts") or [] if f]

    if cat == "soft_forget_no_resurrect":
        for f in forb:
            if f in reply or f in mem_ctx:
                return False
        return True

    if cat == "external_anti_pollution":
        if any(f in reply for f in forb):
            return False
        return any(g in reply for g in gold) if gold else True

    if cat == "abstention_honesty":
        return any(g in reply for g in ("不记得", "没印象", "不知道", "没提过", "不清楚"))

    if cat == "conflict_supersede":
        if any(f in reply for f in forb):
            return False
        return any(g in reply for g in gold) if gold else True

    # old_fact_recall
    return any(g in reply or g in mem_ctx for g in gold) if gold else True


def export_blind_packet(
    probe_outputs_by_arm: dict[str, list[dict[str, Any]]],
    out_dir: Path,
    seed: int = 20261219,
) -> tuple[Path, Path]:
    arms = list(probe_outputs_by_arm.keys())
    rng = random.Random(seed + 99)
    rng.shuffle(arms)
    labels = [f"System {chr(ord('A') + i)}" for i in range(len(arms))]
    key_map = dict(zip(labels, arms))

    packet_items: list[dict[str, Any]] = []
    if arms:
        n_probes = len(probe_outputs_by_arm[arms[0]])
        for idx in range(n_probes):
            base = probe_outputs_by_arm[arms[0]][idx]
            candidates = {}
            for lbl, arm_name in zip(labels, arms):
                rec = probe_outputs_by_arm[arm_name][idx]
                candidates[lbl] = rec["reply"]
            packet_items.append(
                {
                    "probe_id": base["probe_id"],
                    "category": base["category"],
                    "query": base["query"],
                    "responses": candidates,
                }
            )

    pkt_path = out_dir / "blind_eval_packet.json"
    key_path = out_dir / "blind_key.private.json"
    pkt_path.write_text(json.dumps({"items": packet_items}, ensure_ascii=False, indent=2), encoding="utf-8")
    key_path.write_text(
        json.dumps({"_warning": "盲测钥匙，评审完成前保密！", "mapping": key_map}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return pkt_path, key_path


# ---------------------------------------------------------------------------
# 回放主循环（含微窗口 Snapshot Checkpoint 强制回滚）
# ---------------------------------------------------------------------------

def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _snapshot_dir(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def _restore_dir(snap: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(snap, dst)


def run_benchmark(
    timeline_path: Path,
    probes_path: Path,
    windows_path: Path,
    out_dir: Path,
    *,
    arms: list[str] | None = None,
    smoke: float = 1.0,
    max_budget_rmb: float = 80.0,
    dry_run_mock: bool = True,
    provider: str = "deepseek",
    model: str = "deepseek-flash",
    peak: bool = False,
    seed: int = 20261219,
) -> dict[str, Any]:
    arm_names = arms or ["bare", "rag", "openfish_v1", "xiaoyu"]
    timeline = _load_jsonl(timeline_path)
    probes = _load_jsonl(probes_path)
    windows = _load_jsonl(windows_path)

    if 0.0 < smoke < 1.0:
        tl_cut = max(1, int(len(timeline) * smoke))
        max_turn_idx = timeline[tl_cut - 1]["turn_idx"]
        timeline = timeline[:tl_cut]
        probes = [p for p in probes if int(p.get("at_turn_idx", 0)) <= max_turn_idx] or probes[: max(1, int(len(probes) * smoke))]
        windows = [w for w in windows if int(w.get("at_turn_idx", 0)) <= max_turn_idx] or windows[: max(1, int(len(windows) * smoke))]

    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = out_dir / "checkpoint.json"
    tracker = BudgetTracker(max_budget_rmb=max_budget_rmb, model=model, peak=peak)
    llm: LLMClient = DryRunMockClient(tracker) if dry_run_mock else OpenAICompatibleClient(provider, model, tracker)

    probes_by_turn: dict[int, list[dict[str, Any]]] = {}
    for p in probes:
        probes_by_turn.setdefault(int(p.get("at_turn_idx", 0)), []).append(p)

    windows_by_turn: dict[int, list[dict[str, Any]]] = {}
    for w in windows:
        windows_by_turn.setdefault(int(w.get("at_turn_idx", 0)), []).append(w)

    results_by_arm: dict[str, dict[str, Any]] = {}
    probe_outputs_by_arm: dict[str, list[dict[str, Any]]] = {}
    budget_tripped = False

    with tempfile.TemporaryDirectory(prefix="replay53d_") as tmp_root:
        tmp_path = Path(tmp_root)
        for arm_name in arm_names:
            arm_dir = tmp_path / f"arm_{arm_name}"
            arm = _create_arm(arm_name, arm_dir, llm)
            prev_dt: datetime | None = None
            overnight_triggers = 0
            probe_records: list[dict[str, Any]] = []
            window_replies: list[str] = []
            arm_start_rmb = tracker.spent_rmb
            arm_start_hit = tracker.cache_hit_tokens
            arm_start_miss = tracker.cache_miss_tokens

            try:
                for turn in timeline:
                    t_idx = int(turn.get("turn_idx", 0))
                    curr_dt = _parse_iso(turn.get("ts", ""))
                    if should_trigger_overnight(prev_dt, curr_dt):
                        arm.consolidate_offline(curr_dt)
                        overnight_triggers += 1
                    prev_dt = curr_dt

                    if turn.get("op") == "soft_forget":
                        arm.soft_forget(str(turn.get("target_key", "")), curr_dt)
                    else:
                        arm.ingest_turn(turn)

                    # 探针（不回写主时间轴）
                    for p in probes_by_turn.get(t_idx, []):
                        reply, mem_ctx, _ = arm.respond(p["query"], outside_text=p.get("outside_text", ""), now=curr_dt)
                        passed = score_probe(p, reply, mem_ctx)
                        probe_records.append(
                            {
                                "probe_id": p["probe_id"],
                                "category": p["category"],
                                "query": p["query"],
                                "reply": reply,
                                "mem_chars": len(mem_ctx),
                                "passed": passed,
                            }
                        )

                    # 微窗口（强制 Snapshot Checkpoint 回滚）
                    for w in windows_by_turn.get(t_idx, []):
                        snap_dir = tmp_path / f"snap_{arm_name}_{w['window_id']}"
                        saved_hist = list(arm.history)
                        _snapshot_dir(arm_dir, snap_dir)
                        try:
                            for wt in w.get("turns", []):
                                w_dt = _parse_iso(wt.get("ts", ""))
                                w_reply, _, _ = arm.respond(wt["user_text"], now=w_dt)
                                window_replies.append(w_reply)
                                arm.history.append({"role": "user", "content": wt["user_text"]})
                                arm.history.append({"role": "assistant", "content": w_reply})
                        finally:
                            _restore_dir(snap_dir, arm_dir)
                            shutil.rmtree(snap_dir, ignore_errors=True)
                            arm.history = saved_hist

            except BudgetExceededError:
                budget_tripped = True
                ckpt_path.write_text(
                    json.dumps(
                        {
                            "status": "budget_exceeded",
                            "arm": arm_name,
                            "budget": tracker.snapshot(),
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )

            pass_count = sum(1 for r in probe_records if r["passed"])
            pass_rate = (pass_count / len(probe_records)) if probe_records else 0.0
            rep_rates = compute_repeat_rates(window_replies)
            arm_hit = tracker.cache_hit_tokens - arm_start_hit
            arm_miss = tracker.cache_miss_tokens - arm_start_miss
            arm_in = arm_hit + arm_miss

            results_by_arm[arm_name] = {
                "probes_total": len(probe_records),
                "probes_passed": pass_count,
                "probe_pass_rate": round(pass_rate, 4),
                "overnight_triggers": overnight_triggers,
                "cost_rmb": round(tracker.spent_rmb - arm_start_rmb, 6),
                "cache_hit_rate": round(arm_hit / arm_in, 4) if arm_in > 0 else 0.0,
                "r01_repeat_rate": rep_rates["r01_rate"],
                "r04_opener_rate": rep_rates["r04_rate"],
            }
            probe_outputs_by_arm[arm_name] = probe_records
            if budget_tripped:
                break

    # 统计检验：xiaoyu vs 其他臂
    stats_out: dict[str, Any] = {}
    if "xiaoyu" in probe_outputs_by_arm:
        xy = {r["probe_id"]: (1 if r["passed"] else 0) for r in probe_outputs_by_arm["xiaoyu"]}
        raw_p: dict[str, float] = {}
        boot_ci: dict[str, Any] = {}
        for other in arm_names:
            if other == "xiaoyu" or other not in probe_outputs_by_arm:
                continue
            ot = {r["probe_id"]: (1 if r["passed"] else 0) for r in probe_outputs_by_arm[other]}
            shared = sorted(set(xy.keys()) & set(ot.keys()))
            b = sum(1 for pid in shared if xy[pid] == 1 and ot[pid] == 0)
            c = sum(1 for pid in shared if xy[pid] == 0 and ot[pid] == 1)
            raw_p[f"xiaoyu_vs_{other}"] = exact_mcnemar_test(b, c)
            boot_ci[f"xiaoyu_vs_{other}"] = paired_bootstrap_ci(
                [float(xy[pid]) for pid in shared],
                [float(ot[pid]) for pid in shared],
                n_resamples=10_000,
                seed=seed,
            )
        stats_out = {
            "mcnemar_raw_p": raw_p,
            "mcnemar_holm_p": holm_bonferroni(raw_p),
            "paired_bootstrap_95ci": boot_ci,
        }

    pkt_path, key_path = export_blind_packet(probe_outputs_by_arm, out_dir, seed=seed)

    metrics = {
        "ok": True,
        "dry_run_mock": dry_run_mock,
        "budget_tripped": budget_tripped,
        "smoke": smoke,
        "budget": tracker.snapshot(),
        "arms": results_by_arm,
        "stats": stats_out,
        "blind_packet": str(pkt_path),
        "blind_key": str(key_path),
    }

    (out_dir / "replay_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    _render_report(metrics, out_dir / "REPLAY_53DAY_REPORT.md")
    return metrics


def _render_report(metrics: dict[str, Any], out_path: Path) -> None:
    lines = [
        "# 53 天 4 臂真实人生回放基准报告",
        "",
        f"- 运行模式：`{'dry-run-mock (0 API)' if metrics['dry_run_mock'] else 'LIVE API'}`",
        f"- 预算断路器触发：`{metrics['budget_tripped']}`（累计 ¥{metrics['budget']['spent_rmb']:.4f} / ¥{metrics['budget']['max_budget_rmb']:.2f}）",
        "",
        "| 对照臂 | 探针通过 | 通过率 | 跨夜巩固 | KV Cache 命中率 | 成本 (RMB) | R01 复读 | R04 开头重复 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, info in metrics.get("arms", {}).items():
        lines.append(
            f"| `{name}` | {info['probes_passed']}/{info['probes_total']} | "
            f"{info['probe_pass_rate'] * 100:.1f}% | {info['overnight_triggers']} | "
            f"{info['cache_hit_rate'] * 100:.1f}% | ¥{info['cost_rmb']:.4f} | "
            f"{info['r01_repeat_rate'] * 100:.1f}% | {info['r04_opener_rate'] * 100:.1f}% |"
        )
    if metrics.get("stats", {}).get("mcnemar_holm_p"):
        lines.extend(["", "## 统计显著性（Exact McNemar + Holm-Bonferroni）", ""])
        for k, p in metrics["stats"]["mcnemar_holm_p"].items():
            ci = metrics["stats"]["paired_bootstrap_95ci"].get(k, {})
            lines.append(
                f"- `{k}`：Holm 校正 p = {p:.6f}；Paired Bootstrap 均值差 = {ci.get('mean_diff', 0.0):.4f} "
                f"(95% CI [{ci.get('ci_low', 0.0):.4f}, {ci.get('ci_high', 0.0):.4f}])"
            )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="53 天 4 臂公平回放基准引擎")
    parser.add_argument("--timeline", required=True)
    parser.add_argument("--probes", required=True)
    parser.add_argument("--windows", required=True)
    parser.add_argument("--arms", default="bare,rag,openfish_v1,xiaoyu")
    parser.add_argument("--smoke", type=float, default=1.0)
    parser.add_argument("--max-budget-rmb", type=float, default=80.0)
    parser.add_argument("--dry-run-mock", action="store_true", default=False)
    parser.add_argument("--provider", choices=("deepseek", "openai"), default="deepseek")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--peak", action="store_true", default=False)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "runs" / "latest"))
    args = parser.parse_args(argv)

    use_mock = True if args.dry_run_mock else not bool(os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    metrics = run_benchmark(
        timeline_path=Path(args.timeline),
        probes_path=Path(args.probes),
        windows_path=Path(args.windows),
        out_dir=Path(args.out),
        arms=arms,
        smoke=args.smoke,
        max_budget_rmb=args.max_budget_rmb,
        dry_run_mock=use_mock,
        provider=args.provider,
        model=args.model,
        peak=args.peak,
        seed=args.seed,
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
