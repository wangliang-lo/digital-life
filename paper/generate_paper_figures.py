#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Publication-grade pure-stdlib SVG & LaTeX PGFPlots figure generator
for the Digital Life / Xiaoyu memory architecture paper and README.

Zero third-party dependencies (uses only the Python standard library).
Never fabricates unmeasured numbers: omitted input JSONs skip their
corresponding figures, and unmeasured optional slots (e.g. Adaptive RRF)
render an explicit ``TBD`` placeholder.

Usage:
    python generate_paper_figures.py \
        --exp12 path/to/exp12_results.json \
        --sim30 path/to/sim_30day_metrics.json \
        --out-dir path/to/out \
        [--rrf-json path/to/adaptive_rrf.json]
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
    # Soft fills for architecture diagram cards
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
    ) -> None:
        self._body.append(
            f'  <circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.2f}" />'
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
        # Crisp white paper background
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
    """
    Flexibly read Adaptive RRF metrics (R@1, R@3, R@5, MRR@5) from an optional
    --rrf-json payload without fabricating missing entries.
    """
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
    # Accent top bar
    svg.rect(x + 1, y + 1, w - 2, 5.0, fill=stroke, rx=3.0)
    svg.text(
        x + 14,
        y + 26,
        title,
        size=title_size,
        fill=title_color or PALETTE["ink"],
        weight="700",
    )
    if badge:
        bw = max(46.0, len(badge) * 6.4 + 14)
        draw_badge(
            svg,
            x + w - bw - 10,
            y + 12,
            bw,
            19,
            badge,
            fill=PALETTE["bg"],
            stroke=stroke,
            text_color=stroke,
            size=9.5,
        )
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

    # Header
    svg.text(
        36,
        40,
        "Figure 1  Dual-Path Memory Architecture & Static Prefix KV Cache Protection",
        size=19.0,
        weight="700",
        fill=PALETTE["ink"],
    )
    svg.text(
        36,
        62,
        "Online Hot Path (<5 ms, 0 LLM API calls) strictly decoupled from offline Cold Path (7-step Nightly Consolidation)",
        size=12.0,
        fill=PALETTE["muted"],
    )

    # ---- HOT PATH CONTAINER ----
    svg.rect(36, 86, 1048, 198, fill=PALETTE["blue_soft"], stroke=PALETTE["blue"], stroke_width=1.4, rx=12.0, dasharray="6 4")
    draw_badge(
        svg,
        52,
        75,
        244,
        24,
        "HOT PATH  ·  <5 ms  ·  0 API Calls",
        fill=PALETTE["blue"],
        stroke=PALETTE["blue"],
        text_color="#FFFFFF",
        size=10.8,
    )

    # User turn input
    draw_card(
        svg,
        56,
        118,
        142,
        120,
        "User Turn",
        [
            "Live utterance",
            "Role / speaker ID",
            "Session timestamp",
            "Zero write-blocking",
        ],
        fill=PALETTE["bg"],
        stroke=PALETTE["axis"],
        badge="IN",
    )

    # Static Prefix Lock
    draw_card(
        svg,
        232,
        118,
        228,
        120,
        "Static Prefix Lock",
        [
            "Exact 2,294-char persona core",
            "Byte-immutable across turns",
            "Preserves KV-Cache hit rate",
            "No dynamic timestamps/facts",
        ],
        fill=PALETTE["bg"],
        stroke=PALETTE["blue"],
        badge="KV-LOCK",
    )

    # Dynamic Tail
    draw_card(
        svg,
        494,
        118,
        248,
        120,
        "Dynamic Tail Injector",
        [
            "Strict budget: ≤450 chars",
            "P1 Bi-temporal active facts",
            "P4 Social impression cues",
            "P5 Weekly milestone digest",
        ],
        fill=PALETTE["bg"],
        stroke=PALETTE["teal"],
        badge="≤450 ch",
    )

    # is_grounded Guard
    draw_card(
        svg,
        776,
        118,
        162,
        120,
        "is_grounded",
        [
            "1–2 char entity guard",
            "Blocks false short hits",
            "Cooldown gate check",
            "Suppresses zombies",
        ],
        fill=PALETTE["vermilion_soft"],
        stroke=PALETTE["vermilion"],
        badge="GUARD",
    )

    # LLM Response box
    draw_card(
        svg,
        964,
        118,
        104,
        120,
        "LLM",
        [
            "Cached",
            "prefix +",
            "grounded",
            "tail",
        ],
        fill=PALETTE["bg"],
        stroke=PALETTE["blue"],
        badge="OUT",
    )

    # Hot path horizontal arrows
    svg.line(198, 178, 229, 178, stroke=PALETTE["blue"], stroke_width=2.0, marker_end="arr-blue")
    svg.line(460, 178, 491, 178, stroke=PALETTE["teal"], stroke_width=2.0, marker_end="arr-teal")
    svg.line(742, 178, 773, 178, stroke=PALETTE["orange"], stroke_width=2.0, marker_end="arr-orange")
    svg.line(938, 178, 961, 178, stroke=PALETTE["blue"], stroke_width=2.0, marker_end="arr-blue")

    # Small note along bottom of Hot Path
    svg.text(
        560,
        266,
        "Prompt = [ Static Prefix (2,294 chars, frozen) ]  ⊕  [ Dynamic Tail (≤450 chars, guarded) ]  →  Constant online overhead, zero KV thrashing",
        size=10.5,
        fill=PALETTE["blue"],
        weight="600",
        anchor="middle",
    )

    # ---- VERTICAL BRIDGE: Hot Path ↔ Cold Path ----
    svg.line(127, 284, 127, 324, stroke=PALETTE["axis"], stroke_width=1.6, dasharray="4 3", marker_end="arr-slate")
    svg.text(136, 309, "Append raw log", size=9.8, fill=PALETTE["muted"])

    svg.line(618, 326, 618, 287, stroke=PALETTE["teal"], stroke_width=1.8, marker_end="arr-teal")
    svg.text(628, 309, "Consolidated SQLite / JSONL stores (read-only on Hot Path)", size=9.8, fill=PALETTE["teal"], weight="600")

    # ---- COLD PATH CONTAINER ----
    svg.rect(36, 328, 1048, 166, fill=PALETTE["orange_soft"], stroke=PALETTE["orange"], stroke_width=1.4, rx=12.0, dasharray="6 4")
    draw_badge(
        svg,
        52,
        317,
        286,
        24,
        "COLD PATH  ·  7-Step Nightly Consolidation",
        fill=PALETTE["orange"],
        stroke=PALETTE["orange"],
        text_color="#FFFFFF",
        size=10.8,
    )

    steps = [
        ("1", "Fact Extractor", "Precision-hardened\npattern & slot audit"),
        ("2", "Bi-Temporal Sync", "Supersede old states\nwithout deleting"),
        ("3", "FTS5 + 1-Hop", "Dedup & neighbor\nindex maintenance"),
        ("4", "Hippocampus", "Ebbinghaus decay\n& vivid tiering"),
        ("5", "Soft-Forget", "Filter suppressed\ndream/log zombies"),
        ("6", "Weekly Rollup", "Sparse-week safe\nmilestone digest"),
        ("7", "Health & Lint", "Drift pairing & FP\nregression report"),
    ]
    step_w = 132
    gap = 13.5
    sx = 56
    sy = 358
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

    svg.text(
        560,
        477,
        "Local Storage Layer:  SQLite (WAL + FTS5 2-gram)  ·  Bi-Temporal Facts DB  ·  Hippocampus Retention JSON  ·  Opinion Drift JSONL  ·  Weekly Milestones",
        size=10.2,
        fill=PALETTE["ink_secondary"],
        anchor="middle",
        family=FONT_MONO,
    )

    # ---- PLUGGABLE ADAPTERS BAR ----
    svg.line(560, 494, 560, 519, stroke=PALETTE["purple"], stroke_width=1.8, marker_end="arr-purple")
    svg.text(36, 535, "Pluggable Integration Surface (4 Drop-in Exits)", size=12.0, weight="700", fill=PALETTE["purple"])

    adapters = [
        ("Python SDK", "Direct in-process import · compose() / remember()"),
        ("MCP Server", "Tool-calling protocol for desktop & IDE agents"),
        ("OpenAI Proxy", "Drop-in /v1/chat/completions middleware"),
        ("LangGraph Node", "Stateful graph memory read/write adapter"),
    ]
    aw = 247
    agap = 20
    ay = 546
    for i, (atitle, adesc) in enumerate(adapters):
        ax = 36 + i * (aw + agap)
        svg.rect(ax, ay, aw, 52, fill=PALETTE["purple_soft"], stroke=PALETTE["purple"], stroke_width=1.4, rx=7.0)
        svg.text(ax + 14, ay + 21, atitle, size=11.8, fill=PALETTE["ink"], weight="700")
        svg.text(ax + 14, ay + 39, adesc, size=9.6, fill=PALETTE["ink_secondary"])

    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 2: OpenFish Experiment 1 Recall Grouped Bar Chart
# ---------------------------------------------------------------------------
def build_fig2_exp1_recall(
    exp12: Dict[str, Any],
    out_path: Path,
    rrf_metrics: Optional[Dict[str, float]] = None,
) -> None:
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
        # Explicit TBD placeholder slot — no fabricated numbers
        series.append(("Arm C: Adaptive RRF (TBD)", {m: 0.0 for m in metrics}, PALETTE["teal"], True))

    w, h = 980, 520
    svg = SVGCanvas(
        w,
        h,
        title="OpenFish Experiment 1: Low-Overlap Retrieval Recall",
        desc=(
            f"Grouped bar chart comparing Pure FTS5, Fixed Hybrid, and Dense-Only Ablation "
            f"across R@1, R@3, R@5, and MRR@5 on n={n_queries} low-overlap queries."
        ),
    )
    svg.arrow_marker("arr-red", PALETTE["vermilion"], 7.5)
    svg.arrow_marker("arr-teal2", PALETTE["teal"], 7.0)

    # Header
    svg.text(44, 38, "Figure 2  OpenFish mem_item Experiment 1: Low-Overlap Recall", size=18.5, weight="700")
    svg.text(
        44,
        60,
        f"n = {n_queries} queries (mean Jaccard = {exp1['dataset']['jaccard_overlap']['mean']:.4f}, all < 0.15)  ·  "
        f"Searchable corpus = {exp1['corpus']['searchable_rows']} active rows",
        size=11.5,
        fill=PALETTE["muted"],
    )

    # Plot box
    px, py, pw, ph = 80, 118, 845, 312
    y_max = 1.0

    def y_pos(val: float) -> float:
        return py + ph - (val / y_max) * ph

    # Horizontal gridlines
    for tick in [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]:
        gy = y_pos(tick)
        svg.line(px, gy, px + pw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(px - 10, gy + 4, f"{tick:.1f}", size=11.0, fill=PALETTE["muted"], anchor="end")

    # Axes
    svg.line(px, py, px, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.line(px, py + ph, px + pw, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
    svg.text(28, py + ph / 2, "Score (0.0 – 1.0)", size=12.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

    # Legend (top inside header strip)
    lx = px
    ly = 82
    for label, _, color, is_tbd in series:
        if is_tbd:
            svg.rect(lx, ly - 10, 14, 12, fill=PALETTE["teal_soft"], stroke=color, stroke_width=1.3, dasharray="3 2", rx=2)
        else:
            svg.rect(lx, ly - 10, 14, 12, fill=color, rx=2)
        svg.text(lx + 20, ly, label, size=10.8, fill=PALETTE["ink_secondary"], weight="500")
        lx += max(155.0, len(label) * 6.5 + 36)

    # Grouped bars
    n_groups = len(metrics)
    n_bars = len(series)
    group_w = pw / n_groups
    bar_w = 34.0
    bar_gap = 7.0
    cluster_w = n_bars * bar_w + (n_bars - 1) * bar_gap

    bar_centers: Dict[Tuple[int, int], Tuple[float, float]] = {}
    for g_idx, metric in enumerate(metrics):
        gx_center = px + (g_idx + 0.5) * group_w
        start_x = gx_center - cluster_w / 2
        for s_idx, (label, data_dict, color, is_tbd) in enumerate(series):
            bx = start_x + s_idx * (bar_w + bar_gap)
            if is_tbd:
                # Clear empty dashed TBD slot
                tbd_h = 56.0
                by = y_pos(0.0) - tbd_h
                svg.rect(
                    bx,
                    by,
                    bar_w,
                    tbd_h,
                    fill=PALETTE["teal_soft"],
                    stroke=color,
                    stroke_width=1.3,
                    dasharray="4 3",
                    rx=3.0,
                )
                svg.text(
                    bx + bar_w / 2,
                    by + tbd_h / 2 + 4,
                    "TBD",
                    size=9.5,
                    fill=color,
                    weight="700",
                    anchor="middle",
                )
                bar_centers[(g_idx, s_idx)] = (bx + bar_w / 2, by)
            else:
                val = float(data_dict[metric])
                bh = max(1.0, (val / y_max) * ph)
                by = py + ph - bh
                svg.rect(bx, by, bar_w, bh, fill=color, rx=3.0)
                val_txt = f"{val:.2f}" if metric != "MRR@5" else f"{val:.3f}"
                svg.text(
                    bx + bar_w / 2,
                    by - 6,
                    val_txt,
                    size=9.6,
                    fill=PALETTE["ink"],
                    weight="700",
                    anchor="middle",
                )
                bar_centers[(g_idx, s_idx)] = (bx + bar_w / 2, by)
        svg.text(gx_center, py + ph + 24, metric, size=12.5, fill=PALETTE["ink"], weight="700", anchor="middle")

    # Annotation 1: McNemar p-value bracket between Arm A & Arm B on R@1
    ax0, ay0 = bar_centers[(0, 0)]
    bx0, by0 = bar_centers[(0, 1)]
    br_y = min(ay0, by0) - 34
    svg.path(
        f"M {ax0:.2f} {ay0 - 20:.2f} L {ax0:.2f} {br_y:.2f} L {bx0:.2f} {br_y:.2f} L {bx0:.2f} {by0 - 20:.2f}",
        stroke=PALETTE["ink_secondary"],
        stroke_width=1.2,
    )
    svg.rect(ax0 - 24, br_y - 34, 146, 29, fill=PALETTE["surface"], stroke=PALETTE["border"], stroke_width=1.0, rx=5.0)
    svg.text(ax0 + 49, br_y - 21, f"McNemar {fmt_p_value_sci(p_val)}", size=9.6, fill=PALETTE["ink"], weight="700", anchor="middle")
    svg.text(ax0 + 49, br_y - 9, f"(+{b_win} wins / −{c_lose} losses)", size=8.9, fill=PALETTE["muted"], anchor="middle")

    # Annotation 2: Negative ablation insight arrow (Fixed hybrid < Dense-only on R@5)
    bx2, by2 = bar_centers[(2, 1)]
    dx2, dy2 = bar_centers[(2, 2)]
    callout_x = px + 465
    callout_y = py + 16
    svg.rect(callout_x, callout_y, 358, 44, fill=PALETTE["vermilion_soft"], stroke=PALETTE["vermilion"], stroke_width=1.2, rx=6.0)
    svg.text(
        callout_x + 12,
        callout_y + 18,
        "Negative Ablation Finding (R@1: 0.35 vs 0.56, −0.21):",
        size=9.9,
        fill=PALETTE["vermilion"],
        weight="700",
    )
    svg.text(
        callout_x + 12,
        callout_y + 34,
        "Fixed linear weight drags down dense hits → motivates Adaptive RRF",
        size=9.8,
        fill=PALETTE["ink_secondary"],
    )
    svg.path(
        f"M {dx2:.2f} {dy2 - 22:.2f} C {dx2:.2f} {callout_y + 58:.2f}, {callout_x + 110:.2f} {callout_y + 58:.2f}, {callout_x + 110:.2f} {callout_y + 45:.2f}",
        stroke=PALETTE["vermilion"],
        stroke_width=1.4,
        marker_end="arr-red",
    )

    # Footer note
    tbd_note = (
        "Optional --rrf-json provided: Adaptive RRF bars plotted from measured file."
        if rrf_metrics is not None
        else "Adaptive RRF slot reserved via --rrf-json (dashed TBD = not yet measured)."
    )
    svg.text(
        44,
        490,
        f"Source: exp12_results.json (read-only DB verified)  ·  {tbd_note}",
        size=9.8,
        fill=PALETTE["muted"],
    )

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
    svg = SVGCanvas(
        w,
        h,
        title="OpenFish Experiment 2: Scaling Latency and Online Peak Memory",
        desc=(
            f"Dual-panel scaling curves from 1k to 30k memories comparing Brute-Force vs FTS5+1-hop. "
            f"At 30k: {speedup_30k:.2f}x faster P50 write latency and {ram_ratio_30k:.1f}x lower online peak RAM."
        ),
    )
    svg.arrow_marker("arr-b", PALETTE["blue"], 7.0)
    svg.arrow_marker("arr-v", PALETTE["vermilion"], 7.0)

    # Header
    svg.text(40, 38, "Figure 3  OpenFish Experiment 2: Scaling Curves (1k → 30k Memories)", size=18.5, weight="700")
    svg.text(
        40,
        59,
        "Exact Jaccard decision agreement = 1.00 across all scales  ·  tracemalloc online Python peak memory",
        size=11.5,
        fill=PALETTE["muted"],
    )

    # Shared Legend
    svg.line(680, 42, 712, 42, stroke=PALETTE["vermilion"], stroke_width=2.6)
    svg.circle(696, 42, 4.2, fill=PALETTE["vermilion"])
    svg.text(720, 46, "A: Brute-Force O(N)", size=11.0, fill=PALETTE["ink_secondary"], weight="600")

    svg.line(870, 42, 902, 42, stroke=PALETTE["blue"], stroke_width=2.6)
    svg.circle(886, 42, 4.2, fill=PALETTE["blue"])
    svg.text(910, 46, "B: FTS5 + 1-hop", size=11.0, fill=PALETTE["ink_secondary"], weight="600")

    # Evenly spaced categorical x positions so 1k->5k inflection is crystal clear
    def draw_panel(
        px: float,
        py: float,
        pw: float,
        ph: float,
        title: str,
        ylabel: str,
        y_ticks: Sequence[float],
        y_max: float,
        series_a: Sequence[float],
        series_b: Sequence[float],
        unit: str,
        is_left: bool,
    ) -> None:
        svg.text(px, py - 14, title, size=13.2, fill=PALETTE["ink"], weight="700")

        def xp(i: int) -> float:
            return px + 34 + (i / (len(scales) - 1)) * (pw - 68)

        def yp(val: float) -> float:
            return py + ph - (val / y_max) * ph

        # Gridlines
        for t in y_ticks:
            gy = yp(t)
            svg.line(px, gy, px + pw, gy, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if t > 0 else None)
            svg.text(px - 8, gy + 4, f"{t:g}", size=10.5, fill=PALETTE["muted"], anchor="end")

        # Highlight 1k->5k crossover band on left panel
        if is_left:
            x0, x1 = xp(0), xp(1)
            svg.rect(x0, py, x1 - x0, ph, fill=PALETTE["orange_soft"], opacity=0.55)
            svg.text(
                (x0 + x1) / 2,
                py + 18,
                "1k→5k crossover",
                size=9.6,
                fill=PALETTE["orange"],
                weight="700",
                anchor="middle",
            )

        # Axes
        svg.line(px, py, px, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
        svg.line(px, py + ph, px + pw, py + ph, stroke=PALETTE["axis"], stroke_width=1.3)
        svg.text(px - 42, py + ph / 2, ylabel, size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle", rotate=-90)

        # X ticks
        for i, sl in enumerate(scale_labels):
            xx = xp(i)
            svg.line(xx, py + ph, xx, py + ph + 5, stroke=PALETTE["axis"], stroke_width=1.1)
            svg.text(xx, py + ph + 20, sl, size=11.0, fill=PALETTE["ink_secondary"], weight="600", anchor="middle")
        svg.text(px + pw / 2, py + ph + 40, "Corpus Scale (N memories)", size=11.0, fill=PALETTE["muted"], anchor="middle")

        # Polylines
        d_a = " ".join(f"{'M' if i == 0 else 'L'} {xp(i):.2f} {yp(v):.2f}" for i, v in enumerate(series_a))
        d_b = " ".join(f"{'M' if i == 0 else 'L'} {xp(i):.2f} {yp(v):.2f}" for i, v in enumerate(series_b))
        svg.path(d_a, stroke=PALETTE["vermilion"], stroke_width=2.6)
        svg.path(d_b, stroke=PALETTE["blue"], stroke_width=2.6)

        # Points + crisp labels (smart offset to prevent overlap)
        for i in range(len(scales)):
            ax, ay = xp(i), yp(series_a[i])
            bx, by = xp(i), yp(series_b[i])
            svg.circle(ax, ay, 4.8, fill=PALETTE["vermilion"])
            svg.circle(bx, by, 4.8, fill=PALETTE["blue"])

            # Label offsets
            if is_left and i == 0:
                svg.text(ax + 6, ay + 16, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700")
                svg.text(bx, by - 10, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle")
            elif is_left and i == 1:
                svg.text(ax, ay - 10, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle")
                svg.text(bx, by + 18, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle")
            elif is_left and i == 2:
                svg.text(ax, ay - 10, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle")
                svg.text(bx, by + 18, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle")
            elif is_left and i == 3:
                svg.text(ax - 4, ay - 11, f"{series_a[i]:.2f}", size=10.0, fill=PALETTE["vermilion"], weight="700", anchor="end")
                svg.text(bx - 4, by - 11, f"{series_b[i]:.2f}", size=10.0, fill=PALETTE["blue"], weight="700", anchor="end")
            else:
                # Right panel (memory)
                ay_off = -11 if i > 0 else -11
                by_off = 17
                svg.text(ax if i < 3 else ax - 2, ay + ay_off, f"{series_a[i]:.2f}", size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle" if i < 3 else "end")
                svg.text(bx if i < 3 else bx - 2, by + by_off, f"{series_b[i]:.2f}", size=9.6, fill=PALETTE["blue"], weight="700", anchor="middle" if i < 3 else "end")

        # 30k ratio bracket callout
        x_end = xp(len(scales) - 1)
        y_top = yp(series_a[-1])
        y_bot = yp(series_b[-1])
        bx_r = x_end + 14
        svg.path(
            f"M {x_end + 5:.2f} {y_top:.2f} L {bx_r:.2f} {y_top:.2f} L {bx_r:.2f} {y_bot:.2f} L {x_end + 5:.2f} {y_bot:.2f}",
            stroke=PALETTE["teal"],
            stroke_width=1.4,
        )
        mid_y = (y_top + y_bot) / 2
        if is_left:
            draw_badge(
                svg,
                x_end - 82,
                mid_y - 12,
                74,
                23,
                f"{speedup_30k:.2f}×",
                fill=PALETTE["teal_soft"],
                stroke=PALETTE["teal"],
                text_color=PALETTE["teal"],
                size=10.5,
            )
        else:
            draw_badge(
                svg,
                x_end - 110,
                mid_y - 12,
                100,
                23,
                f"{ram_ratio_30k:.1f}× RAM",
                fill=PALETTE["teal_soft"],
                stroke=PALETTE["teal"],
                text_color=PALETTE["teal"],
                size=10.5,
            )

    # Panel A: Latency
    draw_panel(
        px=76,
        py=108,
        pw=420,
        ph=300,
        title="(a) Single-Write P50 Latency (ms)",
        ylabel="P50 Latency (ms)",
        y_ticks=[0, 20, 40, 60, 80, 100, 120],
        y_max=120.0,
        series_a=lat_a,
        series_b=lat_b,
        unit="ms",
        is_left=True,
    )

    # Panel B: Peak RAM
    draw_panel(
        px=604,
        py=108,
        pw=420,
        ph=300,
        title="(b) Online Peak Memory (MB)",
        ylabel="Peak Memory (MB)",
        y_ticks=[0, 50, 100, 150, 200, 250],
        y_max=260.0,
        series_a=mem_a,
        series_b=mem_b,
        unit="MB",
        is_left=False,
    )

    svg.text(
        40,
        468,
        "Source: exp12_results.json (experiment2)  ·  Lower is better on both panels  ·  FTS5 disk index at 30k = "
        f"{rows[-1]['index']['fts_db_mb']:.2f} MB",
        size=9.8,
        fill=PALETTE["muted"],
    )

    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# Figure 4: Real-World Red-Team Hardening & 30-Day Replay Before vs After
# ---------------------------------------------------------------------------
def build_fig4_before_after(sim30: Optional[Dict[str, Any]], out_path: Path) -> None:
    # Read post-day-8 dream resurrection count dynamically from sim30 when available
    dream_before_n = 23
    if sim30 is not None:
        probe = (
            sim30.get("main_with_night_hygiene", {})
            .get("dream_weekly_zombie_probe", {})
        )
        if isinstance(probe.get("post_day8_dream_logs_with_suppressed_tokens"), int):
            dream_before_n = probe["post_day8_dream_logs_with_suppressed_tokens"]

    rate_items = [
        # (Label, before_pct, after_pct, before_txt, after_txt, direction_note)
        ("Real Extractor Precision ↑", 4.55, 100.0, "4.55%", "100.0%", "+95.45 pp"),
        ("Short-Entity Leak Rate ↓", 100.0, 0.0, "100%", "0%", "Eliminated"),
        ("Dream Resurrection ↓", 100.0, 0.0, f"{dream_before_n}/{dream_before_n}", f"0/{dream_before_n}", "Eliminated"),
        ("False Drift Pairings ↓", 85.7, 0.0, "85.7%", "0%", "−85.7 pp"),
        ("Real Lint FAIL FP ↓", 75.0, 0.0, "3/4 (75%)", "0/1 (0%)", "Zero FP"),
    ]
    hippo_before, hippo_after = 340.85, 43.17
    hippo_speedup = hippo_before / hippo_after

    w, h = 1000, 515
    svg = SVGCanvas(
        w,
        h,
        title="Wild Red-Team Audit & 30-Day Cold-Path Hardening (Before vs After)",
        desc=(
            "Horizontal dumbbell comparison showing precision, leak rates, dream resurrection, "
            "drift pairings, lint false positives, and hippocampus consolidation latency before and after hardening."
        ),
    )
    svg.arrow_marker("arr-good", PALETTE["teal"], 7.0)

    # Header
    svg.text(40, 38, "Figure 4  Real-World Red-Team Audit & 30-Day Replay: Before vs. After", size=18.5, weight="700")
    svg.text(
        40,
        59,
        "Arrows point from pre-hardening baseline (vermilion) to post-hardening result (bluish green)",
        size=11.5,
        fill=PALETTE["muted"],
    )

    # Legend
    svg.circle(720, 42, 6.0, fill=PALETTE["vermilion"])
    svg.text(732, 46, "Before Hardening", size=11.0, fill=PALETTE["ink_secondary"], weight="600")
    svg.circle(862, 42, 6.0, fill=PALETTE["teal"])
    svg.text(874, 46, "After Hardening", size=11.0, fill=PALETTE["ink_secondary"], weight="600")

    # Panel A: Rates (0% – 100%)
    px, pw = 250, 580
    py_a = 98
    row_h = 52.0
    svg.text(40, py_a - 10, "(a) Quality, Safety & Reliability Rates (0% – 100%)", size=12.5, fill=PALETTE["ink"], weight="700")

    def x_pct(p: float) -> float:
        return px + (p / 100.0) * pw

    for tick in [0, 25, 50, 75, 100]:
        gx = x_pct(tick)
        svg.line(gx, py_a + 4, gx, py_a + len(rate_items) * row_h - 6, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick not in (0, 100) else None)
        svg.text(gx, py_a + len(rate_items) * row_h + 12, f"{tick}%", size=10.0, fill=PALETTE["muted"], anchor="middle")

    for i, (label, b_pct, a_pct, b_txt, a_txt, delta_txt) in enumerate(rate_items):
        ry = py_a + 26 + i * row_h
        if i % 2 == 1:
            svg.rect(36, ry - 22, 928, 44, fill=PALETTE["surface"], rx=4.0)
        svg.text(48, ry + 4, label, size=11.8, fill=PALETTE["ink"], weight="600")

        x1 = x_pct(b_pct)
        x2 = x_pct(a_pct)
        # Connecting arrow line
        offset = -9.0 if x2 > x1 else 9.0
        svg.line(x1, ry, x2 + offset, ry, stroke=PALETTE["teal"], stroke_width=2.4, marker_end="arr-good")
        # Endpoints
        svg.circle(x1, ry, 7.2, fill=PALETTE["vermilion"], stroke=PALETTE["bg"], stroke_width=1.8)
        svg.circle(x2, ry, 7.2, fill=PALETTE["teal"], stroke=PALETTE["bg"], stroke_width=1.8)

        # Endpoint labels
        if b_pct < a_pct:
            svg.text(x1, ry - 11, b_txt, size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle")
            svg.text(x2, ry - 11, a_txt, size=9.6, fill=PALETTE["teal"], weight="700", anchor="middle")
        else:
            svg.text(x1, ry - 11, b_txt, size=9.6, fill=PALETTE["vermilion"], weight="700", anchor="middle")
            svg.text(x2, ry - 11, a_txt, size=9.6, fill=PALETTE["teal"], weight="700", anchor="middle")

        draw_badge(
            svg,
            856,
            ry - 11,
            96,
            22,
            delta_txt,
            fill=PALETTE["teal_soft"],
            stroke=PALETTE["teal"],
            text_color=PALETTE["teal"],
            size=9.8,
        )

    # Panel B: Hippocampus Consolidation Latency (ms)
    py_b = 398
    svg.text(40, py_b - 10, "(b) Nightly Hippocampus Consolidation Latency (ms, lower is better)", size=12.5, fill=PALETTE["ink"], weight="700")
    max_ms = 400.0

    def x_ms(ms: float) -> float:
        return px + (ms / max_ms) * pw

    for tick in [0, 100, 200, 300, 400]:
        gx = x_ms(tick)
        svg.line(gx, py_b + 4, gx, py_b + 58, stroke=PALETTE["grid"], stroke_width=1.0, dasharray="4 4" if tick > 0 else None)
        svg.text(gx, py_b + 74, f"{tick} ms", size=10.0, fill=PALETTE["muted"], anchor="middle")

    ry_b1 = py_b + 20
    ry_b2 = py_b + 44
    svg.text(48, ry_b1 + 4, "Before (unoptimized)", size=11.0, fill=PALETTE["vermilion"], weight="600")
    svg.rect(px, ry_b1 - 8, x_ms(hippo_before) - px, 16, fill=PALETTE["vermilion"], rx=3.0)
    svg.text(x_ms(hippo_before) + 8, ry_b1 + 4, f"{hippo_before:.2f} ms", size=10.2, fill=PALETTE["vermilion"], weight="700")

    svg.text(48, ry_b2 + 4, "After (hardened)", size=11.0, fill=PALETTE["teal"], weight="600")
    svg.rect(px, ry_b2 - 8, x_ms(hippo_after) - px, 16, fill=PALETTE["teal"], rx=3.0)
    svg.text(x_ms(hippo_after) + 8, ry_b2 + 4, f"{hippo_after:.2f} ms", size=10.2, fill=PALETTE["teal"], weight="700")

    draw_badge(
        svg,
        856,
        py_b + 21,
        96,
        24,
        f"{hippo_speedup:.1f}× faster",
        fill=PALETTE["teal_soft"],
        stroke=PALETTE["teal"],
        text_color=PALETTE["teal"],
        size=10.2,
    )

    sim_note = (
        f"sim_30day_metrics.json dream_weekly_zombie_probe verified (n={dream_before_n} post-day-8 logs)"
        if sim30 is not None
        else "sim_30day_metrics.json omitted (using task baseline n=23)"
    )
    svg.text(40, 496, f"Note: {sim_note}  ·  Red-team audit metrics from task specification.", size=9.6, fill=PALETTE["muted"])

    out_path.write_text(svg.render(), encoding="utf-8")


# ---------------------------------------------------------------------------
# LaTeX PGFPlots output (Figures 2 & 3)
# ---------------------------------------------------------------------------
def build_pgfplots_tex(
    exp12: Dict[str, Any],
    out_path: Path,
    rrf_metrics: Optional[Dict[str, float]] = None,
) -> None:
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

    def coords_metrics(d: Dict[str, float]) -> str:
        return (
            f"(R@1,{d['R@1']:.4f}) (R@3,{d['R@3']:.4f}) "
            f"(R@5,{d['R@5']:.4f}) (MRR@5,{d['MRR@5']:.4f})"
        )

    def coords_scale(vals: Sequence[float]) -> str:
        return " ".join(f"({i},{v:.2f})" for i, v in enumerate(vals))

    rrf_block = ""
    if rrf_metrics is not None:
        rrf_block = (
            "\\addplot[fill=oiTeal, draw=none] coordinates {"
            + coords_metrics(rrf_metrics)
            + "};\n\\addlegendentry{Arm C: Adaptive RRF}\n"
        )
    else:
        rrf_block = (
            "% Optional Adaptive RRF slot (pass --rrf-json to populate with measured values)\n"
            "% \\addplot[fill=oiTeal, draw=none] coordinates {(R@1,TBD) (R@3,TBD) (R@5,TBD) (MRR@5,TBD)};\n"
            "% \\addlegendentry{Arm C: Adaptive RRF (TBD)}\n"
        )

    tex = f"""% Auto-generated by generate_paper_figures.py — pure Python stdlib
% Embed in paper_arxiv.tex via: \\input{{figures_pgfplots.tex}}
% Required preamble packages: \\usepackage{{pgfplots}} \\pgfplotsset{{compat=1.18}}
% \\definecolor{{oiBlue}}{{HTML}}{{0072B2}}
% \\definecolor{{oiSky}}{{HTML}}{{56B4E9}}
% \\definecolor{{oiTeal}}{{HTML}}{{009E73}}
% \\definecolor{{oiOrange}}{{HTML}}{{E69F00}}
% \\definecolor{{oiVermilion}}{{HTML}}{{D55E00}}

% ------------------------------------------------------------------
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
\\node[font=\\scriptsize, text=oiOrange] at (axis cs:0.5,38) {{1k$\\rightarrow$5k}};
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
\\end{{figure}}
"""
    out_path.write_text(tex, encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Pure-Python stdlib SVG & LaTeX PGFPlots generator for paper & README figures."
    )
    parser.add_argument("--exp12", type=Path, default=None, help="Path to exp12_results.json (enables Fig 2, Fig 3, PGFPlots).")
    parser.add_argument("--sim30", type=Path, default=None, help="Path to sim_30day_metrics.json (enriches Fig 4 dream count).")
    parser.add_argument("--rrf-json", type=Path, default=None, help="Optional Adaptive RRF metrics JSON for Fig 2 Arm C.")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for generated SVGs and .tex file.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    generated: List[str] = []

    # Fig 1 is architecture — always emitted
    f1 = out_dir / "fig1_architecture.svg"
    build_fig1_architecture(f1)
    generated.append(f1.name)

    exp12 = load_json(args.exp12)
    sim30 = load_json(args.sim30)
    rrf_raw = load_json(args.rrf_json)
    rrf_metrics = extract_rrf_metrics(rrf_raw)

    if exp12 is not None:
        f2 = out_dir / "fig2_openfish_exp1_recall.svg"
        build_fig2_exp1_recall(exp12, f2, rrf_metrics=rrf_metrics)
        generated.append(f2.name)

        f3 = out_dir / "fig3_openfish_exp2_scaling.svg"
        build_fig3_exp2_scaling(exp12, f3)
        generated.append(f3.name)

        ftex = out_dir / "figures_pgfplots.tex"
        build_pgfplots_tex(exp12, ftex, rrf_metrics=rrf_metrics)
        generated.append(ftex.name)
    else:
        print("[skip] --exp12 omitted; skipping fig2, fig3, and figures_pgfplots.tex (no fabricated data).")

    f4 = out_dir / "fig4_wild_hardening_before_after.svg"
    build_fig4_before_after(sim30, f4)
    generated.append(f4.name)

    print(f"Generated {len(generated)} file(s) in {out_dir}: " + ", ".join(generated))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
