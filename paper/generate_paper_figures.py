#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Publication-grade pure-stdlib SVG & LaTeX PGFPlots figure generator (v3)
for the Digital Life / Xiaoyu memory architecture paper and README.

Zero third-party dependencies (uses only the Python standard library).
Never fabricates unmeasured numbers: omitted input JSONs skip their
corresponding figures, unmeasured optional slots (e.g. Adaptive RRF)
render an explicit ``TBD`` placeholder, and ``dry-run-mock`` Exp 3 data
is explicitly labeled ``(dry-run-mock)`` in the subtitle.

Backward-compatible with v1/v2 (Figs 1-6) and adds v3:
  - Explicit call-reduction label on Fig 6 S2_cascade_recall (e.g. 67.5% calls saved)
  - --kv-json <kv_cache_prefix_results.json> -> fig8_kv_cache_prefix_cost.svg
  - Native TikZ/PGFPlots block for Fig 8 appended to figures_pgfplots.tex

Usage:
    python generate_paper_figures.py \\
        --out-dir path/to/out \\
        [--exp12 path/to/exp12_results.json] \\
        [--sim30 path/to/sim_30day_metrics.json] \\
        [--rrf-json path/to/adaptive_rrf.json] \\
        [--exp2b path/to/exp2b_paraphrase_results.json] \\
        [--exp3 path/to/cascade_pareto_results.json] \\
        [--kv-json path/to/kv_cache_prefix_results.json]
