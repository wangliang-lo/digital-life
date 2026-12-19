#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一 Token 预算控管仿生记忆编排器 v2（P1 精修版）。

v2 精修要点（100% 向下兼容 v1 全部函数签名与既有断言）：
1. 热路径零 CREATE TABLE / 零 commit + (path, mtime_ns, size) 进程内缓存：
   - bitemporal_facts.db 严格以 ?mode=ro 只读打开（不存在直接跳过不建表）；
   - 缓存 opinion_drift.jsonl / emotional_residue.json / social_impressions.json /
     weekly_milestones/latest.json / phrase_cooldown.json，稳压热路径 < 2ms。
2. 冷却器改为行级/条级过滤并接入 "inject_with_hint"：
   - suppress 仅拦截命中的单行，不再整块连坐丢弃；
   - inject_with_hint 在该行旁附加轻量防复读软提示。
3. 支持可选参数 prior_memory_texts: list[str] | None = None：
   - 对 P1/P2/P5 与老链路记忆 2-gram 重叠率 >= 0.65 的条目自动去重，记入 telemetry["deduped_items"]。
4. 夜间 6 步升级为 7 步闭环：
   - 保留原有 1~6 步键名不变，新增 7_social_impression_refresh（默认 use_ollama=False，异常隔离）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _try_import(module_name: str) -> Any:
    try:
        return __import__(module_name)
    except Exception:  # noqa: BLE001
        return None


bitemporal_facts = _try_import("bitemporal_facts")
sleep_hippocampus = _try_import("sleep_hippocampus")
emotional_residue = _try_import("emotional_residue")
social_impression = _try_import("social_impression")
weekly_rollup = _try_import("weekly_rollup")
attention_gate = _try_import("attention_gate")
fact_extractor_offline = _try_import("fact_extractor_offline")
biomimetic_health_report = _try_import("biomimetic_health_report")
memory_governance = _try_import("memory_governance")

# ---------------------------------------------------------------------------
# 进程内 (path, mtime_ns, size) 轻量缓存
# ---------------------------------------------------------------------------
_FILE_CACHE: dict[str, tuple[tuple[int, int], Any]] = {}

_STOPWORDS = {
    "今天", "昨天", "明天", "现在", "时候", "这个", "那个", "一下", "什么",
    "怎么", "其实", "还是", "就是", "可以", "没有", "不要", "知道", "觉得",
    "早上", "晚上", "下午", "中午", "刚才", "最近", "是不是", "猜我",
}
_HINT_SUFFIX = "（今天已提过，除非对方主动问，别主动复读）"
_DEDUP_THRESHOLD = 0.65


def clear_runtime_caches() -> None:
    """清空进程内缓存（供单元测试或外部强制刷新使用）。"""
    _FILE_CACHE.clear()


def _stat_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _cached_load(path: Path, loader: Any, default: Any) -> Any:
    sig = _stat_sig(path)
    if sig is None:
        _FILE_CACHE.pop(str(path), None)
        return default
    key = str(path)
    hit = _FILE_CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    try:
        val = loader(path)
    except Exception:  # noqa: BLE001
        return default
    _FILE_CACHE[key] = (sig, val)
    return val


def _load_json_dict(path: Path) -> dict[str, Any]:
    obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    return obj if isinstance(obj, dict) else {}


