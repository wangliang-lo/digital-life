# Xiaoyu — Pluggable 0-API Biomimetic Memory Engine (`v0.2.2`)

`Python 3.10+` · `Zero Dependencies (Stdlib + SQLite)` · `526 Python + 13 Node Tests Passing (539 Total)` · `Quad-Gate CI` · `Technical Report & Reproducible Benchmarks` · `License: MIT`

> **EN:** A pluggable, zero-API-cost biomimetic memory kernel that preserves a living companion persona (biological rhythm, emotional residue, Ebbinghaus forgetting, dreams, anti-AI-smell) while addressing four production failure modes: KV-cache prefix stability (`-86.7%` modeled), bilingual grounding (`60/60 = 100%`), polarity-safe bitemporal updates (`0%` false merges), and the **real-world Recall Cliff / hallucination avalanche** on 53 days of logs—cutting write-path LLM calls by **`86.0%`** while suppressing false writes from **`28 FP (Acc 0.68)`** to **`5 FP (Acc 0.89)`** (`p = 1.94e-5`).  
> **ZH:** 面向长期陪伴与个性化 Agent 的可插拔 **仿生记忆内核**——保留激素节律、情绪余波、四态遗忘与梦境的「活人感」，同时直面真实 53 天对话暴露的核心发现：**结构化生平事实抽取遭遇 Recall Cliff（`0.867 → 0.100`，9/10 珍贵记忆是开放式关系锚点），而放开全量 LLM 抽开放关系会引发幻觉雪崩（`28 FP, Acc 0.68`），确定性门控可将其显著压制（`p < 2e-5`）**；配套 KV-Cache 静态前缀锁、60/60 双语防污染与 0% 极性反转误并，纯标准库零依赖，附原生 Node.js / OpenFish v2 AI 交接套件。

---

## Core Advantages at a Glance / 五大核心优点

1. **Persona-Preserving Biomimetic Soul（不杀死人格的活人感）**: 5-class decaying emotional residue (`hurt / warm / annoyed / amused / groggy`, zero numeric scores shown to the LLM), Ebbinghaus four-state decay (`detail → summary → ghost → dormant`), dream consolidation, 6-hour phrase cooldown, and 58-rule anti-AI-smell linting (`P50 = 11.0 chars/bubble` stable across 53 real days).
2. **Dual-Track Memory（双轨记忆：情景叙事 + 双时态状态与关系锚点）**: Episodic narrative `books` + offline hippocampus preserve open-ended relational rituals (codewords, inside jokes, shared vows), while `bitemporal_facts` + `hasPolarityConflict` seals superseded life updates (`13.33% → 0.00%` fatal conflict merges).
3. **Deterministic Gate Against Hallucination Avalanche & Cost Waste（确定性门控压制幻觉雪崩与调用成本）**: Static Prefix Lock + `≤450`-char dynamic tail + deferred `redact_queue` yields **`91.7%` cached prefix tokens (`-86.68%` DeepSeek / `-58.77%` OpenAI modeled input cost)**; on real 53-day Holdout-100 (`qwen2.5:14b`), `S2_cascade_balanced` cuts **`86.0%` LLM calls (`100 → 14`)** and reduces false positives from **`28 → 5`** (**`Acc 0.89 vs 0.68`, `F1 0.421 vs 0.273`, exact McNemar `p = 1.94e-5`**).
4. **Memory Immune System（防污染 + 防梦境诈尸 + 隐私隔离）**: Bilingual `is_grounded()` blocks external webpage/tool snippets & short entities (`Go`, `K8s`, `CLI`, `枫`) at **60/60 (`100.0%`, Wilson 95% CI `[0.9398, 1.0]`)**; soft-forgotten memories never resurrect in dreams or hippocampus links (`0%`) and stay auditable/restorable; strict owner/guest isolation.
5. **Zero-Dependency Pluggable Ecosystem（纯标准库零依赖、7 种即插即用）**: Completely decoupled from host UI/hormone modules—plug in via `pip install -e packages/biomimetic_memory`, 2-line `BiomimeticOpenAIWrapper`, MCP Server (6 tools), OpenAI Proxy, FastAPI ASGI Middleware, HTTP Webhook + Docker, LangGraph Store, or our **AI-agent-ready [OpenFish v2 Node/TS PR Kit](benchmarks/openfish_v2/openfish_v2_pr_kit/)**.

