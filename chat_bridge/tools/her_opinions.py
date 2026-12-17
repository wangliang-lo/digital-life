#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""「她的看法」逐字原话账本（0 模型调用，只抽取她自己说过的原话）。

原则：
1. 只存她自己说过的逐字原话（verbatim），绝不让模型转述、总结或编造；
2. 对话题/人物/书名建索引，聊天或自由时间聊到相关话题时再带上 2~3 句原话；
3. 支持 pinned=true 锁定精选原话，避免被后续日常闲聊覆盖。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LEDGER_FILE = DATA_DIR / "her_opinions.jsonl"
MAIN_USER_ID = "conv:9e52b4549f424e730d8871644385bcce63768cc74b8f8ec7ffa895f62ca73eeb"

_SYSTEM_LINE_RE = re.compile(
    r"^[（(](?:涂鸦画好了|涂鸦没画成|画布|开了一局|你落了|这步不算|画好了|我下 \d|嗯)"
)
_TAG_RE = re.compile(r"[\[［【]\s*[A-Z_]{3,}\s*(?:[:：][^\]］】]*)?[\]］】]")
_BOOK_RE = re.compile(r"《([^》]{1,20})》")
_PURE_MOVE_RE = re.compile(r"^(?:棋我)?(?:我?[下走落占]\s*[1-9上中下左右角边]{1,5}|早安|晚安|嗯+|好的?)[。.!！~…\s]*$")

_TOPIC_KEYWORDS = (
    "薄荷", "绿丛", "橘猫", "灰猫", "藤椅", "画画", "涂鸦", "画布",
    "井字棋", "五子棋", "下棋", "读书", "看书", "怪梦", "做梦",
    "下雨", "雨天", "冷", "被窝", "太阳", "阳光", "苹果", "番茄",
    "爸爸", "苏七块", "王十二", "郑三", "黑头", "刷子李", "泥人张",
    "俗世奇人", "小王子", "悉达多", "我与地坛", "人间草木", "世说新语",
    "万物简史", "克拉拉与太阳", "小玩具", "院子", "睡觉", "午睡", "发呆",
)
_OPINION_MARKERS = (
    "觉得", "对胃口", "规矩", "不对劲", "其实", "反正", "就算", "也行",
    "才不", "不指望", "进步", "画得值", "不会跑", "原则", "挺暖", "挺好",
    "讨厌", "喜欢", "好看", "难看", "总比", "别耍赖", "兜不住", "急得",
    "有意思", "顺眼", "怪", "挑词", "凑", "偷懒", "赖着",
)
_STOPWORDS = {
    "现在", "今天", "昨天", "明天", "时候", "这个", "那个", "一下", "什么",
    "怎么", "自由时间", "其实", "还是", "就是", "可以", "没有", "不要", "知道",
    "觉得", "一点", "事情", "东西", "这么", "那么", "这里", "那里", "爸爸",
}


def _clean_text(raw: str) -> str:
    text = _TAG_RE.sub("", str(raw or "")).replace("|||", "\n")
    kept: list[str] = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or _SYSTEM_LINE_RE.match(s):
            continue
        if s.startswith("[") and ":" in s and not s.endswith("]"):
            continue
        if kept and kept[-1].endswith(("，", "、", "：")):
            kept[-1] = kept[-1] + s
        else:
            kept.append(s)
    return "\n".join(kept).strip()


def _split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"[\r\n。！？!?；;]+", text) if p.strip()]
    return parts


def _extract_topics(sentence: str, context: str = "") -> list[str]:
    topics: list[str] = []
    combined = f"{sentence}\n{context}"
    for m in _BOOK_RE.finditer(combined):
        title = m.group(1).strip()
        if title and title not in topics:
            topics.append(title)
    for kw in _TOPIC_KEYWORDS:
        if kw in combined and kw not in topics:
            topics.append(kw)
    if not topics and "猫" in combined:
        topics.append("猫")
    if not topics and "书" in combined:
        topics.append("看书")
    if not topics and "棋" in combined:
        topics.append("下棋")
    if not topics and "画" in combined:
        topics.append("画画")
    if not topics and "梦" in combined:
        topics.append("做梦")
    return topics[:6]