def _load_jsonl_list(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def _load_pending_redaction_keywords_from(path: Path) -> list[str]:
    words: list[str] = []
    seen: set[str] = set()
    for row in _load_jsonl_list(path):
        if row.get("status") != "pending":
            continue
        for value in row.get("keywords") or []:
            word = str(value or "").strip()
            folded = word.casefold()
            if word and folded not in seen:
                words.append(word)
                seen.add(folded)
    return words


def _load_pending_redaction_keywords(data_dir: Path) -> list[str]:
    return _cached_load(
        Path(data_dir) / "redact_queue.jsonl",
        _load_pending_redaction_keywords_from,
        [],
    )


def _load_facts_ro(path: Path) -> list[dict[str, Any]]:
    """严格以 ?mode=ro 只读读取 bitemporal_facts.db，绝不建表或 commit。"""
    p = path.resolve()
    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(facts)").fetchall()}
        if not cols:
            return []
        rows = con.execute("SELECT * FROM facts ORDER BY valid_from ASC, id ASC").fetchall()
        return [
            {
                "id": int(r["id"]),
                "subject": str(r["subject"]),
                "predicate": str(r["predicate"]),
                "value": str(r["value"]),
                "valid_from": str(r["valid_from"]),
                "valid_to": str(r["valid_to"]) if r["valid_to"] is not None else None,
                "source_quote": str(r["source_quote"] or ""),
            }
            for r in rows
        ]
    finally:
        con.close()


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _parse_iso(raw: Any, fallback: datetime) -> datetime:
    text = str(raw or "").strip()
    if not text:
        return fallback
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=fallback.tzinfo)
    except ValueError:
        return fallback


def _cn_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()·\-]+", "", str(text or ""))
    out: set[str] = set()
    for chunk in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,}", cleaned):
        if len(chunk) == 2:
            if chunk not in _STOPWORDS:
                out.add(chunk)
        else:
            for i in range(len(chunk) - 1):
                bg = chunk[i : i + 2]
                if bg not in _STOPWORDS:
                    out.add(bg)
    return out


def _overlap_ratio(line: str, prior_bigrams: list[set[str]]) -> float:
    if not prior_bigrams:
        return 0.0
    l_bg = _cn_bigrams(line)
    if not l_bg:
        return 0.0
    best = 0.0
    for p_bg in prior_bigrams:
        if not p_bg:
            continue
        r = len(l_bg & p_bg) / len(l_bg)
        if r > best:
            best = r
    return best


def _render_cached_bitemporal_block(
    data_dir: Path,
    query_text: str,
    *,
    subject_hint: str = "",
    limit: int = 3,
) -> str:
    """只读缓存版冲突感知双时态事实召回（无表/无库直接返回 ''）。"""
    q = str(query_text or "").strip()
    if not q or limit <= 0:
        return ""
    db_path = data_dir / "bitemporal_facts.db"
    rows = _cached_load(db_path, _load_facts_ro, [])
    if not rows:
        return ""

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault((r["subject"], r["predicate"]), []).append(r)

    q_bg = _cn_bigrams(q)
    hint = subject_hint.strip()
    scored: list[tuple[int, str, list[dict[str, Any]]]] = []

    try:
        import bitemporal_facts as _bf_mod  # noqa: PLC0415
        _pred_score_fn = getattr(_bf_mod, "_predicate_query_score", None)
    except Exception:  # noqa: BLE001
        _pred_score_fn = None

    for (subj, pred), chain in grouped.items():
        current = next((x for x in reversed(chain) if x["valid_to"] is None), chain[-1])
        history_text = " ".join(
            [subj, pred] + [str(x["value"]) + " " + str(x["source_quote"]) for x in chain]
        )
        score = 0
        subject_hit = bool((hint and subj == hint) or (subj and subj in q))
        if subject_hit:
            score += 1
        pred_score = int(_pred_score_fn(pred, q)) if callable(_pred_score_fn) else (6 if pred in q else 0)
        score += pred_score
        val_hit = any(x["value"] and x["value"] in q for x in chain)
        if val_hit:
            score += 8
        h_bg = _cn_bigrams(history_text)
        overlap = len(q_bg & h_bg)
        if overlap > 0:
            score += min(4, overlap)

        strong_hit = bool(pred_score > 0 or val_hit)
        if not strong_hit and overlap < 2:
            continue
        if hint and subj != hint and not strong_hit and overlap < 2:
            continue
        if score >= 2:
            scored.append((score, current["valid_from"], chain))

    if not scored:
        return ""

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    lines: list[str] = []
    for _, _, chain in scored[:limit]:
        current = next((x for x in reversed(chain) if x["valid_to"] is None), chain[-1])
        prevs = [x for x in chain if x["id"] != current["id"]]
        v_from = current["valid_from"][:10]
        if prevs:
            old_val = prevs[-1]["value"]
            lines.append(
                f"【最新状态（含变更）】{current['subject']}·{current['predicate']}："
                f"现在是「{current['value']}」（{v_from} 起；此前是「{old_val}」）。"
            )
        else:
            lines.append(
                f"【最新状态】{current['subject']}·{current['predicate']}："
                f"「{current['value']}」（{v_from} 起）。"
            )
    return "\n".join(lines)