---

## Why Biomimetic Memory? (The Real-World Failure Mode)

Treating a long-term companion like a generic profile-slot RAG chatbot breaks in ways synthetic benchmarks miss:

1. **The Recall Cliff (`0.867 → 0.100`)**: On 100 real human-labeled turns from 53 days of logs (local `qwen2.5:14b`), narrow biographical extraction (`bio`) collapsed from `0.867` to **`0.100` recall** because **9 out of 10 treasured memories are open-ended relational anchors** (codewords, inside jokes, shared vows), not fixed profile fields.
2. **The All-LLM Hallucination Avalanche (`28 FP, Acc = 0.68`)**: Widening the prompt to `dual_track` relational extraction raised recall **6× (`0.100 → 0.600`)**, but running the 14B LLM on every turn flooded memory with **28 false positives** (`Acc = 0.68, P = 0.176, F1 = 0.273`). Deterministic gating fixes this:
   - `S2_cascade_balanced` (`14` calls, `-86.0%`): **`Acc = 0.89`, `F1 = 0.421`** vs `S0_all_llm` (`23 vs 2`, exact McNemar **`p = 1.94e-5`**).
   - `S1_pure_rules` (`0` calls, `-100%`): **`Acc = 0.92`, `P = 1.000`, `F1 = 0.333`** vs `S0_all_llm` (`28 vs 4`, exact McNemar **`p = 1.93e-5`**).
   - **Honest statistical caveat**: On this `n_pos = 10` sample, **`S2_cascade_balanced` vs `S1_pure_rules` is NOT statistically significant (`2 vs 5`, `p = 0.453`)** and their Wilson 95% CIs overlap. Expanding the labeled positive set to 50–100 turns is our explicit next step.
3. **Cache Busting & Polarity Merges**: Injecting clocks or dynamic snippets at the top of `system` invalidates KV-cache prefixes on every turn, while dense cosine dedup alone falsely merges polarity flips (**`13.33%` → `0.00%`** with our conflict guard in Exp 2B).

---

## 60-Second Pluggable Matrix (`Pluggable Everywhere`)

Zero lock-in to any UI shell, graph database, or cloud memory vendor:

| Integration Mode | Entry Point / Command | Target Host | Extra Deps |
|---|---|---|---|
| **2-Line OpenAI Wrapper & Bot/ASGI Adapters** | `from biomimetic_memory.adapters import BiomimeticOpenAIWrapper, BiomimeticBotPlugin, BiomimeticASGIMiddleware` | Any OpenAI-compatible client / Bot / FastAPI | None (stdlib + SQLite) |
| **Standalone Package** | `pip install -e packages/biomimetic_memory && biomimetic-doctor` | Reusable library / CI | None |
| **MCP Server (6 Tools)** | Expose `to_mcp_tool_schemas()` (incl. `biomimetic_enqueue_redaction`) | Claude Desktop / Cursor / MCP Hosts | None |
| **OpenAI-Compatible Proxy** | Intercept `/v1/chat/completions` with `before_reply` / `after_reply` | SillyTavern / LLM gateways | None |
| **HTTP Webhook + Docker** | `docker/biomimetic_webhook/` containerized REST bridge | Go / Rust / JS / QQ / Telegram bots | Docker (optional) |
| **LangGraph Store Adapter** | Plug `before_reply` / `after_reply` into graph state nodes | LangGraph / Agent workflows | None |
| **OpenFish Node/TS PR Kit (AI-Agent Ready)** | [`benchmarks/openfish_v2/openfish_v2_pr_kit/`](benchmarks/openfish_v2/openfish_v2_pr_kit/) (`README.md` + `AGENT_HANDOFF.md`) | TypeScript / Node v22+/v26 (`node:sqlite`) | Zero `npm install` |

**Interactive Offline Sandbox Inspector (1 line, 0 API cost):**

```bash
python chat_bridge/tools/biomimetic_inspector_ui.py
```

---

## Holdout-100 Real Dirty-Data Breakdown (`dual_track`, `qwen2.5:14b`, `N = 100`, `n_pos = 10`)

Source artifact: [`HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md`](benchmarks/holdout_dirty/HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md) · [`holdout_dirty_dual_track_results.json`](benchmarks/holdout_dirty/holdout_dirty_dual_track_results.json)

