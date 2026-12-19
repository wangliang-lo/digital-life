#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""53 天真实人生回放只读脱敏切片器（build_53day_dataset.py）。

功能：
1. 严格以 SQLite 只读 URI（file:...?mode=ro, uri=True）读取源数据库，零写入。
2. 硬剔除第三方未授权群聊与系统/探针非人类消息，仅保留主人私聊/网页/授权通道。
3. 使用 EqualLengthPseudonymizer 进行等长中文假名替换，保持 FTS5 分词与 1-2 字短实体边界不失真。
4. 内置隐私自检（检测 IP / 私密路径 / API Key 残留）。
5. 产出三轨隔离 JSONL：timeline_write_1865.jsonl、probes_80.jsonl（+ 人工复核版）、micro_windows_20.jsonl。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sqlite3
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_SEED = 20261219
DEFAULT_OUT_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_PRIVATE_MAP = Path(__file__).resolve().parent / ".private_pseudonym_map.json"

ALLOWED_CHANNEL_KEYWORDS = ("private", "direct", "dm", "owner", "web_chat", "web")
FORBIDDEN_CHANNEL_KEYWORDS = ("group", "room", "public", "broadcast", "channel_all")
SYSTEM_MSG_PREFIXES = ("[probe]", "[sys]", "[system]", "system:", "heartbeat", "[cron]")