def _render_cached_drift_block(data_dir: Path, query_text: str, limit: int = 1) -> str:
    """只读缓存版立场演进召回（按 new.at 倒序优先返回最新演进）。"""
    q = str(query_text or "").strip()
    if not q or limit <= 0:
        return ""
    drifts = _cached_load(data_dir / "opinion_drift.jsonl", _load_jsonl_list, [])
    if not drifts:
        return ""
    q_bg = _cn_bigrams(q)
    matched: list[tuple[str, dict[str, Any]]] = []
    for d in drifts:
        anchors = [str(a).strip() for a in (d.get("topic_anchors") or []) if str(a).strip()]
        if any(a in q for a in anchors) or (anchors and any(a in q_bg for a in anchors)):
            new_at = str((d.get("new") or {}).get("at") or "")
            matched.append((new_at, d))
    if not matched:
        return ""
    matched.sort(key=lambda item: item[0], reverse=True)
    lines: list[str] = []
    for _, d in matched[:limit]:
        old = d.get("old") or {}
        new = d.get("new") or {}
        old_q = str(old.get("quote") or "").strip()
        new_q = str(new.get("quote") or "").strip()
        if old_q and new_q:
            lines.append(
                f"【立场演进】你曾说「{old_q}」（{str(old.get('at') or '')[:10]}），"
                f"后来改为「{new_q}」（{str(new.get('at') or '')[:10]}）。"
            )
    return "\n".join(lines)


def _render_cached_residue_block(data_dir: Path, ref_now: datetime) -> str:
    """只读缓存版情绪余波渲染（无数字情绪短句）。"""
    res_path = data_dir / "emotional_residue.json"
    if not res_path.exists():
        return ""
    data = _cached_load(res_path, _load_json_dict, {})
    items = data.get("items") if isinstance(data.get("items"), dict) else {}
    if not items:
        return ""
    label_map = {
        "warm": "心里还留着点暖意",
        "annoyed": "心里还有点闷气",
        "sad": "胸口还有点发沉",
        "tired": "还带着点倦意",
        "proud": "心里还有点小得意",
        "shy": "还有点不好意思",
    }
    if emotional_residue is not None and hasattr(emotional_residue, "render_residue_block"):
        # 使用缓存文件检查是否存在活跃余波后再调用，避免无数据时多余 I/O
        has_active = any(
            isinstance(v, dict) and float(v.get("intensity") or 0.0) >= 0.15
            for v in items.values()
        )
        if not has_active:
            return ""
        return str(emotional_residue.render_residue_block(data_dir, now=ref_now) or "").strip()
    top_k = max(
        ((k, v) for k, v in items.items() if isinstance(v, dict)),
        key=lambda kv: float(kv[1].get("intensity") or 0.0),
        default=None,
    )
    if not top_k or float(top_k[1].get("intensity") or 0.0) < 0.2:
        return ""
    hint = label_map.get(top_k[0], "")
    return f"【余波】{hint}。" if hint else ""


def _render_cached_impression_block(data_dir: Path, contact_id: str, max_chars: int = 110) -> str:
    cid = str(contact_id or "").strip()
    if not cid or max_chars <= 0:
        return ""
    ledger = _cached_load(data_dir / "social_impressions.json", _load_json_dict, {})
    entry = (ledger.get("contacts") or {}).get(cid)
    if not isinstance(entry, dict):
        return ""
    imp = str(entry.get("impression") or "").strip()
    if not imp:
        return ""
    name = str(entry.get("display_name") or cid)
    topics = [str(t).strip() for t in (entry.get("open_topics") or []) if str(t).strip()]
    tail = f"；最近聊过：{'/'.join(topics[:2])}（别直接念出来）" if topics else ""
    line = f"【对{name}的印象】{imp}{tail}"
    if len(line) > max_chars:
        line = line[: max(0, max_chars - 1)] + "…"
    return line


