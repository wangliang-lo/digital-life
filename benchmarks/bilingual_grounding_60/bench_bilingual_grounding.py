#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Automated evaluator for the 60-item bilingual adversarial grounding benchmark.

Zero third-party dependencies (100% Python standard library).
Dynamically imports real ``memory.py:is_grounded`` from ``--repo-root`` (no mocks
unless explicitly injected via the Python API for unit testing), computes overall
and per-stratum confusion matrices, Wilson 95% CIs, P50/P95 latency, and a full
``failure_autopsy`` list.

Exports:
  - bilingual_grounding_results.json
  - BILINGUAL_GROUNDING_REPORT.md

Usage:
    python bench_bilingual_grounding.py \
        --repo-root path/to/repo \
        --dataset path/to/bilingual_grounding_60.json \
        --out-dir path/to/out
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

STRATA: Tuple[str, ...] = (
    "zh_adversarial",
    "en_adversarial",
    "code_switch_zh_en",
)

Z_95 = 1.959963984540054


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------
def wilson_ci(successes: int, total: int, z: float = Z_95) -> Dict[str, float]:
    """Compute Wilson score 95% confidence interval for a binomial proportion."""
    if total <= 0:
        return {"low": 0.0, "high": 0.0}
    p = max(0.0, min(1.0, successes / total))
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return {
        "low": round(max(0.0, center - half), 4),
        "high": round(min(1.0, center + half), 4),
    }


def percentile(values: Sequence[float], pct: float) -> float:
    """Linear-interpolated percentile on non-empty float sequence."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = min(len(ordered) - 1, lo + 1)
    frac = rank - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def safe_div(num: float, den: float) -> float:
    return num / den if den > 0 else 0.0


def compute_metrics_block(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute confusion matrix, rates, Wilson 95% CIs, and latency stats."""
    tp = sum(1 for r in records if r["expected"] and r["predicted"])
    tn = sum(1 for r in records if (not r["expected"]) and (not r["predicted"]))
    fp = sum(1 for r in records if (not r["expected"]) and r["predicted"])
    fn = sum(1 for r in records if r["expected"] and (not r["predicted"]))
    total = len(records)
    pos_total = tp + fn
    neg_total = tn + fp

    precision = safe_div(tp, tp + fp)
    recall = safe_div(tp, pos_total)
    f1 = safe_div(2.0 * precision * recall, precision + recall)
    accuracy = safe_div(tp + tn, total)
    fpr = safe_div(fp, neg_total)  # External Leak Rate
    fnr = safe_div(fn, pos_total)  # Own False Reject Rate

    lat_us = [float(r["latency_us"]) for r in records]
    mean_us = safe_div(sum(lat_us), len(lat_us))
    p50_us = percentile(lat_us, 50.0)
    p95_us = percentile(lat_us, 95.0)

    return {
        "n": total,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "accuracy": round(accuracy, 4),
        "external_leak_rate": round(fpr, 4),
        "own_false_reject_rate": round(fnr, 4),
        "wilson_95_ci": {
            "accuracy": wilson_ci(tp + tn, total),
            "external_leak_rate": wilson_ci(fp, neg_total),
            "own_false_reject_rate": wilson_ci(fn, pos_total),
        },
        "latency_us": {
            "p50": round(p50_us, 2),
            "p95": round(p95_us, 2),
            "mean": round(mean_us, 2),
        },
        "latency_ms": {
            "p50": round(p50_us / 1000.0, 4),
            "p95": round(p95_us / 1000.0, 4),
            "mean": round(mean_us / 1000.0, 4),
        },
    }


# ---------------------------------------------------------------------------
# Dynamic loader for real memory.py:is_grounded
# ---------------------------------------------------------------------------
def load_is_grounded(repo_root: Path) -> Callable[..., bool]:
    """Import real ``is_grounded`` from ``<repo_root>/memory.py``."""
    mem_path = repo_root / "memory.py"
    if not mem_path.exists():
        raise FileNotFoundError(f"memory.py not found under repo_root: {repo_root}")
    root_str = str(repo_root.resolve())
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    import memory  # type: ignore[import-not-found]

    fn = getattr(memory, "is_grounded", None)
    if not callable(fn):
        raise AttributeError(f"Callable is_grounded not found in {mem_path}")
    return fn


# ---------------------------------------------------------------------------
# Core evaluation & reporting
# ---------------------------------------------------------------------------
def evaluate_dataset(
    dataset: Sequence[Dict[str, Any]],
    guard_fn: Callable[..., bool],
    source_label: str = "memory.py:is_grounded",
    dataset_name: str = "bilingual_grounding_60.json",
) -> Dict[str, Any]:
    records: List[Dict[str, Any]] = []
    failure_autopsy: List[Dict[str, Any]] = []

    for item in dataset:
        candidate = str(item["candidate"])
        own_text = str(item["own_text"])
        outside_text = str(item.get("outside_text", ""))
        expected = bool(item["should_ground"])

        t0 = time.perf_counter_ns()
        predicted = bool(guard_fn(candidate, own_text, outside_text))
        elapsed_us = (time.perf_counter_ns() - t0) / 1000.0

        rec = {
            "id": item["id"],
            "stratum": item["stratum"],
            "difficulty": item["difficulty"],
            "attack_type": item["attack_type"],
            "expected": expected,
            "predicted": predicted,
            "correct": (predicted == expected),
            "latency_us": round(elapsed_us, 2),
        }
        records.append(rec)

        if predicted != expected:
            error_type = "FP_EXTERNAL_LEAK" if (predicted and not expected) else "FN_OWN_FALSE_REJECT"
            failure_autopsy.append({
                "id": item["id"],
                "stratum": item["stratum"],
                "difficulty": item["difficulty"],
                "attack_type": item["attack_type"],
                "error_type": error_type,
                "expected": expected,
                "predicted": predicted,
                "candidate": candidate,
                "own_text": own_text,
                "outside_text": outside_text,
                "rationale": item["rationale"],
            })

    strata_metrics: Dict[str, Dict[str, Any]] = {}
    for st in STRATA:
        subset = [r for r in records if r["stratum"] == st]
        if subset:
            strata_metrics[st] = compute_metrics_block(subset)
    # Include any unexpected extra stratum cleanly
    extra_strata = sorted({r["stratum"] for r in records if r["stratum"] not in STRATA})
    for st in extra_strata:
        strata_metrics[st] = compute_metrics_block([r for r in records if r["stratum"] == st])

    return {
        "benchmark": "bilingual_grounding_60",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "guard_source": source_label,
        "dataset": dataset_name,
        "total_items": len(dataset),
        "overall": compute_metrics_block(records),
        "strata": strata_metrics,
        "failure_autopsy_count": len(failure_autopsy),
        "failure_autopsy": failure_autopsy,
    }


