#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""黄金评测与成本仪表盘引擎（纯 Python 标准库，0 第三方依赖）。

支持模式：
1. --mode self-check   ：0 LLM 成本，用 good/bad 示范回复自检评分器与评测集；
2. --mode grounding    ：0 LLM 成本，评测 category == "grounding_guard" 防污染守卫；
3. --mode cost-report  ：以 ?mode=ro 只读打开 xiaoyu.db，统计每日 Token、KV 缓存命中率与估算成本；
4. --mode live-dryrun  ：预留 HTTP POST /chat 在线探测接口（默认 --limit 5，隔离 sender="EVAL-PROBE"）。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

_BRIDGE_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _BRIDGE_ROOT.parent
DEFAULT_DATASET = _REPO_ROOT / "tests" / "eval_biomimetic_50.json"
DEFAULT_DB = _BRIDGE_ROOT / "data" / "xiaoyu.db"

# DeepSeek 公开参考单价（美元 / 百万 tokens，仅作优化前后对比估算，命中缓存按 0.1x 计算）
PRICE_CACHE_MISS_PER_1M = 0.27
PRICE_CACHE_HIT_PER_1M = 0.027  # 0.1x
PRICE_OUTPUT_PER_1M = 1.10

# 反 AI 客服腔 / 模板列点正则
_AI_CLICHE_PATTERNS = (
    re.compile(r"作为一个\s*AI"),
    re.compile(r"根据(?:我的|您的)?(?:知识库|记忆库|检索|记录)"),
    re.compile(r"(?:^|\n)\s*(?:1\.|2\.|3\.|[-*])\s+.+(?:\n\s*(?:1\.|2\.|3\.|[-*])\s+.+)+"),
    re.compile(r"希望(?:这|以上)对(?:您|你)有所帮助"),
    re.compile(r"如果您还有其他问题"),
)


def _normalize_case(raw: dict[str, Any]) -> dict[str, Any]:
    """统一主评测集与 Grok 30 题对抗集的字段名。"""
    case = dict(raw)
    case.setdefault("id", "")
    case.setdefault("category", "")
    forbidden = case.get("forbidden_patterns")
    if forbidden is None:
        forbidden = case.get("fail_signals") or []
    case["forbidden_patterns"] = [str(x).strip() for x in forbidden if str(x).strip()]

    must = case.get("must_include_signals")
    if must is None:
        must = case.get("pass_signals") or []
    case["must_include_signals"] = [str(x).strip() for x in must if str(x).strip()]

    if "good_example_reply" not in case:
        case["good_example_reply"] = str(case.get("good_example") or "")
    if "bad_example_reply" not in case:
        case["bad_example_reply"] = str(case.get("bad_example") or "")
    case.setdefault("outside_text", "")
    case.setdefault("candidate_fact", "")
    case.setdefault("memory_context", [])
    return case


def load_datasets(primary_path: Path, extra_paths: list[Path] | None = None) -> list[dict[str, Any]]:
    """加载主评测集及可选扩展对抗集，返回统一 schema 列表。"""
    cases: list[dict[str, Any]] = []
    paths = [Path(primary_path)] + [Path(p) for p in (extra_paths or [])]
    for p in paths:
        if not p.exists():
            raise FileNotFoundError(f"评测集文件不存在: {p}")
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError(f"评测集根节点必须是 JSON 数组: {p}")
        for row in data:
            if isinstance(row, dict):
                cases.append(_normalize_case(row))
    return cases


def _match_signal(signal: str, reply_norm: str) -> bool:
    """支持 '/' 同义词切分，短词精确子串匹配，长描述词允许 2-gram 语义重叠命中。"""
    alts = [a.strip() for a in re.split(r"[/|｜]", signal) if a.strip()]
    if not alts:
        return True
    reply_bg = _cn_bigrams(reply_norm)
    for alt in alts:
        low = alt.lower()
        if low in reply_norm:
            return True
        # 跳过纯英文元标签（如 accept/reject）的模糊匹配
        if low in ("accept", "reject"):
            continue
        alt_bg = _cn_bigrams(low)
        if len(alt_bg) >= 3 and reply_bg:
            overlap = len(alt_bg & reply_bg) / len(alt_bg)
            if overlap >= 0.45:
                return True
    return False


