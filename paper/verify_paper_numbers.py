#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Automated CI gatekeeper for paper number consistency and hygiene.

Zero third-party dependencies (100% Python standard library).
Audits 5 real benchmark JSON files, paper_arxiv.tex, references.bib,
6 SVG figures, and OPENFISH_V2_PROPOSAL_DRAFT.md with one command.

Checks:
  1. JSON integrity & anti-mock contamination (plus Table 4 TBD guard)
  2. LaTeX static health (ASCII/control chars, braces, begin/end, citations)
  3. Cross-file key metric consistency (JSON <-> LaTeX <-> Proposal <-> SVG)
  4. SVG XML validity + zero TBD / dry-run-mock residue
  5. Privacy / de-identification leak scan

Usage:
    python verify_paper_numbers.py [--repo-root PATH] [--json] [--strict]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Relative repository layout
# ---------------------------------------------------------------------------
JSON_RELPATHS: Dict[str, str] = {
    "exp12": "benchmarks/openfish_v2/exp12_results.json",
    "rrf": "benchmarks/openfish_v2/rrf_ablation_results.json",
    "exp2b": "benchmarks/openfish_v2/exp2b_paraphrase_results.json",
    "exp3": "benchmarks/openfish_v2/cascade_pareto_results.json",
    "cross_persona": "benchmarks/cross_persona_n3/cross_persona_n3_results.json",
}

LIVE_ONLY_KEYS = ("exp2b", "exp3")
MOCK_MARKERS = ("dry-run-mock", "offline-sim", "mock-only", "fake-sim")
ALLOWED_REAL_PROVIDERS = ("ollama", "deepseek", "openai")

SVG_NAMES: Tuple[str, ...] = (
    "fig1_architecture.svg",
    "fig2_openfish_exp1_recall.svg",
    "fig3_openfish_exp2_scaling.svg",
    "fig4_wild_hardening_before_after.svg",
    "fig5_exp2b_paraphrase_vs_conflict.svg",
    "fig6_exp3_cascade_pareto.svg",
)

PAPER_TEX_REL = "paper/paper_arxiv.tex"
REFS_BIB_REL = "paper/references.bib"
FIGURES_DIR_REL = "paper/figures"
PROPOSAL_REL = "docs/OPENFISH_V2_PROPOSAL_DRAFT.md"
REPLAY_CANDIDATES: Tuple[str, ...] = (
    "benchmarks/replay_53day/replay_metrics.json",
    "benchmarks/openfish_v2/replay_metrics.json",
    "replay_metrics.json",
)