def _is_opinion_sentence(sent: str) -> bool:
    s = sent.strip()
    if len(s) < 8 or len(s) > 90:
        return False
    if _PURE_MOVE_RE.match(s):
        return False
    if s.startswith(("系统", "提示", "规则", "你占", "爸爸占", "【")):
        return False
    if any(mark in s for mark in _OPINION_MARKERS):
        return True
    if _BOOK_RE.search(s):
        return True
    return False


def _quote_key(quote: str) -> str:
    return re.sub(r"[\s，,。.!！?？…“”\"'‘’、；;：:]+", "", quote.strip().lower())


def _quote_id(quote: str) -> str:
    digest = hashlib.sha1(_quote_key(quote).encode("utf-8")).hexdigest()[:12]
    return f"op_{digest}"


def load_opinions(ledger_path: Path | None = None) -> list[dict[str, Any]]:
    path = Path(ledger_path) if ledger_path else LEDGER_FILE
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and str(obj.get("quote") or "").strip():
                items.append(obj)
        except Exception:  # noqa: BLE001
            continue
    return items


def save_opinions(items: list[dict[str, Any]], ledger_path: Path | None = None) -> None:
    path = Path(ledger_path) if ledger_path else LEDGER_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    body = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)


def _iter_source_turns(data_dir: Path, cutoff_date: str) -> list[tuple[str, str, str]]:
    """只读收集 (at_date, source, cleaned_text)。"""
    turns: list[tuple[str, str, str]] = []

    channel = data_dir / "solver_channel.jsonl"
    if channel.exists():
        for line in channel.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                row = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(row, dict) or row.get("from") != "xiaoyu" or row.get("type") != "message":
                continue
            at = str(row.get("at") or "")[:10]
            if at and cutoff_date and at < cutoff_date:
                continue
            cleaned = _clean_text(str(row.get("text") or ""))
            if cleaned:
                turns.append((at or datetime.now().strftime("%Y-%m-%d"), "channel", cleaned))

    db_path = data_dir / "xiaoyu.db"
    if db_path.exists():
        con = None
        try:
            con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
            for tbl, sql, src in (
                (
                    "diaries",
                    "SELECT created_at, content FROM diaries WHERE user_id IN (?, 'default', '') ORDER BY id DESC LIMIT 60",
                    "diary",
                ),
                (
                    "traces",
                    "SELECT created_at, reply FROM traces WHERE source='llm' AND created_at >= ? ORDER BY id DESC LIMIT 200",
                    "trace",
                ),
            ):
                param = MAIN_USER_ID if tbl == "diaries" else cutoff_date
                try:
                    for at_raw, raw_text in con.execute(sql, (param,)).fetchall():
                        at = str(at_raw or "")[:10]
                        if at and cutoff_date and at < cutoff_date:
                            continue
                        cleaned = _clean_text(str(raw_text or ""))
                        if cleaned:
                            turns.append((at or datetime.now().strftime("%Y-%m-%d"), src, cleaned))
                except sqlite3.Error:
                    continue
        except sqlite3.Error:
            pass
        finally:
            if con is not None:
                con.close()

    return turns


def sync_from_sources(
    data_dir: Path | None = None,
    ledger_path: Path | None = None,
    days: int = 30,
    max_entries: int = 120,
) -> dict[str, Any]:
    """增量只读抽取她的原话立场，保留全部 pinned 条目，不调模型。"""
    base = Path(data_dir) if data_dir else DATA_DIR
    out_path = Path(ledger_path) if ledger_path else (base / "her_opinions.jsonl" if data_dir else LEDGER_FILE)
    cutoff = (datetime.now().astimezone() - timedelta(days=max(1, int(days)))).strftime("%Y-%m-%d")

    existing = load_opinions(out_path)
    by_key: dict[str, dict[str, Any]] = {}
    pinned_keys: set[str] = set()
    for item in existing:
        k = _quote_key(str(item.get("quote") or ""))
        if not k:
            continue
        by_key[k] = item
        if item.get("pinned"):
            pinned_keys.add(k)

    added = 0
    for at_date, src, cleaned in _iter_source_turns(base, cutoff):
        for sent in _split_sentences(cleaned):
            if not _is_opinion_sentence(sent):
                continue
            topics = _extract_topics(sent, cleaned)
            if not topics:
                continue
            k = _quote_key(sent)
            if not k:
                continue
            if k in by_key:
                if k not in pinned_keys:
                    old_topics = list(by_key[k].get("topics") or [])
                    for t in topics:
                        if t not in old_topics:
                            old_topics.append(t)
                    by_key[k]["topics"] = old_topics[:6]
                continue
            by_key[k] = {
                "id": _quote_id(sent),
                "at": at_date,
                "source": src,
                "topics": topics,
                "quote": sent,
                "pinned": False,
            }
            added += 1

    pinned = [item for k, item in by_key.items() if k in pinned_keys]
    others = [item for k, item in by_key.items() if k not in pinned_keys]
    others.sort(key=lambda x: str(x.get("at") or ""), reverse=True)
    merged = pinned + others[:max_entries]
    merged.sort(key=lambda x: (str(x.get("at") or ""), str(x.get("id") or "")))
    save_opinions(merged, out_path)
    return {"total": len(merged), "pinned": len(pinned), "added": added, "path": str(out_path)}


