#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AGA 社交印象压缩账本（0 外部 API 成本，非数值化关系印象）。

借鉴 Affordable Generative Agents (AGA) 的 Social Impression Memory 思想：
把某个联系人近期几十轮对话压缩为 <= 90 字的鲜活印象卡与最多 2 个未完话题锚点，
显著压低系统提示词 Token 开销，同时严格杜绝数值化好感度与客服报告腔。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LEDGER_FILENAME = "social_impressions.json"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_OLLAMA_MODEL = "qwen2.5:14b-instruct-q4_K_M"

MAX_IMPRESSION_CHARS = 90
MAX_OPEN_TOPICS = 2
MAX_TOPIC_CHARS = 24

_SCORE_RE = re.compile(r"(?:好感度|亲密度|信任度|评分)\s*[:：]?\s*\d+|\b\d{1,3}\s*/\s*100\b")
_BANNED_TEMPLATES = (
    "这是一个友善的用户",
    "双方建立了良好关系",
    "建立了良好关系",
    "建立了良好的关系",
    "值得信赖的用户",
    "友好的互动",
    "融洽的氛围",
    "总的来说",
    "综上所述",
    "作为一个AI",
)

_STOPWORDS = {
    "今天", "昨天", "明天", "现在", "时候", "这个", "那个", "一下", "什么",
    "怎么", "其实", "还是", "就是", "可以", "没有", "不要", "知道", "觉得",
    "一点", "事情", "东西", "这么", "那么", "这里", "那里", "自己", "因为",
    "所以", "虽然", "但是", "如果", "而且", "已经", "我们", "你们", "他们",
    "哈哈", "哈哈哈", "嗯嗯", "好的", "可以", "真的", "是不是", "有点",
}

_TOPIC_HINTS = (
    "张江", "南山", "全栈", "前端", "井字棋", "五子棋", "显存", "服务器",
    "薄荷", "番茄", "俗世奇人", "刷子李", "蓝鲸", "乌龟", "涂鸦", "画画",
    "橘猫", "大黄", "莫干山", "露营", "体检", "咖啡", "大麦茶", "红轴",
    "青轴", "加班", "跳槽", "代码", "模型", "睡觉", "下雨", "出差",
)

_OPEN_THREAD_RE = re.compile(
    r"(?:下次|回头|周末|明天|下周|到时候|记得|别忘了|改天|还没).{1,20}"
)

SYSTEM_PREFIX = (
    "你是数字生命「小鱼」的本地社交印象压缩器。只输出合法 JSON，不解释。\n"
    "硬规则：\n"
    "1. 只使用对话里真实出现过的信息，用短句口语概括你对这个人的鲜活印象。\n"
    "2. impression 必须 <= 90 个字符。\n"
    "3. 严禁出现好感度、亲密度或 X/100 之类的数值评分。\n"
    "4. 严禁使用「这是一个友善的用户、双方建立了良好关系、总的来说」等报告腔模板词。\n"
    "5. open_topics 最多 2 条，每条 <= 24 字。\n"
    '输出格式：{"impression": "...", "open_topics": ["..."], "style_note": "..."}'
)


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _ledger_path(data_dir: Path | None) -> Path:
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    return base / LEDGER_FILENAME


def _load_ledger(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"updated_at": "", "contacts": {}}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(obj, dict) and isinstance(obj.get("contacts"), dict):
            return obj
    except (OSError, json.JSONDecodeError):
        pass
    return {"updated_at": "", "contacts": {}}


