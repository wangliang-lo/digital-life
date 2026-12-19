# Xiaoyu — Pluggable 0-API Biomimetic Memory Engine (`v0.2.0`)

`Python 3.10+` · `Zero Dependencies (Stdlib + SQLite)` · `479 Python + 13 Node Tests Passing` · `arXiv Preprint Ready` · `License: MIT`

> **EN:** A pluggable, zero-API-cost biomimetic memory kernel that protects long-term companion persona, KV-cache prefixes, and privacy boundaries—built on pure Python stdlib + SQLite with native Node.js/TypeScript interop.  
> **ZH:** 面向长期陪伴与个性化 Agent 的可插拔 **0-API 仿生记忆内核**——纯标准库 + SQLite，热路径 `< 5 ms`，原生保护 KV-Cache 静态前缀、防外部污染、防软遗忘复活，并提供零依赖 Node.js/TypeScript PR 验证包。

---

## Why Biomimetic Memory? (30 Seconds)

Treating a long-term companion like a generic RAG chatbot quietly breaks its persona:

1. **Dynamic prompts bust your prefix cache.** Injecting clocks or freshly retrieved fragments at the top of `system` destroys DeepSeek/OpenAI/Anthropic KV-cache hits on every turn.
2. **Naive similarity merges overwrite life updates.** Dense cosine similarity alone falsely merges polarity flips (e.g., *"loves iced americano"* → *"quit iced americano, switched to hot barley tea"*), corrupting memory state (**13.33%** false-merge rate in our Exp 2B benchmark).
3. **90% of cherished companion memories are NOT profile slots.** On a real 53-day longitudinal Holdout-100 evaluation (local `qwen2.5:14b`), both our cascade extractor (`S2_cascade_recall`) and an all-LLM baseline (`S0_all_llm`) achieved **100/100 agreement** (`McNemar p = 1.0`) and **0/89 noise false positives**, yet **recall dropped from `0.867` to `0.100`**. Why? In real human companionship, most treasured memories are **open-ended relational anchors**—shared inside jokes, nicknames, origin stories, and mutual promises—not structured `"favorite_drink"` fields. This quantitatively motivates our **dual-track design**: episodic narrative `books` paired with a structured `bitemporal_facts` ledger.

---

## 60-Second Pluggable Matrix (`Pluggable Everywhere`)

Zero lock-in to any UI shell, graph database, or cloud memory vendor:

| Integration Mode | Entry Point / Command | Target Host | Extra Deps |
|---|---|---|---|
| **Python SDK (3 lines)** | `from biomimetic_sdk import BiomimeticMemoryEngine, to_openai_messages` | Any Python bot / script | None (stdlib + SQLite) |
| **Standalone Package** | `pip install -e packages/biomimetic_memory && biomimetic-doctor` | Reusable library / CI | None |
| **MCP Server (6 Tools)** | Expose `to_mcp_tool_schemas()` to MCP `tools/list` | Claude Desktop / Cursor / MCP Hosts | None |
| **OpenAI-Compatible Proxy** | Intercept `/v1/chat/completions` with `before_reply` / `after_reply` | Existing LLM gateways | None |
| **HTTP Webhook + Docker** | Containerized REST bridge for non-Python stacks | Go / Rust / JS microservices | Docker (optional) |
| **LangGraph Store Adapter** | Plug `before_reply` / `after_reply` into graph state nodes | LangGraph / Agent workflows | None |
| **OpenFish Node/TS PR Kit** | `node --test test_openfish_v2_pr.mjs test_bench_ts_scaling.mjs` | TypeScript / Node v22+/v26 (`node:sqlite`) | Zero `npm install` |

**Interactive Offline Sandbox Inspector (1 line, 0 API cost):**

```bash
python chat_bridge/tools/biomimetic_inspector_ui.py
```

---

## Verified Benchmark Scorecard (All 9 Datasets)

Every metric below maps directly to a reproducible JSON artifact in this repository. Unexecuted experiments are explicitly marked `[TBD]`.

