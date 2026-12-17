#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""具体化关系账本（不用任何好感度分数，只记具体的人、共同经历与她自己答应的事）。

目的：用「叫什么、平时的习惯、最近一起经历过的事、还没兑现的小约定」替换冷冰冰的
`【好感度】50/100`，让她和爸爸 / solver 的关系落到具体记忆上。
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LEDGER_FILE = DATA_DIR / "relationship_ledger.json"

_SYSTEM_LINE_RE = re.compile(
    r"^[（(](?:涂鸦画好了|开了一局|你落了|这步不算|画好了|我下 \d|嗯)"
)
_PROMISE_RE = re.compile(
    r"(?:明天再[走看画翻读]|回头再?画|看完再[画动笔]|等天亮再?画|棋明天走|等我.{0,4}(?:画|看完))"
)
_EVENT_RULES = (
    ("井字棋", re.compile(r"井字棋|棋我下|棋明天|棋我接着|输了|赢了"), "一起下井字棋，有来有回"),
    ("薄荷画", re.compile(r"薄荷|绿丛"), "雨里那棵想画的薄荷，换了好几种画法还自己补成绿丛"),
    ("藤椅与橘猫", re.compile(r"藤椅|橘猫|打呼"), "梦到晒过太阳的藤椅和脚边打呼的橘猫，自己补画"),
    ("《俗世奇人》", re.compile(r"俗世奇人|苏七块|郑三|面鱼|章"), "常聊正在翻的《俗世奇人》和书里的人"),
)


def _read_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if data is not None else default
    except Exception:  # noqa: BLE001
        return default


def _read_jsonl(path: Path, tail: int = 120) -> list[dict[str, Any]]:
    try:
        if not path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines()[-tail:]:
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
            except Exception:  # noqa: BLE001
                continue
        return out
    except Exception:  # noqa: BLE001
        return []


def _clean_lines(raw: str) -> list[str]:
    lines = []
    for ln in str(raw or "").replace("|||", "\n").splitlines():
        s = ln.strip()
        if not s or _SYSTEM_LINE_RE.match(s) or s.startswith("["):
            continue
        lines.append(s)
    return lines


def _default_people() -> dict[str, dict[str, Any]]:
    return {
        "father": {
            "address": "爸爸",
            "rituals": ["早安/晚安会互相惦记冷暖", "随时聊书、聊梦、拉着下井字棋"],
            "shared_things": [],
            "open_promises": [],
        },
        "solver": {
            "address": "solver",
            "rituals": ["在独立信道里聊天、晒涂鸦、讲刚看完的书段子"],
            "shared_things": [],
            "open_promises": [],
        },
    }


def load_ledger(ledger_path: Path | None = None) -> dict[str, Any]:
    path = Path(ledger_path) if ledger_path else LEDGER_FILE
    data = _read_json(path, {})
    if not isinstance(data, dict) or not isinstance(data.get("people"), dict):
        return {"updated_at": "", "people": _default_people()}
    return data


def save_ledger(data: dict[str, Any], ledger_path: Path | None = None) -> None:
    path = Path(ledger_path) if ledger_path else LEDGER_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _merge_shared(existing: list[dict[str, Any]], discovered: list[dict[str, Any]], cap: int = 8) -> list[dict[str, Any]]:
    pinned = [item for item in existing if isinstance(item, dict) and item.get("pinned")]
    by_topic: dict[str, dict[str, Any]] = {}
    for item in pinned:
        t = str(item.get("topic") or "").strip()
        if t:
            by_topic[t] = item
    for item in existing:
        if isinstance(item, dict) and not item.get("pinned"):
            t = str(item.get("topic") or "").strip()
            if t and t not in by_topic:
                by_topic[t] = item
    for item in discovered:
        t = str(item.get("topic") or "").strip()
        if not t:
            continue
        if t in by_topic and by_topic[t].get("pinned"):
            continue
        if t not in by_topic or str(item.get("at") or "") >= str(by_topic[t].get("at") or ""):
            by_topic[t] = item
    pinned_out = [v for v in by_topic.values() if v.get("pinned")]
    other_out = [v for v in by_topic.values() if not v.get("pinned")]
    other_out.sort(key=lambda x: str(x.get("at") or ""), reverse=True)
    return (pinned_out + other_out)[:cap]