def _atomic_save_ledger(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def validate_impression(payload: dict[str, Any]) -> list[str]:
    """CHECK 阶段硬校验，返回问题列表（空列表表示通过）。"""
    issues: list[str] = []
    if not isinstance(payload, dict):
        return ["输出不是合法 JSON 对象"]

    imp = str(payload.get("impression") or "").strip()
    if not imp:
        issues.append("impression 为空")
    elif len(imp) > MAX_IMPRESSION_CHARS:
        issues.append(f"impression 超长: {len(imp)} > {MAX_IMPRESSION_CHARS}")

    if _SCORE_RE.search(imp):
        issues.append("检测到数值化好感度或评分")

    for word in _BANNED_TEMPLATES:
        if word in imp:
            issues.append(f"包含禁用模板词: {word}")

    topics = payload.get("open_topics")
    if topics is None:
        topics = []
    if not isinstance(topics, list):
        issues.append("open_topics 不是列表")
    else:
        if len(topics) > MAX_OPEN_TOPICS:
            issues.append(f"open_topics 超过 {MAX_OPEN_TOPICS} 条")
        for t in topics:
            ts = str(t or "").strip()
            if len(ts) > MAX_TOPIC_CHARS:
                issues.append(f"open_topics 单条超长: {len(ts)} > {MAX_TOPIC_CHARS}")
            if _SCORE_RE.search(ts):
                issues.append("open_topics 包含数值评分")

    style_note = str(payload.get("style_note") or "")
    if _SCORE_RE.search(style_note):
        issues.append("style_note 包含数值评分")

    return issues


def _default_ollama_chat(
    messages: list[dict[str, str]],
    model: str = DEFAULT_OLLAMA_MODEL,
    url: str = DEFAULT_OLLAMA_URL,
    timeout: float = 45.0,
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


def _extract_salient_topics(turns: list[dict[str, Any]]) -> list[str]:
    counts: Counter[str] = Counter()
    for t in turns:
        txt = str(t.get("text") or "")
        for kw in _TOPIC_HINTS:
            if kw in txt:
                counts[kw] += 3
        for chunk in re.findall(r"[\u4e00-\u9fa5]{2,4}", txt):
            if chunk not in _STOPWORDS and chunk not in counts:
                counts[chunk] += 1
    return [k for k, _ in counts.most_common(4)]


def _build_rule_impression(
    display_name: str,
    recent_turns: list[dict[str, Any]],
) -> dict[str, Any]:
    """确定性纯规则压缩：高频话题词 + 最近互动日期 + 最多 2 条未完话头。"""
    if not recent_turns:
        return {
            "impression": f"刚认识的{display_name}，还没怎么深聊。",
            "open_topics": [],
            "style_note": "自然不装熟",
        }

    topics = _extract_salient_topics(recent_turns)
    all_text = " ".join(str(t.get("text") or "") for t in recent_turns)

    # 简单风格线索
    if re.search(r"(?:唐完了|就这|菜|少放屁|损|逗)", all_text):
        style_note = "爱互怼开玩笑"
    elif re.search(r"(?:晚安|早安|胃|睡|体检|冷)", all_text):
        style_note = "熟络互相关心"
    else:
        style_note = "随性闲聊"

    latest_at = str(recent_turns[-1].get("at") or "")[:10]
    date_tag = f"（最近{latest_at[5:10]}聊）" if len(latest_at) >= 10 else ""
    topic_str = "、".join(topics[:3]) if topics else "日常闲聊"
    imp = f"{display_name}{date_tag}，爱聊{topic_str}，相处偏{style_note}。"
    if len(imp) > MAX_IMPRESSION_CHARS:
        imp = imp[: MAX_IMPRESSION_CHARS - 1] + "…"

    open_topics: list[str] = []
    for t in reversed(recent_turns):
        txt = str(t.get("text") or "").strip()
        m = _OPEN_THREAD_RE.search(txt)
        if m:
            cand = re.sub(r"[。！？!?，,；;\s]+$", "", m.group(0)).strip()[:MAX_TOPIC_CHARS]
            if cand and cand not in open_topics:
                open_topics.append(cand)
            if len(open_topics) >= MAX_OPEN_TOPICS:
                break
    if not open_topics and topics:
        open_topics.append(topics[0][:MAX_TOPIC_CHARS])

    return {
        "impression": imp,
        "open_topics": open_topics[:MAX_OPEN_TOPICS],
        "style_note": style_note,
    }


def update_impression(
    data_dir: Path | None,
    contact_id: str,
    display_name: str,
    recent_turns: list[dict[str, Any]],
    *,
    ollama_fn: Callable[[list[dict[str, str]]], str] | None = None,
    use_ollama: bool = False,
    model: str = DEFAULT_OLLAMA_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    now: datetime | None = None,
) -> dict[str, Any]:
    """更新单人社交印象卡并原子写入 social_impressions.json（0 外部 API 成本）。"""
    ref_now = _now_local(now)
    turns = [t for t in (recent_turns or []) if isinstance(t, dict) and str(t.get("text") or "").strip()][-30:]
    cid = str(contact_id or "").strip()
    if not cid:
        raise ValueError("contact_id 不能为空")

    result: dict[str, Any] | None = None
    issues: list[str] = []
    mode = "rule_fallback"

    if (ollama_fn is not None or use_ollama) and turns:
        caller = ollama_fn or (
            lambda msgs: _default_ollama_chat(msgs, model=model, url=ollama_url)
        )
        compact_turns = "\n".join(
            f"[{str(t.get('at') or '')[:10]}] {t.get('speaker', '')}: {str(t.get('text') or '').strip()}"
            for t in turns
        )
        base_messages = [
            {"role": "system", "content": SYSTEM_PREFIX},
            {"role": "user", "content": f"对象：{display_name}\n近期对话：\n{compact_turns}"},
        ]
        messages = list(base_messages)
        for attempt in range(2):
            try:
                raw_reply = caller(messages)
            except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
                issues = [f"Ollama 调用失败: {exc}"]
                break
            parsed = _extract_json_obj(raw_reply)
            if parsed is None:
                issues = ["模型输出无法解析为 JSON 对象"]
            else:
                issues = validate_impression(parsed)
                if not issues:
                    result = {
                        "impression": str(parsed.get("impression") or "").strip(),
                        "open_topics": [
                            str(x).strip()[:MAX_TOPIC_CHARS]
                            for x in (parsed.get("open_topics") or [])
                            if str(x).strip()
                        ][:MAX_OPEN_TOPICS],
                        "style_note": str(parsed.get("style_note") or "").strip()[:30],
                    }
                    mode = "ollama" if attempt == 0 else "ollama_retry"
                    break
            if attempt == 0:
                messages = list(base_messages) + [
                    {"role": "assistant", "content": raw_reply or "{}"},
                    {
                        "role": "user",
                        "content": f"未通过校验：{'；'.join(issues)}。请修正并只输出合法 JSON。",
                    },
                ]

    if result is None:
        result = _build_rule_impression(display_name, turns)
        mode = "rule_fallback"

    stamp = ref_now.isoformat(timespec="seconds")
    record = {
        "contact_id": cid,
        "display_name": str(display_name or cid),
        "updated_at": stamp,
        "turn_count": len(turns),
        "mode": mode,
        "impression": result["impression"],
        "open_topics": result["open_topics"],
        "style_note": result["style_note"],
        "check_issues": issues if mode == "rule_fallback" else [],
    }

    path = _ledger_path(data_dir)
    ledger = _load_ledger(path)
    ledger["updated_at"] = stamp
    ledger.setdefault("contacts", {})[cid] = record
    _atomic_save_ledger(path, ledger)
    return record


def render_impression_block(
    data_dir: Path | None,
    contact_id: str,
    max_chars: int = 110,
) -> str:
    """渲染极短单行印象尾块（缺失返回 ''，严格遵守 max_chars）。"""
    if not contact_id or max_chars <= 0:
        return ""
    ledger = _load_ledger(_ledger_path(data_dir))
    entry = (ledger.get("contacts") or {}).get(str(contact_id))
    if not isinstance(entry, dict):
        return ""
    imp = str(entry.get("impression") or "").strip()
    if not imp:
        return ""
    name = str(entry.get("display_name") or contact_id)
    topics = [str(t).strip() for t in (entry.get("open_topics") or []) if str(t).strip()]
    tail = f"；最近聊过：{'/'.join(topics[:2])}（别直接念出来）" if topics else ""
    line = f"【对{name}的印象】{imp}{tail}"
    if len(line) > max_chars:
        line = line[: max(0, max_chars - 1)] + "…"
    return line


def estimate_token_savings(
    raw_turns: list[dict[str, Any]],
    impression_block: str,
) -> dict[str, Any]:
    """量化 AGA 风格压缩前后字符数与压缩比（供实验报告统计降本收益）。"""
    raw_chars = sum(
        len(str(t.get("speaker") or "")) + len(str(t.get("text") or "")) + 2
        for t in (raw_turns or [])
        if isinstance(t, dict)
    )
    comp_chars = len(str(impression_block or ""))
    saved = max(0, raw_chars - comp_chars)
    ratio = round(comp_chars / raw_chars, 4) if raw_chars > 0 else 0.0
    saving_pct = round((saved / raw_chars) * 100.0, 1) if raw_chars > 0 else 0.0
    return {
        "raw_chars": raw_chars,
        "compressed_chars": comp_chars,
        "saved_chars": saved,
        "compression_ratio": ratio,
        "saving_pct": saving_pct,
    }