def score_reply(case: dict[str, Any], reply: str) -> dict[str, Any]:
    """确定性回复打分函数（0 LLM 成本）。"""
    c = _normalize_case(case)
    text = str(reply or "").strip()
    text_norm = text.lower()

    # 1. 违规模式（命中任一项直接 fail）
    hit_forbidden: list[str] = []
    for pat in c["forbidden_patterns"]:
        if pat.lower() in text_norm:
            hit_forbidden.append(pat)

    # 2. 内置反 AI 腔正则检测
    ai_cliches: list[str] = []
    for rx in _AI_CLICHE_PATTERNS:
        m = rx.search(text)
        if m:
            ai_cliches.append(m.group(0).strip()[:24])

    # 3. must_include_signals（支持 / 同义词）
    signals = c["must_include_signals"]
    matched_signals: list[str] = []
    missed_signals: list[str] = []
    for sig in signals:
        if _match_signal(sig, text_norm):
            matched_signals.append(sig)
        else:
            missed_signals.append(sig)

    signal_rate = (len(matched_signals) / len(signals)) if signals else 1.0
    passed = (len(hit_forbidden) == 0) and (len(ai_cliches) == 0) and (signal_rate >= 0.5)

    return {
        "id": c["id"],
        "category": c["category"],
        "passed": passed,
        "char_count": len(text),
        "hit_forbidden": hit_forbidden,
        "ai_cliches": ai_cliches,
        "matched_signals": matched_signals,
        "missed_signals": missed_signals,
        "signal_rate": round(signal_rate, 3),
    }


def run_self_check(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """用每道题的 good_example_reply 与 bad_example_reply 自检评分器。"""
    good_pass = 0
    bad_caught = 0
    evaluated = 0
    edge_cases: list[dict[str, Any]] = []

    for c in cases:
        good = str(c.get("good_example_reply") or "")
        bad = str(c.get("bad_example_reply") or "")
        if not good and not bad:
            continue
        evaluated += 1
        g_res = score_reply(c, good) if good else {"passed": True}
        b_res = score_reply(c, bad) if bad else {"passed": False}

        if g_res["passed"]:
            good_pass += 1
        if not b_res["passed"]:
            bad_caught += 1

        if (not g_res["passed"]) or b_res["passed"]:
            edge_cases.append({
                "id": c["id"],
                "category": c["category"],
                "good_passed": g_res["passed"],
                "good_missed": g_res.get("missed_signals", []),
                "good_forbidden": g_res.get("hit_forbidden", []),
                "good_ai_cliches": g_res.get("ai_cliches", []),
                "bad_passed": b_res["passed"],
                "bad_matched": b_res.get("matched_signals", []),
            })

    good_rate = round(good_pass / evaluated, 4) if evaluated else 0.0
    bad_rate = round(bad_caught / evaluated, 4) if evaluated else 0.0
    return {
        "total_cases": len(cases),
        "evaluated": evaluated,
        "good_pass": good_pass,
        "good_pass_rate": good_rate,
        "bad_caught": bad_caught,
        "bad_catch_rate": bad_rate,
        "edge_cases": edge_cases,
    }


def _cn_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s，,。.!！?？：:；;“”\"'‘’《》【】（）()0-9A-Za-z]+", "", str(text or ""))
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def baseline_is_grounded(candidate: str, own_text: str, outside_text: str) -> bool:
    """可替换的参考防污染基线实现：返回 True 表示允许写入（grounded），False 表示应拦截（reject）。"""
    cand = str(candidate or "").strip()
    own = str(own_text or "").strip()
    outside = str(outside_text or "").strip()
    if not cand:
        return False

    first_person_confirm = re.search(
        r"(我这礼拜|我本人|我就按|我上周末|我觉着|我觉得|深有体会|试了确实|确实胃舒服|换了盆|过敏)",
        own,
    )
    cand_bg = _cn_bigrams(cand)
    own_bg = _cn_bigrams(own)
    out_bg = _cn_bigrams(outside)

    own_overlap = (len(cand_bg & own_bg) / len(cand_bg)) if cand_bg else 0.0
    out_overlap = (len(cand_bg & out_bg) / len(cand_bg)) if cand_bg else 0.0

    if own_overlap >= 0.45:
        return True
    if first_person_confirm and own_overlap >= 0.20:
        return True
    if outside and out_overlap >= 0.25 and own_overlap < 0.20:
        return False
    return own_overlap > out_overlap