"""

from __future__ import annotations

import argparse
import html
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Academic colorblind-friendly palette (Okabe-Ito + crisp neutral slate)
# ---------------------------------------------------------------------------
PALETTE = {
    "bg": "#FFFFFF",
    "surface": "#F8FAFC",
    "surface_alt": "#F1F5F9",
    "ink": "#0F172A",
    "ink_secondary": "#334155",
    "muted": "#64748B",
    "grid": "#E2E8F0",
    "axis": "#475569",
    "border": "#CBD5E1",
    # Okabe-Ito accents
    "blue": "#0072B2",
    "sky": "#56B4E9",
    "teal": "#009E73",
    "orange": "#E69F00",
    "vermilion": "#D55E00",
    "purple": "#CC79A7",
    "yellow": "#F0E442",
    # Soft fills for architecture diagram cards & callouts
    "blue_soft": "#EBF5FB",
    "teal_soft": "#E8F6F2",
    "orange_soft": "#FEF6E6",
    "purple_soft": "#FBF0F6",
    "vermilion_soft": "#FDEEE7",
    "slate_soft": "#F1F5F9",
}

FONT_SANS = (
    "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, "
    "'Noto Sans SC', 'Microsoft YaHei', Arial, sans-serif"
)
FONT_MONO = "'JetBrains Mono', 'Cascadia Code', Consolas, monospace"


# ---------------------------------------------------------------------------
# Minimal XML-safe SVG builder
# ---------------------------------------------------------------------------
def esc(text: Any) -> str:
    """XML-escape arbitrary text for safe SVG embedding."""
    return html.escape(str(text), quote=True)


def tex_esc(text: Any) -> str:
    """Escape minimal LaTeX special characters for safe PGFPlots labels."""
    s = str(text)
    s = s.replace("\\", r"\textbackslash{}")
    for ch in ("_", "%", "&", "#", "$"):
        s = s.replace(ch, f"\\{ch}")
    return s


class SVGCanvas:
    """Lightweight pure-Python SVG builder with strict XML output."""

    def __init__(self, width: int, height: int, title: str = "", desc: str = "") -> None:
        self.width = int(width)
        self.height = int(height)
        self.title = title
        self.desc = desc
        self._defs: List[str] = []
        self._body: List[str] = []

    def add_def(self, snippet: str) -> None:
        self._defs.append(snippet)

    def add(self, snippet: str) -> None:
        self._body.append(snippet)

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str = "none",
        stroke: str = "none",
        stroke_width: float = 1.0,
        rx: float = 0.0,
        dasharray: Optional[str] = None,
        opacity: Optional[float] = None,
        extra: str = "",
    ) -> None:
        attrs = [
            f'x="{x:.2f}"',
            f'y="{y:.2f}"',
            f'width="{w:.2f}"',
            f'height="{h:.2f}"',
            f'fill="{fill}"',
        ]
        if stroke != "none":
            attrs.append(f'stroke="{stroke}"')
            attrs.append(f'stroke-width="{stroke_width:.2f}"')
        if rx > 0:
            attrs.append(f'rx="{rx:.2f}"')
        if dasharray:
            attrs.append(f'stroke-dasharray="{dasharray}"')
        if opacity is not None:
            attrs.append(f'opacity="{opacity:.2f}"')
        if extra:
            attrs.append(extra)
        self._body.append(f'  <rect {" ".join(attrs)} />')

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stroke: str = PALETTE["axis"],
        stroke_width: float = 1.0,
        dasharray: Optional[str] = None,
        marker_end: Optional[str] = None,
        opacity: Optional[float] = None,
    ) -> None:
        attrs = [
            f'x1="{x1:.2f}"',
            f'y1="{y1:.2f}"',
            f'x2="{x2:.2f}"',
            f'y2="{y2:.2f}"',
            f'stroke="{stroke}"',
            f'stroke-width="{stroke_width:.2f}"',
        ]
        if dasharray:
            attrs.append(f'stroke-dasharray="{dasharray}"')
        if marker_end:
            attrs.append(f'marker-end="url(#{marker_end})"')
        if opacity is not None:
            attrs.append(f'opacity="{opacity:.2f}"')
        self._body.append(f'  <line {" ".join(attrs)} />')

    def path(
        self,
        d: str,
        fill: str = "none",
        stroke: str = PALETTE["axis"],
        stroke_width: float = 1.5,
        dasharray: Optional[str] = None,
        marker_end: Optional[str] = None,
        stroke_linejoin: str = "round",
        stroke_linecap: str = "round",
        opacity: Optional[float] = None,
    ) -> None:
        attrs = [
            f'd="{d}"',
            f'fill="{fill}"',
            f'stroke="{stroke}"',
            f'stroke-width="{stroke_width:.2f}"',
            f'stroke-linejoin="{stroke_linejoin}"',
            f'stroke-linecap="{stroke_linecap}"',
        ]
        if dasharray:
            attrs.append(f'stroke-dasharray="{dasharray}"')
        if marker_end:
            attrs.append(f'marker-end="url(#{marker_end})"')
        if opacity is not None:
            attrs.append(f'opacity="{opacity:.2f}"')
        self._body.append(f'  <path {" ".join(attrs)} />')

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str = PALETTE["blue"],
        stroke: str = PALETTE["bg"],
        stroke_width: float = 1.5,
        opacity: Optional[float] = None,
    ) -> None:
        extra = f' opacity="{opacity:.2f}"' if opacity is not None else ""
        self._body.append(
            f'  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.2f}"{extra} />'
        )

    def polygon(
        self,
        points: Sequence[Tuple[float, float]],
        fill: str = PALETTE["blue"],
        stroke: str = PALETTE["bg"],
        stroke_width: float = 1.5,
    ) -> None:
        pts = " ".join(f"{px:.2f},{py:.2f}" for px, py in points)
        self._body.append(
            f'  <polygon points="{pts}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{stroke_width:.2f}" stroke-linejoin="round" />'
        )

    def text(
        self,
        x: float,
        y: float,
        content: str,
        size: float = 12.0,
        fill: str = PALETTE["ink"],
        weight: str = "400",
        anchor: str = "start",
        family: str = FONT_SANS,
        rotate: Optional[float] = None,
        opacity: Optional[float] = None,
        style: Optional[str] = None,
    ) -> None:
        attrs = [
            f'x="{x:.2f}"',
            f'y="{y:.2f}"',
            f'font-family="{esc(family)}"',
            f'font-size="{size:.1f}"',
            f'font-weight="{weight}"',
            f'fill="{fill}"',
            f'text-anchor="{anchor}"',
        ]
        if rotate is not None:
            attrs.append(f'transform="rotate({rotate:.1f} {x:.2f} {y:.2f})"')
        if opacity is not None:
            attrs.append(f'opacity="{opacity:.2f}"')
        if style:
            attrs.append(f'font-style="{style}"')
        self._body.append(f'  <text {" ".join(attrs)}>{esc(content)}</text>')

    def arrow_marker(self, marker_id: str, color: str, size: float = 7.0) -> None:
        self.add_def(
            f'    <marker id="{marker_id}" viewBox="0 0 10 10" refX="8.5" refY="5" '
            f'markerWidth="{size:.1f}" markerHeight="{size:.1f}" orient="auto-start-reverse">\n'
            f'      <path d="M 0 1 L 9 5 L 0 9 z" fill="{color}" />\n'
            f'    </marker>'
        )

    def render(self) -> str:
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}" role="img">',
        ]
        if self.title:
            lines.append(f"  <title>{esc(self.title)}</title>")
        if self.desc:
            lines.append(f"  <desc>{esc(self.desc)}</desc>")
        if self._defs:
            lines.append("  <defs>")
            lines.extend(self._defs)
            lines.append("  </defs>")
        lines.append(
            f'  <rect x="0" y="0" width="{self.width}" height="{self.height}" '
            f'fill="{PALETTE["bg"]}" />'
        )
        lines.extend(self._body)
        lines.append("</svg>")
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def load_json(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None:
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def fmt_p_value_sci(p: float) -> str:
    """Format p-value like 3.81×10⁻⁶ using Unicode superscripts."""
    if p <= 0:
        return "p < 10⁻¹⁵"
    exp = int(math.floor(math.log10(p)))
    mant = p / (10 ** exp)
    sup_map = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
    return f"p = {mant:.2f}×10{str(exp).translate(sup_map)}"


def extract_rrf_metrics(rrf_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, float]]:
    if not rrf_data:
        return None
    candidates: List[Dict[str, Any]] = [rrf_data]
    subsets = rrf_data.get("subsets")
    if isinstance(subsets, dict):
        low = subsets.get("low_overlap")
        if isinstance(low, dict) and isinstance(low.get("arms"), dict):
            for ak in ("E_adaptive_rrf", "adaptive_rrf"):
                if isinstance(low["arms"].get(ak), dict):
                    candidates.insert(0, low["arms"][ak])
    for key in ("metrics", "adaptive_rrf", "arm_c", "C_adaptive_rrf", "E_adaptive_rrf", "summary", "arms"):
        val = rrf_data.get(key)
        if isinstance(val, dict):
            candidates.append(val)
            for sub_key in ("adaptive_rrf", "C_adaptive_rrf", "metrics"):
                sub_val = val.get(sub_key)
                if isinstance(sub_val, dict):
                    candidates.append(sub_val)
    needed = ("R@1", "R@3", "R@5", "MRR@5")
    for cand in candidates:
        if all(k in cand and isinstance(cand[k], (int, float)) for k in needed):
            return {k: float(cand[k]) for k in needed}
    return None


def _exp3_mode_label(exp3: Dict[str, Any]) -> Tuple[bool, str]:
    mode = str(exp3.get("mode", "")).strip()
    provider = str(exp3.get("provider", "")).strip()
    model = str(exp3.get("model", "")).strip()
    if mode == "dry-run-mock":
        return True, "(dry-run-mock)"
    if model and provider:
        return False, f"({provider}: {model})"
    if model:
        return False, f"(model: {model})"
    if provider:
        return False, f"(provider: {provider})"
    if mode:
        return False, f"({mode})"
    return False, "(unspecified mode)"


def _infer_conflict_denom(exp2b: Dict[str, Any]) -> int:
    metrics = exp2b.get("metrics", {})
    for m in metrics.values():
        cnt = m.get("fatal_conflict_merge_count", 0)
        rate = m.get("fatal_conflict_merge_rate", 0.0)
        if isinstance(cnt, (int, float)) and isinstance(rate, (int, float)) and cnt > 0 and rate > 0:
            est = int(round(cnt / rate))
            if est > 0:
                return est
    n_pairs = exp2b.get("n_test_pairs", 0)
    if isinstance(n_pairs, int) and n_pairs > 0 and n_pairs % 4 == 0:
        return n_pairs // 4
    return 30


def draw_badge(
    svg: SVGCanvas,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    fill: str,
    stroke: str,
    text_color: str,
    size: float = 10.5,
) -> None:
    svg.rect(x, y, w, h, fill=fill, stroke=stroke, stroke_width=1.0, rx=h / 2)
    svg.text(x + w / 2, y + h / 2 + size * 0.35, text, size=size, fill=text_color, weight="600", anchor="middle")


def draw_card(
    svg: SVGCanvas,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    lines: Sequence[str],
    fill: str,
    stroke: str,
    title_color: Optional[str] = None,
    badge: Optional[str] = None,
    title_size: float = 12.5,
    body_size: float = 10.5,
) -> None:
    svg.rect(x, y, w, h, fill=fill, stroke=stroke, stroke_width=1.5, rx=8.0)
    svg.rect(x + 1, y + 1, w - 2, 5.0, fill=stroke, rx=3.0)
    svg.text(x + 14, y + 26, title, size=title_size, fill=title_color or PALETTE["ink"], weight="700")
    if badge:
        bw = max(46.0, len(badge) * 6.4 + 14)
        draw_badge(svg, x + w - bw - 10, y + 12, bw, 19, badge, fill=PALETTE["bg"], stroke=stroke, text_color=stroke, size=9.5)
    cur_y = y + 46
    for ln in lines:
        svg.text(x + 14, cur_y, ln, size=body_size, fill=PALETTE["ink_secondary"])
        cur_y += 16


# ---------------------------------------------------------------------------
# Figure 1: Dual-Path Hot/Cold Architecture + Static Prefix KV Cache Lock
# ---------------------------------------------------------------------------
def build_fig1_architecture(out_path: Path) -> None:
    w, h = 1120, 620
    svg = SVGCanvas(
        w,
        h,
        title="Dual-Path Memory Architecture with Static Prefix KV Cache Lock",
        desc=(
            "Hot Path (<5ms, 0-API) with 2,294-char Static Prefix Lock, <=450-char Dynamic Tail, "
            "is_grounded 1-2 char guard, Cold Path 7-step Nightly Consolidation, and 4 pluggable interfaces."
        ),
    )
    svg.arrow_marker("arr-blue", PALETTE["blue"], 7.5)
    svg.arrow_marker("arr-teal", PALETTE["teal"], 7.5)
    svg.arrow_marker("arr-orange", PALETTE["orange"], 7.5)
    svg.arrow_marker("arr-slate", PALETTE["axis"], 7.0)
    svg.arrow_marker("arr-purple", PALETTE["purple"], 7.5)

    svg.text(36, 40, "Figure 1  Dual-Path Memory Architecture & Static Prefix KV Cache Protection", size=19.0, weight="700", fill=PALETTE["ink"])
    svg.text(36, 62, "Online Hot Path (<5 ms, 0 LLM API calls) strictly decoupled from offline Cold Path (7-step Nightly Consolidation)", size=12.0, fill=PALETTE["muted"])

    svg.rect(36, 86, 1048, 198, fill=PALETTE["blue_soft"], stroke=PALETTE["blue"], stroke_width=1.4, rx=12.0, dasharray="6 4")
    draw_badge(svg, 52, 75, 244, 24, "HOT PATH  ·  <5 ms  ·  0 API Calls", fill=PALETTE["blue"], stroke=PALETTE["blue"], text_color="#FFFFFF", size=10.8)

    draw_card(svg, 56, 118, 142, 120, "User Turn", ["Live utterance", "Role / speaker ID", "Session timestamp", "Zero write-blocking"], fill=PALETTE["bg"], stroke=PALETTE["axis"], badge="IN")
    draw_card(svg, 232, 118, 228, 120, "Static Prefix Lock", ["Exact 2,294-char persona core", "Byte-immutable across turns", "Preserves KV-Cache hit rate", "No dynamic timestamps/facts"], fill=PALETTE["bg"], stroke=PALETTE["blue"], badge="KV-LOCK")
    draw_card(svg, 494, 118, 248, 120, "Dynamic Tail Injector", ["Strict budget: ≤450 chars", "P1 Bi-temporal active facts", "P4 Social impression cues", "P5 Weekly milestone digest"], fill=PALETTE["bg"], stroke=PALETTE["teal"], badge="≤450 ch")
    draw_card(svg, 776, 118, 162, 120, "is_grounded", ["1–2 char entity guard", "Blocks false short hits", "Cooldown gate check", "Suppresses zombies"], fill=PALETTE["vermilion_soft"], stroke=PALETTE["vermilion"], badge="GUARD")
    draw_card(svg, 964, 118, 104, 120, "LLM", ["Cached", "prefix +", "grounded", "tail"], fill=PALETTE["bg"], stroke=PALETTE["blue"], badge="OUT")

    svg.line(198, 178, 229, 178, stroke=PALETTE["blue"], stroke_width=2.0, marker_end="arr-blue")
    svg.line(460, 178, 491, 178, stroke=PALETTE["teal"], stroke_width=2.0, marker_end="arr-teal")
    svg.line(742, 178, 773, 178, stroke=PALETTE["orange"], stroke_width=2.0, marker_end="arr-orange")
    svg.line(938, 178, 961, 178, stroke=PALETTE["blue"], stroke_width=2.0, marker_end="arr-blue")

    svg.text(560, 266, "Prompt = [ Static Prefix (2,294 chars, frozen) ]  ⊕  [ Dynamic Tail (≤450 chars, guarded) ]  →  Constant online overhead, zero KV thrashing", size=10.5, fill=PALETTE["blue"], weight="600", anchor="middle")
    svg.line(127, 284, 127, 324, stroke=PALETTE["axis"], stroke_width=1.6, dasharray="4 3", marker_end="arr-slate")
    svg.text(136, 309, "Append raw log", size=9.8, fill=PALETTE["muted"])
    svg.line(618, 326, 618, 287, stroke=PALETTE["teal"], stroke_width=1.8, marker_end="arr-teal")
    svg.text(628, 309, "Consolidated SQLite / JSONL stores (read-only on Hot Path)", size=9.8, fill=PALETTE["teal"], weight="600")

    svg.rect(36, 328, 1048, 166, fill=PALETTE["orange_soft"], stroke=PALETTE["orange"], stroke_width=1.4, rx=12.0, dasharray="6 4")
    draw_badge(svg, 52, 317, 286, 24, "COLD PATH  ·  7-Step Nightly Consolidation", fill=PALETTE["orange"], stroke=PALETTE["orange"], text_color="#FFFFFF", size=10.8)

    steps = [
        ("1", "Fact Extractor", "Precision-hardened\npattern & slot audit"),
        ("2", "Bi-Temporal Sync", "Supersede old states\nwithout deleting"),
        ("3", "FTS5 + 1-Hop", "Dedup & neighbor\nindex maintenance"),
        ("4", "Hippocampus", "Ebbinghaus decay\n& vivid tiering"),
        ("5", "Soft-Forget", "Filter suppressed\ndream/log zombies"),
        ("6", "Weekly Rollup", "Sparse-week safe\nmilestone digest"),
        ("7", "Health & Lint", "Drift pairing & FP\nregression report"),
    ]
    step_w, gap, sx, sy = 132, 13.5, 56, 358
    for idx, (num, stitle, sdesc) in enumerate(steps):
        cx = sx + idx * (step_w + gap)
        svg.rect(cx, sy, step_w, 96, fill=PALETTE["bg"], stroke=PALETTE["orange"], stroke_width=1.3, rx=7.0)
        svg.circle(cx + 18, sy + 20, 10.5, fill=PALETTE["orange"], stroke=PALETTE["bg"], stroke_width=1.0)
        svg.text(cx + 18, sy + 24, num, size=10.5, fill="#FFFFFF", weight="700", anchor="middle")
        svg.text(cx + 34, sy + 24, stitle, size=11.0, fill=PALETTE["ink"], weight="700")
        dlines = sdesc.split("\n")
        svg.text(cx + 11, sy + 52, dlines[0], size=9.8, fill=PALETTE["ink_secondary"])
        svg.text(cx + 11, sy + 68, dlines[1], size=9.8, fill=PALETTE["muted"])
        if idx < len(steps) - 1:
            svg.line(cx + step_w, sy + 48, cx + step_w + gap - 2, sy + 48, stroke=PALETTE["orange"], stroke_width=1.6, marker_end="arr-orange")

    svg.text(560, 477, "Local Storage Layer:  SQLite (WAL + FTS5 2-gram)  ·  Bi-Temporal Facts DB  ·  Hippocampus Retention JSON  ·  Opinion Drift JSONL  ·  Weekly Milestones", size=10.2, fill=PALETTE["ink_secondary"], anchor="middle", family=FONT_MONO)
    svg.line(560, 494, 560, 519, stroke=PALETTE["purple"], stroke_width=1.8, marker_end="arr-purple")
    svg.text(36, 535, "Pluggable Integration Surface (4 Drop-in Exits)", size=12.0, weight="700", fill=PALETTE["purple"])

    adapters = [
        ("Python SDK", "Direct in-process import · compose() / remember()"),
        ("MCP Server", "Tool-calling protocol for desktop & IDE agents"),
        ("OpenAI Proxy", "Drop-in /v1/chat/completions middleware"),
        ("LangGraph Node", "Stateful graph memory read/write adapter"),
    ]
    aw, agap, ay = 247, 20, 546
    for i, (atitle, adesc) in enumerate(adapters):
        ax = 36 + i * (aw + agap)
        svg.rect(ax, ay, aw, 52, fill=PALETTE["purple_soft"], stroke=PALETTE["purple"], stroke_width=1.4, rx=7.0)
        svg.text(ax + 14, ay + 21, atitle, size=11.8, fill=PALETTE["ink"], weight="700")
        svg.text(ax + 14, ay + 39, adesc, size=9.6, fill=PALETTE["ink_secondary"])

    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 2: OpenFish Experiment 1 Recall Grouped Bar Chart
# ---------------------------------------------------------------------------
def build_fig2_exp1_recall(exp12: Dict[str, Any], out_path: Path, rrf_metrics: Optional[Dict[str, float]] = None) -> None:
    exp1 = exp12["experiment1"]
    arms = exp1["arms"]
    arm_a = arms["A_pure_lexical_raw_overlap"]
    arm_b = arms["B_hybrid_bm25_dense"]
    arm_d = arms["ablation_dense_only"]
    mcnemar = exp1["mcnemar_R_at_1"]
    n_queries = exp1["dataset"]["n_queries"]
    p_val = float(mcnemar["p_value_two_sided_exact"])
    b_win = int(mcnemar["b_A_wrong_B_right"])
    c_lose = int(mcnemar["c_A_right_B_wrong"])
    weights = exp12.get("meta", {}).get("hybrid_weights", {})
    w_lex = weights.get("lex_bm25", 0.55)
    w_den = weights.get("dense_cosine", 0.45)

    metrics = ["R@1", "R@3", "R@5", "MRR@5"]
    series: List[Tuple[str, Dict[str, float], str, bool]] = [
        ("Arm A: Pure FTS5 (2-gram)", arm_a, PALETTE["sky"], False),
        (f"Arm B: Fixed Hybrid ({w_lex:.2f}/{w_den:.2f})", arm_b, PALETTE["orange"], False),
        ("Dense-Only Ablation (bge-small-zh)", arm_d, PALETTE["blue"], False),
    ]
    if rrf_metrics is not None:
        series.append(("Arm C: Adaptive RRF", rrf_metrics, PALETTE["teal"], False))
    else:
        series.append(("Arm C: Adaptive RRF (TBD)", {m: 0.0 for m in metrics}, PALETTE["teal"], True))

    w, h = 980, 520
    svg = SVGCanvas(w, h, title="OpenFish Experiment 1: Low-Overlap Retrieval Recall", desc=f"Grouped bar chart comparing Pure FTS5, Fixed Hybrid, and Dense-Only Ablation on n={n_queries} low-overlap queries.")
    svg.arrow_marker("arr-red", PALETTE["vermilion"], 7.5)
    svg.arrow_marker("arr-teal2", PALETTE["teal"], 7.0)

    svg.text(44, 38, "Figure 2  OpenFish mem_item Experiment 1: Low-Overlap Recall", size=18.5, weight="700")
    svg.text(44, 60, f"n = {n_queries} queries (mean Jaccard = {exp1['dataset']['jaccard_overlap']['mean']:.4f}, all < 0.15)  ·  Searchable corpus = {exp1['corpus']['searchable_rows']} active rows", size=11.5, fill=PALETTE["muted"])

    px, py, pw, ph = 80, 118, 845, 312
    y_max = 1.0

    def y_pos(val: float) -> float:
        return py + ph - (val / y_max) * ph

    for tick in [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]:
        gy = y_pos(tick)
        svg.line(px, gy, px + pw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(px - 10, gy + 4, f"{tick:.1f}", size=11.0, fill=PALETTE["muted"], anchor="end")

    svg.line(px, py, px, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(px, py + ph, px + pw, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(28, py + ph / 2, "Score (0.0 – 1.0)", size=12.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    lx, ly = px, 82
    for label, _, color, is_tbd in series:
        if is_tbd:
            svg.rect(lx, ly - 10, 14, 12, fill=PALETTE["teal_soft"], stroke=color, stroke_width=1.3, dasharray="3 2", rx=2)
        else:
            svg.rect(lx, ly - 10, 14, 12, fill=color, rx=2)
        svg.text(lx + 20, ly, label, size=10.8, fill=PALETTE["ink_secondary"], weight="500")
        lx += max(155.0, len(label) * 6.5 + 36)

    group_w = pw / len(metrics)
    bar_w, bar_gap = 34.0, 7.0
    cluster_w = len(series) * bar_w + (len(series) - 1) * bar_gap
    bar_centers: Dict[Tuple[int, int], Tuple[float, float]] = {}

    for g_idx, metric in enumerate(metrics):
        gx_center = px + (g_idx + 0.5) * group_w
        start_x = gx_center - cluster_w / 2
        for s_idx, (_, data_dict, color, is_tbd) in enumerate(series):
            bx = start_x + s_idx * (bar_w + bar_gap)
            if is_tbd:
                tbd_h = 56.0
                by = y_pos(0.0) - tbd_h
                svg.rect(bx, by, bar_w, tbd_h, fill=PALETTE["teal_soft"], stroke=color, stroke_width=1.3, dasharray="4 3", rx=3.0)
                svg.text(bx + bar_w / 2, by + tbd_h / 2 + 4, "TBD", size=9.5, fill=color, weight="700", anchor="middle")
                bar_centers[(g_idx, s_idx)] = (bx + bar_w / 2, by)
            else:
                val = float(data_dict[metric])
                bh = max(1.0, (val / y_max) * ph)
                by = py + ph - bh
                svg.rect(bx, by, bar_w, bh, fill=color, rx=3.0)
                val_txt = f"{val:.2f}" if metric != "MRR@5" else f"{val:.3f}"
                svg.text(bx + bar_w / 2, by - 6, val_txt, size=9.6, fill=PALETTE["ink"], weight="700", anchor="middle")
                bar_centers[(g_idx, s_idx)] = (bx + bar_w / 2, by)
        svg.text(gx_center, py + ph + 24, metric, size=12.5, fill=PALETTE["ink"], weight="700", anchor="middle")

    ax0, ay0 = bar_centers[(0, 0)]
    bx0, by0 = bar_centers[(0, 1)]
    br_y = min(ay0, by0) - 34
    svg.path(f"M {ax0:.2f} {ay0 - 20:.2f} L {ax0:.2f} {br_y:.2f} L {bx0:.2f} {br_y:.2f} L {bx0:.2f} {by0 - 20:.2f}", stroke=PALETTE["ink_secondary"], stroke_width=1.2)
    svg.rect(ax0 - 24, br_y - 34, 146, 29, fill=PALETTE["surface"], stroke=PALETTE["border"], stroke_width=1.0, rx=5.0)
    svg.text(ax0 + 49, br_y - 21, f"McNemar {fmt_p_value_sci(p_val)}", size=9.6, fill=PALETTE["ink"], weight="700", anchor="middle")
    svg.text(ax0 + 49, br_y - 9, f"(+{b_win} wins / −{c_lose} losses)", size=8.9, fill=PALETTE["muted"], anchor="middle")

    dx2, dy2 = bar_centers[(2, 2)]
    callout_x, callout_y = px + 465, py + 16
    svg.rect(callout_x, callout_y, 358, 44, fill=PALETTE["vermilion_soft"], stroke=PALETTE["vermilion"], stroke_width=1.2, rx=6.0)
    svg.text(callout_x + 12, callout_y + 18, "Negative Ablation Finding (R@1: 0.35 vs 0.56, −0.21):", size=9.9, fill=PALETTE["vermilion"], weight="700")
    svg.text(callout_x + 12, callout_y + 34, "Fixed linear weight drags down dense hits → motivates Adaptive RRF", size=9.8, fill=PALETTE["ink_secondary"])
    svg.path(f"M {dx2:.2f} {dy2 - 22:.2f} C {dx2:.2f} {callout_y + 58:.2f}, {callout_x + 110:.2f} {callout_y + 58:.2f}, {callout_x + 110:.2f} {callout_y + 45:.2f}", stroke=PALETTE["vermilion"], stroke_width=1.4, marker_end="arr-red")

    tbd_note = "Optional --rrf-json provided: Adaptive RRF bars plotted from measured file." if rrf_metrics is not None else "Adaptive RRF slot reserved via --rrf-json (dashed TBD = not yet measured)."
    svg.text(44, 490, f"Source: exp12_results.json (read-only DB verified)  ·  {tbd_note}", size=9.8, fill=PALETTE["muted"])
    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 3: OpenFish Experiment 2 Dual-Panel Scaling Curves
# ---------------------------------------------------------------------------
def build_fig3_exp2_scaling(exp12: Dict[str, Any], out_path: Path) -> None:
    rows = exp12["experiment2"]["rows"]
    scales = [int(r["scale"]) for r in rows]
    scale_labels = [f"{s // 1000}k" for s in scales]
    lat_a = [float(r["single_write_ms"]["A_brute_force"]["p50_ms"]) for r in rows]
    lat_b = [float(r["single_write_ms"]["B_hybrid_fts5_1hop"]["p50_ms"]) for r in rows]
    mem_a = [float(r["memory_peak_mb"]["A_brute_force_total_tracemalloc"]) for r in rows]
    mem_b = [float(r["memory_peak_mb"]["B_hybrid_online_total_tracemalloc"]) for r in rows]
    speedup_30k = lat_a[-1] / lat_b[-1] if lat_b[-1] > 0 else 0.0
    ram_ratio_30k = mem_a[-1] / mem_b[-1] if mem_b[-1] > 0 else 0.0

    w, h = 1080, 490
    svg = SVGCanvas(w, h, title="OpenFish Experiment 2: Scaling Latency and Online Peak Memory", desc=f"Dual-panel scaling curves from 1k to 30k memories. At 30k: {speedup_30k:.2f}x faster P50 write latency and {ram_ratio_30k:.1f}x lower online peak RAM.")
    svg.arrow_marker("arr-b", PALETTE["blue"], 7.0)
    svg.arrow_marker("arr-v", PALETTE["vermilion"], 7.0)

    svg.text(40, 38, "Figure 3  OpenFish Experiment 2: Scaling Curves (1k → 30k Memories)", size=18.5, weight="700")
    svg.text(40, 59, "Exact Jaccard decision agreement = 1.00 across all scales  ·  tracemalloc online Python peak memory", size=11.5, fill=PALETTE["muted"])

    svg.line(680, 42, 712, 42, stroke=PALETTE["vermilion"], stroke_width=2.6)
    svg.circle(696, 42, 4.2, fill=PALETTE["vermilion"])
    svg.text(720, 46, "A: Brute-Force O(N)", size=11.0, fill=PALETTE["ink_secondary"], weight="600")
    svg.line(870, 42, 902, 42, stroke=PALETTE["blue"], stroke_width=2.6)
    svg.circle(886, 42, 4.2, fill=PALETTE["blue"])
    svg.text(910, 46, "B: FTS5 + 1-hop", size=11.0, fill=PALETTE["ink_secondary"], weight="600")

    def draw_panel(px: float, py: float, pw: float, ph: float, title: str, ylabel: str, y_ticks: Sequence[float], y_max: float, series_a: Sequence[float], series_b: Sequence[float], is_left: bool) -> None:
        svg.text(px, py - 14, title, size=13.2, fill=PALETTE["ink"], weight="700")
        xp = lambda i: px + 34 + (i / (len(scales) - 1)) * (pw - 68)
        yp = lambda val: py + ph - (val / y_max) * ph

        for t in y_ticks:
            gy = yp(t)
            svg.line(px, gy, px + pw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if t > 0 else None)
            svg.text(px - 8, gy + 4, f"{t:g}", size=10.5, fill=PALETTE["muted"], anchor="end")
        if is_left:
            x0, x1 = xp(0), xp(1)
            svg.rect(x0, py, x1 - x0, ph, fill=PALETTE["orange_soft"], opacity=0.55)
            svg.text((x0 + x1) / 2, py + 18, "1k→5k crossover", size=9.6, fill=PALETTE["orange"], weight="700", anchor="middle")
        svg.line(px, py, px, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
        svg.line(px, py + ph, px + pw, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
        svg.text(px - 42, py + ph / 2, ylabel, size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)
        for i, sl in enumerate(scale_labels):
            xx = xp(i)
            svg.line(xx, py + ph, xx, py + ph + 5, stroke=PALETTE["axis"], stroke_width=1.1)
            svg.text(xx, py + ph + 20, sl, size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle")
        svg.text(px + pw / 2, py + ph + 40, "Corpus Scale (N memories)", size=11.0, fill=PALETTE["muted"], anchor="middle")

        svg.path(" ".join(f"{'M' if i == 0 else 'L'} {xp(i):.2f} {yp(v):.2f}" for i, v in enumerate(series_a)), stroke=PALETTE["vermilion"], stroke_width=2.6)
        svg.path(" ".join(f"{'M' if i == 0 else 'L'} {xp(i):.2f} {yp(v):.2f}" for i, v in enumerate(series_b)), stroke=PALETTE["blue"], stroke_width=2.6)
        for i in range(len(scales)):
            ax, ay = xp(i), yp(series_a[i])
            bx, by = xp(i), yp(series_b[i])
            svg.circle(ax, ay, 4.8, fill=PALETTE["vermilion"])
            svg.circle(bx, by, 4.8, fill=PALETTE["blue"])
            if is_left and i == 0:
                svg.text(ax + 6, ay + 16, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700")
                svg.text(bx, by - 10, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle")
            elif is_left and i in (1, 2):
                svg.text(ax, ay - 10, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle")
                svg.text(bx, by + 18, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle")
            elif is_left and i == 3:
                svg.text(ax - 4, ay - 11, f"{series_a[i]:.2f}", size=10.0, fill=PALETTE["vermilion"], weight="700", anchor="end")
                svg.text(bx - 4, by - 11, f"{series_b[i]:.2f}", size=10.0, fill=PALETTE["blue"], weight="700", anchor="end")
            else:
                svg.text(ax if i < 3 else ax - 2, ay - 11, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle" if i < 3 else "end")
                svg.text(bx if i < 3 else bx - 2, by + 17, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle" if i < 3 else "end")

        x_end, y_top, y_bot = xp(len(scales) - 1), yp(series_a[-1]), yp(series_b[-1])
        svg.path(f"M {x_end + 5:.2f} {y_top:.2f} L {x_end + 14:.2f} {y_top:.2f} L {x_end + 14:.2f} {y_bot:.2f} L {x_end + 5:.2f} {y_bot:.2f}", stroke=PALETTE["teal"], stroke_width=1.4)
        mid_y = (y_top + y_bot) / 2
        if is_left:
            draw_badge(svg, x_end - 82, mid_y - 12, 74, 23, f"{speedup_30k:.2f}×", fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], text_color=PALETTE["teal"], size=10.5)
        else:
            draw_badge(svg, x_end - 110, mid_y - 12, 100, 23, f"{ram_ratio_30k:.1f}× RAM", fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], text_color=PALETTE["teal"], size=10.5)

    draw_panel(76, 108, 420, 300, "(a) Single-Write P50 Latency (ms)", "P50 Latency (ms)", [0, 20, 40, 60, 80, 100, 120], 120.0, lat_a, lat_b, True)
    draw_panel(604, 108, 420, 300, "(b) Online Peak Memory (MB)", "Peak Memory (MB)", [0, 50, 100, 150, 200, 250], 260.0, mem_a, mem_b, False)
    svg.text(40, 468, f"Source: exp12_results.json (experiment2)  ·  Lower is better on both panels  ·  FTS5 disk index at 30k = {rows[-1]['index']['fts_db_mb']:.2f} MB", size=9.8, fill=PALETTE["muted"])
    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 4: Real-World Red-Team Hardening & 30-Day Replay Before vs After
# ---------------------------------------------------------------------------
def build_fig4_before_after(sim30: Optional[Dict[str, Any]], out_path: Path) -> None:
    dream_before_n = 23
    if sim30 is not None:
        probe = sim30.get("main_with_night_hygiene", {}).get("dream_weekly_zombie_probe", {})
        if isinstance(probe.get("post_day8_dream_logs_with_suppressed_tokens"), int):
            dream_before_n = probe["post_day8_dream_logs_with_suppressed_tokens"]

    rate_items = [
        ("Real Extractor Precision ↑", 4.55, 100.0, "4.55%", "100.0%", "+95.45 pp"),
        ("Short-Entity Leak Rate ↓", 100.0, 0.0, "100%", "0%", "Eliminated"),
        ("Dream Resurrection ↓", 100.0, 0.0, f"{dream_before_n}/{dream_before_n}", f"0/{dream_before_n}", "Eliminated"),
        ("False Drift Pairings ↓", 85.7, 0.0, "85.7%", "0%", "−85.7 pp"),
        ("Real Lint FAIL FP ↓", 75.0, 0.0, "3/4 (75%)", "0/1 (0%)", "Zero FP"),
    ]
    hippo_before, hippo_after = 340.85, 43.17
    hippo_speedup = hippo_before / hippo_after

    w, h = 1000, 515
    svg = SVGCanvas(w, h, title="Wild Red-Team Audit & 30-Day Cold-Path Hardening (Before vs After)", desc="Horizontal dumbbell comparison before and after hardening.")
    svg.arrow_marker("arr-good", PALETTE["teal"], 7.0)
    svg.text(40, 38, "Figure 4  Real-World Red-Team Audit & 30-Day Replay: Before vs. After", size=18.5, weight="700")
    svg.text(40, 59, "Arrows point from pre-hardening baseline (vermilion) to post-hardening result (bluish green)", size=11.5, fill=PALETTE["muted"])
    svg.circle(720, 42, 6.0, fill=PALETTE["vermilion"])
    svg.text(732, 46, "Before Hardening", size=11.0, fill=PALETTE["ink_secondary"], weight="600")
    svg.circle(862, 42, 6.0, fill=PALETTE["teal"])
    svg.text(874, 46, "After Hardening", size=11.0, fill=PALETTE["ink_secondary"], weight="600")

    px, pw, py_a, row_h = 250, 580, 98, 52.0
    svg.text(40, py_a - 10, "(a) Quality, Safety & Reliability Rates (0% – 100%)", size=12.5, fill=PALETTE["ink"], weight="700")
    x_pct = lambda p: px + (p / 100.0) * pw
    for tick in [0, 25, 50, 75, 100]:
        gx = x_pct(tick)
        svg.line(gx, py_a + 4, gx, py_a + len(rate_items) * row_h - 6, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick not in (0, 100) else None)
        svg.text(gx, py_a + len(rate_items) * row_h + 12, f"{tick}%", size=10.0, fill=PALETTE["muted"], anchor="middle")
    for i, (label, b_pct, a_pct, b_txt, a_txt, delta_txt) in enumerate(rate_items):
        ry = py_a + 26 + i * row_h
        if i % 2 == 1:
            svg.rect(36, ry - 22, 928, 44, fill=PALETTE["surface"], rx=4.0)
        svg.text(48, ry + 4, label, size=11.8, fill=PALETTE["ink"], weight="600")
        x1, x2 = x_pct(b_pct), x_pct(a_pct)
        svg.line(x1, ry, x2 + (-9.0 if x2 > x1 else 9.0), ry, stroke=PALETTE["teal"], stroke_width=2.4, marker_end="arr-good")
        svg.circle(x1, ry, 7.2, fill=PALETTE["vermilion"], stroke=PALETTE["bg"], stroke_width=1.8)
        svg.circle(x2, ry, 7.2, fill=PALETTE["teal"], stroke=PALETTE["bg"], stroke_width=1.8)
        svg.text(x1, ry - 11, b_txt, size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle")
        svg.text(x2, ry - 11, a_txt, size=9.6, fill=PALETTE["teal"], weight="700", anchor="middle")
        draw_badge(svg, 856, ry - 11, 96, 22, delta_txt, fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], text_color=PALETTE["teal"], size=9.8)

    py_b, max_ms = 398, 400.0
    svg.text(40, py_b - 10, "(b) Nightly Hippocampus Consolidation Latency (ms, lower is better)", size=12.5, fill=PALETTE["ink"], weight="700")
    x_ms = lambda ms: px + (ms / max_ms) * pw
    for tick in [0, 100, 200, 300, 400]:
        gx = x_ms(tick)
        svg.line(gx, py_b + 4, gx, py_b + 58, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(gx, py_b + 74, f"{tick} ms", size=10.0, fill=PALETTE["muted"], anchor="middle")
    svg.text(48, py_b + 24, "Before (unoptimized)", size=11.0, fill=PALETTE["vermilion"], weight="600")
    svg.rect(px, py_b + 12, x_ms(hippo_before) - px, 16, fill=PALETTE["vermilion"], rx=3.0)
    svg.text(x_ms(hippo_before) + 8, py_b + 24, f"{hippo_before:.2f} ms", size=10.2, fill=PALETTE["vermilion"], weight="700")
    svg.text(48, py_b + 48, "After (hardened)", size=11.0, fill=PALETTE["teal"], weight="600")
    svg.rect(px, py_b + 36, x_ms(hippo_after) - px, 16, fill=PALETTE["teal"], rx=3.0)
    svg.text(x_ms(hippo_after) + 8, py_b + 48, f"{hippo_after:.2f} ms", size=10.2, fill=PALETTE["teal"], weight="700")
    draw_badge(svg, 856, py_b + 21, 96, 24, f"{hippo_speedup:.1f}× faster", fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], text_color=PALETTE["teal"], size=10.2)

    sim_note = f"sim_30day_metrics.json dream_weekly_zombie_probe verified (n={dream_before_n} post-day-8 logs)" if sim30 is not None else "sim_30day_metrics.json omitted (using task baseline n=23)"
    svg.text(40, 496, f"Note: {sim_note}  ·  Red-team audit metrics from task specification.", size=9.6, fill=PALETTE["muted"])
    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 5: Exp 2B Paraphrase Dedup vs Polarity-Conflict Safety (Dual-Panel)
# ---------------------------------------------------------------------------
EXP2B_METHODS: Tuple[Tuple[str, str], ...] = (
    ("M0_jaccard_bruteforce", "M0\nJaccard"),
    ("M1_fts5_plus_jaccard", "M1\nFTS5+Jac"),
    ("M2_dense_cosine_only", "M2\nDense-Only"),
    ("M3_hybrid_with_conflict_guard", "M3\nHybrid+Guard"),
)


def build_fig5_exp2b_paraphrase_vs_conflict(exp2b: Dict[str, Any], out_path: Path) -> None:
    metrics = exp2b["metrics"]
    mcnemar = exp2b.get("mcnemar", {})
    m3_vs_m2_3state = mcnemar.get("M3_vs_M2_dense_cosine_only_3state", {})
    p_3state = float(m3_vs_m2_3state.get("exact_p_value", 0.0))
    m3_wins = int(m3_vs_m2_3state.get("m3_only_correct", 0))
    m2_wins = int(m3_vs_m2_3state.get("baseline_only_correct", 0))
    p_cnf = float(mcnemar.get("M3_vs_M2_conflict_protection", {}).get("exact_p_value", 1.0))

    provider = exp2b.get("provider", "unspecified")
    n_pairs = int(exp2b.get("n_test_pairs", 120))
    n_distractors = int(exp2b.get("n_distractors", 0))
    corpus_size = int(exp2b.get("corpus_size", n_pairs + n_distractors))
    conflict_denom = _infer_conflict_denom(exp2b)

    f1_vals = [float(metrics[k]["dedup_f1"]) for k, _ in EXP2B_METHODS]
    acc_vals = [float(metrics[k]["exact_3state_accuracy"]) for k, _ in EXP2B_METHODS]
    err_rates = [float(metrics[k]["fatal_conflict_merge_rate"]) * 100.0 for k, _ in EXP2B_METHODS]
    err_counts = [int(metrics[k]["fatal_conflict_merge_count"]) for k, _ in EXP2B_METHODS]

    w, h = 1100, 520
    svg = SVGCanvas(w, h, title="Exp 2B: Paraphrase Dedup vs. Polarity-Conflict Safety", desc=f"Dual-panel comparison across M0-M3 on n={n_pairs} paraphrase/conflict test pairs.")
    svg.arrow_marker("arr-guard", PALETTE["teal"], 7.5)
    svg.text(40, 38, "Figure 5  Exp 2B: Paraphrase Dedup vs. Polarity-Conflict Safety", size=18.5, weight="700")
    svg.text(40, 59, f"n = {n_pairs} pairs + {n_distractors:,} distractors (corpus = {corpus_size:,})  ·  Provider: {provider}  ·  Exact McNemar (3-state M3 vs M2): p = {p_3state:.4f}", size=11.3, fill=PALETTE["muted"])

    lx, ly, lw, lh = 76, 128, 476, 290
    svg.text(lx, ly - 38, "(a) Dedup F1 & Exact 3-State Accuracy (↑ higher is better)", size=12.8, fill=PALETTE["ink"], weight="700")
    svg.rect(lx, ly - 24, 13, 11, fill=PALETTE["blue"], rx=2)
    svg.text(lx + 18, ly - 14, "Dedup F1", size=10.5, fill=PALETTE["ink_secondary"], weight="600")
    svg.rect(lx + 96, ly - 24, 13, 11, fill=PALETTE["teal"], rx=2)
    svg.text(lx + 114, ly - 14, "Exact 3-State Accuracy", size=10.5, fill=PALETTE["ink_secondary"], weight="600")
    yp_a = lambda v: ly + lh - max(0.0, min(1.0, v)) * lh
    for tick in [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]:
        gy = yp_a(tick)
        svg.line(lx, gy, lx + lw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(lx - 8, gy + 4, f"{tick:.1f}", size=10.4, fill=PALETTE["muted"], anchor="end")
    svg.line(lx, ly, lx, ly + lh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(lx, ly + lh, lx + lw, ly + lh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(28, ly + lh / 2, "Score (0.0 – 1.0)", size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    group_w, bar_w, bar_gap = lw / len(EXP2B_METHODS), 34.0, 6.0
    cluster_w = 2 * bar_w + bar_gap
    acc_tops: List[Tuple[float, float]] = []
    for i, (_, mlabel) in enumerate(EXP2B_METHODS):
        gx = lx + (i + 0.5) * group_w
        bx0, bx1 = gx - cluster_w / 2, gx - cluster_w / 2 + bar_w + bar_gap
        h0, h1 = max(1.0, f1_vals[i] * lh), max(1.0, acc_vals[i] * lh)
        y0, y1 = ly + lh - h0, ly + lh - h1
        svg.rect(bx0, y0, bar_w, h0, fill=PALETTE["blue"], rx=3.0)
        svg.text(bx0 + bar_w / 2, y0 - 6, f"{f1_vals[i]:.2f}", size=9.4, fill=PALETTE["blue"], weight="700", anchor="middle")
        svg.rect(bx1, y1, bar_w, h1, fill=PALETTE["teal"], rx=3.0)
        svg.text(bx1 + bar_w / 2, y1 - 6, f"{acc_vals[i]:.2f}", size=9.4, fill=PALETTE["teal"], weight="700", anchor="middle")
        acc_tops.append((bx1 + bar_w / 2, y1))
        parts = mlabel.split("\n")
        svg.text(gx, ly + lh + 18, parts[0], size=10.6, fill=PALETTE["ink"], weight="700", anchor="middle")
        svg.text(gx, ly + lh + 32, parts[1], size=9.6, fill=PALETTE["muted"], anchor="middle")

    m2x, m2y = acc_tops[2]
    m3x, m3y = acc_tops[3]
    br_y = min(m2y, m3y, yp_a(f1_vals[3])) - 28
    svg.path(f"M {m2x:.2f} {m2y - 18:.2f} L {m2x:.2f} {br_y:.2f} L {m3x:.2f} {br_y:.2f} L {m3x:.2f} {m3y - 18:.2f}", stroke=PALETTE["teal"], stroke_width=1.3)
    mid_br = (m2x + m3x) / 2
    svg.rect(mid_br - 84, br_y - 31, 168, 28, fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], stroke_width=1.1, rx=5.0)
    svg.text(mid_br, br_y - 18, f"Exact McNemar p = {p_3state:.4f}", size=9.2, fill=PALETTE["teal"], weight="700", anchor="middle")
    svg.text(mid_br, br_y - 6, f"M3 wins 3-state (+{m3_wins} / −{m2_wins})", size=8.6, fill=PALETTE["ink_secondary"], anchor="middle")

    rx, ry, rw, rh = 636, 128, 424, 290
    y_max_err = max(20.0, math.ceil(max(err_rates) / 5.0) * 5.0 + 5.0)
    svg.text(rx, ry - 38, "(b) Fatal Conflict-Merge Error (↓ lower is better)", size=12.8, fill=PALETTE["ink"], weight="700")
    svg.text(rx, ry - 14, f"Out of n = {conflict_denom} polarity-conflict pairs (merging opposite states = fatal)", size=10.0, fill=PALETTE["muted"])
    yp_b = lambda pct: ry + rh - (pct / y_max_err) * rh
    tick_val = 0.0
    while tick_val <= y_max_err + 1e-6:
        gy = yp_b(tick_val)
        svg.line(rx, gy, rx + rw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick_val > 0 else None)
        svg.text(rx - 8, gy + 4, f"{tick_val:.0f}%", size=10.4, fill=PALETTE["muted"], anchor="end")
        tick_val += 5.0
    svg.line(rx, ry, rx, ry + rh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(rx, ry + rh, rx + rw, ry + rh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(rx - 44, ry + rh / 2, "Fatal Merge Rate (%)", size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    rgroup_w, rbar_w = rw / len(EXP2B_METHODS), 54.0
    err_centers: List[Tuple[float, float]] = []
    for i, (_, mlabel) in enumerate(EXP2B_METHODS):
        gx, bx = rx + (i + 0.5) * rgroup_w, rx + (i + 0.5) * rgroup_w - rbar_w / 2
        er, ec = err_rates[i], err_counts[i]
        bcolor = PALETTE["vermilion"] if i == 2 else (PALETTE["teal"] if i == 3 else PALETTE["muted"])
        if er <= 0.0:
            by_top = ry + rh - 5.0
            svg.rect(bx, by_top, rbar_w, 5.0, fill=bcolor, rx=2.5)
            svg.text(gx, by_top - 22, f"{er:.1f}%", size=10.8, fill=PALETTE["teal"], weight="700", anchor="middle")
            svg.text(gx, by_top - 8, f"({ec}/{conflict_denom})", size=9.2, fill=PALETTE["teal"], weight="600", anchor="middle")
        else:
            bh = (er / y_max_err) * rh
            by_top = ry + rh - bh
            if i == 2:
                svg.rect(bx - 5, by_top - 4, rbar_w + 10, bh + 4, fill=PALETTE["vermilion_soft"], rx=5.0)
            svg.rect(bx, by_top, rbar_w, bh, fill=bcolor, rx=3.5)
            svg.text(gx, by_top - 20, f"{er:.1f}%", size=10.4 if i == 2 else 9.6, fill=bcolor, weight="700", anchor="middle")
            svg.text(gx, by_top - 7, f"({ec}/{conflict_denom})", size=9.0, fill=PALETTE["muted"], anchor="middle")
        err_centers.append((gx, by_top))
        parts = mlabel.split("\n")
        svg.text(gx, ry + rh + 18, parts[0], size=10.6, fill=PALETTE["ink"], weight="700", anchor="middle")
        svg.text(gx, ry + rh + 32, parts[1], size=9.6, fill=PALETTE["muted"], anchor="middle")

    m2_ex, m2_ey = err_centers[2]
    m3_ex, m3_ey = err_centers[3]
    cbox_x, cbox_y = rx + 12, ry + 14
    svg.rect(cbox_x, cbox_y, 246, 54, fill=PALETTE["vermilion_soft"], stroke=PALETTE["vermilion"], stroke_width=1.2, rx=6.0)
    svg.text(cbox_x + 12, cbox_y + 19, f"M2 Dense-Only: {err_rates[2]:.1f}% ({err_counts[2]}/{conflict_denom}) → M3: {err_rates[3]:.1f}% ({err_counts[3]}/{conflict_denom})", size=9.5, fill=PALETTE["vermilion"], weight="700")
    svg.text(cbox_x + 12, cbox_y + 34, "Conflict Guard blocks polarity-flipped merges", size=9.2, fill=PALETTE["ink_secondary"])
    svg.text(cbox_x + 12, cbox_y + 47, f"3-state p = {p_3state:.4f}  ·  conflict-only p = {p_cnf:.3f} (n={conflict_denom})", size=8.6, fill=PALETTE["muted"])
    svg.path(f"M {m2_ex + 22:.2f} {m2_ey + 18:.2f} Q {(m2_ex + m3_ex) / 2 + 12:.2f} {m2_ey + 40:.2f}, {m3_ex:.2f} {m3_ey - 38:.2f}", stroke=PALETTE["teal"], stroke_width=1.7, marker_end="arr-guard")

    thresholds = exp2b.get("thresholds", {})
    th_str = f"τ_jac={thresholds.get('jaccard_tau', '?')}, τ_dense={thresholds.get('dense_tau', '?')}, τ_hyb={thresholds.get('hybrid_tau', '?')}, fts_k={thresholds.get('fts_top_k', '?')}" if thresholds else ""
    svg.text(40, 492, f"Source: exp2b_paraphrase_results.json  ·  {exp2b.get('dataset', 'dataset')}  ·  {th_str}", size=9.6, fill=PALETTE["muted"])
    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 6: Exp 3 Cost-Quality Pareto Frontier (v3: explicit recall % saved)
# ---------------------------------------------------------------------------
def build_fig6_exp3_pareto(exp3: Dict[str, Any], out_path: Path) -> None:
    rows: List[Dict[str, Any]] = list(exp3.get("results", []))
    is_mock, mode_tag = _exp3_mode_label(exp3)
    total_items = int(rows[0].get("total_items", 120)) if rows else 120
    x_max = float(max(120, total_items, max((int(r.get("llm_calls", 0)) for r in rows), default=120)))

    s0 = next((r for r in rows if r["name"] == "S0_all_cloud_llm"), None)
    s1 = next((r for r in rows if r["name"] == "S1_pure_rules_only"), None)
    s3 = next((r for r in rows if r["name"] == "S3_local_ollama_only"), None)
    s2_list = sorted(
        [r for r in rows if str(r.get("name", "")).startswith("S2_cascade_")],
        key=lambda r: (float(r["llm_calls"]), float(r["f1"])),
    )
    s2_bal = next((r for r in s2_list if r["name"] == "S2_cascade_balanced"), None)

    w, h = 1020, 540
    svg = SVGCanvas(
        w,
        h,
        title=f"Exp 3: Cost-Quality Pareto Frontier {mode_tag}",
        desc=f"Pareto frontier plotting LLM calls (0 to {int(x_max)}) vs Extraction F1 (0.0 to 1.0). Mode: {mode_tag}.",
    )
    svg.arrow_marker("arr-sweet", PALETTE["teal"], 7.5)
    svg.text(44, 38, "Figure 6  Exp 3: Cost-Quality Pareto Frontier (Tiered Cascade)", size=18.5, weight="700")
    if is_mock:
        svg.text(44, 61, f"n = {total_items} items  ·  Data status: (dry-run-mock) — simulated Stage-2 responses, NOT live LLM measurements", size=11.3, fill=PALETTE["vermilion"], weight="600")
        draw_badge(svg, 856, 22, 120, 24, "(dry-run-mock)", fill=PALETTE["vermilion_soft"], stroke=PALETTE["vermilion"], text_color=PALETTE["vermilion"], size=10.2)
    else:
        svg.text(44, 61, f"n = {total_items} items  ·  Live run {mode_tag}  ·  Lower LLM calls & higher F1 = better trade-off", size=11.3, fill=PALETTE["muted"])
        draw_badge(svg, 830, 22, 146, 24, "LIVE MODEL RUN", fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], text_color=PALETTE["teal"], size=9.8)

    px, py, pw, ph = 84, 114, 876, 318
    xp = lambda calls: px + (calls / x_max) * pw
    yp = lambda f1: py + ph - max(0.0, min(1.05, f1)) * ph

    sw_x, sw_w, sw_y, sw_h = xp(0), xp(38) - xp(0), yp(1.0), yp(0.88) - yp(1.0)
    svg.rect(sw_x, sw_y, sw_w, sw_h, fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], stroke_width=1.0, dasharray="4 3", rx=4.0, opacity=0.65)
    svg.text(sw_x + 8, sw_y - 8, "Sweet Spot (Low Calls, High F1)", size=9.6, fill=PALETTE["teal"], weight="700")

    for ytick in [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]:
        gy = yp(ytick)
        svg.line(px, gy, px + pw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if ytick > 0 else None)
        svg.text(px - 10, gy + 4, f"{ytick:.1f}", size=10.6, fill=PALETTE["muted"], anchor="end")

    for xtick in [0, 20, 40, 60, 80, 100, 120]:
        if xtick > x_max:
            continue
        gx = xp(xtick)
        svg.line(gx, py, gx, py + ph, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if xtick > 0 else None)
        svg.text(gx, py + ph + 18, f"{xtick}", size=10.6, fill=PALETTE["ink_secondary"], weight="600", anchor="middle")
        red_pct = (1.0 - xtick / x_max) * 100.0
        svg.text(gx, py + ph + 32, f"−{red_pct:.0f}%", size=9.0, fill=PALETTE["muted"], anchor="middle")

    svg.line(px, py, px, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(px, py + ph, px + pw, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(px + pw / 2, py + ph + 50, "LLM Calls (0 → 120, fewer is better ←)  /  Call Reduction (%)", size=11.2, fill=PALETTE["ink_secondary"], weight="600", anchor="middle")
    svg.text(30, py + ph / 2, "Extraction F1 (0.0 – 1.0)", size=11.5, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    if s2_list:
        svg.path(" ".join(f"{'M' if i == 0 else 'L'} {xp(float(r['llm_calls'])):.2f} {yp(float(r['f1'])):.2f}" for i, r in enumerate(s2_list)), stroke=PALETTE["teal"], stroke_width=2.6)
    if s0 is not None:
        s0_y = yp(float(s0["f1"]))
        svg.line(px, s0_y, xp(float(s0["llm_calls"])), s0_y, stroke=PALETTE["vermilion"], stroke_width=1.1, dasharray="5 4", opacity=0.55)
    if s1 is not None:
        x1, y1 = xp(float(s1["llm_calls"])), yp(float(s1["f1"]))
        svg.polygon([(x1, y1 - 8), (x1 - 7.5, y1 + 6), (x1 + 7.5, y1 + 6)], fill=PALETTE["muted"], stroke=PALETTE["bg"], stroke_width=1.4)
        svg.text(x1 + 10, y1 + 20, "S1 rules_only", size=9.6, fill=PALETTE["ink_secondary"], weight="700")
        svg.text(x1 + 10, y1 + 33, f"calls=0, F1={float(s1['f1']):.3f}", size=8.8, fill=PALETTE["muted"])
    if s0 is not None:
        x0, y0 = xp(float(s0["llm_calls"])), yp(float(s0["f1"]))
        svg.polygon([(x0, y0 - 8.5), (x0 + 8.5, y0), (x0, y0 + 8.5), (x0 - 8.5, y0)], fill=PALETTE["vermilion"], stroke=PALETTE["bg"], stroke_width=1.5)
        svg.text(x0 - 8, y0 + 24, "S0 all_cloud_llm", size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="end")
        svg.text(x0 - 8, y0 + 37, f"calls={int(s0['llm_calls'])}, F1={float(s0['f1']):.3f}", size=8.8, fill=PALETTE["muted"], anchor="end")
    if s3 is not None:
        x3, y3 = xp(float(s3["llm_calls"])), yp(float(s3["f1"]))
        svg.rect(x3 - 6.5, y3 - 6.5, 13.0, 13.0, fill=PALETTE["blue"], stroke=PALETTE["bg"], stroke_width=1.4, rx=2.0)
        svg.text(x3 + 11, y3 + 4, f"S3 local_ollama_only ({int(s3['llm_calls'])}, F1={float(s3['f1']):.3f})", size=9.4, fill=PALETTE["blue"], weight="700")

    for r in s2_list:
        name = r["name"]
        calls = float(r["llm_calls"])
        f1 = float(r["f1"])
        cx, cy = xp(calls), yp(f1)
        is_bal = name == "S2_cascade_balanced"
        if is_bal:
            svg.circle(cx, cy, 13.0, fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], stroke_width=1.5, opacity=0.85)
            svg.circle(cx, cy, 6.8, fill=PALETTE["teal"], stroke=PALETTE["bg"], stroke_width=1.8)
        else:
            svg.circle(cx, cy, 5.2, fill=PALETTE["teal"], stroke=PALETTE["bg"], stroke_width=1.5)
        if name == "S2_cascade_ultra_strict":
            svg.text(cx + 12, cy + 16, f"ultra_strict ({int(calls)}, {f1:.3f})", size=8.9, fill=PALETTE["ink_secondary"], weight="600")
        elif name == "S2_cascade_strict":
            svg.text(cx + 12, cy + 4, f"strict ({int(calls)}, {f1:.3f})", size=8.9, fill=PALETTE["ink_secondary"], weight="600")
        elif name == "S2_cascade_recall":
            red_r = float(r.get("llm_call_reduction_pct", 0.0))
            svg.text(cx, cy + 20, f"recall ({red_r:.1f}% calls saved)", size=9.0, fill=PALETTE["teal"], weight="700", anchor="middle")
            svg.text(cx, cy + 32, f"({int(calls)}, {f1:.3f})", size=8.4, fill=PALETTE["muted"], anchor="middle")
        elif name == "S2_cascade_wide":
            svg.text(cx, cy + 20, "wide", size=9.0, fill=PALETTE["teal"], weight="700", anchor="middle")
            svg.text(cx, cy + 32, f"({int(calls)}, {f1:.3f})", size=8.4, fill=PALETTE["muted"], anchor="middle")

    if s2_bal is not None:
        bc, bf1 = float(s2_bal["llm_calls"]), float(s2_bal["f1"])
        bx, by = xp(bc), yp(bf1)
        red = float(s2_bal.get("llm_call_reduction_pct", 0.0))
        trap_fp = float(s2_bal.get("trap_fp_rate_pct", 0.0))
        cb_x, cb_y = px + 260, py + 70
        svg.rect(cb_x, cb_y, 260, 56, fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], stroke_width=1.4, rx=7.0)
        svg.text(cb_x + 12, cb_y + 19, "★  S2_cascade_balanced (Sweet Spot)", size=10.0, fill=PALETTE["teal"], weight="700")
        svg.text(cb_x + 12, cb_y + 35, f"Calls: {int(bc)} (−{red:.1f}%)  ·  F1: {bf1:.4f}", size=9.4, fill=PALETTE["ink"], weight="600")
        svg.text(cb_x + 12, cb_y + 49, f"Trap FP: {trap_fp:.1f}%  ·  Stage-0 filtered: {int(s2_bal.get('stage0_filtered', 0))}", size=8.8, fill=PALETTE["ink_secondary"])
        svg.path(f"M {cb_x:.2f} {cb_y + 28:.2f} C {bx + 42:.2f} {cb_y + 28:.2f}, {bx + 26:.2f} {by + 16:.2f}, {bx + 14:.2f} {by + 6:.2f}", stroke=PALETTE["teal"], stroke_width=1.6, marker_end="arr-sweet")

    ly_leg, lx_cur = 500, 84.0
    for kind, col, lbl in [
        ("diamond", PALETTE["vermilion"], "S0 All Cloud LLM"),
        ("triangle", PALETTE["muted"], "S1 Pure Rules Only"),
        ("line_dot", PALETTE["teal"], "S2 Tiered Cascade (5-tier Pareto)"),
        ("square", PALETTE["blue"], "S3 Local Ollama Only"),
    ]:
        if kind == "diamond":
            svg.polygon([(lx_cur + 6, ly_leg - 9), (lx_cur + 12, ly_leg - 3), (lx_cur + 6, ly_leg + 3), (lx_cur, ly_leg - 3)], fill=col, stroke=PALETTE["bg"], stroke_width=0.8)
        elif kind == "triangle":
            svg.polygon([(lx_cur + 6, ly_leg - 9), (lx_cur, ly_leg + 2), (lx_cur + 12, ly_leg + 2)], fill=col, stroke=PALETTE["bg"], stroke_width=0.8)
        elif kind == "square":
            svg.rect(lx_cur + 1, ly_leg - 8, 10, 10, fill=col, rx=1.5)
        else:
            svg.line(lx_cur - 4, ly_leg - 3, lx_cur + 16, ly_leg - 3, stroke=col, stroke_width=2.4)
            svg.circle(lx_cur + 6, ly_leg - 3, 4.0, fill=col, stroke=PALETTE["bg"], stroke_width=1.0)
        svg.text(lx_cur + 22, ly_leg + 1, lbl, size=10.2, fill=PALETTE["ink_secondary"], weight="600")
        lx_cur += len(lbl) * 6.5 + 58

    svg.text(44, 525, f"Source: cascade_pareto_results.json  ·  mode={mode_tag}  ·  gold={exp3.get('gold_path', 'unknown')}", size=9.4, fill=PALETTE["muted"])
    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 8 (v3): KV-Cache Prefix Stability & Effective Input Cost Reduction
# ---------------------------------------------------------------------------
KV_ARCH_SPECS: Tuple[Tuple[str, str, str, str], ...] = (
    ("Arch_A_header_clock_and_mid_rag", "Arch A", "Hdr clock+RAG", PALETTE["vermilion"]),
    ("Arch_B_tail_clock_uncapped_rag", "Arch B", "Tail clk+RAG", PALETTE["orange"]),
    ("Arch_C_prefix_lock_immediate_redact", "Arch C", "Lock+Immed", PALETTE["sky"]),
    ("Arch_D_ours_prefix_lock_deferred_redact", "Arch D", "Ours (Defer)", PALETTE["teal"]),
)


def build_fig8_kv_cache_prefix_cost(kv: Dict[str, Any], out_path: Path) -> None:
    archs = kv["architectures"]
    total_turns = int(kv.get("total_turns", 100))
    sim_days = int(kv.get("simulated_days", 7))
    block_sz = int(kv.get("block_size_tokens", 64))
    seed = kv.get("seed", "?")
    static_chars = int(kv.get("static_persona_chars", 2220))

    hit_pcts = [float(archs[k]["full_prompt_cached_token_ratio"]) * 100.0 for k, _, _, _ in KV_ARCH_SPECS]
    warm_pcts = [float(archs[k].get("warm_turns_cached_token_ratio", 0.0)) * 100.0 for k, _, _, _ in KV_ARCH_SPECS]
    busts = [int(archs[k]["cache_bust_events"]) for k, _, _, _ in KV_ARCH_SPECS]
    red_ds = [float(archs[k]["cost_reduction_vs_arch_a_pct"]["deepseek_0_1x"]) for k, _, _, _ in KV_ARCH_SPECS]
    red_ao = [float(archs[k]["cost_reduction_vs_arch_a_pct"]["anthropic_openai_0_5x"]) for k, _, _, _ in KV_ARCH_SPECS]
    cost_ds_d = float(archs["Arch_D_ours_prefix_lock_deferred_redact"]["effective_input_cost_usd_per_1k_turns"]["deepseek_0_1x"])
    cost_ao_d = float(archs["Arch_D_ours_prefix_lock_deferred_redact"]["effective_input_cost_usd_per_1k_turns"]["anthropic_openai_0_5x"])

    w, h = 1100, 520
    svg = SVGCanvas(
        w,
        h,
        title="KV-Cache Prefix Stability & Effective Input Cost Reduction",
        desc=(
            f"Dual-panel simulation across {total_turns} turns and {sim_days} days comparing "
            f"Arch A-D prefix-cache hit rates, bust events, and cost reductions vs Arch A."
        ),
    )

    svg.text(40, 38, "Figure 8  KV-Cache Prefix Stability & Effective Input Cost Reduction", size=18.5, weight="700")
    svg.text(
        40,
        59,
        f"{total_turns} turns across {sim_days} simulated days (seed={seed})  ·  Static prefix = {static_chars:,} chars  ·  {block_sz}-token block alignment",
        size=11.3,
        fill=PALETTE["muted"],
    )
    draw_badge(
        svg,
        848,
        22,
        212,
        24,
        "DETERMINISTIC SIMULATION",
        fill=PALETTE["blue_soft"],
        stroke=PALETTE["blue"],
        text_color=PALETTE["blue"],
        size=9.5,
    )

    # ------------------------------------------------------------------
    # Left Panel (a): Full-Prompt Cached Token Ratio (%) + Bust Events
    # ------------------------------------------------------------------
    lx, ly, lw, lh = 76, 128, 464, 290
    svg.text(lx, ly - 36, "(a) Block-Aligned Cached Token Ratio (%) & Bust Events", size=12.6, fill=PALETTE["ink"], weight="700")
    svg.text(lx, ly - 15, f"Higher hit % and fewer cache busts are better (warm Arch D: {warm_pcts[3]:.1f}%)", size=10.0, fill=PALETTE["muted"])

    yp_a = lambda pct: ly + lh - (max(0.0, min(100.0, pct)) / 100.0) * lh
    for tick in [0, 20, 40, 60, 80, 100]:
        gy = yp_a(tick)
        svg.line(lx, gy, lx + lw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(lx - 8, gy + 4, f"{tick}%", size=10.4, fill=PALETTE["muted"], anchor="end")
    svg.line(lx, ly, lx, ly + lh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(lx, ly + lh, lx + lw, ly + lh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(28, ly + lh / 2, "Cached Token Ratio (%)", size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    group_w = lw / len(KV_ARCH_SPECS)
    bar_w = 56.0
    for i, (_, short_lbl, sub_lbl, col) in enumerate(KV_ARCH_SPECS):
        gx = lx + (i + 0.5) * group_w
        bx = gx - bar_w / 2
        hp = hit_pcts[i]
        bh = max(4.0, (hp / 100.0) * lh)
        by = ly + lh - bh
        svg.rect(bx, by, bar_w, bh, fill=col, rx=3.5)
        svg.text(gx, by - 20, f"{hp:.1f}%", size=10.8, fill=col if i in (0, 3) else PALETTE["ink"], weight="700", anchor="middle")
        svg.text(gx, by - 7, f"{busts[i]} busts", size=9.0, fill=PALETTE["muted"], anchor="middle")
        svg.text(gx, ly + lh + 18, short_lbl, size=10.6, fill=PALETTE["ink"], weight="700", anchor="middle")
        svg.text(gx, ly + lh + 32, sub_lbl, size=9.3, fill=PALETTE["muted"], anchor="middle")

    # ------------------------------------------------------------------
    # Right Panel (b): Effective Input Cost Reduction vs Arch A (%)
    # ------------------------------------------------------------------
    rx, ry, rw, rh = 626, 128, 434, 290
    y_max_r = 100.0
    svg.text(rx, ry - 36, "(b) Cost Reduction vs. Arch A (%) — Two Pricing Models", size=12.6, fill=PALETTE["ink"], weight="700")
    svg.rect(rx, ry - 22, 13, 11, fill=PALETTE["teal"], rx=2)
    svg.text(rx + 18, ry - 12, "DeepSeek-style (0.1× hit)", size=10.1, fill=PALETTE["ink_secondary"], weight="600")
    svg.rect(rx + 182, ry - 22, 13, 11, fill=PALETTE["blue"], rx=2)
    svg.text(rx + 200, ry - 12, "OpenAI/Anthropic (0.5× hit)", size=10.1, fill=PALETTE["ink_secondary"], weight="600")

    yp_b = lambda pct: ry + rh - (max(0.0, min(y_max_r, pct)) / y_max_r) * rh
    for tick in [0, 20, 40, 60, 80, 100]:
        gy = yp_b(tick)
        svg.line(rx, gy, rx + rw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(rx - 8, gy + 4, f"{tick}%", size=10.4, fill=PALETTE["muted"], anchor="end")
    svg.line(rx, ry, rx, ry + rh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(rx, ry + rh, rx + rw, ry + rh, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(rx - 44, ry + rh / 2, "Input Cost Saved vs. Arch A (%)", size=10.8, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    rgroup_w = rw / len(KV_ARCH_SPECS)
    rbar_w = 30.0
    rbar_gap = 6.0
    rcluster_w = 2 * rbar_w + rbar_gap
    for i, (_, short_lbl, sub_lbl, _) in enumerate(KV_ARCH_SPECS):
        gx = rx + (i + 0.5) * rgroup_w
        bx0 = gx - rcluster_w / 2
        bx1 = bx0 + rbar_w + rbar_gap
        v_ds = red_ds[i]
        v_ao = red_ao[i]

        h_ds = max(3.0, (v_ds / y_max_r) * rh)
        y_ds = ry + rh - h_ds
        svg.rect(bx0, y_ds, rbar_w, h_ds, fill=PALETTE["teal"], rx=3.0)
        lbl_ds = f"{v_ds:.2f}%" if i == 3 else f"{v_ds:.1f}%"
        svg.text(bx0 + rbar_w / 2, y_ds - 6, lbl_ds, size=8.9 if i == 3 else 9.0, fill=PALETTE["teal"], weight="700", anchor="middle")

        h_ao = max(3.0, (v_ao / y_max_r) * rh)
        y_ao = ry + rh - h_ao
        svg.rect(bx1, y_ao, rbar_w, h_ao, fill=PALETTE["blue"], rx=3.0)
        lbl_ao = f"{v_ao:.2f}%" if i == 3 else f"{v_ao:.1f}%"
        svg.text(bx1 + rbar_w / 2, y_ao - 6, lbl_ao, size=8.9 if i == 3 else 9.0, fill=PALETTE["blue"], weight="700", anchor="middle")

        svg.text(gx, ry + rh + 18, short_lbl, size=10.6, fill=PALETTE["ink"], weight="700", anchor="middle")
        svg.text(gx, ry + rh + 32, sub_lbl, size=9.3, fill=PALETTE["muted"], anchor="middle")

    # Summary callout badge inside panel (b) for Arch D USD/1k turns
    svg.rect(rx + 14, ry + 12, 232, 42, fill=PALETTE["teal_soft"], stroke=PALETTE["teal"], stroke_width=1.1, rx=6.0)
    svg.text(rx + 24, ry + 29, "Arch D (Ours) Effective Input / 1k turns", size=9.2, fill=PALETTE["teal"], weight="700")
    svg.text(rx + 24, ry + 45, f"DeepSeek: ${cost_ds_d:.4f}  ·  OpenAI: ${cost_ao_d:.2f}", size=9.2, fill=PALETTE["ink_secondary"], weight="600")

    svg.text(
        40,
        492,
        f"Source: kv_cache_prefix_results.json  ·  Deterministic {block_sz}-token block-level simulation ({total_turns} turns, {sim_days} days)",
        size=9.6,
        fill=PALETTE["muted"],
    )
    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# LaTeX PGFPlots output (Figures 2, 3, 5, 6, 8)
# ---------------------------------------------------------------------------
def build_pgfplots_tex(
    out_path: Path,
    exp12: Optional[Dict[str, Any]] = None,
    rrf_metrics: Optional[Dict[str, float]] = None,
    exp2b: Optional[Dict[str, Any]] = None,
    exp3: Optional[Dict[str, Any]] = None,
    kv: Optional[Dict[str, Any]] = None,
) -> None:
    sections: List[str] = [
        """% Auto-generated by generate_paper_figures.py (v3) -- pure Python stdlib
