#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Permanent CI rigor gatekeeper for repository hygiene and scientific integrity.

Zero third-party dependencies (100% Python standard library).
Catches reviewer-fatal flaws before publication:
  R1: Zero [TBD] / standalone TBD in paper/paper_arxiv.tex and paper/appendix_arxiv.tex
  R2: Zero silent-zero telemetry (access_count >= 3 reported as 0.00% when unavailable)
  R3: Holdout statistical transparency (accuracy/tp/fp/fn/tn, required McNemar pairs, Acc column)
  R4: Zero broken relative links/images in README.md and docs/*.md
  R5: Anti-hype (unreconciled 27.6x / 27.6× claims) and generic privacy leak scan

Usage:
    python audit_repo_rigor.py [--repo-root PATH] [--json] [--strict]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Relative repository layout
# ---------------------------------------------------------------------------
PAPER_TEX_FILES: Tuple[Tuple[str, bool], ...] = (
    ("paper/paper_arxiv.tex", True),      # (relpath, required)
    ("paper/appendix_arxiv.tex", False),
)

TELEMETRY_JSON_REL = "benchmarks/longitudinal_53day/growth_53day_telemetry.json"
TELEMETRY_MD_REL = "benchmarks/longitudinal_53day/GROWTH_53DAY_REPORT.md"

HOLDOUT_JSON_REL = "benchmarks/holdout_dirty/holdout_dirty_dual_track_results.json"
HOLDOUT_MD_REL = "benchmarks/holdout_dirty/HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md"

README_REL = "README.md"
DOCS_DIR_REL = "docs"

REQUIRED_STRATEGY_FIELDS: Tuple[str, ...] = ("accuracy", "tp", "fp", "fn", "tn")
REQUIRED_MCNEMAR_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("S2_cascade_balanced", "S0_all_llm"),
    ("S2_cascade_balanced", "S1_pure_rules"),
    ("S1_pure_rules", "S0_all_llm"),
)

# Generic anti-hype & privacy patterns (zero hardcoded personal names/paths)
OLD_HYPE_RE = re.compile(r"(?<![0-9])27\.6\s*(?:×|x|\\times)", re.IGNORECASE)
TBD_BRACKET_RE = re.compile(r"\[\s*TBD\s*\]", re.IGNORECASE)
TBD_WORD_RE = re.compile(r"\bTBD\b")
SILENT_ZERO_PCT_RE = re.compile(r"(?<!\d)0(?:\.0+)?%")
NA_MARKER_RE = re.compile(r"\bN/A\b", re.IGNORECASE)

MD_LINK_OR_IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)|(?<!!)\[[^\]]*\]\(([^)]+)\)")
SKIP_SCHEMES = (
    "ht" + "tp://",
    "ht" + "tps://",
    "mailto:",
    "tel:",
    "ftp://",
    "data:",
    "javascript:",
)

PRIVACY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("windows_users_path", re.compile(r"[A-Za-z]:[/\\]Users[/\\][^/\\\s\"'<>]+", re.IGNORECASE)),
    ("unix_home_path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/")),
    (
        "lan_ipv4",
        re.compile(
            r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
            r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
    (
        "api_key_like",
        re.compile(r"\b(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{20,})\b"),
    ),
    (
        "email_address",
        re.compile(
            r"\b[A-Za-z0-9._%+-]+@(?!example\.com\b|example\.org\b|users\.noreply\.github\.com\b)"
            r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
        ),
    ),
)


@dataclass
class Finding:
    check_id: str
    severity: str  # "PASS" | "WARN" | "FAIL"
    target: str
    message: str
    expected: Optional[str] = None
    actual: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def default_repo_root() -> Path:
    """Infer repository root relative to this script (assumes <repo>/<subdir>/script.py)."""
    return Path(__file__).resolve().parents[1]


def strip_tex_comments(text: str) -> str:
    """Remove unescaped LaTeX % comments line-by-line while preserving line numbers."""
    return "\n".join(re.sub(r"(?<!\\)%.*$", "", line) for line in text.splitlines())


def strip_markdown_code(text: str) -> str:
    """Replace fenced code blocks and inline code spans with blanks while preserving line numbers."""
    lines = text.splitlines()
    out: List[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        stripped = line.lstrip()
        m_fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if m_fence:
            marker = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            out.append("")
            continue
        if in_fence:
            out.append("")
            continue
        cleaned = re.sub(r"`[^`]*`", "", line)
        out.append(cleaned)
    return "\n".join(out)


def _normalize_pair_key(a: str, b: str) -> Tuple[str, str]:
    return (a.strip(), b.strip())


def _pair_present(mcnemar: Dict[str, Any], name_a: str, name_b: str) -> bool:
    """Check whether (A vs B) or (B vs A) is present in the mcnemar mapping."""
    wanted = {_normalize_pair_key(name_a, name_b), _normalize_pair_key(name_b, name_a)}
    for raw_key in mcnemar.keys():
        if not isinstance(raw_key, str):
            continue
        parts = re.split(r"\s+vs\s+", raw_key.strip(), maxsplit=1, flags=re.IGNORECASE)
        if len(parts) == 2 and _normalize_pair_key(parts[0], parts[1]) in wanted:
            return True
    return False


def _extract_strategies(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Support both list-based `results` and dict/list `strategies` layouts."""
    raw_results = data.get("results")
    if isinstance(raw_results, list):
        return [item for item in raw_results if isinstance(item, dict)]
    raw_strategies = data.get("strategies")
    if isinstance(raw_strategies, list):
        return [item for item in raw_strategies if isinstance(item, dict)]
    if isinstance(raw_strategies, dict):
        out: List[Dict[str, Any]] = []
        for k, v in raw_strategies.items():
            if isinstance(v, dict):
                entry = dict(v)
                entry.setdefault("name", k)
                out.append(entry)
        return out
    return []


def _parse_md_link_target(raw_target: str) -> str:
    """Extract clean path component from a Markdown link destination."""
    s = raw_target.strip()
    if s.startswith("<") and ">" in s:
        s = s[1:s.index(">")].strip()
    else:
        parts = s.split(None, 1)
        if parts:
            s = parts[0]
    s = s.split("#", 1)[0].split("?", 1)[0].strip()
    return urllib.parse.unquote(s)


# ---------------------------------------------------------------------------
# Check R1: Zero [TBD] in Paper
# ---------------------------------------------------------------------------
def check_r1_zero_tbd(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    for rel, required in PAPER_TEX_FILES:
        path = repo_root / rel
        if not path.exists():
            sev = "FAIL" if required else "WARN"
            findings.append(Finding("R1_ZERO_TBD", sev, rel, f"{'Missing required' if required else 'Optional file not found:'} {rel}"))
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        body = strip_tex_comments(raw)
        hits: List[Tuple[int, str]] = []
        for lineno, line in enumerate(body.splitlines(), start=1):
            for m in TBD_BRACKET_RE.finditer(line):
                hits.append((lineno, m.group(0)))
            line_no_brackets = TBD_BRACKET_RE.sub("", line)
            for m in TBD_WORD_RE.finditer(line_no_brackets):
                hits.append((lineno, m.group(0)))
        if hits:
            sample = ", ".join(f"L{ln}:{tok}" for ln, tok in hits[:8])
            if len(hits) > 8:
                sample += f", ... (+{len(hits) - 8} more)"
            findings.append(
                Finding(
                    "R1_ZERO_TBD",
                    "FAIL",
                    rel,
                    f"Found {len(hits)} unresolved TBD marker(s) in non-comment LaTeX body ({sample})",
                    expected="0 [TBD]/TBD occurrences",
                    actual=str(len(hits)),
                )
            )
        else:
            findings.append(Finding("R1_ZERO_TBD", "PASS", rel, "Zero [TBD]/TBD markers in non-comment body"))
    return findings


# ---------------------------------------------------------------------------
# Check R2: Zero Silent-Zero Telemetry
# ---------------------------------------------------------------------------
def check_r2_silent_zero_telemetry(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    json_path = repo_root / TELEMETRY_JSON_REL
    md_path = repo_root / TELEMETRY_MD_REL

    if not json_path.exists():
        return [Finding("R2_SILENT_ZERO", "FAIL", TELEMETRY_JSON_REL, f"Missing telemetry JSON: {TELEMETRY_JSON_REL}")]

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [Finding("R2_SILENT_ZERO", "FAIL", TELEMETRY_JSON_REL, f"Invalid JSON: {exc}")]

    md = data.get("memory_dynamics") if isinstance(data.get("memory_dynamics"), dict) else data
    avail = md.get("access_count_available", data.get("access_count_available"))
    high_cnt = md.get("high_access_count", md.get("high_access_books", 0))
    ac_stats = md.get("access_count_stats") if isinstance(md.get("access_count_stats"), dict) else {}
    ac_mean = ac_stats.get("mean", 0.0)
    try:
        ac_mean_val = float(ac_mean) if ac_mean is not None else 0.0
    except (TypeError, ValueError):
        ac_mean_val = 0.0

    unavailable = (avail is False) or (avail is None and high_cnt == 0 and ac_mean_val == 0.0)
    if not unavailable:
        findings.append(Finding("R2_SILENT_ZERO", "PASS", TELEMETRY_JSON_REL, "access_count telemetry is available"))
        return findings

    if not md_path.exists():
        findings.append(Finding("R2_SILENT_ZERO", "FAIL", TELEMETRY_MD_REL, f"Missing telemetry report: {TELEMETRY_MD_REL}"))
        return findings

    md_text = md_path.read_text(encoding="utf-8", errors="replace")
    target_lines = [
        (i, line)
        for i, line in enumerate(md_text.splitlines(), start=1)
        if ("access_count" in line or "高访问记忆" in line)
    ]

    if not target_lines:
        findings.append(
            Finding(
                "R2_SILENT_ZERO",
                "WARN",
                TELEMETRY_MD_REL,
                "access_count appears unavailable, and no access_count/高访问记忆 line was found in report",
            )
        )
        return findings

    silent_zero_hits: List[str] = []
    missing_na_hits: List[str] = []
    for lineno, line in target_lines:
        has_zero_pct = bool(SILENT_ZERO_PCT_RE.search(line))
        has_na = bool(NA_MARKER_RE.search(line))
        if has_zero_pct and not has_na:
            silent_zero_hits.append(f"L{lineno}")
        elif not has_na and ("access_count >= 3" in line or "高访问记忆" in line):
            missing_na_hits.append(f"L{lineno}")

    if silent_zero_hits:
        findings.append(
            Finding(
                "R2_SILENT_ZERO",
                "FAIL",
                TELEMETRY_MD_REL,
                f"Silent-zero access_count reported as 0%/0.00% when column is unavailable ({', '.join(silent_zero_hits)})",
                expected="N/A (column unavailable)",
                actual="0.00%",
            )
        )
    elif missing_na_hits:
        findings.append(
            Finding(
                "R2_SILENT_ZERO",
                "FAIL",
                TELEMETRY_MD_REL,
                f"Unavailable access_count >= 3 line must be explicitly marked N/A ({', '.join(missing_na_hits)})",
                expected="N/A",
                actual="missing N/A",
            )
        )
    else:
        findings.append(
            Finding(
                "R2_SILENT_ZERO",
                "PASS",
                TELEMETRY_MD_REL,
                "Unavailable access_count is explicitly disclosed as N/A (zero silent-zero bias)",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Check R3: Holdout Statistical Transparency
# ---------------------------------------------------------------------------
def check_r3_holdout_transparency(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    json_path = repo_root / HOLDOUT_JSON_REL
    md_path = repo_root / HOLDOUT_MD_REL

    if not json_path.exists():
        findings.append(Finding("R3_HOLDOUT_STATS", "FAIL", HOLDOUT_JSON_REL, f"Missing holdout JSON: {HOLDOUT_JSON_REL}"))
    else:
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            findings.append(Finding("R3_HOLDOUT_STATS", "FAIL", HOLDOUT_JSON_REL, f"Invalid JSON: {exc}"))
        else:
            strategies = _extract_strategies(data)
            if not strategies:
                findings.append(Finding("R3_HOLDOUT_STATS", "FAIL", HOLDOUT_JSON_REL, "No strategy entries found in results/strategies"))
            else:
                missing_fields: List[str] = []
                for idx, entry in enumerate(strategies):
                    name = str(entry.get("name", f"strategy[{idx}]"))
                    for field in REQUIRED_STRATEGY_FIELDS:
                        val = entry.get(field)
                        if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
                            missing_fields.append(f"{name}.{field}")
                if missing_fields:
                    findings.append(
                        Finding(
                            "R3_HOLDOUT_STATS",
                            "FAIL",
                            HOLDOUT_JSON_REL,
                            f"Missing numeric transparency field(s): {', '.join(missing_fields)}",
                            expected=f"all of {REQUIRED_STRATEGY_FIELDS}",
                            actual=", ".join(missing_fields),
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "R3_HOLDOUT_STATS",
                            "PASS",
                            HOLDOUT_JSON_REL,
                            f"All {len(strategies)} strategy entries include accuracy/tp/fp/fn/tn",
                        )
                    )

            mcnemar = data.get("mcnemar")
            if not isinstance(mcnemar, dict):
                findings.append(Finding("R3_HOLDOUT_STATS", "FAIL", HOLDOUT_JSON_REL, "Missing 'mcnemar' object in holdout JSON"))
            else:
                missing_pairs = [
                    f"{a} vs {b}"
                    for a, b in REQUIRED_MCNEMAR_PAIRS
                    if not _pair_present(mcnemar, a, b)
                ]
                if missing_pairs:
                    findings.append(
                        Finding(
                            "R3_HOLDOUT_STATS",
                            "FAIL",
                            HOLDOUT_JSON_REL,
                            f"Missing required paired McNemar comparison(s): {', '.join(missing_pairs)}",
                            expected=", ".join(f"{a} vs {b}" for a, b in REQUIRED_MCNEMAR_PAIRS),
                            actual=", ".join(str(k) for k in mcnemar.keys()) or "<empty>",
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "R3_HOLDOUT_STATS",
                            "PASS",
                            HOLDOUT_JSON_REL,
                            "All 3 required paired McNemar comparisons are present",
                        )
                    )

    if not md_path.exists():
        findings.append(Finding("R3_HOLDOUT_STATS", "FAIL", HOLDOUT_MD_REL, f"Missing holdout report: {HOLDOUT_MD_REL}"))
    else:
        md_text = md_path.read_text(encoding="utf-8", errors="replace")
        has_acc_col = False
        for line in md_text.splitlines():
            s = line.strip()
            if not (s.startswith("|") and s.endswith("|")):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if any(re.search(r"\bAcc(?:uracy)?\b", cell, re.IGNORECASE) for cell in cells):
                has_acc_col = True
                break
        if has_acc_col:
            findings.append(Finding("R3_HOLDOUT_STATS", "PASS", HOLDOUT_MD_REL, "Markdown table includes Acc/Accuracy column"))
        else:
            findings.append(
                Finding(
                    "R3_HOLDOUT_STATS",
                    "FAIL",
                    HOLDOUT_MD_REL,
                    "Markdown strategy table is missing an Acc/Accuracy column",
                    expected="table header containing 'Acc' or 'Accuracy'",
                    actual="missing",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Check R4: Zero Broken Relative Links in README.md & docs/*.md
# ---------------------------------------------------------------------------
def check_r4_broken_links(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    md_files: List[Path] = []
    readme = repo_root / README_REL
    if readme.exists():
        md_files.append(readme)
    else:
        findings.append(Finding("R4_LINKS", "FAIL", README_REL, f"Missing {README_REL}"))

    docs_dir = repo_root / DOCS_DIR_REL
    if docs_dir.is_dir():
        md_files.extend(sorted(docs_dir.rglob("*.md")))

    broken: List[str] = []
    checked_count = 0
    for md_file in md_files:
        rel_src = md_file.relative_to(repo_root).as_posix()
        raw = md_file.read_text(encoding="utf-8", errors="replace")
        cleaned = strip_markdown_code(raw)
        for lineno, line in enumerate(cleaned.splitlines(), start=1):
            for m in MD_LINK_OR_IMG_RE.finditer(line):
                raw_dest = m.group(1) or m.group(2) or ""
                dest_stripped = raw_dest.strip()
                if not dest_stripped or dest_stripped.startswith("#"):
                    continue
                low = dest_stripped.lower()
                if any(low.startswith(scheme) for scheme in SKIP_SCHEMES):
                    continue
                target_str = _parse_md_link_target(dest_stripped)
                if not target_str:
                    continue
                checked_count += 1
                if target_str.startswith("/"):
                    resolved = (repo_root / target_str.lstrip("/")).resolve()
                else:
                    resolved = (md_file.parent / target_str).resolve()
                if not resolved.exists():
                    broken.append(f"{rel_src}:L{lineno} -> {target_str}")

    if broken:
        sample = "; ".join(broken[:10])
        if len(broken) > 10:
            sample += f"; ... (+{len(broken) - 10} more)"
        findings.append(
            Finding(
                "R4_LINKS",
                "FAIL",
                "README.md / docs/*.md",
                f"Found {len(broken)} broken relative link(s)/image(s) out of {checked_count} checked: {sample}",
                expected="0 broken relative links",
                actual=str(len(broken)),
            )
        )
    else:
        findings.append(
            Finding(
                "R4_LINKS",
                "PASS",
                "README.md / docs/*.md",
                f"All {checked_count} relative link(s)/image(s) across {len(md_files)} markdown file(s) resolve cleanly",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Check R5: Anti-Hype & Generic Privacy Leak Guard
# ---------------------------------------------------------------------------
def check_r5_anti_hype_and_privacy(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    anti_hype_targets = [README_REL] + [rel for rel, _ in PAPER_TEX_FILES]
    privacy_targets = list(anti_hype_targets) + [
        TELEMETRY_JSON_REL,
        TELEMETRY_MD_REL,
        HOLDOUT_JSON_REL,
        HOLDOUT_MD_REL,
    ]

    hype_hits: List[str] = []
    for rel in anti_hype_targets:
        path = repo_root / rel
        if not path.exists():
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        body = strip_tex_comments(raw) if rel.endswith(".tex") else strip_markdown_code(raw)
        for lineno, line in enumerate(body.splitlines(), start=1):
            for m in OLD_HYPE_RE.finditer(line):
                hype_hits.append(f"{rel}:L{lineno} ({m.group(0)})")

    if hype_hits:
        findings.append(
            Finding(
                "R5_ANTI_HYPE",
                "FAIL",
                "README.md / paper/*.tex",
                f"Unreconciled legacy 27.6x claim detected: {'; '.join(hype_hits[:8])}",
                expected="0 occurrences of legacy 27.6x / 27.6× claim",
                actual=str(len(hype_hits)),
            )
        )
    else:
        findings.append(
            Finding(
                "R5_ANTI_HYPE",
                "PASS",
                "README.md / paper/*.tex",
                "Zero unreconciled legacy 27.6x / 27.6× claims detected",
            )
        )

    privacy_hits: List[str] = []
    for rel in privacy_targets:
        path = repo_root / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in PRIVACY_PATTERNS:
            for m in pattern.finditer(text):
                privacy_hits.append(f"{rel}:{label}")
                break

    if privacy_hits:
        findings.append(
            Finding(
                "R5_PRIVACY",
                "FAIL",
                "audited_files",
                f"Potential privacy/path/secret leak(s) detected: {', '.join(privacy_hits[:10])}",
                expected="0 privacy hits",
                actual=str(len(privacy_hits)),
            )
        )
    else:
        findings.append(
            Finding(
                "R5_PRIVACY",
                "PASS",
                "audited_files",
                "Zero privacy/path/secret leaks detected across audited files",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Orchestrator & CLI
# ---------------------------------------------------------------------------
def run_audit(repo_root: Path, strict: bool = False) -> Dict[str, Any]:
    findings: List[Finding] = []
    findings.extend(check_r1_zero_tbd(repo_root))
    findings.extend(check_r2_silent_zero_telemetry(repo_root))
    findings.extend(check_r3_holdout_transparency(repo_root))
    findings.extend(check_r4_broken_links(repo_root))
    findings.extend(check_r5_anti_hype_and_privacy(repo_root))

    n_pass = sum(1 for f in findings if f.severity == "PASS")
    n_warn = sum(1 for f in findings if f.severity == "WARN")
    n_fail = sum(1 for f in findings if f.severity == "FAIL")
    ok = (n_fail == 0) and (not strict or n_warn == 0)

    return {
        "repo_root": str(repo_root),
        "strict": strict,
        "ok": ok,
        "summary": {"pass": n_pass, "warn": n_warn, "fail": n_fail},
        "findings": [asdict(f) for f in findings],
    }


def format_human_report(report: Dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"Rigor Audit: {'PASS' if report['ok'] else 'FAIL'} "
        f"(pass={s['pass']}, warn={s['warn']}, fail={s['fail']}, strict={report['strict']})",
    ]
    for item in report["findings"]:
        lines.append(f"  [{item['severity']}] {item['check_id']} | {item['target']} | {item['message']}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Permanent CI rigor gatekeeper for repo/paper/benchmark audits.")
    parser.add_argument("--repo-root", type=Path, default=None, help="Repository root (defaults to script parent's parent).")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report to stdout.")
    parser.add_argument("--strict", action="store_true", help="Treat WARN findings as audit failure (exit 1).")
    args = parser.parse_args(argv)

    repo_root = (args.repo_root or default_repo_root()).resolve()
    report = run_audit(repo_root, strict=args.strict)

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_human_report(report))

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
