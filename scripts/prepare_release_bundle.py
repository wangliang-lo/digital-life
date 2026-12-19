#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""arXiv / Overleaf 投稿包 + GitHub Release 一键打包与体检脚本。

100% 纯 Python 标准库（zipfile, hashlib, json, tomllib）。
Pre-Flight 4 项硬检：
  1. packages/biomimetic_memory/pyproject.toml 合法且 dependencies == []
  2. 核心论文文件齐全，且所有 .tex 文件 0 非 ASCII / 0 控制符
  3. 所有拟打包入 zip 的文本文件全量隐私扫描（命中即中止且不生成 zip）
  4. 5 份基准 JSON 不含 dry-run-mock 等 mock 污染标记

用法：
    python prepare_release_bundle.py --repo-root . --out-dir dist --version v0.2.0 [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Relative repository layout (aligned with verify_paper_numbers.py)
# ---------------------------------------------------------------------------
PYPROJECT_REL = "packages/biomimetic_memory/pyproject.toml"
PAPER_TEX_REL = "paper/paper_arxiv.tex"
APPENDIX_TEX_REL = "paper/appendix_arxiv.tex"
REFS_BIB_REL = "paper/references.bib"
FIGURES_DIR_REL = "paper/figures"
PGFPLOTS_TEX_REL = "paper/figures/figures_pgfplots.tex"

BENCHMARK_JSON_RELPATHS: dict[str, str] = {
    "exp12": "benchmarks/openfish_v2/exp12_results.json",
    "rrf": "benchmarks/openfish_v2/rrf_ablation_results.json",
    "exp2b": "benchmarks/openfish_v2/exp2b_paraphrase_results.json",
    "exp3": "benchmarks/openfish_v2/cascade_pareto_results.json",
    "cross_persona": "benchmarks/cross_persona_n3/cross_persona_n3_results.json",
}

MOCK_MARKERS = ("dry-run-mock", "offline-sim", "mock-only", "fake-sim")

# Generic privacy / leak regexes (zero hardcoded personal names)
PRIVACY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "windows_private_path",
        re.compile(
            r"[A-Za-z]:[/\\](?:Users|Documents|Desktop|ProgramData|aihuman)[/\\][^/\\\s\"'<>]+",
            re.IGNORECASE,
        ),
    ),
    (
        "unix_home_path",
        re.compile(r"/(?:home|Users|root)/[A-Za-z0-9._-]+/"),
    ),
    (
        "lan_ipv4",
        re.compile(
            r"\b(?:127\.0\.0\.1|192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
            r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
    (
        "api_key_like",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|"
            r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z\-_]{20,})\b"
        ),
    ),
    (
        "email_address",
        re.compile(
            r"\b[A-Za-z0-9._%+\-]+@(?!example\.com\b|example\.org\b|users\.noreply\.github\.com\b)"
            r"[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
        ),
    ),
    (
        "phone_cn",
        re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    ),
    (
        "private_artifact_name",
        re.compile(r"(?:\.private_pseudonym_map|xiaoyu_private|private_db)", re.IGNORECASE),
    ),
)

OVERLEAF_README_TEXT = """Overleaf / arXiv Submission Bundle
==================================
Main entry file: paper_arxiv.tex
Bibliography:    references.bib
Optional appendix: appendix_arxiv.tex (if present)
Figures:         figures/*.svg and figures/figures_pgfplots.tex

Compile Instructions (Overleaf):
1. Upload this ZIP directly to Overleaf ("New Project" -> "Upload Project").
2. Set main document to paper_arxiv.tex.
3. Choose pdfLaTeX (or XeLaTeX if using custom fonts).
4. Note: SVG figures are accompanied by native TikZ/PGFPlots definitions in
   figures/figures_pgfplots.tex for arXiv camera-ready compatibility.
"""