| Strategy | LLM Calls | TP / FP / FN / TN | Acc | Precision | Recall | F1 |
|---|---:|---|---:|---:|---:|---:|
| `S0_all_llm` | 100 (`0.0%` cut) | `6 / 28 / 4 / 62` | **0.68** | 0.176 | 0.600 | 0.273 |
| `S1_pure_rules` | 0 (`-100.0%`) | `2 / 0 / 8 / 90` | **0.92** | 1.000 | 0.200 | 0.333 |
| `S2_cascade_balanced` | 14 (`-86.0%`) | `4 / 5 / 6 / 85` | **0.89** | 0.444 | 0.400 | 0.421 |
| `S2_cascade_recall` | 65 (`-35.0%`) | `6 / 26 / 4 / 64` | **0.70** | 0.188 | 0.600 | 0.286 |

**All 5 Exact McNemar Two-Sided Paired Tests (Accuracy):**

| Comparison (A vs B) | A-only / B-only | Two-sided `p` | Interpretation |
|---|---:|---:|---|
| `S2_cascade_balanced` vs `S0_all_llm` | `23 / 2` | **`1.94e-5`** | Significant (`S2_balanced` wins) |
| `S1_pure_rules` vs `S0_all_llm` | `28 / 4` | **`1.93e-5`** | Significant (`S1` wins) |
| **`S2_cascade_balanced` vs `S1_pure_rules`** | **`2 / 5`** | **`0.453`** | **Not significant** (`n_pos = 10`, Wilson 95% CIs overlap) |
| `S2_cascade_recall` vs `S0_all_llm` | `2 / 0` | `0.500` | Not significant |
| `S2_cascade_recall` vs `S1_pure_rules` | `4 / 26` | `5.9e-5` | Significant (`S1` wins over `S2_recall`) |

*Trap FP note:* All four strategies recorded `0/3` trap false positives (`0.0%`, Wilson 95% CI `[0.0%, 56.1%]`) on the `quote_or_forward` traps in this set. Because `n_pos = 10`, our next milestone is expanding the human-labeled positive set to **50–100 positive turns** before drawing any claim separating `S2_cascade_balanced` from `S1_pure_rules`.

### Holdout-200 Public Reproducible Expansion (`dual_track`, `qwen2.5:14b`, `N = 200`, `n_pos = 25`, `traps = 4`)

**Public 0-residual sanitized dataset now included in-repo:** [`holdout_200_public_sanitized.jsonl`](benchmarks/holdout_dirty/holdout_200_public_sanitized.jsonl) · [`SANITIZE_AUDIT_200.json`](benchmarks/holdout_dirty/SANITIZE_AUDIT_200.json) · [`HOLDOUT_DIRTY_200_REPORT.md`](benchmarks/holdout_dirty/HOLDOUT_DIRTY_200_REPORT.md) · [`holdout_dirty_200_results.json`](benchmarks/holdout_dirty/holdout_dirty_200_results.json)

| Strategy | LLM Calls | TP / FP / FN / TN | Acc (95% CI) | Precision | Recall | F1 | Trap FP% |
|---|---:|---|---|---:|---:|---:|---:|
| `S0_all_llm` | 200 (`0.0%` cut) | `19 / 54 / 6 / 121` | **0.700** `[0.633, 0.759]` | 0.260 | 0.760 | 0.388 | `0.0%` (`0/4`) |
| `S1_pure_rules` | 0 (`-100.0%`) | `3 / 0 / 22 / 175` | **0.890** `[0.839, 0.926]` | 1.000 | 0.120 | 0.214 | `0.0%` (`0/4`) |
| `S2_cascade_balanced` | 38 (`-81.0%`) | `8 / 9 / 17 / 166` | **0.870** `[0.816, 0.910]` | 0.471 | 0.320 | 0.381 | `0.0%` (`0/4`) |
| `S2_cascade_recall` | 152 (`-24.0%`) | `18 / 51 / 7 / 124` | **0.710** `[0.644, 0.768]` | 0.261 | 0.720 | 0.383 | `0.0%` (`0/4`) |

