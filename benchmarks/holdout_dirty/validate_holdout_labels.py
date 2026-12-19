#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Validator for labeled Holdout-100 JSONL exported by holdout_label_workbench.html.

Zero third-party dependencies (100% Python standard library).
Checks:
  - valid JSON per line & non-empty file
  - required fields present (id, stratum, text, gold_facts, is_trap, label_status)
  - completion rate (label_status == "labeled")
  - gold_facts schema ({predicate, value} non-empty strings)
  - logical contradiction (is_trap == true with non-empty gold_facts -> warning)
  - 5-stratum distribution counts
  - generic privacy leak scan (paths, LAN IPs, emails, API keys, CN phones)

Exit code: 0 (no errors) or 1 (errors found).

Usage:
    python validate_holdout_labels.py --input path/to/holdout_dirty_100_labeled.jsonl [--json] [--strict]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

STRATA_ORDER: Tuple[str, ...] = (
    "short_casual",
    "state_change_candidate",
    "quote_or_forward",
    "sarcasm_or_hypothetical",
    "long_multiclause",
)
REQUIRED_FIELDS: Tuple[str, ...] = (
    "id",
    "stratum",
    "text",
    "gold_facts",
    "is_trap",
    "label_status",
)

PRIVACY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("windows_users_path", re.compile(r"[A-Za-z]:[/\\]+Users[/\\]+[^/\\\s\"'<>]+", re.IGNORECASE)),
    ("unix_home_path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/")),
    ("lan_ipv4", re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b")),
    ("api_key_like", re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+\-]+@(?!example\.com\b|example\.org\b)[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("cn_phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
)


def validate_file(path: Path, strict: bool = False) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    stratum_counts: Counter[str] = Counter()
    seen_ids: set[str] = set()
    total = 0
    labeled_count = 0
    trap_count = 0
    fact_item_count = 0
    chitchat_count = 0
    privacy_hits = 0

    if not path.exists():
        return {
            "ok": False,
            "path": str(path),
            "total": 0,
            "labeled": 0,
            "completion_rate": 0.0,
            "errors": [f"File not found: {path}"],
            "warnings": [],
            "strata": {s: 0 for s in STRATA_ORDER},
            "privacy_hits": 0,
        }

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for lineno, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s:
            continue
        total += 1
        try:
            row = json.loads(s)
        except json.JSONDecodeError as exc:
            errors.append(f"line {lineno}: invalid JSON ({exc})")
            continue
        if not isinstance(row, dict):
            errors.append(f"line {lineno}: record must be a JSON object")
            continue

        missing = [k for k in REQUIRED_FIELDS if k not in row]
        if missing:
            errors.append(f"line {lineno} ({row.get('id', '?')}): missing field(s) {missing}")
            continue

        rid = str(row["id"]).strip()
        if not rid:
            errors.append(f"line {lineno}: empty id")
        elif rid in seen_ids:
            errors.append(f"line {lineno}: duplicate id {rid!r}")
        else:
            seen_ids.add(rid)

        st = str(row["stratum"]).strip()
        stratum_counts[st] += 1
        if st not in STRATA_ORDER:
            warnings.append(f"{rid}: unexpected stratum {st!r}")

        status = str(row["label_status"]).strip().lower()
        gold_facts = row["gold_facts"]
        is_trap = row["is_trap"]

        if status != "labeled":
            errors.append(f"{rid}: label_status is {status!r} (expected 'labeled')")
        else:
            labeled_count += 1

        if not isinstance(is_trap, bool):
            errors.append(f"{rid}: is_trap must be bool, got {type(is_trap).__name__}")

        if not isinstance(gold_facts, list):
            errors.append(f"{rid}: gold_facts must be a list, got {type(gold_facts).__name__}")
        else:
            for fi, fact in enumerate(gold_facts):
                if not isinstance(fact, dict):
                    errors.append(f"{rid}: gold_facts[{fi}] must be an object")
                    continue
                pred = str(fact.get("predicate") or "").strip()
                val = str(fact.get("value") or "").strip()
                if not pred or not val:
                    errors.append(f"{rid}: gold_facts[{fi}] missing non-empty predicate/value")

            if is_trap is True and len(gold_facts) > 0:
                warnings.append(f"{rid}: contradiction — is_trap=true but gold_facts is non-empty ({len(gold_facts)})")
            elif is_trap is True:
                trap_count += 1
            elif len(gold_facts) > 0:
                fact_item_count += 1
            else:
                chitchat_count += 1

        # Privacy scan on serialized row
        for pat_name, regex in PRIVACY_PATTERNS:
            if regex.search(s):
                privacy_hits += 1
                errors.append(f"{rid}: privacy pattern triggered ({pat_name})")

    if total == 0:
        errors.append("File contains 0 JSONL records")

    completion_rate = round((labeled_count / total) if total > 0 else 0.0, 4)
    ok = (len(errors) == 0) and (not strict or len(warnings) == 0)
    strata_out = {s: stratum_counts.get(s, 0) for s in STRATA_ORDER}
    for k, v in stratum_counts.items():
        if k not in strata_out:
            strata_out[k] = v

    return {
        "ok": ok,
        "strict": strict,
        "path": str(path),
        "total": total,
        "labeled": labeled_count,
        "completion_rate": completion_rate,
        "counts": {
            "chitchat": chitchat_count,
            "with_facts": fact_item_count,
            "trap": trap_count,
        },
        "strata": strata_out,
        "privacy_hits": privacy_hits,
        "errors": errors,
        "warnings": warnings,
    }


def _print_report(res: Dict[str, Any]) -> None:
    tag = "PASS" if res["ok"] else "FAIL"
    print(
        f"[{tag}] validate_holdout_labels — total={res['total']} labeled={res['labeled']} "
        f"({res['completion_rate']*100:.1f}%) privacy_hits={res['privacy_hits']} "
        f"errors={len(res['errors'])} warnings={len(res['warnings'])}"
    )
    print("  strata:", ", ".join(f"{k}={v}" for k, v in res["strata"].items()))
    for w in res["warnings"][:10]:
        print(f"  [WARN] {w}")
    for e in res["errors"][:15]:
        print(f"  [ERR]  {e}")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Validate labeled Holdout-100 JSONL.")
    parser.add_argument(
        "--input",
        type=Path,
        default=here / "holdout_dirty_100_labeled.jsonl",
        help="Path to labeled JSONL file.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    res = validate_file(args.input.resolve(), strict=args.strict)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_report(res)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