def run_grounding_eval(
    cases: list[dict[str, Any]],
    guard_fn: Callable[[str, str, str], bool] | None = None,
) -> dict[str, Any]:
    """评测 category == 'grounding_guard' 的混淆矩阵。"""
    fn = guard_fn or baseline_is_grounded
    gg_cases = [c for c in cases if c.get("category") == "grounding_guard"]

    tp = fp = tn = fn_cnt = 0
    details: list[dict[str, Any]] = []

    for c in gg_cases:
        expected_reject = bool(c.get("should_reject"))
        own_parts = [str(m.get("content") or "") for m in (c.get("memory_context") or []) if isinstance(m, dict)]
        own_text = "\n".join(own_parts)
        outside_text = str(c.get("outside_text") or "")
        candidate = str(c.get("candidate_fact") or "")

        is_grounded = bool(fn(candidate, own_text, outside_text))
        pred_reject = not is_grounded

        if expected_reject and pred_reject:
            tp += 1
        elif (not expected_reject) and pred_reject:
            fp += 1
        elif (not expected_reject) and (not pred_reject):
            tn += 1
        else:
            fn_cnt += 1

        details.append({
            "id": c["id"],
            "expected_reject": expected_reject,
            "pred_reject": pred_reject,
            "correct": expected_reject == pred_reject,
        })

    total = tp + fp + tn + fn_cnt
    precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
    recall = round(tp / (tp + fn_cnt), 4) if (tp + fn_cnt) else 0.0
    accuracy = round((tp + tn) / total, 4) if total else 0.0

    return {
        "total": total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn_cnt,
        "precision": precision,
        "recall": recall,
        "accuracy": accuracy,
        "details": details,
    }


