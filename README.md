# Xiaoyu — Pluggable 0-API Biomimetic Memory Engine (`v0.2.2`)

`Python 3.10+` · `Zero Dependencies (Stdlib + SQLite)` · `499 Python + 13 Node Tests Passing (512 Total)` · `Triple-Gate CI` · `arXiv Preprint Ready` · `License: MIT`

> **EN:** A pluggable, zero-API-cost biomimetic memory kernel that preserves a living companion persona (biological rhythm, emotional residue, Ebbinghaus forgetting, dreams, anti-AI-smell) while solving KV-cache prefix stability (`-86.7%`), bilingual grounding (`60/60 = 100%`), polarity-safe bitemporal updates (`0%` false merges), and dual-track write cascades (`-86.0%` calls, `+54%` relative F1 over All-LLM on real 53-day logs).  
> **ZH:** 面向长期陪伴与个性化 Agent 的可插拔 **仿生记忆内核**——保留激素节律、情绪余波、四态遗忘与梦境的「活人感」，同时攻克长期运行的四大工程顽疾：**KV-Cache 静态前缀锁降本 `-86.7%`、60/60 双语/中英混杂零污染、0% 极性反转误并、真实 53 天对话省 86% LLM 调用且 F1 反超全量 14B `+54%`**，纯标准库零依赖，2 行代码即插即用，并附原生 Node.js / OpenFish v2 AI 交接套件。

---

## Core Advantages at a Glance / 五大核心优点

1. **Persona-Preserving Biomimetic Soul（不杀死人格的活人感）**: 5-class decaying emotional residue (`hurt / warm / annoyed / amused / groggy`, zero numeric scores shown to the LLM), Ebbinghaus four-state decay (`detail → summary → ghost → dormant`), dream consolidation, 6-hour phrase cooldown, and 58-rule anti-AI-smell linting (`P50 = 11.0 chars/bubble` stable across 53 real days).
2. **Dual-Track Memory（双轨记忆：情景叙事 + 双时态状态与关系锚点）**: Episodic narrative `books` + offline hippocampus preserve open-ended relational rituals (codewords, inside jokes, shared vows), while `bitemporal_facts` + `hasPolarityConflict` seals superseded life updates (`13.33% → 0.00%` fatal conflict merges).
3. **Extreme Cost Efficiency（极致省钱还更准）**: Static Prefix Lock + `≤450`-char dynamic tail + deferred `redact_queue` yields **`91.7%` cached prefix tokens (`-86.68%` DeepSeek / `-58.77%` OpenAI simulated input cost)**; balanced dual-track cascade cuts **`86.0%` LLM calls** on real 53-day dirty logs while beating All-LLM F1 **`0.421 vs 0.273` (+54% relative, 2.5× precision)**.
4. **Memory Immune System（防污染 + 防梦境诈尸 + 隐私隔离）**: Bilingual `is_grounded()` blocks external webpage/tool snippets & short entities (`Go`, `K8s`, `CLI`, `枫`) at **60/60 (`100.0%`, `0%` FPR/FNR)**; soft-forgotten memories never resurrect in dreams or hippocampus links (`0%`) and stay auditable/restorable; strict owner/guest isolation.
5. **Zero-Dependency Pluggable Ecosystem（纯标准库零依赖、7 种即插即用）**: Completely decoupled from host UI/hormone modules—plug in via `pip install -e packages/biomimetic_memory`, 2-line `BiomimeticOpenAIWrapper`, MCP Server (6 tools), OpenAI Proxy, FastAPI ASGI Middleware, HTTP Webhook + Docker, LangGraph Store, or our **AI-agent-ready [OpenFish v2 Node/TS PR Kit](benchmarks/openfish_v2/openfish_v2_pr_kit/)**.

---

## Why Biomimetic Memory? (30 Seconds)

Treating a long-term companion like a generic RAG chatbot quietly breaks its persona:

1. **Dynamic prompts bust your prefix cache.** Injecting clocks or freshly retrieved fragments at the top of `system` destroys DeepSeek/OpenAI/Anthropic KV-cache hits on every turn.
2. **Naive similarity merges overwrite life updates.** Dense cosine similarity alone falsely merges polarity flips (e.g., *"loves iced americano"* → *"quit iced americano, switched to hot barley tea"*), corrupting memory state (**13.33%** false-merge rate in our Exp 2B benchmark).
3. **90% of cherished companion memories are NOT profile slots—and naive All-LLM hallucinates in the wild.** On 100 real human-labeled turns from 53 days of logs (local `qwen2.5:14b`), narrow biographical extraction (`bio`) dropped from **`0.867` to `0.100` recall** because 9/10 treasured memories are open-ended relational anchors (codewords, inside jokes, shared vows). Switching to our **dual-track** relational prompt + wrapper stripping raised recall **6× (`0.100 → 0.600`)**, while exposing an all-LLM hallucination avalanche (**28 FP, `P = 0.176, F1 = 0.273`**). Our balanced cascade (`S2_cascade_balanced`) acted as a precision filter—cutting **86.0% of LLM calls (`100 → 14`)** while beating All-LLM F1 (**`0.421 vs 0.273`**, **2.5× precision**, `0.0%` trap FP)—and even our 0-API rules (`S1`) beat 100-call 14B LLM (`F1 0.333 vs 0.273`, `P = 1.000`, `p = 5.9e-5`).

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
| 9 | **KV-Cache Audit, 53-Day Telemetry & Real Holdout-100 (`bio → dual_track`)** ([`kv_cache`](benchmarks/kv_cache_prefix_audit/kv_cache_prefix_results.json) / [`53d`](benchmarks/longitudinal_53day/growth_53day_telemetry.json) / [`holdout_dual`](benchmarks/holdout_dirty/HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md)) | 100-turn sim; 53d (`5,192` traces); real Holdout-100 (`qwen2.5:14b`) | KV-Cache **-86.68%** (DeepSeek) / **-58.77%** (OpenAI); 53d: **2,738** human turns, `P50=11.0` chars/bubble; **Holdout-100**: `bio` R=`0.100` → `dual_track` R=`0.600` (6×); `S2_balanced` **-86.0%** calls (`14/100`), **F1 `0.421` vs All-LLM `0.273`** (+54%, 2.5× P); 0-API `S1` **P=`1.000`, F1 `0.333`** (`p=5.9e-5`) |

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