def _render_cached_weekly_block(data_dir: Path, max_chars: int = 220) -> str:
    latest_path = data_dir / "weekly_milestones" / "latest.json"
    if not latest_path.exists():
        return ""
    obj = _cached_load(latest_path, _load_json_dict, {})
    digest = str(obj.get("prompt_digest") or "").strip()
    if not digest:
        return ""
    if len(digest) > max_chars:
        digest = digest[: max(0, max_chars - 1)] + "…"
    return digest


def _load_cooldown_cached(data_dir: Path) -> dict[str, list[str]]:
    cd_path = Path(data_dir) / "phrase_cooldown.json"
    raw = _cached_load(cd_path, _load_json_dict, {})
    cleaned: dict[str, list[str]] = {}
    for k, v in raw.items():
        if isinstance(v, list):
            cleaned[str(k)] = [str(x) for x in v if str(x).strip()]
    return cleaned


def _load_tracked_phrases(data_dir: Path, cd_table: dict[str, list[str]]) -> list[str]:
    phrases: list[str] = []
    if attention_gate is not None and hasattr(attention_gate, "DEFAULT_TRACKED_PHRASES"):
        phrases.extend(str(p) for p in attention_gate.DEFAULT_TRACKED_PHRASES if p)
    for k in cd_table.keys():
        ks = str(k).strip()
        if ks and ks not in phrases:
            phrases.append(ks)
    return phrases


def _phrase_gate_cached(
    cd_table: dict[str, list[str]],
    phrase: str,
    ref_now: datetime,
    cooldown_hours: float = 6.0,
    daily_max: int = 2,
) -> str:
    """与 attention_gate.phrase_gate 同口径的内存判定（0 磁盘 I/O）。"""
    stamps = cd_table.get(phrase) or []
    if not stamps:
        return "inject"
    cd_cutoff = ref_now - timedelta(hours=max(0.0, float(cooldown_hours)))
    day_cutoff = ref_now - timedelta(hours=24.0)
    count_24h = 0
    for s in stamps:
        dt = _parse_iso(s, ref_now)
        if dt >= cd_cutoff:
            return "suppress"
        if dt >= day_cutoff:
            count_24h += 1
    if count_24h >= int(daily_max):
        return "inject_with_hint"
    return "inject"


def _filter_private_owner_lines(text: str) -> tuple[str, bool]:
    """非主人视角过滤爸爸私密事实行。"""
    kept: list[str] = []
    filtered = False
    for ln in str(text or "").splitlines():
        if "爸爸·" in ln or ("爸爸" in ln and "【最新状态" in ln):
            filtered = True
            continue
        kept.append(ln)
    return "\n".join(kept).strip(), filtered