- **2× scale replication (Exact McNemar):** `S2_cascade_balanced` vs `S0_all_llm` = **`45 / 11`, `p = 5.38e-6`** (-81.0% LLM calls, -83.3% FP, +17.0 pp Acc, 98.2% F1 parity `0.381` vs `0.388`); `S1_pure_rules` vs `S0_all_llm` = **`54 / 16`, `p = 5.85e-6`**; **`S2_cascade_balanced` vs `S1_pure_rules` = `5 / 9`, `p = 0.424` (still n.s. on overall Acc at `n_pos = 25`, while lifting Recall 2.67× `0.120 → 0.320` and F1 +78% `0.214 → 0.381`)**.
- **Full-corpus reality check:** Across all `5,208` real 53-day traces, traditional biographical state-change cues (`戒了/改喝/跳槽/搬家`) matched only **2 turns** in the entire database, whereas relational anchors & social/preference cues filled 62+ turns.

---

## Verified Benchmark Scorecard (All 9 Datasets)

Every metric below maps directly to a reproducible artifact in this repository. Unexecuted experiments are explicitly marked `[TBD]`.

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
| 9 | **KV-Cache Audit, 53-Day Telemetry & Real Holdout-100** ([`kv_cache`](benchmarks/kv_cache_prefix_audit/kv_cache_prefix_results.json) / [`53d`](benchmarks/longitudinal_53day/growth_53day_telemetry.json) / [`holdout_dual`](benchmarks/holdout_dirty/HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md)) | 100-turn sim; 53d (`5,192` traces); real Holdout-100 | KV-Cache **-86.68%** (DeepSeek) / **-58.77%** (OpenAI) modeled; 53d: **2,738** human turns, `P50=11.0` chars/bubble; **Holdout-100**: `bio` R=`0.100` → `dual_track` R=`0.600`; `S2_balanced` **Acc `0.89`** vs `S0` **`0.68`** (`p=1.94e-5`), `S1` **Acc `0.92`** vs `S0` (`p=1.93e-5`), **`S2_balanced vs S1` `p=0.453` (n.s.)** |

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
- **Pluggable Engine Guide**: [`docs/ARCHITECTURE_PLUGGABLE.md`](docs/ARCHITECTURE_PLUGGABLE.md)
- **OpenFish v2 AI-Agent Handoff Kit**: [`benchmarks/openfish_v2/openfish_v2_pr_kit/README.md`](benchmarks/openfish_v2/openfish_v2_pr_kit/README.md) · [`docs/OPENFISH_FINAL_SEND_PACK.md`](docs/OPENFISH_FINAL_SEND_PACK.md)
- **Competitive Landscape (2026)**: [`docs/COMPETITIVE_LANDSCAPE_2026.md`](docs/COMPETITIVE_LANDSCAPE_2026.md)
- **5-Minute Lightning Talk Script**: [`docs/LIGHTNING_TALK_5MIN_SCRIPT.md`](docs/LIGHTNING_TALK_5MIN_SCRIPT.md)
- **53-Day Replay Spec**: [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md)
- **Technical Report Source (draft, contains `[TBD]` items)**: [`paper/paper_arxiv.tex`](paper/paper_arxiv.tex)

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

- **Small Holdout-100 positive count (`n_pos = 10`)**: While deterministic gating decisively beats `S0_all_llm` (`S2_balanced vs S0`: `23 vs 2, p = 1.94e-5`; `S1 vs S0`: `28 vs 4, p = 1.93e-5`), **`S2_cascade_balanced` vs `S1_pure_rules` is not significant (`2 vs 5, p = 0.453`)** and Wilson 95% CIs overlap. Expanding to 50–100 positive turns is our next benchmark step.
- **Table 4 (53-day 4-arm cloud timeline replay) is `[TBD]`**: See [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md). We do not publish estimated or fabricated replay scores.
- **Private conversation logs are never open-sourced**: Holdout-100 and 53-day raw chat transcripts remain strictly local and private; only aggregate telemetry and synthetic/sanitized benchmark datasets are included.
- **KV-Cache savings are modeled**: Figures in `fig8_kv_cache_prefix_cost.svg` come from a deterministic 64-token block-level prefix-cache simulation, not live provider invoices.
- **Longitudinal confounder disclosure**: Over the 53-day telemetry window (`2026-10-28` to `2026-12-19`), code, prompts, and gating policies were iterated continuously; those curves document production load and stability rather than an unconfounded causal ablation.
- **Conflict-guard recall ceiling**: The lightweight rule guard in Exp 2B reduces fatal polarity false merges to **0.00%**, but detects **40.00%** (`12/30`) of semantic state flips; unseen paraphrases still benefit from a local LLM verifier on the cold path.

## License

Released under the **MIT License**.