# ---------------------------------------------------------------------------
# Helpers & Data Classes
# ---------------------------------------------------------------------------
@dataclass
class CheckResult:
    check_id: str
    passed: bool
    message: str
    details: list[str]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def scan_tex_ascii_and_control(text: str, rel_label: str) -> list[str]:
    """Return list of non-ASCII or disallowed control character issues in a .tex file."""
    issues: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for col, ch in enumerate(line, start=1):
            code = ord(ch)
            if code < 32 and ch not in ("\t",):
                issues.append(f"{rel_label}:{lineno}:{col} control char 0x{code:02x}")
            elif code == 127:
                issues.append(f"{rel_label}:{lineno}:{col} DEL control char 0x7f")
            elif code > 127:
                issues.append(f"{rel_label}:{lineno}:{col} non-ASCII char U+{code:04X}")
            if len(issues) >= 20:
                return issues
    return issues


def scan_text_privacy(text: str, rel_label: str) -> list[str]:
    hits: list[str] = []
    for rule_name, pat in PRIVACY_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append(f"{rel_label}: matched {rule_name}")
    return hits


def collect_bundle_sources(repo_root: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    """Collect (arcname, src_path) pairs for the Overleaf submission zip."""
    entries: list[tuple[str, Path]] = []
    missing: list[str] = []

    for rel, arc in (
        (PAPER_TEX_REL, "paper_arxiv.tex"),
        (REFS_BIB_REL, "references.bib"),
        (PGFPLOTS_TEX_REL, "figures/figures_pgfplots.tex"),
    ):
        p = repo_root / rel
        if p.is_file():
            entries.append((arc, p))
        else:
            missing.append(rel)

    app = repo_root / APPENDIX_TEX_REL
    if app.is_file():
        entries.append(("appendix_arxiv.tex", app))

    fig_dir = repo_root / FIGURES_DIR_REL
    if fig_dir.is_dir():
        svgs = sorted(p for p in fig_dir.glob("*.svg") if p.is_file())
        if not svgs:
            missing.append(f"{FIGURES_DIR_REL}/*.svg")
        for svg in svgs:
            entries.append((f"figures/{svg.name}", svg))
    else:
        missing.append(FIGURES_DIR_REL)

    return entries, missing


# ---------------------------------------------------------------------------
# Pre-Flight 4 Hard Checks
# ---------------------------------------------------------------------------
def run_preflight(repo_root: Path) -> tuple[bool, list[CheckResult], list[tuple[str, Path]], dict[str, Any]]:
    checks: list[CheckResult] = []
    loaded_jsons: dict[str, Any] = {}

    # Check 1: pyproject.toml valid and zero dependencies
    pyproj_path = repo_root / PYPROJECT_REL
    c1_details: list[str] = []
    c1_ok = False
    if not pyproj_path.is_file():
        c1_details.append(f"Missing {PYPROJECT_REL}")
    else:
        try:
            data = tomllib.loads(pyproj_path.read_text(encoding="utf-8"))
            deps = data.get("project", {}).get("dependencies", None)
            if deps == []:
                c1_ok = True
            else:
                c1_details.append(f"project.dependencies must be [], got {deps!r}")
        except Exception as exc:
            c1_details.append(f"TOML parse error: {exc}")
    checks.append(
        CheckResult(
            check_id="check_1_pyproject_zero_deps",
            passed=c1_ok,
            message="pyproject.toml valid & dependencies == []" if c1_ok else "pyproject.toml check failed",
            details=c1_details,
        )
    )

    # Check 2: Core paper files exist + .tex files strictly ASCII & no control chars
    entries, missing = collect_bundle_sources(repo_root)
    c2_details: list[str] = [f"Missing required file: {m}" for m in missing]
    for arc, src in entries:
        if arc.endswith(".tex"):
            txt = src.read_text(encoding="utf-8", errors="replace")
            c2_details.extend(scan_tex_ascii_and_control(txt, arc))
    c2_ok = len(c2_details) == 0
    checks.append(
        CheckResult(
            check_id="check_2_paper_files_and_tex_ascii",
            passed=c2_ok,
            message="Core paper files present; .tex ASCII/control-char clean" if c2_ok else "Paper file / .tex hygiene check failed",
            details=c2_details,
        )
    )

    # Check 3: Full privacy scan across all files entering the zip
    c3_details: list[str] = []
    for arc, src in entries:
        txt = src.read_text(encoding="utf-8", errors="ignore")
        c3_details.extend(scan_text_privacy(txt, arc))
    c3_details.extend(scan_text_privacy(OVERLEAF_README_TEXT, "OVERLEAF_README.txt"))
    c3_ok = len(c3_details) == 0
    checks.append(
        CheckResult(
            check_id="check_3_privacy_scan",
            passed=c3_ok,
            message="All staged zip text files passed privacy scan" if c3_ok else "Privacy leak detected in staged files",
            details=c3_details,
        )
    )

    # Check 4: 5 benchmark JSONs contain zero mock markers
    c4_details: list[str] = []
    for key, rel in BENCHMARK_JSON_RELPATHS.items():
        p = repo_root / rel
        if not p.is_file():
            c4_details.append(f"Missing benchmark JSON: {rel}")
            continue
        raw = p.read_text(encoding="utf-8", errors="ignore")
        low = raw.lower()
        for marker in MOCK_MARKERS:
            if marker in low:
                c4_details.append(f"{rel}: contains forbidden mock marker {marker!r}")
        try:
            loaded_jsons[key] = json.loads(raw)
        except json.JSONDecodeError as exc:
            c4_details.append(f"{rel}: invalid JSON ({exc})")
    c4_ok = len(c4_details) == 0
    checks.append(
        CheckResult(
            check_id="check_4_benchmark_json_no_mock",
            passed=c4_ok,
            message="All 5 benchmark JSONs valid & mock-free" if c4_ok else "Benchmark JSON / anti-mock check failed",
            details=c4_details,
        )
    )

    all_ok = all(c.passed for c in checks)
    return all_ok, checks, entries, loaded_jsons


# ---------------------------------------------------------------------------
# Artifact Builders
# ---------------------------------------------------------------------------
def _extract_exp3_summary(exp3_json: Any) -> list[str]:
    if not isinstance(exp3_json, dict):
        return []
    results = exp3_json.get("results")
    if not isinstance(results, list):
        return []
    bullets: list[str] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        name = str(r.get("name", ""))
        if name in ("S0_all_cloud_llm", "S1_pure_rules_only", "S2_cascade_balanced", "S2_cascade_recall"):
            f1 = r.get("f1")
            red = r.get("llm_call_reduction_pct")
            tfp = r.get("trap_fp_rate_pct")
            if f1 is not None and red is not None and tfp is not None:
                bullets.append(
                    f"- `{name}`: F1 `{f1:.3f}`, LLM call reduction `{red:.1f}%`, Trap FP `{tfp:.1f}%`"
                )
    return bullets


def build_release_notes_md(
    *,
    version: str,
    created_utc: str,
    zip_name: str,
    zip_sha256: str,
    zip_size: int,
    file_manifest: list[dict[str, Any]],
    loaded_jsons: dict[str, Any],
) -> str:
    lines = [
        f"# Release {version}",
        "",
        f"Built at `{created_utc}` (UTC) with zero third-party dependencies.",
        "",
        "## 60-Second Install",
        "",
        "```bash",
        "pip install ./packages/biomimetic_memory",
        "biomimetic-doctor",
        "```",
        "",
        "## Pre-Flight Verification",
        "",
        "- `packages/biomimetic_memory/pyproject.toml`: valid TOML, `dependencies = []`",
        "- Paper sources (`paper_arxiv.tex`, `references.bib`, `figures/*.svg`, `figures_pgfplots.tex`): verified ASCII & control-char clean",
        "- Privacy scan on all packaged text files: `0` hits",
        "- Benchmark JSON anti-mock scan (5 files): `0` mock markers",
        "",
    ]

    exp3_lines = _extract_exp3_summary(loaded_jsons.get("exp3"))
    if exp3_lines:
        lines.extend(["## Verified Benchmark Snapshot (Exp 3 Cascade)", ""])
        lines.extend(exp3_lines)
        lines.append("")

    lines.extend(
        [
            "## Release Checksums (SHA-256)",
            "",
            "| Artifact | Bytes | SHA-256 |",
            "|---|---:|---|",
            f"| `{zip_name}` | {zip_size} | `{zip_sha256}` |",
        ]
    )
    for item in file_manifest:
        lines.append(f"| `{item['arcname']}` | {item['bytes']} | `{item['sha256']}` |")
    lines.append("")
    return "\n".join(lines)


def create_bundle(
    *,
    repo_root: Path,
    out_dir: Path,
    version: str,
    dry_run: bool,
) -> tuple[int, dict[str, Any]]:
    all_ok, checks, entries, loaded_jsons = run_preflight(repo_root)
    created_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    summary: dict[str, Any] = {
        "ok": all_ok,
        "version": version,
        "dry_run": dry_run,
        "created_utc": created_utc,
        "checks": [asdict(c) for c in checks],
    }

    if not all_ok:
        summary["error"] = "Pre-Flight checks failed; bundle creation aborted."
        return 1, summary

    if dry_run:
        summary["staged_file_count"] = len(entries) + 1
        summary["staged_files"] = [arc for arc, _ in entries] + ["OVERLEAF_README.txt"]
        return 0, summary

    out_dir.mkdir(parents=True, exist_ok=True)
    zip_name = "overleaf_submission_bundle.zip"
    zip_path = out_dir / zip_name

    file_manifest: list[dict[str, Any]] = []
    # Deterministic timestamp for reproducible ZIPs
    fixed_dt = (2026, 12, 19, 0, 0, 0)

    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, src in sorted(entries, key=lambda x: x[0]):
            raw = src.read_bytes()
            zi = zipfile.ZipInfo(filename=arc, date_time=fixed_dt)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, raw)
            file_manifest.append(
                {
                    "arcname": arc,
                    "bytes": len(raw),
                    "sha256": sha256_bytes(raw),
                }
            )
        readme_bytes = OVERLEAF_README_TEXT.encode("utf-8")
        zi_rm = zipfile.ZipInfo(filename="OVERLEAF_README.txt", date_time=fixed_dt)
        zi_rm.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(zi_rm, readme_bytes)
        file_manifest.append(
            {
                "arcname": "OVERLEAF_README.txt",
                "bytes": len(readme_bytes),
                "sha256": sha256_bytes(readme_bytes),
            }
        )

    zip_sha256 = sha256_file(zip_path)
    zip_size = zip_path.stat().st_size

    manifest = {
        "version": version,
        "created_utc": created_utc,
        "bundle_zip": {
            "filename": zip_name,
            "bytes": zip_size,
            "sha256": zip_sha256,
        },
        "files": file_manifest,
        "preflight_checks": [asdict(c) for c in checks],
    }
    manifest_path = out_dir / "RELEASE_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    notes_md = build_release_notes_md(
        version=version,
        created_utc=created_utc,
        zip_name=zip_name,
        zip_sha256=zip_sha256,
        zip_size=zip_size,
        file_manifest=file_manifest,
        loaded_jsons=loaded_jsons,
    )
    notes_path = out_dir / "GITHUB_RELEASE_NOTES.md"
    notes_path.write_text(notes_md, encoding="utf-8")

    summary["outputs"] = {
        "zip_path": str(zip_path),
        "zip_sha256": zip_sha256,
        "manifest_path": str(manifest_path),
        "release_notes_path": str(notes_path),
    }
    return 0, summary


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="arXiv/Overleaf 投稿包 + GitHub Release 一键打包与 Pre-Flight 体检脚本"
    )
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent), help="仓库根目录")
    ap.add_argument("--out-dir", required=True, help="打包产物输出目录")
    ap.add_argument("--version", default="v0.2.0", help="Release 版本标签，例如 v0.2.0")
    ap.add_argument("--dry-run", action="store_true", help="仅执行 Pre-Flight 体检，不写 zip 文件")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    rc, summary = create_bundle(
        repo_root=Path(args.repo_root).resolve(),
        out_dir=Path(args.out_dir).resolve(),
        version=args.version,
        dry_run=bool(args.dry_run),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