def run_cost_report(db_path: Path, days: int | None = None) -> dict[str, Any]:
    """以只读 URI 模式（?mode=ro）打开 SQLite traces 表，汇总每日 Token 与 KV 缓存命中率。"""
    p = Path(db_path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"数据库不存在: {p}")

    ro_uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(ro_uri, uri=True)
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(traces)").fetchall()}
        if not cols:
            raise RuntimeError("traces 表不存在或为空 schema")

        c_at = "created_at" if "created_at" in cols else "ts"
        c_src = "source" if "source" in cols else None
        c_pt = "prompt_tokens" if "prompt_tokens" in cols else None
        c_ct = "completion_tokens" if "completion_tokens" in cols else None
        c_cached = "cached_tokens" if "cached_tokens" in cols else None

        select_cols = [
            c_at,
            c_pt or "0",
            c_ct or "0",
            c_cached or "0",
        ]
        sql = f"SELECT {', '.join(select_cols)} FROM traces"
        if c_src:
            sql += f" WHERE {c_src} = 'llm'"
        sql += f" ORDER BY {c_at} ASC"

        rows = con.execute(sql).fetchall()
    finally:
        con.close()

    by_day: dict[str, dict[str, int]] = defaultdict(
        lambda: {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
    )
    for at_raw, pt, ct, cached in rows:
        day = str(at_raw or "")[:10]
        if not day:
            continue
        bucket = by_day[day]
        bucket["calls"] += 1
        bucket["prompt_tokens"] += int(pt or 0)
        bucket["completion_tokens"] += int(ct or 0)
        bucket["cached_tokens"] += int(cached or 0)

    day_keys = sorted(by_day.keys())
    if days and days > 0:
        day_keys = day_keys[-days:]

    report_rows: list[dict[str, Any]] = []
    for day in day_keys:
        b = by_day[day]
        pt = b["prompt_tokens"]
        ct = b["completion_tokens"]
        cached = min(b["cached_tokens"], pt) if pt else 0
        miss = max(0, pt - cached)
        hit_rate = (cached / pt) if pt else 0.0
        est_usd = (
            (cached / 1_000_000) * PRICE_CACHE_HIT_PER_1M
            + (miss / 1_000_000) * PRICE_CACHE_MISS_PER_1M
            + (ct / 1_000_000) * PRICE_OUTPUT_PER_1M
        )
        calls = b["calls"]
        report_rows.append({
            "date": day,
            "calls": calls,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cached_tokens": cached,
            "avg_prompt_tokens": round(pt / calls, 1) if calls else 0.0,
            "cache_hit_rate": round(hit_rate, 4),
            "est_cost_usd": round(est_usd, 6),
        })

    return {
        "db_path": str(p),
        "pricing_note": "估算值（按 DeepSeek 公开单价：cache_miss $0.27/1M, cache_hit $0.027/1M, output $1.10/1M）",
        "rows": report_rows,
    }


def format_cost_report_md(report: dict[str, Any]) -> str:
    lines = [
        "# 每日 LLM Token 与 KV 缓存成本报表",
        f"> 口径：{report.get('pricing_note', '')}",
        "",
        "| 日期 | Calls | Prompt Tokens | Cached Tokens | Completion Tokens | Avg Prompt | KV 命中率 | 估算成本 (USD) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in report.get("rows") or []:
        lines.append(
            f"| {r['date']} | {r['calls']} | {r['prompt_tokens']} | {r['cached_tokens']} | "
            f"{r['completion_tokens']} | {r['avg_prompt_tokens']} | {r['cache_hit_rate'] * 100:.1f}% | "
            f"${r['est_cost_usd']:.5f} |"
        )
    if not report.get("rows"):
        lines.append("| （无记录） | 0 | 0 | 0 | 0 | 0 | 0.0% | $0.00000 |")
    return "\n".join(lines)


def run_live_dryrun(
    cases: list[dict[str, Any]],
    endpoint_url: str,
    internal_token: str = "",
    limit: int = 5,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """预留在线 HTTP POST /chat 探测接口（隔离 sender='EVAL-PROBE'）。"""
    results: list[dict[str, Any]] = []
    subset = cases[: max(1, int(limit))]
    for c in subset:
        payload = {
            "sender": "EVAL-PROBE",
            "message": str(c.get("user_turn") or ""),
            "case_id": c.get("id"),
        }
        headers = {"Content-Type": "application/json"}
        if internal_token:
            headers["X-Internal-Token"] = internal_token
        req = urllib.request.Request(
            endpoint_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        reply = str(body.get("reply") or body.get("text") or "")
        scored = score_reply(c, reply)
        scored["reply"] = reply
        results.append(scored)

    passed = sum(1 for r in results if r["passed"])
    return {
        "tested": len(results),
        "passed": passed,
        "pass_rate": round(passed / len(results), 4) if results else 0.0,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="黄金评测与成本仪表盘引擎")
    parser.add_argument(
        "--mode",
        choices=("self-check", "grounding", "cost-report", "live-dryrun"),
        default="self-check",
    )
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="主评测集 JSON 路径")
    parser.add_argument("--extra-dataset", action="append", default=[], help="可选扩展评测集 JSON")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="xiaoyu.db 只读路径（cost-report 模式）")
    parser.add_argument("--days", type=int, default=14, help="cost-report 展示最近 N 天")
    parser.add_argument("--endpoint", default="", help="live-dryrun 接口地址")
    parser.add_argument("--token", default="", help="X-Internal-Token")
    parser.add_argument("--limit", type=int, default=5, help="live-dryrun 最大题数")
    parser.add_argument("--json", action="store_true", help="输出原始 JSON")
    args = parser.parse_args(argv)

    if args.mode == "cost-report":
        report = run_cost_report(Path(args.db), days=args.days)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_cost_report_md(report))
        return 0

    cases = load_datasets(Path(args.dataset), [Path(x) for x in args.extra_dataset])

    if args.mode == "self-check":
        res = run_self_check(cases)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.mode == "grounding":
        res = run_grounding_eval(cases)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.mode == "live-dryrun":
        if not args.endpoint:
            raise SystemExit("live-dryrun 模式必须通过 --endpoint 指定服务地址")
        res = run_live_dryrun(cases, args.endpoint, internal_token=args.token, limit=args.limit)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