| # | Benchmark & Source Artifact | Scope | Verified Headline Result |
|---:|---|---|---|
| 1 | **In-the-Wild Audit & 30-Day Replay** ([`paper/paper_arxiv.tex`](paper/paper_arxiv.tex), Table 1) | 1,865 human turns | Rule precision **4.55% → 100.0%** (`0` FP); 1–2 char leak **7/7 → 0/7**; dream resurrection **23/23 → 0**; opinion-drift FP **85.7% → 0**; hippocampus **340.85 → 43.17 ms** (**7.9×**) |
| 2 | **Exp 1: Low-Overlap Retrieval** ([`exp12_results.json`](benchmarks/openfish_v2/exp12_results.json)) | `n=100` colloquial ZH (`mean Jaccard=0.0599`) | FTS5 R@1 **0.16** / R@5 **0.38** → Fixed Hybrid (0.55/0.45) R@1 **0.35** / R@5 **0.58** (McNemar `p=3.81e-6`, `0` reg.); Dense-only **0.56** |
| 3 | **Exp 1B: Adaptive RRF Ablation** ([`rrf_ablation_results.json`](benchmarks/openfish_v2/rrf_ablation_results.json)) | `n=150` (`100` low + `50` high overlap) | Low-overlap R@1: A **0.16**, B **0.35**, C **0.56**, D **0.48**, Adaptive E(`α=0.20`) **0.53** / E(`α=0.10`) **0.54**; High-overlap R@1: Dense **0.90** vs Adaptive **0.96**; Combined **0.6800** |
| 4 | **Exp 2: Python SQLite FTS5 Scaling** ([`PAPER_ARTIFACT_GUIDE.md`](docs/PAPER_ARTIFACT_GUIDE.md)) | `1k → 30k` batch-100 | 30k single P50 **103.38 → 16.72 ms** (**6.18×**); batch-100 **10,640.4 → 2,576.8 ms** (**4.13×**); peak RAM **235.81 → 9.92 MB** (**23.8×**); Recall **1.00** |
| 5 | **Exp 2B: Paraphrase vs Polarity Guard** ([`exp2b_paraphrase_results.json`](benchmarks/openfish_v2/exp2b_paraphrase_results.json)) | `n=120` + `1,000` distractors (`bge-small-zh-v1.5`) | Dense-only fatal conflict merge **13.33%** (`4/30`) → Guard **0.00%** (`0/30`); 3-state acc **50.83% → 60.83%** (McNemar `p=0.0075`); Dedup P **1.0000**; Conflict Det. R **40.00%** |
| 6 | **Exp 3: Tiered Write Cascade Pareto** ([`cascade_pareto_results.json`](benchmarks/openfish_v2/cascade_pareto_results.json)) | `n=120`, LIVE `qwen2.5:14b` | `S0_all_cloud_llm`: 120 calls, F1 **0.8837**, Trap FP **20.0%** → `S2_cascade_recall`: **39** calls (**-67.5%**), **-64.64%** tokens, F1 **0.9286**, Trap FP **0.0%** |
| 7 | **Native Node.js V8 Scaling** ([`ts_scaling_results.json`](benchmarks/openfish_v2/openfish_v2_pr_kit/ts_scaling_results.json)) | `Node v26.13.0`, `1k → 30k`, 50 queries | 30k P50 **9.7879 → 0.7582 ms** (**12.91×**); Batch50 **467.271 → 41.783 ms**; Heap Δ **12.3 MB**; Agreement **1.00**; Polarity false merges **0** |
| 8 | **Cross-Persona & Bilingual Grounding** ([`cross_persona_n3`](benchmarks/cross_persona_n3/cross_persona_n3_results.json) / [`bilingual_60`](benchmarks/bilingual_grounding_60/bilingual_grounding_results.json)) | `N=3` personas + `n=60` ZH/EN/mixed | Cross-persona `all_pass=True`, LCP **100%**, Resurrection **0%**, max **P95 = 0.958 ms**; Bilingual grounding **60/60** (`100%`, Wilson 95% CI `[0.9398, 1.0]`), P50 **38.75 µs** |
| 9 | **KV-Cache Audit, 53-Day Telemetry & Holdout-100** ([`kv_cache`](benchmarks/kv_cache_prefix_audit/kv_cache_prefix_results.json) / [`53d`](benchmarks/longitudinal_53day/growth_53day_telemetry.json)) | 100-turn sim; 53 days (`5,192` traces); real Holdout-100 | KV-Cache **-86.68%** (DeepSeek-style 0.1× hit) / **-58.77%** (Anthropic/OpenAI-style 0.5× hit) vs uncached header; 53 days: **2,738** valid human turns, **1,365** `books`; **Holdout-100**: `S2` vs `S0` **100/100** agreement (`p=1.0`), **-34%** calls, **0/89** noise FP, Recall **0.867 → 0.100** |

