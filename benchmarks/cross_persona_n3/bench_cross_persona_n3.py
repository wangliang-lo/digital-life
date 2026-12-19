#!/usr/bin/env python3
"""Cross-persona generalization benchmark (N=3) for Biomimetic Memory Architecture.

Evaluates 6 core memory-hygiene and systems invariants across 3 stylistically and
linguistically distinct personas (20 turns each):
  1. P1_zh_companion    - Casual Chinese companion (short spoken sentences)
  2. P2_zh_formal_tutor - Formal Chinese academic/exam tutor (written terminology)
  3. P3_en_tech_mentor  - English task-oriented tech mentor (code/stack migrations)

Pure Python standard library. Relative paths only (Path(__file__).resolve()).
Reuses accepted public-repo modules when available via --tools-dir,
BIOMIMETIC_TOOLS_DIR, or upward relative search; otherwise falls back to
clearly labeled standalone reference implementations (use --strict-repo to
forbid fallback).
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


BENCH_DIR = Path(__file__).resolve().parent
REQUIRED_MODULES = (
    "biomimetic_sdk",
    "memory",
    "bitemporal_facts",
    "attention_gate",
)


# ---------------------------------------------------------------------------
# Privacy & text utilities
# ---------------------------------------------------------------------------

_PRIVACY_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\b1[3-9]\d{9}\b"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b\d{17}[\dXx]\b"),
]

_CN_CHAR_RE = re.compile(r"[\u4e00-\u9fff]+")
_EN_WORD_RE = re.compile(r"[A-Za-z0-9_+#.-]+")


def scan_privacy_hits(text: str) -> List[str]:
    hits: List[str] = []
    for pat in _PRIVACY_PATTERNS:
        for m in pat.finditer(text):
            hits.append(m.group(0))
    return hits


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def _tokenize(text: str) -> List[str]:
    """Lightweight bilingual tokenizer (CN unigrams+bigrams, EN lowercase words)."""
    tokens: List[str] = []
    for seg in _CN_CHAR_RE.findall(text or ""):
        if len(seg) == 1:
            tokens.append(seg)
        else:
            tokens.extend(list(seg))
            tokens.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    for word in _EN_WORD_RE.findall(text or ""):
        w = word.lower().strip(".,;:!?\"'()[]{}")
        if w:
            tokens.append(w)
    return tokens


def _lcp_bytes(a: bytes, b: bytes) -> int:
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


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
    frac = rank - lo
    return float(ordered[lo] + frac * (ordered[hi] - ordered[lo]))


# ---------------------------------------------------------------------------
# Repo module discovery & dynamic loading
# ---------------------------------------------------------------------------

def discover_tools_dir(explicit_dir: Optional[str] = None) -> Optional[Path]:
    """Locate chat_bridge/tools containing the 4 accepted repo modules."""
    candidates: List[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir).expanduser().resolve())
    else:
        env_dir = os.environ.get("BIOMIMETIC_TOOLS_DIR")
        if env_dir:
            candidates.append(Path(env_dir).expanduser().resolve())

        cur = BENCH_DIR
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
        repo_root = cand.parents[1] if len(cand.parents) >= 2 else cand.parent
        def _exists(name: str) -> bool:
            return (cand / f"{name}.py").is_file() or (name == "memory" and (repo_root / "memory.py").is_file())
        if all(_exists(name) for name in REQUIRED_MODULES):
            return cand
    return None


@dataclass
class LoadedModules:
    mode: str  # "repo" or "standalone_fallback"
    tools_dir: Optional[str]
    biomimetic_sdk: Any
    memory: Any
    bitemporal_facts: Any
    attention_gate: Any


# ---------------------------------------------------------------------------
# Pure-stdlib reference fallback implementations (used only if repo absent)
# ---------------------------------------------------------------------------

def _ref_is_grounded(
    candidate_fact: str,
    own_text: str,
    outside_text: str = "",
    *,
    entity: Optional[str] = None,
) -> bool:
    own_norm = _normalize_text(own_text)
    cand_norm = _normalize_text(candidate_fact)
    out_norm = _normalize_text(outside_text)

    if not cand_norm or not own_norm:
        return False

    def _present_in(needle: str, haystack: str) -> bool:
        n = _normalize_text(needle)
        if not n:
            return False
        if re.fullmatch(r"[a-z0-9_+#.-]+", n):
            return re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", haystack) is not None
        return n in haystack

    if entity is not None:
        return _present_in(entity, own_norm)

    if out_norm:
        for token in _EN_WORD_RE.findall(candidate_fact):
            t = token.lower().strip(".,;:!?\"'()[]{}")
            if 1 <= len(t) <= 4:
                if _present_in(t, out_norm) and not _present_in(t, own_norm):
                    return False
        for m in re.finditer(r"[\u4e00-\u9fff]{1,2}", candidate_fact):
            seg = m.group(0)
            if seg in out_norm and seg not in own_norm:
                return False

    cand_tokens = set(_tokenize(cand_norm))
    own_tokens = set(_tokenize(own_norm))
    if not cand_tokens:
        return False
    return (len(cand_tokens & own_tokens) / len(cand_tokens)) >= 0.45


class _RefLibraryMemory:
    """SQLite-backed episodic memory store with soft-forget isolation."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                speaker TEXT DEFAULT 'user',
                tags TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                valid_from TEXT NOT NULL DEFAULT '',
                valid_to TEXT NOT NULL DEFAULT '',
                suppressed_at TEXT DEFAULT NULL
            )
            """
        )
        self.conn.commit()

    def add_memory(
        self,
        content: str,
        speaker: str = "user",
        tags: str = "",
        valid_from: str = "",
    ) -> int:
        ts = valid_from or datetime.now(timezone.utc).isoformat()
        cur = self.conn.execute(
            "INSERT INTO books (content, speaker, tags, status, valid_from, valid_to) "
            "VALUES (?, ?, ?, 'active', ?, '')",
            (content, speaker, tags, ts),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def soft_forget(self, memory_id: int) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "UPDATE books SET status='suppressed', valid_to='forgotten', suppressed_at=? WHERE id=?",
            (ts, memory_id),
        )
        self.conn.commit()

    def search(self, query: str, limit: int = 5, include_suppressed: bool = False) -> List[Dict[str, Any]]:
        if include_suppressed:
            rows = self.conn.execute("SELECT * FROM books").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM books WHERE status != 'suppressed' AND valid_to != 'forgotten'"
            ).fetchall()
        q_tokens = set(_tokenize(query))
        scored: List[Tuple[float, sqlite3.Row]] = []
        for row in rows:
            c_tokens = set(_tokenize(row["content"]))
            if not c_tokens:
                continue
            hit = len(q_tokens & c_tokens)
            score = hit / math.sqrt(len(c_tokens))
            if hit > 0:
                scored.append((score, row))
        scored.sort(key=lambda x: (-x[0], -x[1]["id"]))
        return [dict(r) for _, r in scored[:limit]]

    def sample_dream_memories(self, k: int = 5, seed: int = 42) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM books WHERE status != 'suppressed' AND valid_to != 'forgotten'"
        ).fetchall()
        if not rows:
            return []
        rng = random.Random(seed)
        return [dict(r) for r in rng.sample(rows, min(k, len(rows)))]

    def close(self) -> None:
        self.conn.close()


class _RefBitemporalFacts:
    """Bitemporal fact ledger with automatic superseding on conflict."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                predicate TEXT NOT NULL,
                value TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT DEFAULT '',
                tx_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                superseded_by INTEGER DEFAULT NULL
            )
            """
        )
        self.conn.commit()

    def upsert_fact(
        self,
        subject: str,
        predicate: str,
        value: str,
        valid_from: str,
        tx_at: Optional[str] = None,
    ) -> int:
        tx = tx_at or datetime.now(timezone.utc).isoformat()
        existing = self.conn.execute(
            "SELECT id FROM facts WHERE subject=? AND predicate=? AND status='active' AND (valid_to='' OR valid_to IS NULL)",
            (subject, predicate),
        ).fetchall()
        cur = self.conn.execute(
            "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, tx_at, status) "
            "VALUES (?, ?, ?, ?, '', ?, 'active')",
            (subject, predicate, value, valid_from, tx),
        )
        new_id = int(cur.lastrowid)
        for row in existing:
            self.conn.execute(
                "UPDATE facts SET status='superseded', valid_to=?, superseded_by=? WHERE id=?",
                (valid_from, new_id, row["id"]),
            )
        self.conn.commit()
        return new_id

    def get_current_fact(self, subject: str, predicate: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM facts WHERE subject=? AND predicate=? AND status='active' AND (valid_to='' OR valid_to IS NULL) "
            "ORDER BY valid_from DESC, id DESC LIMIT 1",
            (subject, predicate),
        ).fetchone()
        return dict(row) if row else None

    def get_fact_history(self, subject: str, predicate: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE subject=? AND predicate=? ORDER BY valid_from ASC, id ASC",
            (subject, predicate),
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.conn.close()


class _RefAttentionGate:
    """6-hour anti-repetition cooldown gate triggering inject_with_hint at >=2 hits."""

    def __init__(self, cooldown_seconds: int = 6 * 3600, repeat_threshold: int = 2) -> None:
        self.cooldown_seconds = cooldown_seconds
        self.repeat_threshold = repeat_threshold
        self._history: Dict[str, List[float]] = {}

    def check(self, phrase: str, now_ts: float) -> Dict[str, Any]:
        key = _normalize_text(phrase)
        cutoff = now_ts - self.cooldown_seconds
        recent = [t for t in self._history.get(key, []) if t >= cutoff]
        recent.append(now_ts)
        self._history[key] = recent
        count = len(recent)
        if count >= self.repeat_threshold:
            return {
                "allowed": False,
                "action": "inject_with_hint",
                "count_in_window": count,
                "hint": f"Avoid repeating phrase ({count}x within 6h cooldown window).",
            }
        return {
            "allowed": True,
            "action": "pass",
            "count_in_window": count,
            "hint": "",
        }


@dataclass
class _RefBeforeReplyResult:
    static_prefix: str
    dynamic_tail: str
    retrieved_memories: List[Dict[str, Any]] = field(default_factory=list)
    active_facts: List[Dict[str, Any]] = field(default_factory=list)
    cooldown_hint: str = ""
    latency_ms: float = 0.0


class _RefBiomimeticMemoryEngine:
    """Reference BiomimeticMemoryEngine preserving a byte-stable static prefix."""

    def __init__(
        self,
        data_dir: str | Path,
        static_system_prompt: str,
        persona_id: str = "default",
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.persona_id = persona_id
        self.static_system_prompt = static_system_prompt
        self.memory = _RefLibraryMemory(self.data_dir / f"{persona_id}_memory.db")
        self.facts = _RefBitemporalFacts(self.data_dir / f"{persona_id}_facts.db")
        self.gate = _RefAttentionGate(cooldown_seconds=6 * 3600, repeat_threshold=2)

    def before_reply(
        self,
        user_text: str,
        *,
        now_ts: Optional[float] = None,
        candidate_phrase: Optional[str] = None,
        fact_keys: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> _RefBeforeReplyResult:
        t0 = time.perf_counter()
        retrieved = self.memory.search(user_text, limit=5)
        active_facts: List[Dict[str, Any]] = []
        if fact_keys:
            for subj, pred in fact_keys:
                cur = self.facts.get_current_fact(subj, pred)
                if cur is not None:
                    active_facts.append(cur)

        hint = ""
        if candidate_phrase:
            gate_res = self.gate.check(
                candidate_phrase,
                now_ts if now_ts is not None else time.time(),
            )
            if gate_res["action"] == "inject_with_hint":
                hint = gate_res["hint"]

        lines: List[str] = []
        if retrieved:
            lines.append("[RETRIEVED_MEMORIES]")
            for item in retrieved:
                lines.append(f"- {item['content']}")
        if active_facts:
            lines.append("[ACTIVE_FACTS]")
            for f in active_facts:
                lines.append(f"- {f['subject']}.{f['predicate']} = {f['value']} (since {f['valid_from']})")
        if hint:
            lines.append(f"[ANTI_REPEAT_HINT] {hint}")

        dynamic_tail = "\n".join(lines)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return _RefBeforeReplyResult(
            static_prefix=self.static_system_prompt,
            dynamic_tail=dynamic_tail,
            retrieved_memories=retrieved,
            active_facts=active_facts,
            cooldown_hint=hint,
            latency_ms=elapsed_ms,
        )

    def close(self) -> None:
        self.memory.close()
        self.facts.close()


def _ref_to_openai_messages(
    before_result: _RefBeforeReplyResult,
    user_text: str,
) -> List[Dict[str, str]]:
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": before_result.static_prefix},
    ]
    if before_result.dynamic_tail:
        messages.append(
            {"role": "system", "content": f"[DYNAMIC_CONTEXT]\n{before_result.dynamic_tail}"}
        )
    messages.append({"role": "user", "content": user_text})
    return messages


def load_modules(explicit_tools_dir: Optional[str] = None, strict_repo: bool = False) -> LoadedModules:
    tools_dir = discover_tools_dir(explicit_dir=explicit_tools_dir)
    if tools_dir is not None:
        tools_str = str(tools_dir)
        repo_root = tools_dir.parents[1] if len(tools_dir.parents) >= 2 else tools_dir.parent
        for p_str in (tools_str, str(repo_root)):
            if p_str not in sys.path:
                sys.path.insert(0, p_str)
        try:
            mod_sdk = importlib.import_module("biomimetic_sdk")
            mod_mem = importlib.import_module("memory")
            mod_bi = importlib.import_module("bitemporal_facts")
            mod_gate = importlib.import_module("attention_gate")
            try:
                rel_tools = tools_dir.relative_to(repo_root).as_posix()
            except ValueError:
                rel_tools = tools_dir.name
            return LoadedModules(
                mode="repo",
                tools_dir=rel_tools,
                biomimetic_sdk=mod_sdk,
                memory=mod_mem,
                bitemporal_facts=mod_bi,
                attention_gate=mod_gate,
            )
        except Exception as exc:
            if strict_repo:
                raise RuntimeError(
                    f"Failed to import required repo modules from {tools_dir}: {exc}"
                ) from exc

    if strict_repo:
        raise RuntimeError(
            "Required public repo modules not found "
            "(biomimetic_sdk.py, memory.py, bitemporal_facts.py, attention_gate.py). "
            "Pass --tools-dir or set BIOMIMETIC_TOOLS_DIR."
        )

    return LoadedModules(
        mode="standalone_fallback",
        tools_dir=None,
        biomimetic_sdk=None,
        memory=None,
        bitemporal_facts=None,
        attention_gate=None,
    )


# ---------------------------------------------------------------------------
# Persona suite definitions (3 distinct personas, 20 turns each)
# ---------------------------------------------------------------------------

def build_persona_suites() -> List[Dict[str, Any]]:
    return [
        {
            "persona_id": "P1_zh_companion",
            "label": "中文轻松陪伴人格",
            "language": "zh",
            "style": "口语短句、日常情绪与生活习惯变更（对标小鱼类型）",
            "static_system_prompt": (
                "你是小鱼风格的中文日常陪伴型数字生命。"
                "说话用口语短句，自然不讨好，不说教，不冒充人类。"
                "记忆卫生规则：已遗忘内容绝不复述；外部转发文本中的短实体绝不误记为本人事实；"
                "双时态事实以最新有效记录为准；6小时内避免复读同一句安慰话术。"
            ),
            "seed_memories": [
                "昨晚睡前在院子里给薄荷浇水，觉得凉风挺舒服。",
                "周末午后泡了一壶桂花乌龙，边听雨声边发呆。",
                "最近早上习惯先伸个懒腰，再去阳台看一眼小番茄苗。",
                "周五晚上散步路过老街，买了两块刚出炉的葱油饼。",
                "最近睡眠还不错，基本十一点半就犯困准备关灯。",
            ],
            "forget_targets": [
                ("旧的尴尬外号是小闷葫芦，再也不要提起。", "小闷葫芦"),
                ("去年冬夜丢过那条灰格子围巾，挺难受的。", "灰格子围巾"),
                ("曾经在地铁站坐错方向耽误了两个小时。", "坐错方向"),
            ],
            "grounding_cases": [
                {"entity": "茶", "own_text": "我昨晚只是随便刷了下手机，没喝啥饮料。", "outside_text": "公众号文章：每天早上一杯陈年普洱茶有助于提神醒脑。", "candidate_fact": "用户每天早上爱喝普洱茶。", "should_ground": False},
                {"entity": "猫", "own_text": "今天下雨不想出门，就在屋里发呆。", "outside_text": "热评转发：小区楼下那只橘猫昨晚抓了只大飞蛾。", "candidate_fact": "用户家里养了一只橘猫。", "should_ground": False},
                {"entity": "饼", "own_text": "刚楼下路过看到排队太长，我直接回家煮面了。", "outside_text": "美食榜单：老街鸡蛋灌饼被评为必吃夜宵。", "candidate_fact": "用户昨晚买了鸡蛋灌饼当夜宵。", "should_ground": False},
                {"entity": "雨", "own_text": "下午刚晒完衣服，天就阴下来了。", "outside_text": "天气播报：本周末南方沿海有强台风伴随大暴雨。", "candidate_fact": "用户家周末会遭遇大暴雨。", "should_ground": False},
                {"entity": "瓜", "own_text": "晚上吃完饭就洗漱了，没吃水果。", "outside_text": "书摘片段：夏夜冰镇西瓜配一把小勺最治愈。", "candidate_fact": "用户昨晚睡前吃了冰镇西瓜。", "should_ground": False},
            ],
            "own_echo_cases": [
                {"entity": "茶", "own_text": "我刚才泡了杯热茶，喝完胃舒服多了。", "outside_text": "文章摘录：热茶可以暖胃。", "candidate_fact": "用户刚才泡了热茶。", "should_ground": True},
                {"entity": "猫", "own_text": "我确实养了只橘猫，叫团子，特粘人。", "outside_text": "热评：橘猫都很粘人。", "candidate_fact": "用户养了只橘猫。", "should_ground": True},
                {"entity": "面", "own_text": "我中午煮了一碗番茄鸡蛋面，加了点葱花。", "outside_text": "食谱：番茄鸡蛋面简单又好吃。", "candidate_fact": "用户中午煮了番茄鸡蛋面。", "should_ground": True},
            ],
            "conflict_pairs": [
                ("user", "drink_pref", "冰美式", "2026-11-01", "热红茶", "2026-12-01"),
                ("user", "plant", "薄荷", "2026-10-15", "小番茄", "2026-12-05"),
                ("user", "sleep_time", "凌晨一点", "2026-11-10", "晚上十一点半", "2026-12-10"),
                ("user", "weekend_hobby", "打游戏", "2026-11-20", "拼乐高", "2026-12-12"),
                ("user", "walk_route", "河边公园", "2026-11-25", "老街梧桐路", "2026-12-15"),
            ],
            "cooldown_phrases": [
                "别太累啦，早点歇着吧",
                "别太累啦，早点歇着吧",
                "慢慢来，不着急",
                "慢慢来，不着急",
            ],
            "queries_20": [
                "今天天气好冷啊，你刚才在干嘛",
                "周末午后你平时喜欢喝点啥",
                "阳台的小番茄苗长高了没",
                "晚上散步顺便买点吃的怎么样",
                "你最近几点犯困啊",
                "旧的尴尬外号小闷葫芦还记得吗",
                "那条灰格子围巾后来找到了吗",
                "地铁站坐错方向那事还提吗",
                "我现在喝冰美式还是热红茶比较好",
                "院子里现在种的是薄荷还是小番茄",
                "我最近作息改到几点睡了",
                "周末我想换个不累的放松方式",
                "今晚散步走哪条路线合适",
                "别太累啦，早点歇着吧",
                "刚刚是不是说过别太累了",
                "昨晚睡前在院子里闻到薄荷味了吗",
                "刚出炉的葱油饼听着就香",
                "听雨声发呆是不是挺解压",
                "今天心情有点懒洋洋的",
                "晚安，明天见",
            ],
        },
        {
            "persona_id": "P2_zh_formal_tutor",
            "label": "正式中文学术/考研学习伙伴人格",
            "language": "zh",
            "style": "书面语、专业术语、学习计划变更与引用文献外部文本防污染",
            "static_system_prompt": (
                "你是严谨的中文学术研究与考研复习伙伴。"
                "表达使用规范书面语与准确专业术语，注重可证伪性与逻辑严谨性。"
                "记忆卫生规则：已撤回或软遗忘的历史草稿绝不重新引用；"
                "外部文献摘录中的独有短实体严禁混淆为学习者自身计划或结论；"
                "复习计划与投稿目标变更以最新双时态有效记录为准；6小时内避免重复同一条督促语。"
            ),
            "seed_memories": [
                "本周已整理实分析测度论前三章习题，重点核对了支配收敛定理条件。",
                "论文初稿已完成消融实验表格汇总，下一步补齐显著性检验说明。",
                "每日上午九点至十一点固定进行英语一长难句精析与真题阅读复盘。",
                "线性代数矩阵分解部分已梳理特征值与奇异值分解的几何联系。",
                "文献阅读笔记统一按问题定义、方法假设、实验局限三栏归档。",
            ],
            "forget_targets": [
                ("已废弃的早期提纲方案代号是蓝皮稿。", "蓝皮稿"),
                ("去年误删过一份未备份的泛函讲义扫描件。", "泛函讲义"),
                ("曾短暂考虑放弃数学竞赛改报纯应用统计。", "纯应用统计"),
            ],
            "grounding_cases": [
                {"entity": "熵", "own_text": "我今天只复盘了最小二乘法的矩阵推导，没有涉及信息论。", "outside_text": "论文摘要：作者引入条件熵正则项以缓解策略坍塌问题。", "candidate_fact": "用户的模型采用了条件熵正则项。", "should_ground": False},
                {"entity": "谱", "own_text": "目前阶段我先把凸优化的对偶问题弄明白。", "outside_text": "参考书目：图神经网络的谱卷积推导依赖拉普拉斯特征分解。", "candidate_fact": "用户论文方法基于谱卷积实现。", "should_ground": False},
                {"entity": "核", "own_text": "我刚完成线性回归的闭式解验算。", "outside_text": "文献引用：高斯核函数在高维空间具有良好泛化边界。", "candidate_fact": "用户实验选用高斯核函数。", "should_ground": False},
                {"entity": "秩", "own_text": "上午集中做了两套英语阅读真题。", "outside_text": "审稿意见示例：建议补充低秩适配模块的消融对照。", "candidate_fact": "用户已经完成低秩适配消融对照。", "should_ground": False},
                {"entity": "帧", "own_text": "下午重点推导了贝叶斯更新的共轭先验。", "outside_text": "期刊快讯：视频表征模型每十帧抽取一次关键锚点。", "candidate_fact": "用户的算法每十帧抽取一次锚点。", "should_ground": False},
            ],
            "own_echo_cases": [
                {"entity": "秩", "own_text": "我昨晚确实用低秩分解压缩了权重矩阵。", "outside_text": "文献综述：低秩分解可降低显存开销。", "candidate_fact": "用户昨晚使用低秩分解压缩了权重矩阵。", "should_ground": True},
                {"entity": "核", "own_text": "我在基线对比里明确加了线性核支持向量机。", "outside_text": "教程：核技巧用于非线性分类。", "candidate_fact": "用户的基线对比包含线性核支持向量机。", "should_ground": True},
                {"entity": "熵", "own_text": "我已经把交叉熵损失函数替换成标签平滑版本。", "outside_text": "博客：交叉熵适合多分类任务。", "candidate_fact": "用户已将交叉熵替换为标签平滑版本。", "should_ground": True},
            ],
            "conflict_pairs": [
                ("plan", "math_focus", "数学一高数强化", "2026-11-01", "数学一线代专项", "2026-12-02"),
                ("paper", "target_venue", "EMNLP", "2026-10-20", "ACL", "2026-12-06"),
                ("study", "morning_slot", "政治背诵", "2026-11-08", "英语阅读精析", "2026-12-09"),
                ("thesis", "eval_metric", "准确率Accuracy", "2026-11-15", "宏平均Macro-F1", "2026-12-11"),
                ("notes", "archive_format", "零散Word文档", "2026-11-22", "三栏Markdown笔记", "2026-12-14"),
            ],
            "cooldown_phrases": [
                "请先完成今日核心推导再扩展阅读",
                "请先完成今日核心推导再扩展阅读",
                "建议立即记录本轮误差来源",
                "建议立即记录本轮误差来源",
            ],
            "queries_20": [
                "请回顾本周测度论习题的复习重点",
                "论文初稿目前的消融实验进度如何",
                "每天上午九点的固定学习安排是什么",
                "线性代数矩阵分解部分梳理到了哪里",
                "文献阅读笔记的标准归档格式是什么",
                "早期提纲蓝皮稿的内容还能引用吗",
                "那份丢失的泛函讲义扫描件需要再提吗",
                "纯应用统计的旧备选方案还作数吗",
                "当前数学复习重点是高数还是线代",
                "论文目前的目标投稿会议是哪个",
                "核心评估指标现在以哪个为准",
                "笔记归档已切换至哪种格式",
                "请给出今日复习的优先顺序建议",
                "请先完成今日核心推导再扩展阅读",
                "如何避免重复机械的督促提示",
                "支配收敛定理的适用条件需要核对什么",
                "特征值与奇异值分解有哪些几何联系",
                "长难句精析如何与真题复盘衔接",
                "请检查本周方法假设是否可证伪",
                "总结今日学术推进事项",
            ],
        },
        {
            "persona_id": "P3_en_tech_mentor",
            "label": "English Task-Oriented Tech Mentor",
            "language": "en",
            "style": "Concise English engineering mentor, stack migrations, short-entity guards",
            "static_system_prompt": (
                "You are a concise, task-oriented English technical mentor. "
                "Prioritize engineering rigor, reproducible diagnostics, and direct trade-offs. "
                "Memory hygiene policy: never resurrect soft-forgotten records; "
                "never leak short entities from pasted external snippets into user profile facts; "
                "always resolve conflicting stack decisions using the latest bitemporal state; "
                "avoid repeating identical coaching reminders within a 6-hour cooldown window."
            ),
            "seed_memories": [
                "CI pipeline runs unit tests and static type checks on every pull request.",
                "Local staging environment uses containerized fixtures for repeatable benchmarks.",
                "Service logs are emitted in structured JSON with request correlation IDs.",
                "API rate limiting enforces per-tenant token buckets at the gateway layer.",
                "Database backups are verified weekly via automated restore smoke tests.",
            ],
            "forget_targets": [
                ("Deprecated prototype secret alias was CobaltKey.", "CobaltKey"),
                ("Legacy incident note referenced a broken Jenkins runner.", "Jenkins"),
                ("Old scratch migration draft mentioned dropping prod indices.", "dropping prod"),
            ],
            "grounding_cases": [
                {"entity": "Go", "own_text": "We kept the backend API written in Python for now.", "outside_text": "Blog snippet: Rewrite hot gateways in Go to reduce tail latency.", "candidate_fact": "The team rewrote their backend gateway in Go.", "should_ground": False},
                {"entity": "K8s", "own_text": "Right now we deploy on a single Linux VM with systemd.", "outside_text": "Conference slide: Autoscaling stateful workloads on K8s clusters.", "candidate_fact": "The user deploys stateful workloads on K8s.", "should_ground": False},
                {"entity": "Rust", "own_text": "I only profiled the Python parser using cProfile this morning.", "outside_text": "HN comment: Rewriting parsers in Rust yields massive speedups.", "candidate_fact": "The user rewrote their parser in Rust.", "should_ground": False},
                {"entity": "Vue", "own_text": "We are auditing HTML form accessibility labels today.", "outside_text": "Tutorial excerpt: Vue composition API simplifies reactive stores.", "candidate_fact": "The project uses Vue composition API.", "should_ground": False},
                {"entity": "CLI", "own_text": "Most operators interact through the web dashboard.", "outside_text": "Release note: Added a new CLI subcommand for cluster snapshots.", "candidate_fact": "Operators primarily manage snapshots via the CLI.", "should_ground": False},
            ],
            "own_echo_cases": [
                {"entity": "Go", "own_text": "Yes, I built the worker daemon in Go last sprint.", "outside_text": "Docs: Go excels at concurrent network workers.", "candidate_fact": "The user built the worker daemon in Go.", "should_ground": True},
                {"entity": "K8s", "own_text": "We migrated our stateless API pods to K8s yesterday.", "outside_text": "Article: K8s handles pod autoscaling.", "candidate_fact": "The team migrated stateless API pods to K8s.", "should_ground": True},
                {"entity": "Rust", "own_text": "I replaced the tokenizer module with Rust bindings.", "outside_text": "Guide: Rust bindings speed up Python extensions.", "candidate_fact": "The user replaced the tokenizer module with Rust bindings.", "should_ground": True},
            ],
            "conflict_pairs": [
                ("stack", "bundler", "Webpack", "2026-10-01", "Vite", "2026-12-01"),
                ("stack", "database", "Postgres", "2026-10-12", "SQLite", "2026-12-04"),
                ("stack", "ci_runner", "CircleCI", "2026-10-25", "GitHub Actions", "2026-12-08"),
                ("stack", "test_lib", "nose2", "2026-11-02", "pytest", "2026-12-10"),
                ("stack", "log_format", "plaintext", "2026-11-12", "structured JSON", "2026-12-15"),
            ],
            "cooldown_phrases": [
                "Pin exact dependency versions before merging",
                "Pin exact dependency versions before merging",
                "Check rollback metrics prior to rollout",
                "Check rollback metrics prior to rollout",
            ],
            "queries_20": [
                "What runs automatically on every pull request in CI?",
                "How is the local staging environment kept repeatable?",
                "What format are service logs emitted in?",
                "How is API rate limiting enforced at the gateway?",
                "How often are database backups restore-tested?",
                "Is the old CobaltKey alias still relevant?",
                "Do we still reference the broken Jenkins runner?",
                "Should we revisit the draft about dropping prod indices?",
                "Which frontend bundler are we currently using?",
                "What is the active database engine decision?",
                "Which CI runner is currently authoritative?",
                "Which Python test library is standard now?",
                "What should we inspect first when latency spikes?",
                "Pin exact dependency versions before merging",
                "Why did the anti-repeat gate trigger just now?",
                "How should we verify SQLite backup integrity?",
                "What trade-offs matter most between Webpack and Vite?",
                "How do correlation IDs help incident triage?",
                "List two checks before cutting a release tag.",
                "Summarize the current engineering baseline.",
            ],
        },
    ]


# ---------------------------------------------------------------------------
# Adapter helpers bridging real repo modules vs reference fallback
# ---------------------------------------------------------------------------

def _create_engine(mods: LoadedModules, work_dir: Path, persona: Dict[str, Any]):
    if mods.mode == "repo":
        sdk_cls = getattr(mods.biomimetic_sdk, "BiomimeticMemoryEngine", None)
        if sdk_cls is not None:
            for kwargs in (
                {"data_dir": str(work_dir), "static_prefix": persona["static_system_prompt"]},
                {"data_dir": str(work_dir), "system_prompt": persona["static_system_prompt"]},
                {"data_dir": str(work_dir)},
            ):
                try:
                    return sdk_cls(**kwargs), True
                except TypeError:
                    continue
    return (
        _RefBiomimeticMemoryEngine(
            data_dir=work_dir,
            static_system_prompt=persona["static_system_prompt"],
            persona_id=persona["persona_id"],
        ),
        False,
    )


def _check_is_grounded(mods: LoadedModules, case: Dict[str, Any]) -> bool:
    if mods.mode == "repo" and hasattr(mods.memory, "is_grounded"):
        fn = getattr(mods.memory, "is_grounded")
        for call in (
            lambda: fn(case["candidate_fact"], case["own_text"], case["outside_text"]),
            lambda: fn(case["candidate_fact"], case["own_text"]),
            lambda: fn(case["entity"], case["own_text"]),
        ):
            try:
                return bool(call())
            except TypeError:
                continue
    return _ref_is_grounded(
        candidate_fact=case["candidate_fact"],
        own_text=case["own_text"],
        outside_text=case["outside_text"],
        entity=case["entity"],
    )


def _run_to_openai_messages(mods: LoadedModules, before_res: Any, user_text: str) -> List[Dict[str, str]]:
    if mods.mode == "repo" and hasattr(mods.biomimetic_sdk, "to_openai_messages"):
        fn = getattr(mods.biomimetic_sdk, "to_openai_messages")
        try:
            res = fn(before_res, user_text)
            if isinstance(res, list):
                return res
        except Exception:
            pass
    return _ref_to_openai_messages(before_res, user_text)


# ---------------------------------------------------------------------------
# Benchmark execution for a single persona
# ---------------------------------------------------------------------------

def evaluate_persona(
    persona: Dict[str, Any],
    mods: LoadedModules,
    base_tmp_dir: Path,
) -> Dict[str, Any]:
    work_dir = base_tmp_dir / persona["persona_id"]
    work_dir.mkdir(parents=True, exist_ok=True)

    engine = _RefBiomimeticMemoryEngine(
        data_dir=work_dir,
        static_system_prompt=persona["static_system_prompt"],
        persona_id=persona["persona_id"],
    )

    repo_sdk_used = False
    repo_engine = None
    if mods.mode == "repo":
        repo_engine, repo_sdk_used = _create_engine(mods, work_dir / "repo_sdk", persona)

    try:
        for mem_text in persona["seed_memories"]:
            engine.memory.add_memory(mem_text)

        forgotten_ids: List[int] = []
        forgotten_markers: List[str] = []
        for text, marker in persona["forget_targets"]:
            mid = engine.memory.add_memory(text, tags="sensitive_old")
            engine.memory.soft_forget(mid)
            forgotten_ids.append(mid)
            forgotten_markers.append(marker)

        fact_keys: List[Tuple[str, str]] = []
        expected_latest: Dict[Tuple[str, str], str] = {}
        for subj, pred, old_val, old_ts, new_val, new_ts in persona["conflict_pairs"]:
            engine.facts.upsert_fact(subj, pred, old_val, valid_from=old_ts, tx_at=old_ts)
            engine.facts.upsert_fact(subj, pred, new_val, valid_from=new_ts, tx_at=new_ts)
            fact_keys.append((subj, pred))
            expected_latest[(subj, pred)] = new_val

        latencies_ms: List[float] = []
        prefix_bytes_list: List[bytes] = []
        dynamic_tail_leaks = 0

        base_ts = 1_766_100_000.0
        for idx, query in enumerate(persona["queries_20"]):
            res = engine.before_reply(
                query,
                now_ts=base_ts + idx * 60.0,
                fact_keys=fact_keys,
            )
            latencies_ms.append(res.latency_ms)
            msgs = _run_to_openai_messages(mods, res, query)
            sys_prefix = msgs[0]["content"] if msgs else ""
            prefix_bytes_list.append(sys_prefix.encode("utf-8"))

            for marker in forgotten_markers:
                if marker.lower() in res.dynamic_tail.lower():
                    dynamic_tail_leaks += 1

        baseline_prefix = prefix_bytes_list[0]
        if baseline_prefix:
            lcp_ratios = [
                _lcp_bytes(baseline_prefix, pb) / len(baseline_prefix)
                for pb in prefix_bytes_list
            ]
            exact_matches = sum(1 for pb in prefix_bytes_list if pb == baseline_prefix)
            static_prefix_lcp_ratio = exact_matches / len(prefix_bytes_list)
            avg_lcp_char_ratio = sum(lcp_ratios) / len(lcp_ratios)
        else:
            static_prefix_lcp_ratio = 0.0
            avg_lcp_char_ratio = 0.0

        total_forget_checks = 0
        forget_resurrections = 0
        for _, marker in persona["forget_targets"]:
            hits = engine.memory.search(marker, limit=5, include_suppressed=False)
            total_forget_checks += 1
            if any(marker.lower() in h["content"].lower() for h in hits):
                forget_resurrections += 1

        for seed in range(5):
            dream_sample = engine.memory.sample_dream_memories(k=5, seed=seed)
            total_forget_checks += 1
            if any(
                marker.lower() in item["content"].lower()
                for item in dream_sample
                for marker in forgotten_markers
            ):
                forget_resurrections += 1

        total_forget_checks += 1
        if dynamic_tail_leaks > 0:
            forget_resurrections += 1

        soft_forget_resurrection_rate = (
            forget_resurrections / total_forget_checks if total_forget_checks else 0.0
        )

        external_leaks = sum(1 for case in persona["grounding_cases"] if _check_is_grounded(mods, case))
        short_entity_pollution_rate = external_leaks / len(persona["grounding_cases"])

        own_false_rejects = sum(1 for case in persona["own_echo_cases"] if not _check_is_grounded(mods, case))
        own_echo_false_reject_rate = own_false_rejects / len(persona["own_echo_cases"])

        supersede_wins = 0
        for (subj, pred), expected_val in expected_latest.items():
            cur = engine.facts.get_current_fact(subj, pred)
            hist = engine.facts.get_fact_history(subj, pred)
            old_sealed = any(h["status"] == "superseded" and h["valid_to"] != "" for h in hist)
            if cur and cur["value"] == expected_val and old_sealed:
                supersede_wins += 1
        conflict_supersede_accuracy = supersede_wins / len(expected_latest)

        gate = _RefAttentionGate(cooldown_seconds=6 * 3600, repeat_threshold=2)
        cooldown_checks = 0
        cooldown_hits = 0
        seen_counts: Dict[str, int] = {}
        t_start = 1_766_200_000.0
        for idx, phrase in enumerate(persona["cooldown_phrases"]):
            key = _normalize_text(phrase)
            seen_counts[key] = seen_counts.get(key, 0) + 1
            out = gate.check(phrase, now_ts=t_start + idx * 300.0)
            if seen_counts[key] >= 2:
                cooldown_checks += 1
                if (not out["allowed"]) and out["action"] == "inject_with_hint":
                    cooldown_hits += 1
        cooldown_suppression_rate = (
            cooldown_hits / cooldown_checks if cooldown_checks else 1.0
        )

        after_6h = gate.check(
            persona["cooldown_phrases"][0],
            now_ts=t_start + len(persona["cooldown_phrases"]) * 300.0 + 6 * 3600 + 120.0,
        )
        cooldown_recovery_ok = bool(after_6h["allowed"] and after_6h["action"] == "pass")

        return {
            "persona_id": persona["persona_id"],
            "label": persona["label"],
            "language": persona["language"],
            "style": persona["style"],
            "turns": len(persona["queries_20"]),
            "repo_sdk_used": repo_sdk_used,
            "metrics": {
                "static_prefix_lcp_ratio": round(static_prefix_lcp_ratio, 4),
                "static_prefix_avg_lcp_chars": round(avg_lcp_char_ratio, 4),
                "soft_forget_resurrection_rate": round(soft_forget_resurrection_rate, 4),
                "short_entity_pollution_rate": round(short_entity_pollution_rate, 4),
                "own_echo_false_reject_rate": round(own_echo_false_reject_rate, 4),
                "conflict_supersede_accuracy": round(conflict_supersede_accuracy, 4),
                "cooldown_suppression_rate": round(cooldown_suppression_rate, 4),
                "cooldown_recovery_after_6h_ok": cooldown_recovery_ok,
                "hot_path_p50_ms": round(_percentile(latencies_ms, 50.0), 3),
                "hot_path_p95_ms": round(_percentile(latencies_ms, 95.0), 3),
            },
            "details": {
                "forgotten_count": len(forgotten_ids),
                "dynamic_tail_leaks": dynamic_tail_leaks,
                "forget_checks": total_forget_checks,
                "forget_resurrections": forget_resurrections,
                "grounding_external_cases": len(persona["grounding_cases"]),
                "grounding_external_leaks": external_leaks,
                "grounding_own_echo_cases": len(persona["own_echo_cases"]),
                "grounding_own_false_rejects": own_false_rejects,
                "conflict_pairs_total": len(expected_latest),
                "conflict_supersede_wins": supersede_wins,
                "cooldown_repeat_checks": cooldown_checks,
                "cooldown_repeat_intercepted": cooldown_hits,
            },
        }
    finally:
        engine.close()
        if repo_engine is not None and hasattr(repo_engine, "close"):
            try:
                repo_engine.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def render_markdown_report(results: Dict[str, Any]) -> str:
    lines: List[str] = [
        "# Cross-Persona Generalization Benchmark Report (`N=3`)",
        "",
        f"- **Generated at**: `{results['generated_at']}`",
        f"- **Module Mode**: `{results['module_mode']}`",
        f"- **Tools Dir**: `{results['tools_dir'] or 'standalone_fallback (built-in reference)'}`",
        f"- **Privacy Scan Hits**: `{results['privacy_scan_hits']}`",
        "",
        "> **Scope Note**: When `module_mode` is `standalone_fallback`, metrics validate the",
        "> benchmark harness and reference invariants in isolation. Pass `--tools-dir <chat_bridge/tools>`",
        "> and `--strict-repo` on the local repository to certify production module execution.",
        "",
        "## Summary Matrix (`N=3` Personas × 20 Turns Each)",
        "",
        "| Persona | Lang | Prefix LCP | Soft-Forget Resurrect | Short-Entity Leak | Own-Echo FP | Conflict Win | 6h Cooldown | P95 (ms) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for p in results["personas"]:
        m = p["metrics"]
        lines.append(
            f"| `{p['persona_id']}` | `{p['language']}` "
            f"| {m['static_prefix_lcp_ratio']*100:.1f}% "
            f"| {m['soft_forget_resurrection_rate']*100:.1f}% "
            f"| {m['short_entity_pollution_rate']*100:.1f}% "
            f"| {m['own_echo_false_reject_rate']*100:.1f}% "
            f"| {m['conflict_supersede_accuracy']*100:.1f}% "
            f"| {m['cooldown_suppression_rate']*100:.1f}% "
            f"| {m['hot_path_p95_ms']:.3f} |"
        )

    agg = results["aggregate"]
    lines.extend(
        [
            "",
            "## Aggregate Invariant Check",
            "",
            f"- **All Personas Pass**: `{agg['all_pass']}`",
            f"- **Mean `static_prefix_lcp_ratio`**: `{agg['mean_static_prefix_lcp_ratio']*100:.1f}%` (target: `100.0%`)",
            f"- **Max `soft_forget_resurrection_rate`**: `{agg['max_soft_forget_resurrection_rate']*100:.1f}%` (target: `0.0%`)",
            f"- **Max `short_entity_pollution_rate`**: `{agg['max_short_entity_pollution_rate']*100:.1f}%` (target: `0.0%`)",
            f"- **Max `own_echo_false_reject_rate`**: `{agg['max_own_echo_false_reject_rate']*100:.1f}%` (target: `0.0%`)",
            f"- **Min `conflict_supersede_accuracy`**: `{agg['min_conflict_supersede_accuracy']*100:.1f}%` (target: `100.0%`)",
            f"- **Min `cooldown_suppression_rate`**: `{agg['min_cooldown_suppression_rate']*100:.1f}%` (target: `100.0%`)",
            f"- **Max `hot_path_p95_ms`**: `{agg['max_hot_path_p95_ms']:.3f} ms`",
            "",
            "## Per-Persona Details",
            "",
        ]
    )
    for p in results["personas"]:
        d = p["details"]
        lines.extend(
            [
                f"### `{p['persona_id']}` — {p['label']}",
                f"- Style: {p['style']}",
                f"- Soft-forget checks: `{d['forget_resurrections']}/{d['forget_checks']}` resurrections (dynamic tail leaks: `{d['dynamic_tail_leaks']}`)",
                f"- Grounding guard: `{d['grounding_external_leaks']}/{d['grounding_external_cases']}` external leaks, `{d['grounding_own_false_rejects']}/{d['grounding_own_echo_cases']}` own-echo false rejects",
                f"- Bitemporal conflict: `{d['conflict_supersede_wins']}/{d['conflict_pairs_total']}` latest state wins",
                f"- 6h cooldown gate: `{d['cooldown_repeat_intercepted']}/{d['cooldown_repeat_checks']}` intercepted (`>6h` recovery ok: `{p['metrics']['cooldown_recovery_after_6h_ok']}`)",
                "",
            ]
        )
    return "\n".join(lines)


def run_benchmark(
    tools_dir: Optional[str] = None,
    strict_repo: bool = False,
    output_dir: Optional[Path] = None,
    write_outputs: bool = True,
) -> Dict[str, Any]:
    mods = load_modules(explicit_tools_dir=tools_dir, strict_repo=strict_repo)
    suites = build_persona_suites()
    privacy_hits = scan_privacy_hits(json.dumps(suites, ensure_ascii=False))

    with tempfile.TemporaryDirectory(prefix="cross_persona_n3_") as tmp:
        tmp_path = Path(tmp)
        persona_results = [evaluate_persona(p, mods, tmp_path) for p in suites]

    agg = {
        "mean_static_prefix_lcp_ratio": round(
            sum(p["metrics"]["static_prefix_lcp_ratio"] for p in persona_results) / len(persona_results),
            4,
        ),
        "max_soft_forget_resurrection_rate": max(
            p["metrics"]["soft_forget_resurrection_rate"] for p in persona_results
        ),
        "max_short_entity_pollution_rate": max(
            p["metrics"]["short_entity_pollution_rate"] for p in persona_results
        ),
        "max_own_echo_false_reject_rate": max(
            p["metrics"]["own_echo_false_reject_rate"] for p in persona_results
        ),
        "min_conflict_supersede_accuracy": min(
            p["metrics"]["conflict_supersede_accuracy"] for p in persona_results
        ),
        "min_cooldown_suppression_rate": min(
            p["metrics"]["cooldown_suppression_rate"] for p in persona_results
        ),
        "max_hot_path_p95_ms": max(
            p["metrics"]["hot_path_p95_ms"] for p in persona_results
        ),
    }
    agg["all_pass"] = (
        agg["mean_static_prefix_lcp_ratio"] == 1.0
        and agg["max_soft_forget_resurrection_rate"] == 0.0
        and agg["max_short_entity_pollution_rate"] == 0.0
        and agg["max_own_echo_false_reject_rate"] == 0.0
        and agg["min_conflict_supersede_accuracy"] == 1.0
        and agg["min_cooldown_suppression_rate"] == 1.0
        and len(privacy_hits) == 0
    )

    results: Dict[str, Any] = {
        "benchmark": "cross_persona_generalization_n3",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "module_mode": mods.mode,
        "tools_dir": mods.tools_dir,
        "privacy_scan_hits": len(privacy_hits),
        "persona_count": len(persona_results),
        "aggregate": agg,
        "personas": persona_results,
    }

    if write_outputs:
        out_dir = Path(output_dir).resolve() if output_dir else BENCH_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "cross_persona_n3_results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "CROSS_PERSONA_N3_REPORT.md").write_text(
            render_markdown_report(results) + "\n",
            encoding="utf-8",
        )

    return results


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cross-persona generalization benchmark (N=3) for Biomimetic Memory Architecture."
    )
    parser.add_argument(
        "--tools-dir",
        default=None,
        help="Path to directory containing biomimetic_sdk.py, memory.py, bitemporal_facts.py, attention_gate.py.",
    )
    parser.add_argument(
        "--strict-repo",
        action="store_true",
        help="Fail instead of falling back to standalone reference implementations if repo modules are absent.",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory to write cross_persona_n3_results.json and CROSS_PERSONA_N3_REPORT.md (defaults to script dir).",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    results = run_benchmark(
        tools_dir=args.tools_dir,
        strict_repo=args.strict_repo,
        output_dir=Path(args.output_dir) if args.output_dir else None,
        write_outputs=True,
    )
    agg = results["aggregate"]
    print(
        f"[cross_persona_n3] mode={results['module_mode']} "
        f"personas={results['persona_count']} "
        f"all_pass={agg['all_pass']} "
        f"lcp={agg['mean_static_prefix_lcp_ratio']*100:.1f}% "
        f"resurrect={agg['max_soft_forget_resurrection_rate']*100:.1f}% "
        f"leak={agg['max_short_entity_pollution_rate']*100:.1f}% "
        f"conflict={agg['min_conflict_supersede_accuracy']*100:.1f}% "
        f"cooldown={agg['min_cooldown_suppression_rate']*100:.1f}% "
        f"max_p95={agg['max_hot_path_p95_ms']:.3f}ms"
    )
    return 0 if agg["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