def compose_dynamic_memory_tail(
    *,
    query: str,
    data_dir: Path | None = None,
    speaker: str = "",
    contact_id: str = "",
    is_owner: bool = True,
    channel: str = "wechat_private",
    blank_turn: bool = False,
    max_budget_chars: int = 450,
    prior_memory_texts: list[str] | None = None,
    now: datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    """在线动态尾块统一编排（缓存加速 + 行级冷却与软提示 + 去重 + 硬预算 + 隐私隔离）。"""
    t0 = time.perf_counter()
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    ref_now = _now_local(now)
    budget = max(0, int(max_budget_chars))

    telemetry: dict[str, Any] = {
        "total_chars": 0,
        "budget_chars": budget,
        "elapsed_ms": 0.0,
        "included_blocks": [],
        "suppressed_blocks": [],
        "hinted_items": [],
        "deduped_items": [],
        "redacted_items": 0,
        "privacy_filtered": [],
        "channel": str(channel or ""),
        "is_owner": bool(is_owner),
    }

    if blank_turn or budget == 0:
        telemetry["skipped"] = "blank_turn" if blank_turn else "zero_budget"
        telemetry["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return "", telemetry

    pending_redactions = _load_pending_redaction_keywords(base)
    pending_redactions_folded = [word.casefold() for word in pending_redactions]
    redact_blocks = {"P1_bitemporal", "P2_opinion_drift", "P4_social_impression", "P5_weekly_milestone"}

    candidates: list[tuple[str, str]] = []

    # P1: 双时态最新事实与变更（只读缓存版，零 CREATE TABLE/commit）
    try:
        hint = speaker if (is_owner or speaker != "爸爸") else ""
        txt = _render_cached_bitemporal_block(base, query, subject_hint=hint)
        if txt and not is_owner:
            txt, did_filter = _filter_private_owner_lines(txt)
            if did_filter:
                telemetry["privacy_filtered"].append("p1_bitemporal_owner_fact")
        if txt:
            candidates.append(("P1_bitemporal", txt))
    except Exception as exc:  # noqa: BLE001
        telemetry["suppressed_blocks"].append({"block": "P1_bitemporal", "reason": f"error:{exc}"})

    # P2: 原话立场演进（只读缓存版，按最新演进优先）
    try:
        txt = _render_cached_drift_block(base, query, limit=1)
        if txt:
            candidates.append(("P2_opinion_drift", txt))
    except Exception as exc:  # noqa: BLE001
        telemetry["suppressed_blocks"].append({"block": "P2_opinion_drift", "reason": f"error:{exc}"})

    # P3: 无数字情绪余波（只读缓存版）
    try:
        txt = _render_cached_residue_block(base, ref_now)
        if txt:
            candidates.append(("P3_emotional_residue", txt))
    except Exception as exc:  # noqa: BLE001
        telemetry["suppressed_blocks"].append({"block": "P3_emotional_residue", "reason": f"error:{exc}"})

    # P4: AGA 联系人印象卡（仅当 contact_id 非空，只读缓存版）
    if contact_id.strip():
        try:
            txt = _render_cached_impression_block(base, contact_id.strip(), max_chars=110)
            if txt:
                candidates.append(("P4_social_impression", txt))
        except Exception as exc:  # noqa: BLE001
            telemetry["suppressed_blocks"].append({"block": "P4_social_impression", "reason": f"error:{exc}"})

    # P5: 周度里程碑摘要（硬隐私红线：仅主人可见！）
    if is_owner:
        try:
            txt = _render_cached_weekly_block(base, max_chars=220)
            if txt:
                candidates.append(("P5_weekly_milestone", txt))
        except Exception as exc:  # noqa: BLE001
            telemetry["suppressed_blocks"].append({"block": "P5_weekly_milestone", "reason": f"error:{exc}"})
    else:
        telemetry["privacy_filtered"].append("p5_weekly_milestone_non_owner")

    # 预计算冷却表与旧记忆 2-gram（供行级过滤与去重）
    cd_table = _load_cooldown_cached(base)
    tracked_phrases = _load_tracked_phrases(base, cd_table)
    prior_bgs = [_cn_bigrams(t) for t in (prior_memory_texts or []) if str(t or "").strip()]
    dedup_blocks = {"P1_bitemporal", "P2_opinion_drift", "P5_weekly_milestone"}

    selected: list[str] = []
    used_chars = 0

    for name, block in candidates:
        raw_lines = [ln for ln in block.splitlines() if ln.strip()]
        kept_lines: list[str] = []
        for ln in raw_lines:
            if name in redact_blocks and pending_redactions_folded:
                folded_line = ln.casefold()
                if any(word in folded_line for word in pending_redactions_folded):
                    telemetry["redacted_items"] += 1
                    continue

            # 1) 轻量 2-gram 去重（防与老链路【长期记忆】重复喂饭）
            if prior_bgs and name in dedup_blocks:
                ov = _overlap_ratio(ln, prior_bgs)
                if ov >= _DEDUP_THRESHOLD:
                    telemetry["deduped_items"].append({
                        "block": name,
                        "line": ln[:40],
                        "overlap": round(ov, 3),
                    })
                    continue

            # 2) 行级 6 小时冷却过滤 + inject_with_hint 软提示
            line_suppressed_by: str | None = None
            hint_phrase: str | None = None
            if tracked_phrases:
                for p in tracked_phrases:
                    if p in ln:
                        gate = _phrase_gate_cached(cd_table, p, ref_now)
                        if gate == "suppress":
                            line_suppressed_by = p
                            break
                        if gate == "inject_with_hint" and hint_phrase is None:
                            hint_phrase = p

            if line_suppressed_by is not None:
                telemetry["suppressed_blocks"].append({
                    "block": name,
                    "reason": f"cooldown_suppress:{line_suppressed_by}",
                    "line": ln[:40],
                })
                continue

            if hint_phrase is not None:
                ln = ln + _HINT_SUFFIX
                telemetry["hinted_items"].append({
                    "block": name,
                    "phrase": hint_phrase,
                })
            kept_lines.append(ln)

        if not kept_lines:
            continue

        filtered_block = "\n".join(kept_lines)
        sep_len = 1 if selected else 0
        remaining = budget - used_chars - sep_len
        if remaining <= 0:
            telemetry["suppressed_blocks"].append({"block": name, "reason": "budget_exhausted"})
            continue

        if len(filtered_block) <= remaining:
            selected.append(filtered_block)
            used_chars += sep_len + len(filtered_block)
            telemetry["included_blocks"].append({"block": name, "chars": len(filtered_block), "truncated": False})
        elif remaining >= 20:
            clipped = filtered_block[: remaining - 1] + "…"
            selected.append(clipped)
            used_chars += sep_len + len(clipped)
            telemetry["included_blocks"].append({"block": name, "chars": len(clipped), "truncated": True})
        else:
            telemetry["suppressed_blocks"].append({"block": name, "reason": "budget_insufficient"})

    rendered = "\n".join(selected)
    telemetry["total_chars"] = len(rendered)
    telemetry["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
    return rendered, telemetry


def _collect_recent_contact_turns_ro(db_path: Path, limit_per_contact: int = 20) -> dict[str, list[dict[str, Any]]]:
    """以 ?mode=ro 读取 traces 中按 user_id 分组的近期对话（无 user_id 列直接返回 {}）。"""
    p = Path(db_path).resolve()
    if not p.exists():
        return {}
    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(traces)").fetchall()}
        if "user_id" not in cols or "user_text" not in cols:
            return {}
        c_at = "created_at" if "created_at" in cols else "''"
        rows = con.execute(
            f"SELECT user_id, {c_at} AS _at, user_text FROM traces "
            "WHERE user_id IS NOT NULL AND TRIM(user_id) != '' "
            "ORDER BY rowid DESC LIMIT 200"
        ).fetchall()
    finally:
        con.close()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in reversed(rows):
        uid = str(r["user_id"] or "").strip()
        txt = str(r["user_text"] or "").strip()
        if not uid or not txt:
            continue
        bucket = grouped.setdefault(uid, [])
        bucket.append({
            "at": str(r["_at"] or "")[:10],
            "speaker": uid,
            "text": txt,
        })
        if len(bucket) > limit_per_contact:
            del bucket[:-limit_per_contact]
    return grouped


def run_nightly_biomimetic_cycle(
    db_path: Path,
    data_dir: Path,
    *,
    sleep_hours: float = 7.5,
    now: datetime | None = None,
    use_ollama: bool = False,
    flush_redactions: bool = False,
) -> dict[str, Any]:
    """一键串联夜间 0-API 整理；抹除队列默认只预览，显式开关才写源库。"""
    ref_now = _now_local(now)
    base = Path(data_dir)
    base.mkdir(parents=True, exist_ok=True)
    db_p = Path(db_path)
    facts_db = base / "bitemporal_facts.db"

    steps: dict[str, dict[str, Any]] = {}
    t_all = time.perf_counter()

    def _run_step(step_name: str, fn: Any) -> None:
        st0 = time.perf_counter()
        try:
            detail = fn()
            steps[step_name] = {
                "ok": True,
                "elapsed_ms": round((time.perf_counter() - st0) * 1000.0, 2),
                "detail": detail,
            }
        except Exception as exc:  # noqa: BLE001
            steps[step_name] = {
                "ok": False,
                "elapsed_ms": round((time.perf_counter() - st0) * 1000.0, 2),
                "error": str(exc),
            }

    # Step 1: 双时态事实增量抽取
    def step_extract_facts() -> dict[str, Any]:
        if fact_extractor_offline is None:
            return {"skipped": "module_missing"}
        s_struct = fact_extractor_offline.sync_structured_sources(base, facts_db, now=ref_now)
        s_traces = fact_extractor_offline.sync_from_traces_readonly(db_p, base, facts_db)
        return {"structured": s_struct, "traces": s_traces}

    _run_step("1_fact_extractor", step_extract_facts)

    # Step 2: 睡眠期离线海马体整合
    def step_hippocampus() -> dict[str, Any]:
        if sleep_hippocampus is None:
            return {"skipped": "module_missing"}
        return sleep_hippocampus.run_sleep_consolidation(db_p, base, now=ref_now)

    _run_step("2_sleep_hippocampus", step_hippocampus)

    # Step 3: 睡醒情绪余波重置
    def step_residue_reset() -> dict[str, Any]:
        if emotional_residue is None:
            return {"skipped": "module_missing"}
        return emotional_residue.apply_sleep_reset(base, sleep_hours=sleep_hours, now=ref_now)

    _run_step("3_emotional_residue_reset", step_residue_reset)

    # Step 4: 口头禅冷却器夜间遗忘
    def step_nightly_forget() -> dict[str, Any]:
        if attention_gate is None:
            return {"skipped": "module_missing"}
        removed = attention_gate.nightly_forget(base, keep_days=7, now=ref_now)
        return {"removed_entries": removed}

    _run_step("4_attention_nightly_forget", step_nightly_forget)

    # Step 5: 周日自动触发周度里程碑压缩
    def step_weekly_rollup() -> dict[str, Any]:
        if ref_now.weekday() != 6:
            return {"skipped": "not_sunday", "weekday": ref_now.weekday()}
        if weekly_rollup is None:
            return {"skipped": "module_missing"}
        art = weekly_rollup.generate_weekly_rollup(
            base,
            use_ollama=use_ollama,
            today=ref_now.date(),
        )
        return {"week_id": art.get("week_id"), "mode": art.get("mode"), "chars": len(art.get("prompt_digest") or "")}

    _run_step("5_weekly_rollup", step_weekly_rollup)

    # Step 6: 当日仿生实验观察战报落盘
    def step_daily_report() -> dict[str, Any]:
        if biomimetic_health_report is None:
            return {"skipped": "module_missing"}
        _, _, out_path = biomimetic_health_report.write_daily_report(db_p, base, now=ref_now)
        return {"report_path": str(out_path) if out_path else ""}

    _run_step("6_daily_health_report", step_daily_report)

    # Step 7: AGA 社交印象卡线上刷新（默认 use_ollama=False 纯规则降级）
    def step_social_impression_refresh() -> dict[str, Any]:
        if social_impression is None or not hasattr(social_impression, "update_impression"):
            return {"skipped": "module_missing"}
        grouped = _collect_recent_contact_turns_ro(db_p)
        if not grouped:
            return {"updated": 0, "skipped": "no_contact_turns"}
        updated: list[str] = []
        for cid, turns in grouped.items():
            social_impression.update_impression(
                base,
                cid,
                cid,
                turns,
                use_ollama=use_ollama,
                now=ref_now,
            )
            updated.append(cid)
        return {"updated": len(updated), "contacts": updated}

    _run_step("7_social_impression_refresh", step_social_impression_refresh)

    if (base / "redact_queue.jsonl").exists():
        def step_redact_queue_flush() -> dict[str, Any]:
            if memory_governance is None:
                return {"skipped": "module_missing"}
            return memory_governance.flush_redaction_queue(
                db_p, base, dry_run=not flush_redactions, now=ref_now,
            )

        _run_step("8_redact_queue_flush", step_redact_queue_flush)

    all_ok = all(s.get("ok") for s in steps.values())
    return {
        "ok": all_ok,
        "ran_at": ref_now.isoformat(timespec="seconds"),
        "total_elapsed_ms": round((time.perf_counter() - t_all) * 1000.0, 2),
        "steps": steps,
    }