---

## Architecture & Measured Plots

| Dual Hot/Cold Architecture (`fig1`) | Exp 2B Polarity-Conflict Guard (`fig5`) |
| :---: | :---: |
| ![Architecture](paper/figures/fig1_architecture.svg) | ![Exp 2B Paraphrase vs Conflict](paper/figures/fig5_exp2b_paraphrase_vs_conflict.svg) |

| Exp 3 Live Cascade Pareto Frontier (`fig6`) | 53-Day Real Growth Dynamics (`fig7`) |
| :---: | :---: |
| ![Exp 3 Cascade Pareto](paper/figures/fig6_exp3_cascade_pareto.svg) | ![53-Day Growth Telemetry](paper/figures/fig7_53day_growth_dynamics.svg) |

![KV-Cache Prefix Cost Simulation](paper/figures/fig8_kv_cache_prefix_cost.svg)

---

## Documentation Navigation

- **Reproducibility & Artifact Map**: [`docs/PAPER_ARTIFACT_GUIDE.md`](docs/PAPER_ARTIFACT_GUIDE.md)
- **Whitepaper**: [`docs/BIOMIMETIC_MEMORY_WHITEPAPER.md`](docs/BIOMIMETIC_MEMORY_WHITEPAPER.md)
- **Pluggable Engine Guide**: [`docs/PLUGGABLE_ARCHITECTURE.md`](docs/PLUGGABLE_ARCHITECTURE.md)
- **OpenFish v2 Collaboration Pack**: [`docs/OPENFISH_FINAL_SEND_PACK.md`](docs/OPENFISH_FINAL_SEND_PACK.md)
- **Competitive Landscape (2026)**: [`docs/COMPETITIVE_LANDSCAPE_2026.md`](docs/COMPETITIVE_LANDSCAPE_2026.md)
- **5-Minute Lightning Talk Script**: [`docs/LIGHTNING_TALK_5MIN_SCRIPT.md`](docs/LIGHTNING_TALK_5MIN_SCRIPT.md)
- **53-Day Replay Spec**: [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md)
- **arXiv Preprint Source**: [`paper/paper_arxiv.tex`](paper/paper_arxiv.tex)

---

## Quick Verification

```bash
# 1. Full regression test suite (zero external API required)
python run_tests.py

# 2. Cross-persona generalization suite (N=3)
python benchmarks/cross_persona_n3/bench_cross_persona_n3.py --tools-dir chat_bridge/tools --strict-repo

# 3. Native Node.js PR kit & scaling checks (zero npm install)
node --test benchmarks/openfish_v2/openfish_v2_pr_kit/test_openfish_v2_pr.mjs
```

---

## Honest Limitations & Non-Claims

- **Table 4 (53-day 4-arm cloud timeline replay) is `[TBD]`**: See [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md). We do not publish estimated or fabricated replay scores.
- **Private conversation logs are never open-sourced**: Holdout-100 and 53-day raw chat transcripts remain strictly local and private; only aggregate telemetry and synthetic/sanitized benchmark datasets are included.
- **KV-Cache savings are modeled**: Figures in `fig8_kv_cache_prefix_cost.svg` come from a deterministic 64-token block-level prefix-cache simulation, not live provider invoices.
- **Longitudinal confounder disclosure**: Over the 53-day telemetry window (`2026-10-28` to `2026-12-19`), code, prompts, and gating policies were iterated continuously; those curves document production load and stability rather than an unconfounded causal ablation.
- **Conflict-guard recall ceiling**: The lightweight rule guard in Exp 2B reduces fatal polarity false merges to **0.00%**, but detects **40.00%** (`12/30`) of semantic state flips; unseen paraphrases still benefit from a local LLM verifier on the cold path.

## License

Released under the **MIT License**.