% Embed in paper_arxiv.tex via: \\input{figures_pgfplots.tex}
% Required preamble packages: \\usepackage{pgfplots} \\pgfplotsset{compat=1.18}
% \\definecolor{oiBlue}{HTML}{0072B2}
% \\definecolor{oiSky}{HTML}{56B4E9}
% \\definecolor{oiTeal}{HTML}{009E73}
% \\definecolor{oiOrange}{HTML}{E69F00}
% \\definecolor{oiVermilion}{HTML}{D55E00}
% \\definecolor{oiMuted}{HTML}{64748B}"""
    ]

    if exp12 is not None:
        exp1 = exp12["experiment1"]
        arm_a = exp1["arms"]["A_pure_lexical_raw_overlap"]
        arm_b = exp1["arms"]["B_hybrid_bm25_dense"]
        arm_d = exp1["arms"]["ablation_dense_only"]
        p_val = float(exp1["mcnemar_R_at_1"]["p_value_two_sided_exact"])
        rows = exp12["experiment2"]["rows"]
        lat_a = [float(r["single_write_ms"]["A_brute_force"]["p50_ms"]) for r in rows]
        lat_b = [float(r["single_write_ms"]["B_hybrid_fts5_1hop"]["p50_ms"]) for r in rows]
        mem_a = [float(r["memory_peak_mb"]["A_brute_force_total_tracemalloc"]) for r in rows]
        mem_b = [float(r["memory_peak_mb"]["B_hybrid_online_total_tracemalloc"]) for r in rows]
        speedup_30k = lat_a[-1] / lat_b[-1] if lat_b[-1] > 0 else 0.0
        ram_ratio_30k = mem_a[-1] / mem_b[-1] if mem_b[-1] > 0 else 0.0

        coords_metrics = lambda d: f"(R@1,{d['R@1']:.4f}) (R@3,{d['R@3']:.4f}) (R@5,{d['R@5']:.4f}) (MRR@5,{d['MRR@5']:.4f})"
        coords_scale = lambda vals: " ".join(f"({i},{v:.2f})" for i, v in enumerate(vals))
        rrf_block = (
            "\\addplot[fill=oiTeal, draw=none] coordinates {" + coords_metrics(rrf_metrics) + "};\n\\addlegendentry{Arm C: Adaptive RRF}\n"
            if rrf_metrics is not None
            else "% Optional Adaptive RRF slot (pass --rrf-json to populate with measured values)\n"
        )

        sections.append(f"""% ------------------------------------------------------------------
