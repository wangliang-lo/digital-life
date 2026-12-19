#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0-API 周度里程碑压缩器（Agentopia 启发，完全运行在本地 Ollama + 规则兜底）。

功能：
1. 五源容错聚合（dream_logs / her_opinions.jsonl / relationship_ledger.json /
   reading_log.jsonl / drawings.jsonl），按 ISO 周 [start_date, end_date] 过滤；
2. 同前缀双阶段压缩（SUMMARY + 确定性 Python CHECK），校验失败自动带 issues 重试 1 次；
3. Ollama 不可用或两次均未通过校验时，走确定性纯规则降级拼装，保证 100% 不崩、不落脏数据；
4. 原子写入 data_dir/weekly_milestones/YYYY-Www.json 与 latest.json；
5. 提供只读渲染函数 render_latest_weekly_block(data_dir, max_chars=220)。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_OLLAMA_MODEL = "qwen2.5:14b-instruct-q4_K_M"
MAX_DIGEST_CHARS = 220

BANNED_CLICHES = (
    "充实",
    "聊得很开心",
    "收获颇丰",
    "值得回忆",
    "充满意义",
    "度过了一周",
    "增进了感情",
    "期待下周",
    "总的来说",
    "综上所述",
)

SCORE_PATTERN = re.compile(
    r"(?:好感度|亲密度)\s*[:：]?\s*\d+|\b\d{1,3}\s*/\s*100\b"
)
ISO_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")

SYSTEM_PREFIX = (
    "你是数字生命「小鱼」的本地记忆压缩器。只输出合法 JSON，不要任何解释或 Markdown 围栏。\n"
    "硬性规则：\n"
    "1. 只能使用 INPUT 中出现过的日期、事件、人名、书名、画作和原话，严禁编造。\n"
    "2. preserved_quotes 必须原封不动抄自 INPUT.her_opinions 的 quote 字段，一字不改。\n"
    "3. 严禁使用「充实、聊得很开心、增进了感情、收获颇丰、值得回忆、充满意义、度过了一周、期待下周、总的来说、综上所述」等空话。\n"
    "4. 严禁出现好感度分数或 80/100 这类数值评分。\n"
    "5. prompt_digest 用短句口语概括，必须 <= 220 个字符，且至少包含 2~3 个具体事件锚点。\n"
    "输出 JSON 结构：\n"
    "{\n"
    '  "milestones": [{"date": "YYYY-MM-DD", "domain": "relationship|reading|garden|drawing|life", "anchor": "...", "source_ref": "..."}],\n'
    '  "state_updates": [{"subject": "...", "old": "...", "new": "...", "at": "YYYY-MM-DD"}],\n'
    '  "preserved_quotes": [{"opinion_id": "...", "quote": "..."}],\n'
    '  "open_threads": ["..."],\n'
    '  "prompt_digest": "..."\n'
    "}"
)


def parse_week_range(week_id: str | None = None, today: date | None = None) -> tuple[str, date, date]:
    """解析 YYYY-Www 为 (week_id, 周一, 周日)。默认取当前日期所在的 ISO 周。"""
    if week_id:
        m = ISO_WEEK_RE.match(week_id.strip())
        if not m:
            raise ValueError(f"非法 week_id 格式（需 YYYY-Www）: {week_id!r}")
        year, week = int(m.group(1)), int(m.group(2))
        start = date.fromisocalendar(year, week, 1)
        end = start + timedelta(days=6)
        return f"{year:04d}-W{week:02d}", start, end
    ref = today or datetime.now().astimezone().date()
    iso = ref.isocalendar()
    start = date.fromisocalendar(iso.year, iso.week, 1)
    end = start + timedelta(days=6)
    return f"{iso.year:04d}-W{iso.week:02d}", start, end


def _parse_date_prefix(raw: Any) -> date | None:
    """兼容 YYYY-MM-DD 与带时区的 ISO 时间戳。"""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.date()
    except ValueError:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
        if m:
            try:
                return date.fromisoformat(m.group(1))
            except ValueError:
                return None
    return None