# Generic privacy / leak regexes (zero hardcoded personal names or paths)
PRIVACY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("windows_users_path", re.compile(r"[A-Za-z]:[/\\]Users[/\\][^/\\\s\"'<>]+", re.IGNORECASE)),
    ("unix_home_path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/")),
    ("lan_ipv4", re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b")),
    ("api_key_like", re.compile(r"\b(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{20,})\b")),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.com\b|example\.org\b|users\.noreply\.github\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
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
# Generic helpers
# ---------------------------------------------------------------------------
def default_repo_root() -> Path:
    """Infer repository root relative to this script (assumes <repo>/<subdir>/script.py)."""
    return Path(__file__).resolve().parents[1]


def strip_tex_comments(text: str) -> str:
    """Remove unescaped LaTeX % comments line-by-line while preserving line count."""
    out: List[str] = []
    for line in text.splitlines():
        out.append(re.sub(r"(?<!\\)%.*$", "", line))
    return "\n".join(out)


def check_tex_brace_balance(text: str) -> Tuple[int, List[str]]:
    """Return (final_balance, error_messages) ignoring comments and escaped braces."""
    cleaned = strip_tex_comments(text)
    balance = 0
    errors: List[str] = []
    for lineno, line in enumerate(cleaned.splitlines(), start=1):
        s = line.replace(r"\{", "").replace(r"\}", "")
        for ch in s:
            if ch == "{":
                balance += 1
            elif ch == "}":
                balance -= 1
                if balance < 0:
                    errors.append(f"line {lineno}: unmatched closing brace '}}'")
                    balance = 0
    if balance != 0:
        errors.append(f"EOF: {balance} unclosed opening brace(s) '{{'")
    return balance, errors


def check_tex_env_balance(text: str) -> List[str]:
    """Validate nested \\begin{env} / \\end{env} pairs in LaTeX."""
    cleaned = strip_tex_comments(text)
    stack: List[Tuple[str, int]] = []
    errors: List[str] = []
    token_re = re.compile(r"\\(begin|end)\{([^}]+)\}")
    for lineno, line in enumerate(cleaned.splitlines(), start=1):
        for match in token_re.finditer(line):
            kind, env = match.group(1), match.group(2).strip()
            if kind == "begin":
                stack.append((env, lineno))
            else:
                if not stack:
                    errors.append(f"line {lineno}: unmatched \\end{{{env}}}")
                elif stack[-1][0] != env:
                    top_env, top_line = stack.pop()
                    errors.append(
                        f"line {lineno}: expected \\end{{{top_env}}} (opened line {top_line}), found \\end{{{env}}}"
                    )
                else:
                    stack.pop()
    for env, lineno in stack:
        errors.append(f"EOF: unclosed \\begin{{{env}}} opened at line {lineno}")
    return errors


def extract_tex_citations(text: str) -> List[str]:
    """Extract all unique citation keys from \\cite, \\citep, \\citet, \\citealp, \\citealt."""
    cleaned = strip_tex_comments(text)
    cite_re = re.compile(r"\\cite(?:p|t|alp|alt|author|year)?\*?(?:\[[^\]]*\])*\{([^}]+)\}")
    keys: List[str] = []
    seen = set()
    for m in cite_re.finditer(cleaned):
        for raw_key in m.group(1).split(","):
            k = raw_key.strip()
            if k and k not in seen:
                seen.add(k)
                keys.append(k)
    return keys


def extract_bib_keys(bib_text: str) -> set[str]:
    """Extract BibTeX entry keys from a .bib file."""
    return {m.group(1).strip() for m in re.finditer(r"@[A-Za-z]+\s*\{\s*([^,\s]+)\s*,", bib_text)}


def format_candidates(value: float, is_pct: bool = False) -> List[str]:
    """
    Build reasonable decimal / percentage string representations for a float
    so formatting variations (e.g. 0.6813 vs 68.1% vs 68.13%) match cleanly.
    """
    cands: List[str] = []
    if is_pct:
        # Value is already on 0..100 scale
        for fmt in (f"{value:.2f}", f"{value:.1f}", f"{value:.0f}"):
            if fmt not in cands:
                cands.append(fmt)
            if f"{fmt}%" not in cands:
                cands.append(f"{fmt}%")
            if f"{fmt}\\%" not in cands:
                cands.append(f"{fmt}\\%")
        ratio = value / 100.0
        for fmt in (f"{ratio:.4f}", f"{ratio:.3f}", f"{ratio:.2f}"):
            if fmt not in cands:
                cands.append(fmt)
    else:
        for fmt in (f"{value:.4f}", f"{value:.3f}", f"{value:.2f}"):
            if fmt not in cands:
                cands.append(fmt)
        if 0.0 <= value <= 1.0:
            pct = value * 100.0
            for fmt in (f"{pct:.2f}", f"{pct:.1f}"):
                if f"{fmt}%" not in cands:
                    cands.append(f"{fmt}%")
                if f"{fmt}\\%" not in cands:
                    cands.append(f"{fmt}\\%")
    return cands


def any_candidate_in_text(text: str, candidates: Sequence[str]) -> bool:
    """Match any candidate string with numeric boundary safety."""
    for cand in candidates:
        escaped = re.escape(cand)
        # Avoid matching e.g. '0.16' inside '10.16'
        pattern = r"(?<![0-9])" + escaped + r"(?![0-9])"
        if re.search(pattern, text):
            return True
    return False


# ---------------------------------------------------------------------------
# Check 1: JSON Integrity & Anti-Mock Contamination
# ---------------------------------------------------------------------------
def run_check1_jsons(repo_root: Path) -> Tuple[Dict[str, Dict[str, Any]], List[Finding]]:
    findings: List[Finding] = []
    loaded: Dict[str, Dict[str, Any]] = {}

    for key, rel in JSON_RELPATHS.items():
        path = repo_root / rel
        if not path.exists():
            findings.append(Finding("C1_JSON", "FAIL", rel, f"Missing required JSON file: {rel}"))
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            findings.append(Finding("C1_JSON", "FAIL", rel, f"Invalid JSON: {exc}"))
            continue
        loaded[key] = data
        findings.append(Finding("C1_JSON", "PASS", rel, "Exists and parses as valid JSON"))

        if key in LIVE_ONLY_KEYS:
            mode_str = str(data.get("mode", "")).strip()
            provider_str = str(data.get("provider", "")).strip()
            combined = f"{mode_str} {provider_str}".lower()
            bad_hits = [m for m in MOCK_MARKERS if m in combined]
            if bad_hits:
                findings.append(
                    Finding(
                        "C1_ANTI_MOCK",
                        "FAIL",
                        rel,
                        f"Mock/simulation mode detected ({', '.join(bad_hits)}); real provider required",
                        expected=f"provider in {ALLOWED_REAL_PROVIDERS}",
                        actual=combined.strip() or "<empty>",
                    )
                )
            elif any(p in combined for p in ALLOWED_REAL_PROVIDERS):
                findings.append(
                    Finding(
                        "C1_ANTI_MOCK",
                        "PASS",
                        rel,
                        f"Verified real provider execution ({combined.strip()})",
                    )
                )
            else:
                findings.append(
                    Finding(
                        "C1_ANTI_MOCK",
                        "FAIL",
                        rel,
                        "Missing recognized real provider (ollama / deepseek / openai)",
                        expected=f"one of {ALLOWED_REAL_PROVIDERS}",
                        actual=combined.strip() or "<empty>",
                    )
                )

    # Table 4 53-day replay guard: if no real replay_metrics.json exists, tab:replay must keep [TBD]
    replay_path: Optional[Path] = None
    for cand in REPLAY_CANDIDATES:
        p = repo_root / cand
        if p.exists():
            replay_path = p
            break
    tex_path = repo_root / PAPER_TEX_REL
    if tex_path.exists():
        tex_text = tex_path.read_text(encoding="utf-8", errors="replace")
        m_tab = re.search(r"\\label\{tab:replay\}.*?\\end\{tabular\}", tex_text, re.DOTALL)
        if m_tab:
            block = m_tab.group(0)
            has_tbd = "[TBD]" in block
            if replay_path is None:
                if has_tbd:
                    findings.append(
                        Finding("C1_REPLAY_TBD", "PASS", PAPER_TEX_REL, "Table 4 honestly retains [TBD] with no replay_metrics.json present")
                    )
                else:
                    findings.append(
                        Finding("C1_REPLAY_TBD", "FAIL", PAPER_TEX_REL, "Table 4 lacks [TBD] placeholders despite missing replay_metrics.json")
                    )
            else:
                try:
                    rdata = json.loads(replay_path.read_text(encoding="utf-8"))
                    rmode = str(rdata.get("mode", "")).lower()
                    if any(mk in rmode for mk in MOCK_MARKERS) and not has_tbd:
                        findings.append(
                            Finding("C1_REPLAY_TBD", "FAIL", PAPER_TEX_REL, f"Table 4 filled from mock {replay_path.name} ({rmode})")
                        )
                    else:
                        findings.append(
                            Finding("C1_REPLAY_TBD", "PASS", str(replay_path.relative_to(repo_root)), "Replay metrics file checked")
                        )
                except Exception as exc:
                    findings.append(Finding("C1_REPLAY_TBD", "FAIL", replay_path.name, f"Invalid replay JSON: {exc}"))

    return loaded, findings


# ---------------------------------------------------------------------------
# Check 2: LaTeX Static Health & Citation Alignment
# ---------------------------------------------------------------------------
def run_check2_latex(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    tex_path = repo_root / PAPER_TEX_REL
    bib_path = repo_root / REFS_BIB_REL

    if not tex_path.exists():
        findings.append(Finding("C2_LATEX", "FAIL", PAPER_TEX_REL, "Missing paper_arxiv.tex"))
        return findings

    raw = tex_path.read_text(encoding="utf-8", errors="replace")

    # 2a. Non-ASCII & unexpected control characters
    non_ascii: List[Tuple[int, int, str]] = []
    ctrl_chars: List[Tuple[int, int, str]] = []
    for lineno, line in enumerate(raw.splitlines(), start=1):
        for col, ch in enumerate(line, start=1):
            code = ord(ch)
            if code > 127:
                non_ascii.append((lineno, col, repr(ch)))
            elif code < 32 and ch not in ("\t", "\n", "\r"):
                ctrl_chars.append((lineno, col, f"0x{code:02x}"))

    if non_ascii:
        preview = ", ".join(f"L{l}:C{c}({s})" for l, c, s in non_ascii[:5])
        findings.append(
            Finding("C2_ASCII", "FAIL", PAPER_TEX_REL, f"Found {len(non_ascii)} non-ASCII char(s): {preview}")
        )
    else:
        findings.append(Finding("C2_ASCII", "PASS", PAPER_TEX_REL, "0 non-ASCII characters"))

    if ctrl_chars:
        preview = ", ".join(f"L{l}:C{c}({s})" for l, c, s in ctrl_chars[:5])
        findings.append(
            Finding("C2_CTRL", "FAIL", PAPER_TEX_REL, f"Found {len(ctrl_chars)} unexpected control char(s): {preview}")
        )
    else:
        findings.append(Finding("C2_CTRL", "PASS", PAPER_TEX_REL, "0 unexpected control characters"))

    # 2b. Curly brace balance
    _, brace_errors = check_tex_brace_balance(raw)
    if brace_errors:
        findings.append(Finding("C2_BRACES", "FAIL", PAPER_TEX_REL, "; ".join(brace_errors[:5])))
    else:
        findings.append(Finding("C2_BRACES", "PASS", PAPER_TEX_REL, "Curly braces strictly balanced"))

    # 2c. \begin / \end balance
    env_errors = check_tex_env_balance(raw)
    if env_errors:
        findings.append(Finding("C2_ENV", "FAIL", PAPER_TEX_REL, "; ".join(env_errors[:5])))
    else:
        findings.append(Finding("C2_ENV", "PASS", PAPER_TEX_REL, "All \\begin/\\end environments balanced"))

    # 2d. Citations vs references.bib
    cite_keys = extract_tex_citations(raw)
    if not bib_path.exists():
        findings.append(Finding("C2_CITE", "FAIL", REFS_BIB_REL, "Missing references.bib"))
    else:
        bib_keys = extract_bib_keys(bib_path.read_text(encoding="utf-8", errors="replace"))
        missing = [k for k in cite_keys if k not in bib_keys]
        if missing:
            findings.append(
                Finding(
                    "C2_CITE",
                    "FAIL",
                    PAPER_TEX_REL,
                    f"Missing {len(missing)} citation key(s) in references.bib: {', '.join(missing)}",
                )
            )
        else:
            findings.append(
                Finding("C2_CITE", "PASS", PAPER_TEX_REL, f"All {len(cite_keys)} citation keys resolve in references.bib")
            )

    return findings


# ---------------------------------------------------------------------------
# Check 3: Cross-File Key Metric Consistency (JSON <-> LaTeX <-> Proposal <-> SVG)
# ---------------------------------------------------------------------------
def _read_optional(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _extract_rrf_extra_targets(rrf: Dict[str, Any]) -> List[Tuple[str, float]]:
    """Extract primary and optional alpha=0.10 metrics from rrf_ablation_results.json."""
    items: List[Tuple[str, float]] = []
    subsets = rrf.get("subsets", {})
    low = subsets.get("low_overlap", {}).get("arms", {})
    if isinstance(low.get("E_adaptive_rrf"), dict) and "R@1" in low["E_adaptive_rrf"]:
        items.append(("Adaptive RRF low-overlap R@1", float(low["E_adaptive_rrf"]["R@1"])))

    # Optional alpha_sweep / high_overlap / combined entries
    high = subsets.get("high_overlap", {}).get("arms", {})
    if isinstance(high.get("E_adaptive_rrf"), dict) and "R@1" in high["E_adaptive_rrf"]:
        items.append(("Adaptive RRF high-overlap R@1", float(high["E_adaptive_rrf"]["R@1"])))

    combined = subsets.get("combined", {}).get("arms", {})
    if isinstance(combined.get("E_adaptive_rrf"), dict) and "R@1" in combined["E_adaptive_rrf"]:
        items.append(("Adaptive RRF combined R@1", float(combined["E_adaptive_rrf"]["R@1"])))

    sweep = rrf.get("alpha_sweep")
    if isinstance(sweep, dict):
        a10 = sweep.get("0.1") or sweep.get("0.10")
        if isinstance(a10, dict):
            for sub_key, label in (("low_overlap", "alpha=0.10 low R@1"), ("combined", "alpha=0.10 combined R@1")):
                if isinstance(a10.get(sub_key), dict) and "R@1" in a10[sub_key]:
                    items.append((label, float(a10[sub_key]["R@1"])))
    return items


def run_check3_consistency(
    repo_root: Path,
    loaded: Dict[str, Dict[str, Any]],
) -> List[Finding]:
    findings: List[Finding] = []
    docs: Dict[str, Optional[str]] = {
        PAPER_TEX_REL: _read_optional(repo_root / PAPER_TEX_REL),
        PROPOSAL_REL: _read_optional(repo_root / PROPOSAL_REL),
    }
    for sname in SVG_NAMES:
        rel = f"{FIGURES_DIR_REL}/{sname}"
        docs[rel] = _read_optional(repo_root / rel)

    checks: List[Tuple[str, float, bool, List[str], str]] = []
    # Tuple: (metric_label, source_value, is_pct, target_relpaths, miss_severity)

    if "exp12" in loaded:
        exp12 = loaded["exp12"]
        arms = exp12.get("experiment1", {}).get("arms", {})
        for ak, lbl in (
            ("A_pure_lexical_raw_overlap", "Exp 1 Arm A R@1"),
            ("B_hybrid_bm25_dense", "Exp 1 Arm B R@1"),
            ("ablation_dense_only", "Exp 1 Dense-only R@1"),
        ):
            if isinstance(arms.get(ak), dict) and "R@1" in arms[ak]:
                checks.append((
                    lbl,
                    float(arms[ak]["R@1"]),
                    False,
                    [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig2_openfish_exp1_recall.svg"],
                    "WARN",
                ))
        rows2 = exp12.get("experiment2", {}).get("rows", [])
        if rows2:
            r1k = rows2[0]
            r30k = rows2[-1]
            checks.extend([
                ("Exp 2 1k A single P50", float(r1k["single_write_ms"]["A_brute_force"]["p50_ms"]), False, [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig3_openfish_exp2_scaling.svg"], "WARN"),
                ("Exp 2 30k A single P50", float(r30k["single_write_ms"]["A_brute_force"]["p50_ms"]), False, [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig3_openfish_exp2_scaling.svg"], "WARN"),
                ("Exp 2 30k B single P50", float(r30k["single_write_ms"]["B_hybrid_fts5_1hop"]["p50_ms"]), False, [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig3_openfish_exp2_scaling.svg"], "WARN"),
                ("Exp 2 30k A peak RAM", float(r30k["memory_peak_mb"]["A_brute_force_total_tracemalloc"]), False, [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig3_openfish_exp2_scaling.svg"], "WARN"),
                ("Exp 2 30k B peak RAM", float(r30k["memory_peak_mb"]["B_hybrid_online_total_tracemalloc"]), False, [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig3_openfish_exp2_scaling.svg"], "WARN"),
            ])

    if "rrf" in loaded:
        for lbl, val in _extract_rrf_extra_targets(loaded["rrf"]):
            targets = [PAPER_TEX_REL, PROPOSAL_REL]
            if "low-overlap" in lbl:
                targets.append(f"{FIGURES_DIR_REL}/fig2_openfish_exp1_recall.svg")
            checks.append((lbl, val, False, targets, "WARN"))

    if "exp2b" in loaded:
        m = loaded["exp2b"].get("metrics", {})
        if isinstance(m.get("M2_dense_cosine_only"), dict):
            checks.append((
                "Exp 2B M2 fatal conflict merge (%)",
                float(m["M2_dense_cosine_only"]["fatal_conflict_merge_rate"]) * 100.0,
                True,
                [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig5_exp2b_paraphrase_vs_conflict.svg"],
                "WARN",
            ))
        if isinstance(m.get("M3_hybrid_with_conflict_guard"), dict):
            checks.append((
                "Exp 2B M3 fatal conflict merge (%)",
                float(m["M3_hybrid_with_conflict_guard"]["fatal_conflict_merge_rate"]) * 100.0,
                True,
                [PAPER_TEX_REL, PROPOSAL_REL, f"{FIGURES_DIR_REL}/fig5_exp2b_paraphrase_vs_conflict.svg"],
                "WARN",
            ))
            checks.append((
                "Exp 2B M3 dedup F1",
                float(m["M3_hybrid_with_conflict_guard"]["dedup_f1"]),
                False,
                [PAPER_TEX_REL, f"{FIGURES_DIR_REL}/fig5_exp2b_paraphrase_vs_conflict.svg"],
                "WARN",
            ))

    if "exp3" in loaded:
        rows3 = loaded["exp3"].get("results", [])
        by_name = {r["name"]: r for r in rows3 if isinstance(r, dict) and "name" in r}
        if "S2_cascade_recall" in by_name:
            sr = by_name["S2_cascade_recall"]
            checks.extend([
                ("Exp 3 S2_cascade_recall F1", float(sr["f1"]), False, [f"{FIGURES_DIR_REL}/fig6_exp3_cascade_pareto.svg"], "WARN"),
                ("Exp 3 S2_cascade_recall reduction (%)", float(sr["llm_call_reduction_pct"]), True, [f"{FIGURES_DIR_REL}/fig6_exp3_cascade_pareto.svg"], "WARN"),
                ("Exp 3 S2_cascade_recall trap FP (%)", float(sr["trap_fp_rate_pct"]), True, [f"{FIGURES_DIR_REL}/fig6_exp3_cascade_pareto.svg"], "WARN"),
            ])
        if "S0_all_cloud_llm" in by_name:
            s0 = by_name["S0_all_cloud_llm"]
            checks.extend([
                ("Exp 3 S0_all_cloud_llm F1", float(s0["f1"]), False, [f"{FIGURES_DIR_REL}/fig6_exp3_cascade_pareto.svg"], "WARN"),
                ("Exp 3 S0_all_cloud_llm trap FP (%)", float(s0["trap_fp_rate_pct"]), True, [f"{FIGURES_DIR_REL}/fig6_exp3_cascade_pareto.svg"], "WARN"),
            ])

    if "cross_persona" in loaded:
        agg = loaded["cross_persona"].get("aggregate", {})
        if agg.get("all_pass") is True:
            findings.append(
                Finding("C3_CROSS_PERSONA", "PASS", JSON_RELPATHS["cross_persona"], "aggregate.all_pass is True")
            )
        else:
            findings.append(
                Finding(
                    "C3_CROSS_PERSONA",
                    "FAIL",
                    JSON_RELPATHS["cross_persona"],
                    "aggregate.all_pass is not True",
                    expected="True",
                    actual=str(agg.get("all_pass")),
                )
            )
        for k in ("max_soft_forget_resurrection_rate", "max_short_entity_pollution_rate", "max_own_echo_false_reject_rate"):
            val = agg.get(k)
            if isinstance(val, (int, float)) and float(val) == 0.0:
                findings.append(Finding("C3_CROSS_PERSONA", "PASS", JSON_RELPATHS["cross_persona"], f"{k} == 0.0"))
            else:
                findings.append(
                    Finding("C3_CROSS_PERSONA", "FAIL", JSON_RELPATHS["cross_persona"], f"{k} must be 0.0", expected="0.0", actual=str(val))
                )

    for label, value, is_pct, targets, miss_sev in checks:
        cands = format_candidates(value, is_pct=is_pct)
        for target in targets:
            text = docs.get(target)
            if text is None:
                findings.append(
                    Finding("C3_DRIFT", miss_sev, target, f"Target file missing while checking {label}", expected=cands[0])
                )
                continue
            if any_candidate_in_text(text, cands):
                findings.append(
                    Finding("C3_DRIFT", "PASS", target, f"{label} matches source JSON ({cands[0]})")
                )
            else:
                findings.append(
                    Finding(
                        "C3_DRIFT",
                        miss_sev,
                        target,
                        f"{label} not found in target (source={cands[0]}; accepted={cands[:4]})",
                        expected=cands[0],
                        actual="<missing>",
                    )
                )

    return findings


# ---------------------------------------------------------------------------
# Check 4: SVG XML Validity + Zero TBD / Mock Residue
# ---------------------------------------------------------------------------
def run_check4_svgs(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    fig_dir = repo_root / FIGURES_DIR_REL
    for name in SVG_NAMES:
        rel = f"{FIGURES_DIR_REL}/{name}"
        path = fig_dir / name
        if not path.exists():
            findings.append(Finding("C4_SVG", "FAIL", rel, f"Missing SVG figure: {rel}"))
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        try:
            root = ET.fromstring(content)
            if not root.tag.endswith("svg"):
                findings.append(Finding("C4_SVG", "FAIL", rel, f"Root element is not <svg>: {root.tag}"))
                continue
        except ET.ParseError as exc:
            findings.append(Finding("C4_SVG", "FAIL", rel, f"Malformed XML: {exc}"))
            continue

        if re.search(r"\bTBD\b", content, re.IGNORECASE):
            findings.append(Finding("C4_SVG_RESIDUE", "FAIL", rel, "Found forbidden 'TBD' placeholder in rendered SVG"))
        elif any(m in content.lower() for m in MOCK_MARKERS):
            findings.append(Finding("C4_SVG_RESIDUE", "FAIL", rel, "Found forbidden mock marker in rendered SVG"))
        else:
            findings.append(Finding("C4_SVG", "PASS", rel, "Valid XML SVG, 0 TBD, 0 mock markers"))
    return findings


# ---------------------------------------------------------------------------
# Check 5: Privacy / De-identification Leak Scan
# ---------------------------------------------------------------------------
def _iter_privacy_targets(repo_root: Path) -> Iterable[Path]:
    paper_dir = repo_root / "paper"
    if paper_dir.exists():
        for ext in (".tex", ".bib", ".svg", ".md"):
            yield from sorted(paper_dir.rglob(f"*{ext}"))
    for rel in JSON_RELPATHS.values():
        p = repo_root / rel
        if p.exists():
            yield p


def run_check5_privacy(repo_root: Path) -> List[Finding]:
    findings: List[Finding] = []
    leaks = 0
    scanned = 0
    for path in _iter_privacy_targets(repo_root):
        scanned += 1
        rel = str(path.relative_to(repo_root))
        text = path.read_text(encoding="utf-8", errors="replace")
        for pat_name, regex in PRIVACY_PATTERNS:
            m = regex.search(text)
            if m:
                leaks += 1
                findings.append(
                    Finding(
                        "C5_PRIVACY",
                        "FAIL",
                        rel,
                        f"Potential sensitive leak ({pat_name}) detected",
                        expected="0 leaks",
                        actual=m.group(0)[:48],
                    )
                )
    if leaks == 0:
        findings.append(
            Finding("C5_PRIVACY", "PASS", "paper/* + 5 JSONs", f"0 privacy leaks detected across {scanned} scanned file(s)")
        )
    return findings


# ---------------------------------------------------------------------------
# Orchestrator & CLI
# ---------------------------------------------------------------------------
def run_audit(repo_root: Path, strict: bool = False) -> Dict[str, Any]:
    loaded, f1 = run_check1_jsons(repo_root)
    f2 = run_check2_latex(repo_root)
    f3 = run_check3_consistency(repo_root, loaded)
    f4 = run_check4_svgs(repo_root)
    f5 = run_check5_privacy(repo_root)
    all_findings = f1 + f2 + f3 + f4 + f5

    n_pass = sum(1 for f in all_findings if f.severity == "PASS")
    n_warn = sum(1 for f in all_findings if f.severity == "WARN")
    n_fail = sum(1 for f in all_findings if f.severity == "FAIL")
    ok = (n_fail == 0) and (not strict or n_warn == 0)

    return {
        "repo_root": str(repo_root),
        "strict": strict,
        "ok": ok,
        "summary": {"pass": n_pass, "warn": n_warn, "fail": n_fail},
        "findings": [asdict(f) for f in all_findings],
    }


def _print_human_report(report: Dict[str, Any]) -> None:
    s = report["summary"]
    status = "PASS" if report["ok"] else "FAIL"
    print(f"[{status}] verify_paper_numbers — pass={s['pass']} warn={s['warn']} fail={s['fail']} (strict={report['strict']})")
    for f in report["findings"]:
        if f["severity"] == "PASS":
            continue
        print(f"  [{f['severity']}] {f['check_id']} | {f['target']} :: {f['message']}")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automated number-drift, LaTeX, SVG, and privacy auditor (pure Python stdlib)."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Repository root directory (defaults to parent of this script's folder).",
    )
    parser.add_argument("--json", action="store_true", help="Print structured JSON report to stdout.")
    parser.add_argument("--strict", action="store_true", help="Treat WARN findings as failures (exit 1).")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    repo_root = (args.repo_root or default_repo_root()).resolve()
    report = run_audit(repo_root, strict=args.strict)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human_report(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
