#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""仿生实验全景观察日报生成器（纯 Python 标准库，全程 ?mode=ro 只读源库）。

聚合 7 大维度实验指标：
1. 成本与 KV Cache 效率（近 7 天 vs 当日）
2. 人格健康度（防 AI 味与气泡字数 P50/P90）
3. 仿生记忆分层与联想（海马体 retention / links / opinion_drift）
4. 双时态事实与原话/关系账本
5. 周度里程碑摘要状态
6. 0-API 注意力闸门 Shadow 预估省钱率
7. 治理与可控遗忘审计

输出 5 节结构清晰的每日观察日报 Markdown，支持 --dry-run 不落盘。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    import persona_lint as _persona_lint  # type: ignore[import-not-found]
except ImportError:
    _persona_lint = None

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# DeepSeek 公开参考单价（美元 / 百万 tokens，仅作优化前后对比估算，命中缓存按 0.1x）
PRICE_CACHE_MISS_PER_1M = 0.27
PRICE_CACHE_HIT_PER_1M = 0.027
PRICE_OUTPUT_PER_1M = 1.10

_TAG_RE = re.compile(r"[\[［【]\s*[A-Z_]{3,}\s*(?:[:：][^\]］】]*)?[\]］】]")
_AI_FAIL_RE = re.compile(r"(?:作为一个\s*AI|根据(?:我的|您的)?(?:知识库|记忆库|检索记录)|希望这?对(?:您|你)有所帮助)")
_AI_WARN_RE = re.compile(r"(?:(?:^|\n)\s*1\.\s+.+\n\s*2\.\s+|抱歉让您|感谢您的指正)")


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _connect_ro(db_path: Path) -> sqlite3.Connection | None:
    p = Path(db_path).resolve()
    if not p.exists():
        return None
    uri = "file:" + p.as_posix() + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _read_jsonl_safe(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    for line in lines:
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


def _strip_internal_tags(text: str) -> str:
    cleaned = _TAG_RE.sub("", str(text or ""))
    return cleaned.strip()


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    s = sorted(values)
    idx = int(round((len(s) - 1) * max(0.0, min(1.0, pct))))
    return s[idx]


def _lint_reply_fallback(reply_text: str) -> str:
    if _AI_FAIL_RE.search(reply_text):
        return "FAIL"
    if _AI_WARN_RE.search(reply_text):
        return "WARN"
    return "PASS"


def _collect_cost_and_persona(
    db_path: Path,
    days: int,
    ref_now: datetime,
    reply_limit: int = 120,
) -> tuple[dict[str, Any], dict[str, Any]]:
    con = _connect_ro(db_path)
    if con is None:
        return (
            {"status": "未启用/暂无数据", "rows": [], "today": None, "avg_7d": None},
            {"status": "未启用/暂无数据", "sampled": 0},
        )
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(traces)").fetchall()}
        if not cols:
            return (
                {"status": "未启用/暂无数据", "rows": [], "today": None, "avg_7d": None},
                {"status": "未启用/暂无数据", "sampled": 0},
            )

        c_at = "created_at" if "created_at" in cols else "''"
        c_src = "source" if "source" in cols else None
        c_pt = "prompt_tokens" if "prompt_tokens" in cols else "0"
        c_ct = "completion_tokens" if "completion_tokens" in cols else "0"
        c_cached = "cached_tokens" if "cached_tokens" in cols else "0"
        c_reply = "reply" if "reply" in cols else "''"

        where_llm = f" WHERE {c_src} = 'llm'" if c_src else ""
        sql = f"SELECT {c_at} AS _at, {c_pt} AS _pt, {c_ct} AS _ct, {c_cached} AS _cached FROM traces{where_llm} ORDER BY _at ASC"
        cost_rows = con.execute(sql).fetchall()

        r_sql = f"SELECT {c_reply} AS _reply FROM traces{where_llm} ORDER BY rowid DESC LIMIT ?"
        reply_rows = con.execute(r_sql, (int(reply_limit),)).fetchall()
    finally:
        con.close()

    # 1. 成本与 KV 缓存
    by_day: dict[str, dict[str, int]] = defaultdict(
        lambda: {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
    )
    for r in cost_rows:
        day = str(r["_at"] or "")[:10]
        if not day:
            continue
        b = by_day[day]
        b["calls"] += 1
        b["prompt_tokens"] += int(r["_pt"] or 0)
        b["completion_tokens"] += int(r["_ct"] or 0)
        b["cached_tokens"] += int(r["_cached"] or 0)

    cutoff_day = (ref_now - timedelta(days=max(1, int(days)) - 1)).date().isoformat()
    today_day = ref_now.date().isoformat()
    selected_days = [d for d in sorted(by_day.keys()) if d >= cutoff_day][-days:]

    formatted_rows: list[dict[str, Any]] = []
    tot_calls = tot_pt = tot_cached = tot_ct = 0
    tot_usd = 0.0
    for d in selected_days:
        b = by_day[d]
        pt = b["prompt_tokens"]
        ct = b["completion_tokens"]
        cached = min(b["cached_tokens"], pt) if pt else 0
        miss = max(0, pt - cached)
        hit_rate = (cached / pt) if pt else 0.0
        usd = (
            (cached / 1_000_000) * PRICE_CACHE_HIT_PER_1M
            + (miss / 1_000_000) * PRICE_CACHE_MISS_PER_1M
            + (ct / 1_000_000) * PRICE_OUTPUT_PER_1M
        )
        calls = b["calls"]
        tot_calls += calls
        tot_pt += pt
        tot_cached += cached
        tot_ct += ct
        tot_usd += usd
        formatted_rows.append({
            "date": d,
            "calls": calls,
            "avg_prompt_tokens": round(pt / calls, 1) if calls else 0.0,
            "cache_hit_rate": round(hit_rate, 4),
            "est_cost_usd": round(usd, 6),
        })

    today_row = next((x for x in formatted_rows if x["date"] == today_day), formatted_rows[-1] if formatted_rows else None)
    avg_7d = (
        {
            "calls": tot_calls,
            "avg_prompt_tokens": round(tot_pt / tot_calls, 1) if tot_calls else 0.0,
            "cache_hit_rate": round(tot_cached / tot_pt, 4) if tot_pt else 0.0,
            "est_cost_usd": round(tot_usd, 6),
        }
        if tot_calls > 0
        else None
    )
    cost_info = {
        "status": "ok" if formatted_rows else "未启用/暂无数据",
        "rows": formatted_rows,
        "today": today_row,
        "avg_7d": avg_7d,
    }

    # 2. 人格健康度
    verdicts = {"PASS": 0, "WARN": 0, "FAIL": 0}
    bubble_lens: list[int] = []
    seen_bubbles: dict[str, int] = defaultdict(int)
    for r in reply_rows:
        cleaned = _strip_internal_tags(str(r["_reply"] or ""))
        if not cleaned:
            continue
        if _persona_lint is not None and hasattr(_persona_lint, "lint_reply"):
            res = _persona_lint.lint_reply(cleaned)
            v = str(res.get("status") or res.get("level") or "PASS").upper() if isinstance(res, dict) else "PASS"
            if v not in verdicts:
                v = "PASS"
        else:
            v = _lint_reply_fallback(cleaned)
        verdicts[v] += 1
        for seg in cleaned.split("|||"):
            s = seg.strip()
            if s:
                bubble_lens.append(len(s))
                seen_bubbles[s] += 1

    sampled = sum(verdicts.values())
    dup_bubbles = sum(c - 1 for c in seen_bubbles.values() if c > 1)
    persona_info = {
        "status": "ok" if sampled > 0 else "未启用/暂无数据",
        "sampled": sampled,
        "pass_rate": round(verdicts["PASS"] / sampled, 4) if sampled else 0.0,
        "warn_rate": round(verdicts["WARN"] / sampled, 4) if sampled else 0.0,
        "fail_rate": round(verdicts["FAIL"] / sampled, 4) if sampled else 0.0,
        "verdicts": verdicts,
        "bubble_p50": _percentile(bubble_lens, 0.50),
        "bubble_p90": _percentile(bubble_lens, 0.90),
        "repeat_bubbles": dup_bubbles,
    }
    return cost_info, persona_info


def _collect_bitemporal(data_dir: Path) -> dict[str, Any]:
    con = _connect_ro(data_dir / "bitemporal_facts.db")
    if con is None:
        return {"status": "未启用/暂无数据", "active_facts": 0, "superseded_facts": 0}
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(facts)").fetchall()}
        if not cols:
            return {"status": "未启用/暂无数据", "active_facts": 0, "superseded_facts": 0}
        active = int(con.execute("SELECT COUNT(*) FROM facts WHERE valid_to IS NULL").fetchone()[0] or 0)
        superseded = int(con.execute("SELECT COUNT(*) FROM facts WHERE valid_to IS NOT NULL").fetchone()[0] or 0)
        return {"status": "ok", "active_facts": active, "superseded_facts": superseded}
    finally:
        con.close()


def _collect_shadow_gate(data_dir: Path, ref_now: datetime, hours: float = 72.0) -> dict[str, Any]:
    con = _connect_ro(data_dir / "life_events.db")
    if con is None:
        return {"status": "未启用/暂无数据", "total_evaluated": 0, "skip_rate": 0.0}
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(life_events)").fetchall()}
        if not cols:
            return {"status": "未启用/暂无数据", "total_evaluated": 0, "skip_rate": 0.0}
        rows = con.execute(
            "SELECT ts, kind, payload FROM life_events WHERE kind IN ('shadow_gate', 'gate', 'skip')"
        ).fetchall()
    finally:
        con.close()

    cutoff = ref_now - timedelta(hours=hours)
    total = 0
    skips = 0
    for r in rows:
        ts_raw = str(r["ts"] or "").strip()
        try:
            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ref_now.tzinfo)
            if dt < cutoff:
                continue
        except ValueError:
            pass
        total += 1
        if str(r["kind"]) == "skip":
            skips += 1
        else:
            try:
                p = json.loads(str(r["payload"] or "{}"))
                if isinstance(p, dict) and p.get("decision") == "skip":
                    skips += 1
            except json.JSONDecodeError:
                pass
    return {
        "status": "ok" if total > 0 else "未启用/暂无数据",
        "window_hours": hours,
        "total_evaluated": total,
        "skip_count": skips,
        "skip_rate": round(skips / total, 4) if total else 0.0,
    }


def collect_experiment_metrics(
    db_path: Path,
    data_dir: Path,
    *,
    days: int = 7,
    now: datetime | None = None,
) -> dict[str, Any]:
    """全程只读聚合 7 大仿生实验维度，任意文件缺失均优雅降级。"""
    ref_now = _now_local(now)
    base = Path(data_dir)

    cost_info, persona_info = _collect_cost_and_persona(Path(db_path), days=days, ref_now=ref_now)

    # 3. 海马体分层与联想
    ret_snap = _read_json_safe(base / "hippocampus_retention.json")
    ret_summary = ret_snap.get("summary") if isinstance(ret_snap.get("summary"), dict) else None
    links = _read_jsonl_safe(base / "memory_links.jsonl")
    drifts = _read_jsonl_safe(base / "opinion_drift.jsonl")
    hippo_info = {
        "status": "ok" if (ret_summary is not None or links or drifts) else "未启用/暂无数据",
        "retention_summary": ret_summary or {},
        "links_count": len(links),
        "drifts_count": len(drifts),
    }

    # 4. 双时态事实 + 原话 + 关系账本
    bt_info = _collect_bitemporal(base)
    opinions_count = len(_read_jsonl_safe(base / "her_opinions.jsonl"))
    rel_ledger = _read_json_safe(base / "relationship_ledger.json")
    people_count = len(rel_ledger.get("people") or {}) if isinstance(rel_ledger.get("people"), dict) else 0
    ledger_info = {
        "bitemporal": bt_info,
        "opinions_count": opinions_count,
        "relationship_people_count": people_count,
    }

    # 5. 周度里程碑摘要
    weekly = _read_json_safe(base / "weekly_milestones" / "latest.json")
    if weekly and weekly.get("week_id"):
        digest = str(weekly.get("prompt_digest") or "")
        weekly_info = {
            "status": "ok",
            "week_id": str(weekly.get("week_id")),
            "digest_chars": len(digest),
            "mode": str(weekly.get("mode") or ""),
        }
    else:
        weekly_info = {"status": "未启用/暂无数据", "week_id": "", "digest_chars": 0, "mode": ""}

    # 6. 注意力闸门 Shadow 省钱率
    gate_info = _collect_shadow_gate(base, ref_now=ref_now, hours=72.0)

    # 7. 治理审计
    audits = _read_jsonl_safe(base / "governance_audit.jsonl")
    gov_info = {
        "status": "ok" if audits else "未启用/暂无数据",
        "total_audits": len(audits),
        "recent": audits[-3:],
    }

    return {
        "day": ref_now.date().isoformat(),
        "generated_at": ref_now.isoformat(timespec="seconds"),
        "cost": cost_info,
        "persona": persona_info,
        "hippocampus": hippo_info,
        "ledgers": ledger_info,
        "weekly_milestone": weekly_info,
        "attention_gate": gate_info,
        "governance": gov_info,
    }


def render_daily_markdown(metrics: dict[str, Any]) -> str:
    """渲染 5 节清晰的每日实验观察日报 Markdown。"""
    cost = metrics.get("cost") or {}
    persona = metrics.get("persona") or {}
    hippo = metrics.get("hippocampus") or {}
    ledgers = metrics.get("ledgers") or {}
    bt = ledgers.get("bitemporal") or {}
    weekly = metrics.get("weekly_milestone") or {}
    gate = metrics.get("attention_gate") or {}
    gov = metrics.get("governance") or {}

    avg7 = cost.get("avg_7d")
    today_c = cost.get("today")
    cost_summary = (
        f"近 7 天均缓存命中 {avg7['cache_hit_rate'] * 100:.1f}%，均 Prompt {avg7['avg_prompt_tokens']} tokens，累计估算 ${avg7['est_cost_usd']:.5f}"
        if avg7
        else "未启用/暂无数据"
    )
    persona_summary = (
        f"抽样 {persona['sampled']} 条，PASS {persona['pass_rate'] * 100:.1f}% / WARN {persona['warn_rate'] * 100:.1f}% / FAIL {persona['fail_rate'] * 100:.1f}%，气泡 P50={persona['bubble_p50']} 字 / P90={persona['bubble_p90']} 字"
        if persona.get("status") == "ok"
        else "未启用/暂无数据"
    )

    lines = [
        f"# 仿生数字生命实验观察日报（{metrics.get('day', '')}）",
        f"> 生成时间：{metrics.get('generated_at', '')}（全程只读采样，0 外部 API 成本）",
        "",
        "## 1. 结论速览",
        f"- 成本与缓存：{cost_summary}",
        f"- 人格健康度：{persona_summary}",
        f"- 注意力闸门（近 72h Shadow）：{gate.get('total_evaluated', 0)} 次评估，预估拦截率 {gate.get('skip_rate', 0.0) * 100:.1f}%"
        if gate.get("status") == "ok"
        else "- 注意力闸门（近 72h Shadow）：未启用/暂无数据",
        f"- 周度里程碑：{weekly['week_id']}（{weekly['digest_chars']} 字，mode={weekly.get('mode', '')}）"
        if weekly.get("status") == "ok"
        else "- 周度里程碑：未启用/暂无数据",
        "",
        "## 2. 成本×缓存表",
    ]

    rows = cost.get("rows") or []
    if rows:
        lines.extend([
            "| 日期 | Calls | Avg Prompt | KV 命中率 | 估算成本 (USD) |",
            "|---|---:|---:|---:|---:|",
        ])
        for r in rows:
            lines.append(
                f"| {r['date']} | {r['calls']} | {r['avg_prompt_tokens']} | "
                f"{r['cache_hit_rate'] * 100:.1f}% | ${r['est_cost_usd']:.5f} |"
            )
        if today_c and avg7:
            lines.append(
                f"\n当日 vs 7日均：命中率 {today_c['cache_hit_rate'] * 100:.1f}% vs {avg7['cache_hit_rate'] * 100:.1f}%。"
            )
    else:
        lines.append("未启用/暂无数据")

    lines.extend([
        "",
        "## 3. 人格×复读体检",
        persona_summary,
    ])
    if persona.get("status") == "ok":
        lines.append(f"- 重复气泡数：{persona.get('repeat_bubbles', 0)}")

    ret_s = hippo.get("retention_summary") or {}
    ret_line = (
        f"vivid={ret_s.get('vivid', 0)}, fading={ret_s.get('fading', 0)}, dormant={ret_s.get('dormant', 0)}"
        if ret_s
        else "未启用/暂无数据"
    )
    bt_line = (
        f"活跃 {bt.get('active_facts', 0)} 条，历史演进 {bt.get('superseded_facts', 0)} 条"
        if bt.get("status") == "ok"
        else "未启用/暂无数据"
    )
    lines.extend([
        "",
        "## 4. 仿生记忆全景",
        f"- 海马体保留率分层：{ret_line}",
        f"- 跨天联想边（memory_links.jsonl）：{hippo.get('links_count', 0)} 条",
        f"- 原话立场演进对（opinion_drift.jsonl）：{hippo.get('drifts_count', 0)} 对",
        f"- 双时态事实（bitemporal_facts.db）：{bt_line}",
        f"- 原话账本（her_opinions.jsonl）：{ledgers.get('opinions_count', 0)} 条",
        f"- 关系账本（relationship_ledger.json）：{ledgers.get('relationship_people_count', 0)} 位联系人",
        f"- 可控遗忘治理审计（governance_audit.jsonl）：{gov.get('total_audits', 0)} 条",
        "",
        "## 5. 待观察项",
    ])

    notes: list[str] = []
    if gate.get("status") == "ok":
        notes.append("注意力闸门处于 Shadow 观察期，建议累计 72h 后人工抽查 skip 样本误拦率 <= 5% 再开启实拦。")
    if persona.get("status") == "ok" and persona.get("fail_rate", 0.0) > 0:
        notes.append("检测到存在 FAIL 级回复，建议抽查对应 trace 是否触发 AI 腔模板。")
    if not avg7:
        notes.append("traces 表暂无 LLM 成本样本，待上线对话后继续对比 KV 命中率趋势。")
    if not notes:
        notes.append("各模块状态正常，建议持续按周滚动对比 KV 命中率与人格通过率。")
    for n in notes:
        lines.append(f"- {n}")

    return "\n".join(lines) + "\n"


def write_daily_report(
    db_path: Path,
    data_dir: Path,
    out_dir: Path | None = None,
    *,
    dry_run: bool = False,
    days: int = 7,
    now: datetime | None = None,
) -> tuple[dict[str, Any], str, Path | None]:
    """生成并（非 dry_run 时）原子写入 biomimetic_daily_YYYY-MM-DD.md。"""
    metrics = collect_experiment_metrics(db_path, data_dir, days=days, now=now)
    md = render_daily_markdown(metrics)
    if dry_run:
        return metrics, md, None

    target_dir = Path(out_dir) if out_dir is not None else (Path(data_dir) / "reports")
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"biomimetic_daily_{metrics['day']}.md"
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(md, encoding="utf-8")
    os.replace(tmp, out_path)
    return metrics, md, out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="仿生实验全景观察日报生成器")
    parser.add_argument("--db", default=str(DEFAULT_DATA_DIR / "xiaoyu.db"))
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    _, md, out_path = write_daily_report(
        Path(args.db),
        Path(args.data_dir),
        out_dir=Path(args.out_dir) if args.out_dir else None,
        dry_run=args.dry_run,
        days=args.days,
    )
    print(md)
    if out_path is not None:
        print(f"已写入: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