def _in_range(raw: Any, start_date: date, end_date: date) -> tuple[bool, str]:
    d = _parse_date_prefix(raw)
    if d is None:
        return False, ""
    return start_date <= d <= end_date, d.isoformat()


def _read_jsonl_safe(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    for line in content.splitlines():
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


def _summarize_dream_md(text: str, max_chars: int = 360) -> str:
    """压缩单日梦境日志，去掉重复空行与纯标题，优先保留「### 日记」段与首段梦境。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    kept: list[str] = []
    for ln in lines:
        if ln.startswith("# 梦境日志") or ln.startswith("## conv:"):
            continue
        kept.append(ln)
    joined = " ".join(kept)
    joined = re.sub(r"\s+", " ", joined).strip()
    if len(joined) > max_chars:
        return joined[: max_chars - 1] + "…"
    return joined


def collect_week_inputs(data_dir: Path, start_date: date, end_date: date) -> dict[str, Any]:
    """容错聚合五源数据并按 [start_date, end_date] 过滤本周条目。"""
    base = Path(data_dir)
    valid_dates = [
        (start_date + timedelta(days=i)).isoformat()
        for i in range((end_date - start_date).days + 1)
    ]

    # 1. dream_logs/YYYY-MM-DD.md
    dreams: list[dict[str, str]] = []
    dream_dir = base / "dream_logs"
    if dream_dir.exists():
        for d_str in valid_dates:
            md_path = dream_dir / f"{d_str}.md"
            if md_path.exists():
                try:
                    raw = md_path.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if raw:
                    dreams.append({
                        "date": d_str,
                        "source_ref": f"dream_logs/{d_str}.md",
                        "excerpt": _summarize_dream_md(raw),
                    })

    # 2. her_opinions.jsonl（原话全文直传，禁止提前改写）
    opinions: list[dict[str, Any]] = []
    for row in _read_jsonl_safe(base / "her_opinions.jsonl"):
        ok, d_str = _in_range(row.get("at") or row.get("ts"), start_date, end_date)
        quote = str(row.get("quote") or "").strip()
        if ok and quote:
            opinions.append({
                "id": str(row.get("id") or ""),
                "at": d_str,
                "topics": list(row.get("topics") or []),
                "quote": quote,
                "source": str(row.get("source") or ""),
            })

    # 3. relationship_ledger.json（仅取本周有更新的共同经历与未兑现约定）
    rel_updates: list[dict[str, Any]] = []
    ledger = _read_json_safe(base / "relationship_ledger.json")
    people = ledger.get("people") if isinstance(ledger.get("people"), dict) else {}
    for person_key, info in people.items():
        if not isinstance(info, dict):
            continue
        address = str(info.get("address") or person_key)
        for item in info.get("shared_things") or []:
            if not isinstance(item, dict):
                continue
            ok, d_str = _in_range(item.get("at"), start_date, end_date)
            if ok:
                rel_updates.append({
                    "person": address,
                    "kind": "shared_thing",
                    "at": d_str,
                    "topic": str(item.get("topic") or ""),
                    "note": str(item.get("note") or ""),
                    "quote": str(item.get("quote") or ""),
                })
        for item in info.get("open_promises") or []:
            if not isinstance(item, dict):
                continue
            ok, d_str = _in_range(item.get("at"), start_date, end_date)
            if ok:
                rel_updates.append({
                    "person": address,
                    "kind": "open_promise",
                    "at": d_str,
                    "text": str(item.get("text") or ""),
                    "quote": str(item.get("quote") or ""),
                })

    # 4. reading_log.jsonl（合并同本书连续章节，保留最新进度与摘要）
    reading_raw: list[dict[str, Any]] = []
    for row in _read_jsonl_safe(base / "reading_log.jsonl"):
        ok, d_str = _in_range(row.get("at"), start_date, end_date)
        book = str(row.get("book") or "").strip()
        if ok and book:
            reading_raw.append({
                "at": d_str,
                "book": book,
                "chapter": row.get("chapter"),
                "summary": str(row.get("summary") or "").strip(),
            })
    reading_merged: list[dict[str, Any]] = []
    by_book: dict[str, dict[str, Any]] = {}
    for row in reading_raw:
        book = row["book"]
        ch = row.get("chapter")
        entry = by_book.get(book)
        if entry is None:
            entry = {
                "book": book,
                "chapters": [ch] if ch is not None else [],
                "latest_at": row["at"],
                "latest_summary": row["summary"],
            }
            by_book[book] = entry
            reading_merged.append(entry)
        else:
            if ch is not None and ch not in entry["chapters"]:
                entry["chapters"].append(ch)
            if row["at"] >= entry["latest_at"]:
                entry["latest_at"] = row["at"]
                if row["summary"]:
                    entry["latest_summary"] = row["summary"]

    # 5. drawings.jsonl
    drawings: list[dict[str, Any]] = []
    for row in _read_jsonl_safe(base / "drawings.jsonl"):
        ok, d_str = _in_range(row.get("at"), start_date, end_date)
        if not ok:
            continue
        label = str(row.get("caption") or row.get("prompt") or row.get("title") or "").strip()
        if label:
            drawings.append({
                "at": d_str,
                "kind": str(row.get("kind") or row.get("action") or "draw"),
                "label": label[:80],
                "name": str(row.get("name") or ""),
            })

    return {
        "range": [start_date.isoformat(), end_date.isoformat()],
        "valid_dates": valid_dates,
        "dream_logs": dreams,
        "her_opinions": opinions,
        "relationship_updates": rel_updates,
        "reading_log": reading_merged,
        "drawings": drawings,
    }


def _build_source_text(week_inputs: dict[str, Any]) -> str:
    return json.dumps(week_inputs, ensure_ascii=False)


def _has_grounding(anchor: str, source_text: str) -> bool:
    """检查事件锚点是否能在原始输入中找到依据（中文 2-gram 或 4 字片段命中）。"""
    clean = re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()]+", "", anchor)
    if not clean:
        return False
    if clean[:4] in source_text:
        return True
    if len(clean) >= 2:
        grams = {clean[i : i + 2] for i in range(len(clean) - 1)}
        if grams and any(g in source_text for g in grams):
            return True
    return clean in source_text


def validate_weekly_milestone(
    data: dict[str, Any],
    valid_dates: set[str],
    valid_quotes: set[str],
    source_text: str,
) -> list[str]:
    """确定性 Python 校验（CHECK 阶段），返回问题列表，空列表代表通过。"""
    issues: list[str] = []
    if not isinstance(data, dict):
        return ["输出不是合法 JSON 对象"]

    # 1. prompt_digest 长度硬上限
    digest = str(data.get("prompt_digest") or "").strip()
    if not digest:
        issues.append("prompt_digest 为空")
    elif len(digest) > MAX_DIGEST_CHARS:
        issues.append(f"prompt_digest 超长: {len(digest)} > {MAX_DIGEST_CHARS}")

    # 2. 空话黑名单与数值好感度拦截
    for word in BANNED_CLICHES:
        if word in digest:
            issues.append(f"包含空洞模板词: {word}")
    if SCORE_PATTERN.search(digest):
        issues.append("检测到数值化好感度评分")

    # 3. 禁止编造日期（必须在 [start_date, end_date] 内）
    milestones = data.get("milestones")
    if milestones is None:
        milestones = []
    if not isinstance(milestones, list):
        issues.append("milestones 字段不是列表")
        milestones = []
    for m in milestones:
        if not isinstance(m, dict):
            issues.append("milestones 存在非对象元素")
            continue
        d = str(m.get("date") or "").strip()
        if d and d not in valid_dates:
            issues.append(f"非法或越界日期: {d}")

    state_updates = data.get("state_updates")
    if state_updates is None:
        state_updates = []
    if not isinstance(state_updates, list):
        issues.append("state_updates 字段不是列表")
        state_updates = []
    for s in state_updates:
        if not isinstance(s, dict):
            continue
        d = str(s.get("at") or "").strip()
        if d and d not in valid_dates:
            issues.append(f"state_updates 越界日期: {d}")

    # 4. 原话字符级精确校验（防篡改）
    preserved = data.get("preserved_quotes")
    if preserved is None:
        preserved = []
    if not isinstance(preserved, list):
        issues.append("preserved_quotes 字段不是列表")
        preserved = []
    for q in preserved:
        if not isinstance(q, dict):
            continue
        qt = str(q.get("quote") or "").strip()
        if qt and qt not in valid_quotes:
            issues.append(f"原话未精确匹配 her_opinions: {qt[:24]}")

    # 5. 若本周存在原话且 digest/preserved_quotes 全空，要求至少留 1 条原话
    if valid_quotes and not preserved:
        issues.append("本周存在 her_opinions 原话，preserved_quotes 至少需保留 1 条")

    # 6. 具体锚点 grounding 校验
    if milestones and source_text:
        hit_anchors = sum(
            1
            for m in milestones
            if isinstance(m, dict) and _has_grounding(str(m.get("anchor") or ""), source_text)
        )
        need = min(2, len(milestones))
        if hit_anchors < need:
            issues.append(f"milestones 锚点 grounding 匹配不足 ({hit_anchors}/{need})")

    return issues


def _default_ollama_chat(
    messages: list[dict[str, str]],
    model: str = DEFAULT_OLLAMA_MODEL,
    url: str = DEFAULT_OLLAMA_URL,
    timeout: float = 60.0,
) -> str:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.2},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return str(((body.get("message") or {}).get("content")) or "").strip()


def _extract_json_obj(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None


def _is_empty_week(week_inputs: dict[str, Any]) -> bool:
    return not any(
        week_inputs.get(k)
        for k in ("dream_logs", "her_opinions", "relationship_updates", "reading_log", "drawings")
    )


def _trim_chars(text: str, limit: int = MAX_DIGEST_CHARS) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    if len(s) <= limit:
        return s
    return s[: limit - 1] + "…"


def build_rule_fallback(week_id: str, week_inputs: dict[str, Any]) -> dict[str, Any]:
    """确定性纯规则降级拼装（0 LLM，100% 合法且 <= 220 字）。"""
    milestones: list[dict[str, str]] = []
    preserved_quotes: list[dict[str, str]] = []
    open_threads: list[str] = []
    parts: list[str] = []

    if _is_empty_week(week_inputs):
        return {
            "milestones": [],
            "state_updates": [],
            "preserved_quotes": [],
            "open_threads": [],
            "prompt_digest": "",
        }

    # 读书锚点
    for r in week_inputs.get("reading_log") or []:
        book = str(r.get("book") or "").strip()
        chs = r.get("chapters") or []
        if chs:
            ch_label = f"第{chs[0]}–{chs[-1]}章" if len(chs) > 1 else f"第{chs[0]}章"
            anchor = f"读《{book}》{ch_label}"
        else:
            anchor = f"读《{book}》"
        milestones.append({
            "date": str(r.get("latest_at") or week_inputs["range"][0]),
            "domain": "reading",
            "anchor": anchor[:25],
            "source_ref": "reading_log.jsonl",
        })
        parts.append(anchor)

    # 画作锚点（去重并清理截断尾标点）
    seen_draw_anchors: set[str] = set()
    for d in reversed(week_inputs.get("drawings") or []):
        lbl = str(d.get("label") or "").strip()
        if lbl:
            short_lbl = lbl[:14].rstrip("（([、，,;； ")
            anchor = f"画「{short_lbl}」"
            if anchor in seen_draw_anchors:
                continue
            seen_draw_anchors.add(anchor)
            milestones.append({
                "date": str(d.get("at") or week_inputs["range"][0]),
                "domain": "drawing",
                "anchor": anchor[:25],
                "source_ref": "drawings.jsonl",
            })
            parts.append(anchor)
            if len(seen_draw_anchors) >= 2:
                break

    # 关系与约定
    for rel in week_inputs.get("relationship_updates") or []:
        if rel.get("kind") == "open_promise":
            txt = str(rel.get("text") or "").strip()
            if txt and txt not in open_threads:
                open_threads.append(txt[:40])
        else:
            topic = str(rel.get("topic") or "").strip()
            note = str(rel.get("note") or topic).strip()
            if note:
                anchor = f"与{rel.get('person', 'TA')}{note[:16]}"
                milestones.append({
                    "date": str(rel.get("at") or week_inputs["range"][0]),
                    "domain": "relationship",
                    "anchor": anchor[:25],
                    "source_ref": "relationship_ledger.json",
                })
                parts.append(anchor)

    # 梦境日志补充（当读书/画作/关系锚点不足时）
    if len(milestones) < 2:
        for dr in (week_inputs.get("dream_logs") or [])[-2:]:
            snippet = str(dr.get("excerpt") or "").strip()[:18]
            if snippet:
                milestones.append({
                    "date": str(dr.get("date") or week_inputs["range"][0]),
                    "domain": "life",
                    "anchor": snippet,
                    "source_ref": str(dr.get("source_ref") or "dream_logs"),
                })
                parts.append(snippet)

    # 最新一条原话（逐字保留）
    opinions = list(week_inputs.get("her_opinions") or [])
    if opinions:
        latest_op = max(opinions, key=lambda x: str(x.get("at") or ""))
        q_text = str(latest_op.get("quote") or "").strip()
        if q_text:
            preserved_quotes.append({
                "opinion_id": str(latest_op.get("id") or ""),
                "quote": q_text,
            })

    # 拼装 <= 220 字 digest
    head = f"【{week_id}】"
    quote_seg = f"说过“{preserved_quotes[0]['quote']}”" if preserved_quotes else ""
    tail = f"待跟进：{open_threads[0]}" if open_threads else ""

    # 优先保障 head + quote_seg，再尽量塞入事件锚点与待跟进
    core_segments = [s for s in parts[:3] if s]
    body_pieces = core_segments + ([quote_seg] if quote_seg else []) + ([tail] if tail else [])
    digest = head + "；".join(body_pieces)
    if len(digest) > MAX_DIGEST_CHARS:
        # 优先缩短 core_segments 或省略 tail，保证原话尽量完整
        reduced_core = [s[:16] for s in core_segments[:2]]
        digest = head + "；".join(reduced_core + ([quote_seg] if quote_seg else []))
    if len(digest) > MAX_DIGEST_CHARS:
        digest = _trim_chars(head + (quote_seg or "；".join(core_segments)), MAX_DIGEST_CHARS)

    return {
        "milestones": milestones[:6],
        "state_updates": [],
        "preserved_quotes": preserved_quotes,
        "open_threads": open_threads[:3],
        "prompt_digest": digest,
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def generate_weekly_rollup(
    data_dir: Path,
    week_id: str | None = None,
    *,
    use_ollama: bool = True,
    ollama_fn: Callable[[list[dict[str, str]]], str] | None = None,
    model: str = DEFAULT_OLLAMA_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = 60.0,
    dry_run: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """执行五源聚合 -> SUMMARY+CHECK（最多重试 1 次）-> 规则降级 -> 原子落盘。"""
    base = Path(data_dir)
    resolved_week, start_date, end_date = parse_week_range(week_id, today=today)
    week_inputs = collect_week_inputs(base, start_date, end_date)
    valid_dates = set(week_inputs["valid_dates"])
    valid_quotes = {
        str(item.get("quote") or "").strip()
        for item in week_inputs["her_opinions"]
        if str(item.get("quote") or "").strip()
    }
    source_text = _build_source_text(week_inputs)

    created_at = datetime.now().astimezone().isoformat(timespec="seconds")
    result_body: dict[str, Any] | None = None
    issues: list[str] = []
    used_mode = "empty"

    if _is_empty_week(week_inputs):
        result_body = build_rule_fallback(resolved_week, week_inputs)
        used_mode = "empty"
    elif use_ollama:
        caller = ollama_fn or (
            lambda msgs: _default_ollama_chat(msgs, model=model, url=ollama_url, timeout=timeout)
        )
        base_messages = [
            {"role": "system", "content": SYSTEM_PREFIX},
            {
                "role": "user",
                "content": (
                    f"WEEK_ID: {resolved_week}\n"
                    f"RANGE: {start_date.isoformat()} ~ {end_date.isoformat()}\n"
                    f"INPUT:\n{source_text}"
                ),
            },
        ]
        # 同前缀双阶段：首次生成 + 校验失败最多重试 1 次
        messages = list(base_messages)
        for attempt in range(2):
            try:
                raw_reply = caller(messages)
            except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
                issues = [f"Ollama 调用失败: {exc}"]
                break
            parsed = _extract_json_obj(raw_reply)
            if parsed is None:
                issues = ["模型输出无法解析为合法 JSON 对象"]
            else:
                issues = validate_weekly_milestone(parsed, valid_dates, valid_quotes, source_text)
                if not issues:
                    result_body = parsed
                    used_mode = "ollama" if attempt == 0 else "ollama_retry"
                    break
            if attempt == 0:
                issue_str = "；".join(issues)
                messages = list(base_messages) + [
                    {"role": "assistant", "content": raw_reply or "{}"},
                    {
                        "role": "user",
                        "content": (
                            f"上一版未通过校验，问题如下：{issue_str}。\n"
                            "请严格修正并重新输出合法 JSON，不要编造日期、不要改写原话、不要使用空话、确保 prompt_digest <= 220 字。"
                        ),
                    },
                ]

    if result_body is None:
        result_body = build_rule_fallback(resolved_week, week_inputs)
        used_mode = "rule_fallback"

    digest = str(result_body.get("prompt_digest") or "").strip()
    check_issues = [] if used_mode == "empty" else validate_weekly_milestone(
        result_body, valid_dates, valid_quotes, source_text
    )

    artifact = {
        "week_id": resolved_week,
        "range": [start_date.isoformat(), end_date.isoformat()],
        "model": f"ollama/{model}" if used_mode.startswith("ollama") else used_mode,
        "mode": used_mode,
        "created_at": created_at,
        "milestones": list(result_body.get("milestones") or []),
        "state_updates": list(result_body.get("state_updates") or []),
        "preserved_quotes": list(result_body.get("preserved_quotes") or []),
        "open_threads": list(result_body.get("open_threads") or []),
        "prompt_digest": digest,
        "check_report": {
            "passed": len(check_issues) == 0,
            "char_count": len(digest),
            "issues": check_issues,
            "initial_issues": issues if used_mode == "rule_fallback" else [],
        },
    }

    if not dry_run:
        out_dir = base / "weekly_milestones"
        _atomic_write_json(out_dir / f"{resolved_week}.json", artifact)
        _atomic_write_json(out_dir / "latest.json", artifact)

    return artifact


def render_latest_weekly_block(data_dir: Path, max_chars: int = MAX_DIGEST_CHARS) -> str:
    """只读读取 latest.json 并返回供 prompt_builder 注入的精简周度块。"""
    latest = _read_json_safe(Path(data_dir) / "weekly_milestones" / "latest.json")
    digest = str(latest.get("prompt_digest") or "").strip()
    if not digest or max_chars <= 0:
        return ""
    if len(digest) > max_chars:
        digest = digest[: max(0, max_chars - 1)] + "…"
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="0-API 周度里程碑压缩器（Ollama + 规则降级）")
    parser.add_argument("--data-dir", required=True, help="数据目录路径")
    parser.add_argument("--week", default=None, help="ISO 周 ID，例如 2026-W51")
    parser.add_argument("--model", default=DEFAULT_OLLAMA_MODEL, help="Ollama 模型名")
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL, help="Ollama /api/chat 地址")
    parser.add_argument("--timeout", type=float, default=60.0, help="Ollama 请求超时秒数")
    parser.add_argument("--no-ollama", action="store_true", help="纯规则离线模式，不调用 Ollama")
    parser.add_argument("--dry-run", action="store_true", help="仅输出结果，不写盘")
    args = parser.parse_args(argv)

    artifact = generate_weekly_rollup(
        data_dir=Path(args.data_dir),
        week_id=args.week,
        use_ollama=not args.no_ollama,
        model=args.model,
        ollama_url=args.ollama_url,
        timeout=args.timeout,
        dry_run=args.dry_run,
    )
    print(json.dumps(artifact, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