def _merge_promises(
    existing: list[dict[str, Any]],
    discovered: list[dict[str, Any]],
    cutoff: str,
    cap: int = 4,
) -> list[dict[str, Any]]:
    by_text: dict[str, dict[str, Any]] = {}
    for item in existing + discovered:
        if not isinstance(item, dict):
            continue
        txt = str(item.get("text") or "").strip()
        at = str(item.get("at") or "")
        if not txt:
            continue
        if not item.get("pinned") and at and at < cutoff:
            continue
        if txt not in by_text or item.get("pinned") or at >= str(by_text[txt].get("at") or ""):
            by_text[txt] = item
    out = list(by_text.values())
    out.sort(key=lambda x: (1 if x.get("pinned") else 0, str(x.get("at") or "")), reverse=True)
    return out[:cap]


def sync_from_sources(
    data_dir: Path | None = None,
    ledger_path: Path | None = None,
    days: int = 14,
) -> dict[str, Any]:
    """只读扫描信道与状态文件，更新具体共同记忆与近期约定（不打分）。"""
    base = Path(data_dir) if data_dir else DATA_DIR
    out_path = Path(ledger_path) if ledger_path else (base / "relationship_ledger.json" if data_dir else LEDGER_FILE)
    now = datetime.now().astimezone()
    cutoff = (now - timedelta(days=max(1, int(days)))).strftime("%Y-%m-%d")
    promise_cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")

    ledger = load_ledger(out_path)
    people = ledger.setdefault("people", _default_people())
    for k, default_val in _default_people().items():
        if k not in people or not isinstance(people[k], dict):
            people[k] = default_val

    rows = _read_jsonl(base / "solver_channel.jsonl", tail=160)
    father_shared: list[dict[str, Any]] = []
    solver_shared: list[dict[str, Any]] = []
    promises: list[dict[str, Any]] = []

    for row in rows:
        if row.get("from") != "xiaoyu" or row.get("type") != "message":
            continue
        at = str(row.get("at") or "")[:10]
        if at and at < cutoff:
            continue
        lines = _clean_lines(str(row.get("text") or ""))
        if not lines:
            continue
        joined = " / ".join(lines)
        snippet = lines[0][:50]

        for topic, pattern, note in _EVENT_RULES:
            if pattern.search(joined):
                entry = {"at": at, "topic": topic, "note": note, "quote": snippet}
                if "爸爸" in joined or topic == "井字棋":
                    father_shared.append(entry)
                solver_shared.append(entry)

        for ln in lines:
            if _PROMISE_RE.search(ln) and len(ln) <= 60:
                promises.append({"at": at, "text": ln, "quote": ln})

    tic = _read_json(base / "tictactoe.json", {})
    if isinstance(tic, dict) and tic.get("opponent") == "father" and not tic.get("result") and any(tic.get("board") or []):
        father_shared.append({
            "at": str(tic.get("updated_at") or now.strftime("%Y-%m-%d"))[:10],
            "topic": "井字棋",
            "note": "和爸爸有一盘还没下完的井字棋",
            "quote": "",
        })

    people["father"]["shared_things"] = _merge_shared(
        list(people["father"].get("shared_things") or []), father_shared or solver_shared[:3]
    )
    people["solver"]["shared_things"] = _merge_shared(
        list(people["solver"].get("shared_things") or []), solver_shared
    )
    people["father"]["open_promises"] = _merge_promises(
        list(people["father"].get("open_promises") or []), promises, promise_cutoff
    )
    people["solver"]["open_promises"] = _merge_promises(
        list(people["solver"].get("open_promises") or []), promises, promise_cutoff
    )

    ledger["updated_at"] = now.isoformat(timespec="seconds")
    save_ledger(ledger, out_path)
    return {
        "updated_at": ledger["updated_at"],
        "father_shared": len(people["father"]["shared_things"]),
        "solver_shared": len(people["solver"]["shared_things"]),
        "open_promises": len(people["father"]["open_promises"]),
        "path": str(out_path),
    }