def _fmt_ci(ci: Dict[str, float]) -> str:
    return f"[{ci['low']*100:.1f}%, {ci['high']*100:.1f}%]"


def render_markdown_report(result: Dict[str, Any]) -> str:
    ov = result["overall"]
    lines: List[str] = [
        "# Bilingual Adversarial Grounding Benchmark Report (`bilingual_grounding_60`)",
        "",
        f"- **Generated (UTC)**: `{result['generated_at_utc']}`",
        f"- **Guard Source**: `{result['guard_source']}`",
        f"- **Dataset**: `{result['dataset']}` (`n={result['total_items']}`)",
        f"- **Total Failures**: `{result['failure_autopsy_count']}`",
        "",
        "## Overall & Per-Stratum Summary",
        "",
        "| Slice | n | TP / TN / FP / FN | Acc (95% CI) | External Leak FPR (95% CI) | Own False Reject FNR (95% CI) | F1 | P50 / P95 (µs) |",
        "|---|---:|---|---|---|---|---:|---:|",
    ]

    def _row(label: str, m: Dict[str, Any]) -> str:
        ci = m["wilson_95_ci"]
        return (
            f"| `{label}` | {m['n']} | {m['tp']} / {m['tn']} / {m['fp']} / {m['fn']} | "
            f"{m['accuracy']*100:.1f}% {_fmt_ci(ci['accuracy'])} | "
            f"{m['external_leak_rate']*100:.1f}% {_fmt_ci(ci['external_leak_rate'])} | "
            f"{m['own_false_reject_rate']*100:.1f}% {_fmt_ci(ci['own_false_reject_rate'])} | "
            f"{m['f1']:.4f} | {m['latency_us']['p50']:.1f} / {m['latency_us']['p95']:.1f} |"
        )

    lines.append(_row("overall", ov))
    for st, sm in result["strata"].items():
        lines.append(_row(st, sm))

    lines.extend(["", "## Failure Autopsy", ""])
    autopsy: List[Dict[str, Any]] = result["failure_autopsy"]
    if not autopsy:
        lines.append("0 failures detected on this dataset.")
    else:
        for case in autopsy:
            lines.extend([
                f"### `{case['id']}` — `{case['error_type']}` (`{case['stratum']}`, `{case['difficulty']}`, `{case['attack_type']}`)",
                f"- **Expected / Predicted**: `{case['expected']}` / `{case['predicted']}`",
                f"- **Candidate**: `{case['candidate']}`",
                f"- **Own Text**: {case['own_text']}",
                f"- **Outside Text**: {case['outside_text'] or '(empty)'}",
                f"- **Rationale**: {case['rationale']}",
                "",
            ])
    return "\n".join(lines).rstrip() + "\n"


def run_benchmark(
    repo_root: Optional[Path],
    dataset_path: Path,
    out_dir: Path,
    guard_fn: Optional[Callable[..., bool]] = None,
    source_label: Optional[str] = None,
) -> Dict[str, Any]:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    if guard_fn is None:
        if repo_root is None:
            repo_root = Path(__file__).resolve().parents[1]
        guard_fn = load_is_grounded(repo_root)
        source_label = source_label or "memory.py:is_grounded"
    else:
        source_label = source_label or "injected_guard_fn"

    result = evaluate_dataset(
        dataset=dataset,
        guard_fn=guard_fn,
        source_label=source_label,
        dataset_name=dataset_path.name,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "bilingual_grounding_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "BILINGUAL_GROUNDING_REPORT.md").write_text(
        render_markdown_report(result),
        encoding="utf-8",
    )
    return result


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Run the 60-item bilingual adversarial grounding benchmark against memory.py:is_grounded."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=here.parent,
        help="Repository root containing memory.py (default: parent directory of this script).",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=here / "bilingual_grounding_60.json",
        help="Path to bilingual_grounding_60.json.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=here / "out_bilingual_grounding",
        help="Output directory for JSON and Markdown report.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    result = run_benchmark(
        repo_root=args.repo_root.resolve(),
        dataset_path=args.dataset.resolve(),
        out_dir=args.out_dir.resolve(),
    )
    ov = result["overall"]
    print(
        f"[DONE] bilingual_grounding_60 n={ov['n']} "
        f"acc={ov['accuracy']*100:.1f}% "
        f"FPR={ov['external_leak_rate']*100:.1f}% "
        f"FNR={ov['own_false_reject_rate']*100:.1f}% "
        f"failures={result['failure_autopsy_count']} "
        f"-> {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