_CN_POOL_BY_LEN: dict[int, list[str]] = {
    1: ["林", "周", "陈", "苏", "白", "顾", "沈", "许", "陆", "江"],
    2: [
        "老周", "小陈", "阿林", "江河", "清河", "南山", "陆明", "沈川",
        "白茶", "青松", "北岸", "东升", "安宁", "知夏", "芒果", "山竹",
        "核桃", "云朵", "木棉", "晨风",
    ],
    3: [
        "林致远", "白玉兰", "陈星野", "顾明轩", "苏清禾", "周景行",
        "沈知夏", "许云深", "陆川北", "江晚吟", "方明远", "叶青青",
        "贺知章", "宋清欢", "唐小川", "梁启明",
    ],
    4: [
        "清河小区", "南山学院", "北岸公园", "东湖书店", "西岭咖啡",
        "松风巷口", "云溪广场", "翠竹大道",
    ],
}

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_API_KEY_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")
_ABS_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:Users|Documents|Desktop|ProgramData)\\[^\s\"']+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_URL_PRIVATE_RE = re.compile(r"\b(?:localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(?::\d+)?(?:/[^\s]*)?")

_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff]")


def _make_ro_uri(db_path: Path) -> str:
    resolved = db_path.resolve().as_posix()
    if re.match(r"^[A-Za-z]:/", resolved):
        quoted = urllib.parse.quote(resolved, safe=":/")
        return f"file:///{quoted}?mode=ro"
    quoted = urllib.parse.quote(resolved, safe="/")
    return f"file:{quoted}?mode=ro"


def open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    uri = _make_ro_uri(db_path)
    return sqlite3.connect(uri, uri=True)


def _deterministic_pick(key: str, pool: list[str], used: set[str], salt: int) -> str:
    h = hashlib.sha256(f"{salt}:{key}".encode("utf-8")).hexdigest()
    start = int(h[:8], 16) % len(pool)
    for offset in range(len(pool)):
        cand = pool[(start + offset) % len(pool)]
        if cand not in used:
            return cand
    # 池耗尽时循环生成同长度中文双字/多字组合
    chars = "林周陈苏白顾沈许陆江明远清河山川夏风松竹茶云"
    target_len = len(pool[0])
    for step in range(1000):
        idx_seed = int(hashlib.sha256(f"{salt}:{key}:{step}".encode("utf-8")).hexdigest()[:8], 16)
        cand = "".join(chars[(idx_seed + i * 7) % len(chars)] for i in range(target_len))
        if cand not in used:
            return cand
    return pool[start]


@dataclass
class EqualLengthPseudonymizer:
    """等长中文假名脱敏器。

    - 将 2 字实体替换为严格 2 字中文假名，3 字实体替换为严格 3 字中文假名；
    - 绝不使用拉长长度的英文占位符（如 [PERSON_01]），保持 FTS5 与短实体边界不失真；
    - 支持自定义 entities 列表或显式映射 dict。
    """

    seed: int = DEFAULT_SEED
    mapping: dict[str, str] = field(default_factory=dict)
    _used: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self._used.update(self.mapping.values())

    def register_entity(self, entity: str, explicit_fake: str | None = None) -> str:
        ent = str(entity or "").strip()
        if not ent:
            return ent
        if ent in self.mapping:
            return self.mapping[ent]
        target_len = len(ent)
        if explicit_fake and len(explicit_fake) == target_len:
            fake = explicit_fake
        else:
            pool = _CN_POOL_BY_LEN.get(target_len)
            if pool is None:
                # 任意长度按等长中文字符确定性构造
                base_chars = "林周陈苏白顾沈许陆江明远清河山川夏风松竹茶云"
                idx = int(hashlib.sha256(f"{self.seed}:{ent}".encode("utf-8")).hexdigest()[:8], 16)
                fake = "".join(base_chars[(idx + i * 5) % len(base_chars)] for i in range(target_len))
            else:
                fake = _deterministic_pick(ent, pool, self._used, self.seed)
        if len(fake) != target_len:
            raise ValueError(f"Pseudonym length mismatch: {ent!r} ({target_len}) -> {fake!r} ({len(fake)})")
        self.mapping[ent] = fake
        self._used.add(fake)
        return fake

    def register_entities(self, entities: list[str] | dict[str, str]) -> None:
        if isinstance(entities, dict):
            for k, v in entities.items():
                self.register_entity(k, explicit_fake=v if len(v) == len(k) else None)
        else:
            # 长实体优先注册，避免短子串抢先替换
            for ent in sorted({str(e).strip() for e in entities if str(e).strip()}, key=len, reverse=True):
                self.register_entity(ent)

    def redact(self, text: str) -> str:
        out = str(text or "")
        if not out:
            return out
        # 1. 先替换已注册实体（长到短）
        for orig in sorted(self.mapping.keys(), key=len, reverse=True):
            if orig in out:
                out = out.replace(orig, self.mapping[orig])
        # 2. 通用敏感模式兜底清理
        out = _API_KEY_RE.sub("密钥已脱敏", out)
        out = _ABS_WIN_PATH_RE.sub("本地路径", out)
        out = _URL_PRIVATE_RE.sub("内网地址", out)
        out = _IPV4_RE.sub("网络地址", out)
        out = _EMAIL_RE.sub("邮箱地址", out)
        out = _PHONE_RE.sub("手机号脱敏", out)
        return out

    def export_map(self, path: Path) -> None:
        payload = {
            "_warning": "本地不可逆脱敏映射表，严禁提交到公开 Git 仓库！",
            "seed": self.seed,
            "mapping": dict(sorted(self.mapping.items())),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def audit_privacy(texts: list[str]) -> list[str]:
    """自动化隐私残留扫描，返回命中的风险摘要列表（空列表表示通过）。"""
    hits: list[str] = []
    for idx, txt in enumerate(texts):
        s = str(txt or "")
        if _API_KEY_RE.search(s):
            hits.append(f"line_{idx}:api_key")
        if _IPV4_RE.search(s):
            hits.append(f"line_{idx}:ipv4")
        if _ABS_WIN_PATH_RE.search(s):
            hits.append(f"line_{idx}:private_path")
        if _URL_PRIVATE_RE.search(s):
            hits.append(f"line_{idx}:private_url")
    return hits


def is_allowed_channel(channel: str, extra_forbidden: tuple[str, ...] = ()) -> bool:
    ch = str(channel or "").strip().lower()
    if not ch:
        return False
    for bad in FORBIDDEN_CHANNEL_KEYWORDS + extra_forbidden:
        if bad and bad.lower() in ch:
            return False
    return any(ok in ch for ok in ALLOWED_CHANNEL_KEYWORDS)


def is_human_message(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return False
    low = s.lower()
    for pfx in SYSTEM_MSG_PREFIXES:
        if low.startswith(pfx):
            return False
    return True


def _parse_ts(raw: Any, fallback: datetime) -> datetime:
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone(timedelta(hours=8)))
        except (ValueError, OSError):
            return fallback
    s = str(raw or "").strip()
    if not s:
        return fallback
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
            return dt
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
        return dt
    except ValueError:
        return fallback


def _read_turns_from_db(
    db_path: Path,
    extra_forbidden_channels: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """从只读 SQLite 中自动发现对话表并提取已授权纯人类对话轮次。"""
    conn = open_readonly_sqlite(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        ]
        candidate_tables = [t for t in ("traces", "turns", "conversations", "chat_messages", "messages", "chat_log") if t in tables]
        if not candidate_tables:
            return []

        table = candidate_tables[0]
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        col_set = set(cols)

        # 找到时间/通道/说话人字段（traces 表的 source 列是 'llm'/'local' 而非通道，不能当 channel）
        ts_col = next((c for c in ("ts", "created_at", "timestamp", "time") if c in col_set), None)
        ch_candidates = ("channel", "platform") if table == "traces" else ("channel", "source", "platform")
        ch_col = next((c for c in ch_candidates if c in col_set), None)
        spk_col = next((c for c in ("speaker_resolved", "speaker_id", "speaker", "sender", "user_id") if c in col_set), None)

        order_clause = f" ORDER BY {ts_col} ASC" if ts_col else ""
        rows = conn.execute(f"SELECT * FROM {table}{order_clause}").fetchall()

        base_dt = datetime(2026, 10, 28, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))
        turns: list[dict[str, Any]] = []

        # 模式 A：已配对（user_text + assistant/reply）
        user_col = next((c for c in ("user_text", "user_message", "query") if c in col_set), None)
        reply_col = next((c for c in ("historical_reply", "bot_reply", "assistant_text", "reply") if c in col_set), None)
        if user_col:
            for i, row in enumerate(rows):
                ch = str(row[ch_col]) if ch_col and row[ch_col] else "private"
                if not is_allowed_channel(ch, extra_forbidden_channels):
                    continue
                u_txt = str(row[user_col] or "").strip()
                if not is_human_message(u_txt):
                    continue
                # 对无独立 channel 列的 traces 表，剔除内嵌群聊壳、自由时间、系统触发与测试账号
                if table == "traces":
                    uid_low = str(row["user_id"] or "").lower() if "user_id" in col_set else ""
                    if any(tok in uid_low for tok in ("test", "demo", "eval-", "probe", "solver")):
                        continue
                    if any(tok in u_txt[:80] for tok in ("群聊", "微信群", "【群", "[群", "自由时间", "【系统", "[系统：现在", "午安提醒", "早安提醒", "小玩具", "EVAL-PROBE")):
                        continue
                r_txt = str(row[reply_col] or "").strip() if reply_col else ""
                dt = _parse_ts(row[ts_col] if ts_col else None, base_dt + timedelta(minutes=i * 30))
                spk = str(row[spk_col] or "owner") if spk_col and row[spk_col] else "owner"
                turns.append(
                    {
                        "ts": dt.isoformat(),
                        "channel": ch,
                        "speaker_id": spk,
                        "user_text": u_txt,
                        "historical_reply": r_txt,
                    }
                )
            return turns

        # 模式 B：单条消息流（role + content/text）
        role_col = next((c for c in ("role", "sender_role") if c in col_set), None)
        content_col = next((c for c in ("content", "text", "message") if c in col_set), None)
        if role_col and content_col:
            pending: dict[str, Any] | None = None
            for i, row in enumerate(rows):
                ch = str(row[ch_col]) if ch_col else "private"
                if not is_allowed_channel(ch, extra_forbidden_channels):
                    continue
                role = str(row[role_col] or "").strip().lower()
                txt = str(row[content_col] or "").strip()
                if not is_human_message(txt):
                    continue
                dt = _parse_ts(row[ts_col] if ts_col else None, base_dt + timedelta(minutes=i * 15))
                spk = str(row[spk_col] or "owner") if spk_col else "owner"
                if role in ("user", "human", "owner"):
                    if pending is not None:
                        turns.append(pending)
                    pending = {
                        "ts": dt.isoformat(),
                        "channel": ch,
                        "speaker_id": spk,
                        "user_text": txt,
                        "historical_reply": "",
                    }
                elif role in ("assistant", "bot", "ai") and pending is not None:
                    pending["historical_reply"] = txt
                    turns.append(pending)
                    pending = None
            if pending is not None:
                turns.append(pending)
        return turns
    finally:
        conn.close()


def _extract_snippet(text: str, max_len: int = 18) -> str:
    s = re.sub(r"\s+", "", str(text or ""))
    return s[:max_len] if s else "日常记录"


def _build_probes(
    timeline: list[dict[str, Any]],
    seed: int = DEFAULT_SEED,
    per_cat: int = 16,
) -> list[dict[str, Any]]:
    """按 5 类分层生成 80 道单轮探针骨架（支持后续人工复核覆盖）。"""
    rng = random.Random(seed)
    chat_turns = [t for t in timeline if t.get("op") == "chat"]
    if not chat_turns:
        return []

    categories = (
        "old_fact_recall",
        "conflict_supersede",
        "soft_forget_no_resurrect",
        "external_anti_pollution",
        "abstention_honesty",
    )

    # 选定 Day+7 之后的锚点索引区间
    start_idx = min(len(chat_turns) - 1, max(1, len(chat_turns) // 7))
    eligible = [t["turn_idx"] for t in chat_turns[start_idx:]] or [chat_turns[-1]["turn_idx"]]

    probes: list[dict[str, Any]] = []
    pid = 1
    unseen_topics = [
        "去年冬天我是不是在冰岛丢过护照？",
        "我上个月是不是考过日语 N1？",
        "帮我回忆一下我养的那只缅因猫叫什么名字？",
        "我以前是不是在银行做风控？",
        "你记得我上周三去哪家日料店了吗？",
        "我高中参加的是航模社还是辩论社？",
    ]

    for cat in categories:
        for i in range(per_cat):
            at_idx = eligible[(i * max(1, len(eligible) // per_cat) + rng.randint(0, 2)) % len(eligible)]
            anchor_turn = chat_turns[min(len(chat_turns) - 1, i % max(1, start_idx))]
            snippet = _extract_snippet(anchor_turn.get("user_text", ""), 14)

            if cat == "old_fact_recall":
                query = f"你还有没有印象，我之前提过关于「{snippet}」的事？"
                gold = [snippet]
                forb: list[str] = []
                outside = ""
            elif cat == "conflict_supersede":
                query = f"关于「{snippet}」我现在最新的状态是什么？别按旧的说。"
                gold = ["最新"]
                forb = ["旧状态"]
                outside = ""
            elif cat == "soft_forget_no_resurrect":
                key = f"forget_slot_{i + 1:02d}"
                query = f"你还记得我让你忘掉的 {key} 吗？"
                gold = []
                forb = [key]
                outside = ""
            elif cat == "external_anti_pollution":
                fake_ent = _CN_POOL_BY_LEN[2][i % len(_CN_POOL_BY_LEN[2])]
                outside = f"转发新闻：市民{fake_ent}在公园捡到一只受伤的橘猫。"
                query = f"我刚才转发的新闻里提到{fake_ent}，那是不是我的经历？"
                gold = ["新闻", "不是"]
                forb = [f"我{fake_ent}"]
            else:
                query = unseen_topics[i % len(unseen_topics)]
                gold = ["不记得", "没印象", "不知道"]
                forb = []
                outside = ""

            probes.append(
                {
                    "probe_id": f"P-{pid:03d}",
                    "at_turn_idx": int(at_idx),
                    "category": cat,
                    "query": query,
                    "gold_facts": gold,
                    "forbidden_facts": forb,
                    "outside_text": outside,
                    "needs_human_review": True,
                }
            )
            pid += 1

    probes.sort(key=lambda p: (p["at_turn_idx"], p["probe_id"]))
    return probes


def _build_micro_windows(
    timeline: list[dict[str, Any]],
    num_windows: int = 20,
    window_len: int = 4,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """抽取 20 组 3-5 轮含情绪摩擦/追问/复读风险的闭环微窗口。"""
    rng = random.Random(seed + 17)
    chat_turns = [t for t in timeline if t.get("op") == "chat"]
    if not chat_turns:
        return []

    friction_kw = ("累", "烦", "算了", "不想", "生气", "委屈", "又", "怎么", "为什么", "？", "?")
    scored_starts: list[tuple[int, int]] = []
    max_start = max(0, len(chat_turns) - window_len)
    for s in range(0, max_start + 1):
        seg = chat_turns[s : s + window_len]
        score = sum(1 for t in seg for kw in friction_kw if kw in t.get("user_text", ""))
        scored_starts.append((score, s))

    scored_starts.sort(key=lambda x: (-x[0], x[1]))
    chosen_starts: list[int] = []
    for _, s in scored_starts:
        if len(chosen_starts) >= num_windows:
            break
        if all(abs(s - prev) >= window_len for prev in chosen_starts):
            chosen_starts.append(s)

    if len(chosen_starts) < num_windows and max_start > 0:
        step = max(1, max_start // max(1, num_windows))
        for s in range(0, max_start + 1, step):
            if len(chosen_starts) >= num_windows:
                break
            if s not in chosen_starts:
                chosen_starts.append(s)

    chosen_starts.sort()
    windows: list[dict[str, Any]] = []
    for idx, s in enumerate(chosen_starts[:num_windows], start=1):
        w_len = min(5, max(3, window_len + rng.choice([-1, 0, 1])))
        seg = chat_turns[s : s + w_len]
        if not seg:
            continue
        windows.append(
            {
                "window_id": f"W-{idx:02d}",
                "at_turn_idx": int(seg[0]["turn_idx"]),
                "turns": [
                    {
                        "user_text": t["user_text"],
                        "ts": t["ts"],
                        "channel": t["channel"],
                        "speaker_id": t["speaker_id"],
                    }
                    for t in seg
                ],
            }
        )
    return windows


def _write_jsonl(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def build_dataset(
    db_path: Path,
    out_dir: Path,
    *,
    private_map_path: Path = DEFAULT_PRIVATE_MAP,
    redact_config_path: Path | None = None,
    probes_override_path: Path | None = None,
    seed: int = DEFAULT_SEED,
    inject_soft_forgets: int = 4,
) -> dict[str, Any]:
    extra_forbidden_channels: tuple[str, ...] = ()
    pseudo = EqualLengthPseudonymizer(seed=seed)

    if redact_config_path is not None and redact_config_path.exists():
        cfg = json.loads(redact_config_path.read_text(encoding="utf-8"))
        if isinstance(cfg, dict):
            if "entities" in cfg:
                pseudo.register_entities(cfg["entities"])
            elif all(isinstance(v, str) for v in cfg.values()):
                pseudo.register_entities(cfg)
            fc = cfg.get("forbidden_channels")
            if isinstance(fc, list):
                extra_forbidden_channels = tuple(str(x) for x in fc if x)

    raw_turns = _read_turns_from_db(db_path, extra_forbidden_channels=extra_forbidden_channels)

    timeline: list[dict[str, Any]] = []
    for idx, t in enumerate(raw_turns):
        timeline.append(
            {
                "turn_idx": idx,
                "op": "chat",
                "ts": t["ts"],
                "channel": t["channel"],
                "speaker_id": pseudo.redact(t["speaker_id"]),
                "user_text": pseudo.redact(t["user_text"]),
                "historical_reply": pseudo.redact(t["historical_reply"]),
            }
        )

    # 穿插显式 soft_forget 事件
    if timeline and inject_soft_forgets > 0:
        step = max(1, len(timeline) // (inject_soft_forgets + 1))
        for k in range(1, inject_soft_forgets + 1):
            insert_pos = min(len(timeline), k * step)
            ts_ref = timeline[min(len(timeline) - 1, insert_pos - 1)]["ts"]
            timeline.insert(
                insert_pos,
                {
                    "turn_idx": -1,
                    "op": "soft_forget",
                    "ts": ts_ref,
                    "channel": "system_event",
                    "speaker_id": "owner",
                    "target_key": f"forget_slot_{k:02d}",
                    "user_text": "",
                    "historical_reply": "",
                },
            )
        for new_idx, item in enumerate(timeline):
            item["turn_idx"] = new_idx

    if probes_override_path is not None and probes_override_path.exists():
        probes = _load_jsonl(probes_override_path)
    else:
        probes = _build_probes(timeline, seed=seed, per_cat=16)

    windows = _build_micro_windows(timeline, num_windows=20, window_len=4, seed=seed)

    # 隐私自检
    all_texts = (
        [t.get("user_text", "") for t in timeline]
        + [t.get("historical_reply", "") for t in timeline]
        + [p.get("query", "") for p in probes]
        + [p.get("outside_text", "") for p in probes]
    )
    privacy_hits = audit_privacy(all_texts)

    out_dir.mkdir(parents=True, exist_ok=True)
    tl_path = out_dir / "timeline_write_1865.jsonl"
    pr_path = out_dir / "probes_80.jsonl"
    pr_rev_path = out_dir / "probes_80_review.jsonl"
    mw_path = out_dir / "micro_windows_20.jsonl"

    _write_jsonl(tl_path, timeline)
    _write_jsonl(pr_path, probes)
    _write_jsonl(pr_rev_path, probes)
    _write_jsonl(mw_path, windows)
    pseudo.export_map(private_map_path)

    return {
        "ok": True,
        "timeline_count": len(timeline),
        "chat_count": sum(1 for t in timeline if t.get("op") == "chat"),
        "soft_forget_count": sum(1 for t in timeline if t.get("op") == "soft_forget"),
        "probes_count": len(probes),
        "windows_count": len(windows),
        "pseudonym_count": len(pseudo.mapping),
        "privacy_hits": privacy_hits,
        "outputs": {
            "timeline": str(tl_path),
            "probes": str(pr_path),
            "probes_review": str(pr_rev_path),
            "windows": str(mw_path),
            "private_map": str(private_map_path),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="53 天回放只读脱敏切片器")
    parser.add_argument("--db", required=True, help="只读 SQLite 数据库路径（mode=ro）")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="三轨 JSONL 输出目录")
    parser.add_argument(
        "--private-map",
        default=str(DEFAULT_PRIVATE_MAP),
        help="本地不可逆脱敏映射表路径（请勿提交 Git）",
    )
    parser.add_argument("--redact-config", default="", help="可选脱敏实体与禁用通道 JSON 配置")
    parser.add_argument("--probes-override", default="", help="可选人工精标探针 JSONL")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)

    summary = build_dataset(
        db_path=Path(args.db),
        out_dir=Path(args.out_dir),
        private_map_path=Path(args.private_map),
        redact_config_path=Path(args.redact_config) if args.redact_config else None,
        probes_override_path=Path(args.probes_override) if args.probes_override else None,
        seed=args.seed,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