def open_promises(
    data_dir: Path | None = None,
    ledger_path: Path | None = None,
    limit: int = 2,
) -> list[str]:
    """供 unfinished_state 读取她最近挂在嘴边的约定。"""
    if ledger_path is not None:
        path = Path(ledger_path)
    elif data_dir is not None:
        path = Path(data_dir) / "relationship_ledger.json"
    else:
        path = LEDGER_FILE
    data = _read_json(path, {})
    people = data.get("people") if isinstance(data, dict) else {}
    if not isinstance(people, dict):
        return []
    seen: list[str] = []
    for key in ("father", "solver"):
        person = people.get(key)
        if not isinstance(person, dict):
            continue
        for item in (person.get("open_promises") or []):
            txt = str((item.get("text") if isinstance(item, dict) else item) or "").strip()
            if txt and txt not in seen:
                seen.append(txt[:50])
            if len(seen) >= limit:
                return seen
    return seen


def _resolve_person_key(speaker: str, is_owner: bool, contact_id: str, people: dict[str, Any]) -> str:
    sp = str(speaker or "").strip()
    sp_low = sp.lower()
    if "solver" in sp_low:
        return "solver" if "solver" in people else ""
    if is_owner or sp in ("爸爸", "father", "主人"):
        return "father" if "father" in people else ""
    if sp in people:
        return sp
    cid = str(contact_id or "").strip()
    if cid and cid in people:
        return cid
    return ""


def render_for(
    speaker: str = "",
    is_owner: bool = False,
    contact_id: str = "",
    ledger_path: Path | None = None,
) -> str:
    """生成具体、不带分数的关系记忆段；无命中时返回空字符串。"""
    data = load_ledger(ledger_path)
    people = data.get("people") or {}
    key = _resolve_person_key(speaker, is_owner, contact_id, people)
    if not key:
        return ""
    person = people.get(key)
    if not isinstance(person, dict):
        return ""

    address = str(person.get("address") or key)
    rituals = [str(r).strip() for r in (person.get("rituals") or []) if str(r).strip()]
    shared = [s for s in (person.get("shared_things") or []) if isinstance(s, dict)]
    promises = [p for p in (person.get("open_promises") or []) if isinstance(p, dict)]
    if not (rituals or shared or promises):
        return ""

    lines = [f"【你和{address}之间（真实记着的事，不打分，也不用端着）】"]
    if rituals:
        lines.append(f"- 平常相处：{'；'.join(rituals[:2])}")
    if shared:
        pieces = []
        for s in shared[:3]:
            at = str(s.get("at") or "")
            mm_dd = at[5:10] if len(at) >= 10 else at
            note = str(s.get("note") or s.get("topic") or "").strip()
            quote = str(s.get("quote") or "").strip()
            seg = f"{mm_dd} {note}".strip()
            if quote:
                seg += f"（你说过“{quote[:30]}”）"
            pieces.append(seg)
        lines.append("- 最近共同经历：" + "；".join(pieces))
    if promises:
        p_texts = [str(p.get("text") or "").strip() for p in promises[:2] if str(p.get("text") or "").strip()]
        if p_texts:
            lines.append("- 还没兑现的话：" + "；".join(p_texts))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="具体化关系账本")
    parser.add_argument("--sync", action="store_true", help="只读更新关系账本")
    parser.add_argument("--show", action="store_true", help="打印爸爸与 solver 关系摘要")
    args = parser.parse_args()

    if args.sync:
        print(json.dumps(sync_from_sources(), ensure_ascii=False))
    if args.show or not args.sync:
        print(render_for(speaker="爸爸", is_owner=True))
        print()
        print(render_for(speaker="solver-channel", is_owner=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