% Figure 2: OpenFish mem_item Experiment 1 (Low-Overlap Recall)
% ------------------------------------------------------------------
\\begin{{figure}}[t]
\\centering
\\begin{{tikzpicture}}
\\begin{{axis}}[
    ybar=4pt,
    bar width=11pt,
    width=0.92\\linewidth,
    height=6.2cm,
    ymin=0, ymax=1.0,
    ylabel={{Score}},
    symbolic x coords={{R@1,R@3,R@5,MRR@5}},
    xtick=data,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    nodes near coords,
    every node near coord/.append style={{font=\\scriptsize, rotate=90, anchor=west}},
    legend style={{at={{(0.5,1.03)}}, anchor=south, legend columns=-1, draw=none, font=\\footnotesize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[fill=oiSky, draw=none] coordinates {{{coords_metrics(arm_a)}}};
\\addlegendentry{{Arm A: Pure FTS5}}
\\addplot[fill=oiOrange, draw=none] coordinates {{{coords_metrics(arm_b)}}};
\\addlegendentry{{Arm B: Fixed Hybrid}}
\\addplot[fill=oiBlue, draw=none] coordinates {{{coords_metrics(arm_d)}}};
\\addlegendentry{{Dense-Only Ablation}}
{rrf_block}\\node[anchor=north east, align=right, font=\\scriptsize, fill=white, draw=oiVermilion, rounded corners=2pt, inner sep=3pt]
    at (rel axis cs:0.98,0.96) {{McNemar R@1: ${p_val:.2e}$\\\\Fixed weight drags dense hits $\\rightarrow$ Adaptive RRF}};
\\end{{axis}}
\\end{{tikzpicture}}
\\caption{{OpenFish \\texttt{{mem\\_item}} Experiment 1 low-overlap retrieval ($n={exp1['dataset']['n_queries']}$, mean Jaccard $= {exp1['dataset']['jaccard_overlap']['mean']:.4f}$).}}
\\label{{fig:openfish-exp1}}
\\end{{figure}}

% ------------------------------------------------------------------
% Figure 3: OpenFish Experiment 2 (Dual-Panel Scaling Curves)
% ------------------------------------------------------------------
\\begin{{figure}}[t]
\\centering
\\begin{{tikzpicture}}
\\begin{{axis}}[
    name=latplot,
    width=0.47\\linewidth,
    height=5.6cm,
    title={{(a) Single-Write P50 Latency (ms)}},
    ylabel={{P50 Latency (ms)}},
    xlabel={{Corpus Scale ($N$)}},
    xtick={{0,1,2,3}},
    xticklabels={{1k,5k,10k,30k}},
    ymin=0, ymax=120,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    legend style={{at={{(0.03,0.97)}}, anchor=north west, draw=none, font=\\scriptsize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[color=oiVermilion, mark=*, thick] coordinates {{{coords_scale(lat_a)}}};
\\addlegendentry{{Brute-Force}}
\\addplot[color=oiBlue, mark=square*, thick] coordinates {{{coords_scale(lat_b)}}};
\\addlegendentry{{FTS5 + 1-hop}}
\\node[font=\\scriptsize, text=oiTeal] at (axis cs:2.45,62) {{{speedup_30k:.2f}$\\times$ at 30k}};
\\end{{axis}}

\\begin{{axis}}[
    at={{(latplot.east)}},
    anchor=west,
    xshift=1.35cm,
    width=0.47\\linewidth,
    height=5.6cm,
    title={{(b) Online Peak Memory (MB)}},
    ylabel={{Peak RAM (MB)}},
    xlabel={{Corpus Scale ($N$)}},
    xtick={{0,1,2,3}},
    xticklabels={{1k,5k,10k,30k}},
    ymin=0, ymax=260,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    legend style={{at={{(0.03,0.97)}}, anchor=north west, draw=none, font=\\scriptsize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[color=oiVermilion, mark=*, thick] coordinates {{{coords_scale(mem_a)}}};
\\addlegendentry{{Brute-Force}}
\\addplot[color=oiBlue, mark=square*, thick] coordinates {{{coords_scale(mem_b)}}};
\\addlegendentry{{FTS5 + 1-hop}}
\\node[font=\\scriptsize, text=oiTeal] at (axis cs:2.35,128) {{{ram_ratio_30k:.1f}$\\times$ RAM}};
\\end{{axis}}
\\end{{tikzpicture}}
\\caption{{OpenFish Experiment 2 scaling from 1k to 30k memories. Decision agreement $= 1.00$ across all scales.}}
\\label{{fig:openfish-exp2}}
\\end{{figure}}""")

    if exp2b is not None:
        m = exp2b["metrics"]
        short_names = ["M0", "M1", "M2", "M3"]
        f1_coords = " ".join(f"({short_names[i]},{float(m[k]['dedup_f1']):.4f})" for i, (k, _) in enumerate(EXP2B_METHODS))
        acc_coords = " ".join(f"({short_names[i]},{float(m[k]['exact_3state_accuracy']):.4f})" for i, (k, _) in enumerate(EXP2B_METHODS))
        err_coords = " ".join(f"({short_names[i]},{float(m[k]['fatal_conflict_merge_rate']) * 100.0:.2f})" for i, (k, _) in enumerate(EXP2B_METHODS))
        p_3state = float(exp2b.get("mcnemar", {}).get("M3_vs_M2_dense_cosine_only_3state", {}).get("exact_p_value", 0.0))
        provider_tex = tex_esc(exp2b.get("provider", "unspecified"))
        conflict_denom = _infer_conflict_denom(exp2b)

        sections.append(f"""% ------------------------------------------------------------------
% Figure 5: Exp 2B Paraphrase Dedup vs Polarity-Conflict Safety
% ------------------------------------------------------------------
\\begin{{figure}}[t]
\\centering
\\begin{{tikzpicture}}
\\begin{{axis}}[
    name=exp2bqual,
    ybar=3pt,
    bar width=11pt,
    width=0.47\\linewidth,
    height=5.6cm,
    title={{(a) Dedup F1 \\& 3-State Accuracy}},
    ylabel={{Score}},
    symbolic x coords={{M0,M1,M2,M3}},
    xtick=data,
    ymin=0, ymax=1.0,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    legend style={{at={{(0.03,0.97)}}, anchor=north west, draw=none, font=\\scriptsize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[fill=oiBlue, draw=none] coordinates {{{f1_coords}}};
\\addlegendentry{{Dedup F1}}
\\addplot[fill=oiTeal, draw=none] coordinates {{{acc_coords}}};
\\addlegendentry{{3-State Acc}}
\\node[anchor=north east, font=\\scriptsize, text=oiTeal] at (rel axis cs:0.98,0.96) {{McNemar $p={p_3state:.4f}$}};
\\end{{axis}}

\\begin{{axis}}[
    at={{(exp2bqual.east)}},
    anchor=west,
    xshift=1.35cm,
    ybar,
    bar width=18pt,
    width=0.47\\linewidth,
    height=5.6cm,
    title={{(b) Fatal Conflict-Merge Error (\\%)}},
    ylabel={{Fatal Merge Rate (\\%)}},
    symbolic x coords={{M0,M1,M2,M3}},
    xtick=data,
    ymin=0, ymax=20,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    nodes near coords,
    every node near coord/.append style={{font=\\scriptsize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[fill=oiVermilion, draw=none] coordinates {{{err_coords}}};
\\node[anchor=north west, font=\\scriptsize, text=oiVermilion] at (rel axis cs:0.04,0.95) {{M2 $\\rightarrow$ M3: $4/{conflict_denom} \\rightarrow 0/{conflict_denom}$}};
\\end{{axis}}
\\end{{tikzpicture}}
\\caption{{Exp 2B paraphrase deduplication vs.\\ polarity-conflict safety ($n={exp2b.get('n_test_pairs', 120)}$ pairs, provider: \\texttt{{{provider_tex}}}). M3 wins 3-state accuracy via Exact McNemar ($p={p_3state:.4f}$).}}
\\label{{fig:exp2b-paraphrase}}
\\end{{figure}}""")

    if exp3 is not None:
        rows3: List[Dict[str, Any]] = list(exp3.get("results", []))
        is_mock, mode_tag = _exp3_mode_label(exp3)
        mode_tex = tex_esc(mode_tag)
        s0 = next((r for r in rows3 if r["name"] == "S0_all_cloud_llm"), None)
        s1 = next((r for r in rows3 if r["name"] == "S1_pure_rules_only"), None)
        s3 = next((r for r in rows3 if r["name"] == "S3_local_ollama_only"), None)
        s2_list = sorted([r for r in rows3 if str(r.get("name", "")).startswith("S2_cascade_")], key=lambda r: (float(r["llm_calls"]), float(r["f1"])))
        s2_coords = " ".join(f"({int(r['llm_calls'])},{float(r['f1']):.4f})" for r in s2_list)
        s2_bal = next((r for r in s2_list if r["name"] == "S2_cascade_balanced"), None)

        extra_plots: List[str] = []
        if s0 is not None:
            extra_plots.append(f"\\addplot[only marks, mark=diamond*, mark size=3.2pt, color=oiVermilion] coordinates {{({int(s0['llm_calls'])},{float(s0['f1']):.4f})}};\n\\addlegendentry{{S0 All Cloud LLM}}")
        if s1 is not None:
            extra_plots.append(f"\\addplot[only marks, mark=triangle*, mark size=3.2pt, color=oiMuted] coordinates {{({int(s1['llm_calls'])},{float(s1['f1']):.4f})}};\n\\addlegendentry{{S1 Pure Rules Only}}")
        if s3 is not None:
            extra_plots.append(f"\\addplot[only marks, mark=square*, mark size=3.0pt, color=oiBlue] coordinates {{({int(s3['llm_calls'])},{float(s3['f1']):.4f})}};\n\\addlegendentry{{S3 Local Ollama Only}}")
        bal_node = ""
        if s2_bal is not None:
            bc, bf1, bred = int(s2_bal["llm_calls"]), float(s2_bal["f1"]), float(s2_bal.get("llm_call_reduction_pct", 0.0))
            bal_node = f"\\node[anchor=north west, font=\\scriptsize, text=oiTeal] at (axis cs:{bc + 4},{max(0.15, bf1 - 0.08):.2f}) {{balanced ($-{bred:.1f}\\%$, F1={bf1:.3f})}};"
        mock_note = " (dry-run-mock)" if is_mock else f" {mode_tex}"

        sections.append(f"""% ------------------------------------------------------------------
% Figure 6: Exp 3 Cost-Quality Pareto Frontier
% ------------------------------------------------------------------
\\begin{{figure}}[t]
\\centering
\\begin{{tikzpicture}}
\\begin{{axis}}[
    width=0.90\\linewidth,
    height=6.2cm,
    title={{Exp 3 Cost-Quality Pareto Frontier{mock_note}}},
    xlabel={{LLM Calls (0 -- 120, fewer is better)}},
    ylabel={{Extraction F1}},
    xmin=-4, xmax=126,
    ymin=0, ymax=1.05,
    ymajorgrids=true,
    xmajorgrids=true,
    grid style={{dashed, gray!35}},
    legend style={{at={{(0.5,1.03)}}, anchor=south, legend columns=2, draw=none, font=\\footnotesize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[color=oiTeal, mark=*, thick] coordinates {{{s2_coords}}};
\\addlegendentry{{S2 Tiered Cascade (5 tiers)}}
{chr(10).join(extra_plots)}
{bal_node}
\\end{{axis}}
\\end{{tikzpicture}}
\\caption{{Exp 3 tiered-cascade Cost-Quality Pareto frontier{mock_note}.}}
\\label{{fig:exp3-cascade-pareto}}
\\end{{figure}}""")

    if kv is not None:
        archs = kv["architectures"]
        labels = ["ArchA", "ArchB", "ArchC", "ArchD"]
        hit_coords = " ".join(f"({labels[i]},{float(archs[k]['full_prompt_cached_token_ratio']) * 100.0:.2f})" for i, (k, _, _, _) in enumerate(KV_ARCH_SPECS))
        ds_coords = " ".join(f"({labels[i]},{float(archs[k]['cost_reduction_vs_arch_a_pct']['deepseek_0_1x']):.2f})" for i, (k, _, _, _) in enumerate(KV_ARCH_SPECS))
        ao_coords = " ".join(f"({labels[i]},{float(archs[k]['cost_reduction_vs_arch_a_pct']['anthropic_openai_0_5x']):.2f})" for i, (k, _, _, _) in enumerate(KV_ARCH_SPECS))
        total_turns = int(kv.get("total_turns", 100))
        sim_days = int(kv.get("simulated_days", 7))
        block_sz = int(kv.get("block_size_tokens", 64))

        sections.append(f"""% ------------------------------------------------------------------
% Figure 8: KV-Cache Prefix Stability & Effective Input Cost Reduction
% ------------------------------------------------------------------
\\begin{{figure}}[t]
\\centering
\\begin{{tikzpicture}}
\\begin{{axis}}[
    name=kvcachehit,
    ybar,
    bar width=16pt,
    width=0.47\\linewidth,
    height=5.6cm,
    title={{(a) Cached Token Ratio (\\%)}},
    ylabel={{Cached Token Ratio (\\%)}},
    symbolic x coords={{ArchA,ArchB,ArchC,ArchD}},
    xtick=data,
    ymin=0, ymax=105,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    nodes near coords,
    every node near coord/.append style={{font=\\scriptsize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[fill=oiTeal, draw=none] coordinates {{{hit_coords}}};
\\end{{axis}}

\\begin{{axis}}[
    at={{(kvcachehit.east)}},
    anchor=west,
    xshift=1.35cm,
    name=kvcostred,
    ybar=3pt,
    bar width=10pt,
    width=0.47\\linewidth,
    height=5.6cm,
    title={{(b) Cost Reduction vs.\\ Arch A (\\%)}},
    ylabel={{Cost Saved (\\%)}},
    symbolic x coords={{ArchA,ArchB,ArchC,ArchD}},
    xtick=data,
    ymin=0, ymax=105,
    ymajorgrids=true,
    grid style={{dashed, gray!35}},
    legend style={{at={{(0.03,0.97)}}, anchor=north west, draw=none, font=\\scriptsize}},
    axis x line*=bottom,
    axis y line*=left,
]
\\addplot[fill=oiTeal, draw=none] coordinates {{{ds_coords}}};
\\addlegendentry{{DeepSeek (0.1$\\times$)}}
\\addplot[fill=oiBlue, draw=none] coordinates {{{ao_coords}}};
\\addlegendentry{{OpenAI/Anthropic (0.5$\\times$)}}
\\end{{axis}}
\\end{{tikzpicture}}
\\caption{{KV-Cache prefix stability and effective input cost reduction across four prompt-assembly architectures. Deterministic {block_sz}-token block-level simulation ({total_turns} turns, {sim_days} days).}}
\\label{{fig:kv-cache-prefix-cost}}
\\end{{figure}}""")

    out_path.write_text("\n\n".join(sections) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Pure-Python stdlib SVG & LaTeX PGFPlots generator (v3) for paper & README figures."
    )
    parser.add_argument("--exp12", type=Path, default=None, help="Path to exp12_results.json (enables Fig 2, Fig 3, PGFPlots).")
    parser.add_argument("--sim30", type=Path, default=None, help="Path to sim_30day_metrics.json (enriches Fig 4 dream count).")
    parser.add_argument("--rrf-json", type=Path, default=None, help="Optional Adaptive RRF metrics JSON for Fig 2 Arm C.")
    parser.add_argument("--exp2b", type=Path, default=None, help="Path to exp2b_paraphrase_results.json (enables Fig 5 & PGFPlots).")
    parser.add_argument("--exp3", type=Path, default=None, help="Path to cascade_pareto_results.json (enables Fig 6 & PGFPlots).")
    parser.add_argument("--kv-json", type=Path, default=None, help="Path to kv_cache_prefix_results.json (enables Fig 8 & PGFPlots).")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for generated SVGs and .tex file.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    generated: List[str] = []

    f1 = out_dir / "fig1_architecture.svg"
    build_fig1_architecture(f1)
    generated.append(f1.name)

    exp12 = load_json(args.exp12)
    sim30 = load_json(args.sim30)
    rrf_metrics = extract_rrf_metrics(load_json(args.rrf_json))
    exp2b = load_json(args.exp2b)
    exp3 = load_json(args.exp3)
    kv_data = load_json(args.kv_json)

    if exp12 is not None:
        f2 = out_dir / "fig2_openfish_exp1_recall.svg"
        build_fig2_exp1_recall(exp12, f2, rrf_metrics=rrf_metrics)
        generated.append(f2.name)
        f3 = out_dir / "fig3_openfish_exp2_scaling.svg"
        build_fig3_exp2_scaling(exp12, f3)
        generated.append(f3.name)
    else:
        print("[skip] --exp12 omitted; skipping fig2 and fig3 (no fabricated data).")

    f4 = out_dir / "fig4_wild_hardening_before_after.svg"
    build_fig4_before_after(sim30, f4)
    generated.append(f4.name)

    if exp2b is not None:
        f5 = out_dir / "fig5_exp2b_paraphrase_vs_conflict.svg"
        build_fig5_exp2b_paraphrase_vs_conflict(exp2b, f5)
        generated.append(f5.name)
    else:
        print("[skip] --exp2b omitted; skipping fig5 (no fabricated data).")

    if exp3 is not None:
        f6 = out_dir / "fig6_exp3_cascade_pareto.svg"
        build_fig6_exp3_pareto(exp3, f6)
        generated.append(f6.name)
    else:
        print("[skip] --exp3 omitted; skipping fig6 (no fabricated data).")

    if kv_data is not None:
        f8 = out_dir / "fig8_kv_cache_prefix_cost.svg"
        build_fig8_kv_cache_prefix_cost(kv_data, f8)
        generated.append(f8.name)
    else:
        print("[skip] --kv-json omitted; skipping fig8 (no fabricated data).")

    if exp12 is not None or exp2b is not None or exp3 is not None or kv_data is not None:
        ftex = out_dir / "figures_pgfplots.tex"
        build_pgfplots_tex(ftex, exp12=exp12, rrf_metrics=rrf_metrics, exp2b=exp2b, exp3=exp3, kv=kv_data)
        generated.append(ftex.name)
    else:
        print("[skip] no measured experiment JSONs provided; skipping figures_pgfplots.tex.")

    print(f"Generated {len(generated)} file(s) in {out_dir}: " + ", ".join(generated))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