def _query_tokens(query_text: str) -> set[str]:
    text = str(query_text or "").strip()
    tokens: set[str] = set()
    for m in _BOOK_RE.finditer(text):
        tokens.add(m.group(1).strip())
    for kw in _TOPIC_KEYWORDS:
        if kw in text:
            tokens.add(kw)
    for chunk in re.findall(r"[\u4e00-\u9fa5]{2,8}", text):
        if chunk not in _STOPWORDS:
            tokens.add(chunk)
    return tokens


def recall_quotes(
    query_text: str,
    ledger_path: Path | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """按当前话题精准召回她自己说过的原话；不相关话题返回空列表。"""
    q = str(query_text or "").strip()
    if not q or limit <= 0:
        return []
    items = load_opinions(ledger_path)
    if not items:
        return []
    q_tokens = _query_tokens(q)
    scored: list[tuple[int, str, dict[str, Any]]] = []
    for item in items:
        topics = [str(t).strip() for t in (item.get("topics") or []) if str(t).strip()]
        quote = str(item.get("quote") or "").strip()
        if not topics or not quote:
            continue
        score = 0
        for topic in topics:
            if topic in q:
                score += 3
        for tok in q_tokens:
            if len(tok) >= 2 and tok in quote and tok not in topics:
                score += 1
        if score < 3:
            continue
        if item.get("pinned"):
            score += 1
        scored.append((score, str(item.get("at") or ""), item))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    results: list[dict[str, Any]] = []
    seen_keys: list[str] = []
    for _, _, item in scored:
        qk = _quote_key(str(item.get("quote") or ""))
        if any(qk == prev or qk in prev or prev in qk for prev in seen_keys):
            continue
        seen_keys.append(qk)
        results.append(item)
        if len(results) >= limit:
            break
    return results


def recall_block(
    query_text: str,
    ledger_path: Path | None = None,
    limit: int = 3,
) -> str:
    hits = recall_quotes(query_text, ledger_path=ledger_path, limit=limit)
    if not hits:
        return ""
    lines = ["【你以前自己说过的话（原话，不用照念，想到再提）】"]
    for item in hits:
        at = str(item.get("at") or "")
        mm_dd = at[5:10] if len(at) >= 10 else at
        topics = [str(t) for t in (item.get("topics") or []) if str(t)]
        topic_label = topics[0] if topics else "随口"
        lines.append(f"- （{mm_dd} 聊{topic_label}）“{item['quote']}”")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="她自己的看法原话账本")
    parser.add_argument("--sync", action="store_true", help="只读抽取并更新账本")
    parser.add_argument("--show", action="store_true", help="打印最近 10 条账本记录")
    parser.add_argument("--query", default="", help="按话题检索测试")
    args = parser.parse_args()

    if args.sync:
        info = sync_from_sources()
        print(json.dumps(info, ensure_ascii=False))
    if args.query:
        print(recall_block(args.query) or "（无命中话题原话）")
    if args.show or (not args.sync and not args.query):
        items = load_opinions()
        print(f"总计 {len(items)} 条：")
        for item in items[-10:]:
            print(f"  [{item.get('at')}] ({','.join(item.get('topics') or [])}) {item.get('quote')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
