# Beyond RAG-Lobotomy: In-the-Wild Failure Analysis, Zero-API Biomimetic Memory Hygiene, and Longitudinal Evaluation for Personal Companion Agents

> **Manuscript Status**: Workshop / arXiv Preprint Draft (ACL / EMNLP / ICLR Agent Memory Track Ready).  
> **Academic Honesty Notice**: All empirical numbers in Sections 4–5 are verified production measurements (`82f90a9` / `3f2797e`, `exp12_results.json`, 364 CI tests passing in 23s). Unrun 53-day 4-arm API replay cells in Section 6 are explicitly marked `[TBD: backfill after replay_53day_benchmark.py]`. Zero numbers are extrapolated or fabricated.

---

## 中文执行摘要

现有智能体记忆多围绕合成问答基准（LoCoMo、LongMemEval）刷高召回，在长期陪伴中暴露三大盲区：合成过拟合、写入 API 成本与 KV 前缀缓存击穿、以及导致人格稀释与复读的「RAG 失魂症」。基于连续 53 天真实中文对话数据（1,865 条纯人类对话、1,352 条四态记忆），本文提出零云端 API 写路径的可插拔仿生记忆内核，并公开野外审计：自测 100% 的规则抽取器在线上跌至 4.55% 精确率、短实体 7/7 漏穿、30 天冷路径炸出 14 个地雷（含梦境 23/23 晚复活软遗忘、85.7% 立场误配对）。修复后污染清零，海马体提速 7.9×，KV 公共前缀扩至 2,294 字。在 OpenFish 原生表结构上，混合检索将低重叠 R@1 从 0.16 提至 0.35（p=3.81e-6），但纯向量达 0.56，证明需覆盖率自适应 RRF；1k→5k 现规模拐点，30k 预筛提速 6.18×、省内存 23.8×。文末给出 53 天四臂回放协议（待填实跑数）。

---

## Abstract

Long-term memory frameworks for LLM agents are predominantly evaluated on synthetic multi-session QA benchmarks (e.g., LoCoMo, LongMemEval), rewarding exhaustive fact extraction and aggressive Top-K retrieval. Deployed in a continuous personal companion setting, this paradigm suffers from three structural failures: (1) severe overfitting to clean synthetic dialogues, (2) prohibitive write-path LLM bills and KV prefix-cache invalidation, and (3) *RAG-Lobotomy*—where injecting raw retrieved facts every turn destroys persona voice, induces sycophantic capitulation under gaslighting, and causes repetitive self-echoing. We present a pluggable, zero-cloud-API-write biomimetic memory engine and an in-the-wild failure analysis grounded in 53 continuous days of real Chinese human–agent interaction (1,865 pure human turns; 1,352 naturally differentiated four-state memory items). Crucially, we report the unvarnished real-world failures our system hit before hardening: a rule-based extractor scoring 100% on a 50-question self-authored suite collapsed to 4.55% precision (2/44) in the wild; short-entity grounding leaked 7/7 times; and a 30-day continuous cold-path replay uncovered 14 state-machine landmines, including soft-forgotten memories resurrecting through dream edges on 23/23 nights and 85.7% false opinion-drift pairings. After targeted P0/P1 fixes (364 CI tests green), all five pollution/resurrection failure classes drop to 0, nocturnal consolidation accelerates 7.9× (`340.85 ms → 43.17 ms`), and static-prefix KV cache longest common prefix expands from `200` to `2,294` characters. Cross-architecture experiments on OpenFish's native `mem_item` schema further demonstrate statistically significant gains on low-overlap colloquial Chinese queries (Arm A FTS5 `R@1 = 0.16` vs. Arm B Hybrid `0.35`, exact McNemar $p = 3.81\times10^{-6}$, zero regressions), while an ablation (`dense-only R@1 = 0.56`) exposes why fixed linear fusion hurts low-overlap queries and motivates lexical-coverage-adaptive RRF. Scaling experiments from 1k to 30k items pinpoint a `1k → 5k` inflection point, delivering `6.18×` single-write speedup and `23.8×` RAM reduction at 30k with `1.00` duplicate recall. Finally, we specify an anti-strawman 4-arm 53-day longitudinal timeline replay protocol with explicit `[TBD]` slots reserved for upcoming API execution.

---

## 1. Introduction

Personal companion agents—long-lived digital entities interacting with a human across messaging channels over weeks and months—expose a fundamental mismatch between current agent memory research and lived conversational reality. Mainstream memory layers treat companionship as a retrieval-augmented QA problem: extract every user statement into a vector or graph store via an LLM call on every turn, then retrieve Top-K facts into the prompt on the next turn.

Across 53 days of continuous real-world deployment (`2026-10-28` to `2026-12-19`), we identify **three blind spots** of this paradigm:

1. **Synthetic Benchmark Overfitting**: Benchmarks such as LoCoMo and LongMemEval rely on clean, syntactically complete synthetic dialogues. In real colloquial Chinese chat—filled with ellipsis, irony, 1–2 character entity names, and multi-bubble fragments—extractors and guards that pass 100% of author-written tests fail catastrophically in production.
2. **Write-Path Cost & KV Prefix-Cache Thrashing**: Invoking a cloud LLM on every write turn (for fact extraction, deduplication, or graph edge invalidation) multiplies API bills in high-frequency daily chat. Worse, splicing dynamic memory blocks into the middle of the system prompt breaks provider KV prefix caching, keeping cache hit rates stuck at `1%–10%`.
3. **RAG-Lobotomy**: Stuffing Top-K retrieved facts into every turn turns a companion into a database-reciting assistant—over-cueing old facts, instantly resetting emotional friction when topics shift, repeating canned state lines, and capitulating whenever a user gaslights prior shared facts.

**Contributions**:
- A **pluggable, zero-cloud-API-write biomimetic memory engine** (`SQLite` single-file, `<5ms` hot-path orchestration, `≤450`-char dynamic tail budget, static-prefix KV cache protection).
- An **unvarnished in-the-wild failure analysis** across 1,865 real human turns and a 30-day cold-path stress test documenting 14 concrete state-machine landmines and their verified P0/P1 fixes.
- **Reproducible cross-architecture benchmarks** on OpenFish's native `mem_item` schema (`n=100` low-overlap real queries + full `1k→30k` batch-100 scaling curves), including a **negative ablation** proving fixed linear fusion degrades dense retrieval on low-overlap colloquial Chinese.
- A **reviewer-proof 4-arm 53-day longitudinal replay protocol** designed to eliminate off-policy drift and strawman baselines.

---

## 2. Related Work

- **Commercial & Production Memory Layers**: **Mem0** combines vector storage (and managed graph memory on Platform) with LLM-driven write-path fact extraction (`add()`), storing third-person compressed facts by default unless `infer=False`. **Zep / Graphiti** (Rasmussen et al., `arXiv:2501.13956`) introduces a bi-temporal knowledge graph (`t_valid/t_invalid`, `t_created/t_expired`) backed by Neo4j or FalkorDB with LLM entity/edge extraction and contradiction invalidation. **A-MEM** (Xu et al., `arXiv:2502.12110`) adopts Zettelkasten-inspired dynamic note linking and historical memory evolution via per-write LLM calls. **Letta (formerly MemGPT)** manages Core, Recall, and Archival memory through explicit LLM tool calls over Postgres/SQLite. While effective on factual QA, all four incur write-path LLM overhead and lack companion-specific memory hygiene (self-echo cooldown, soft-forget non-resurrection, anti-gaslighting verbatim stance ledgers).
- **Low-Cost & Biomimetic Agent Memory**: **AGA** (Yu et al., `arXiv:2402.02053`) introduces Social Memory (Summary Events + Relationship & Feeling), compressing ~2,000 tokens of retrieved dialogue events to ~100 tokens, reducing cost to `58.6%` of baseline (Social Memory alone) and `31.1%` (full AGA). **Lyfe Agents** (Kaiya et al., `arXiv:2310.02172`) introduces asynchronous self-monitoring and Summarize-and-Forget (`recentmem`/`longmem`) for `10–100×` lower cost. **MemoryBank** (Zhong et al., `arXiv:2305.10250`) applies the Ebbinghaus forgetting curve to long-term companion memory (SiliconFriend). **CharacterBox** (Wang et al., `arXiv:2412.05631`) highlights why single-turn QA fails to measure role-playing fidelity and advocates multi-turn behavioral trajectories.
- **Memory Benchmark Judge Audits**: Recent audits expose severe fragility in LLM-as-a-Judge evaluation on LoCoMo. Jha & Cheema (`arXiv:2611.19199`, Nov 2026) report that a generous LoCoMo judge prompt accepts **63%** of deliberately vague, on-topic wrong answers, with judge selection shifting scores by up to `7.2` points and answer prompts by `9.3` points. Cherepanov (Nov 2026), re-grading 47,253 published LoCoMo/LongMemEval answers across 20 judge configurations, finds judge prompt wording explains **91%** of LoCoMo score variance (model only `1%`). Our evaluation framework therefore relies on deterministic assertions, exact McNemar tests, and fail-closed canary-gated judges.

---

## 3. Architecture: Pluggable Zero-API Biomimetic Memory

We decouple memory into a **deterministic `<5ms` hot path** (0 cloud API calls on write/read) and an **offline nocturnal cold path** (local Ollama, 0 marginal API cost):

1. **Static-Prefix KV Cache Layout**: System prompt blocks are strictly partitioned into a day-stable **Static Prefix** (persona core, colloquial style rules, memory constitution) and a **Dynamic Tail** (`≤450` Chinese characters, ordered from slowest- to fastest-changing: speaker impression card → numberless emotional residue → bi-temporal facts → verbatim stance anchor → current turn). Restructuring expanded the prompt Longest Common Prefix (LCP) from **`200` to `2,294` characters**.
2. **Single-File SQLite Bi-Temporal Ledger + 3-Tier Decay**: Eliminating external graph/vector servers, all 1,352 active memories reside in SQLite with four natural lifecycle states (`detail 630`, `summary 272`, `ghost 393`, `suppressed 57`), Ebbinghaus-inspired salience decay, and explicit `superseded_by` bi-temporal edges.
3. **Verbatim Stance & Non-Numeric Relationship Ledgers**: `her_opinions.jsonl` (120 entries) preserves verbatim first-person stances to resist gaslighting; `relationship_ledger.json` replaces scalar game scores (`affection 50/100`) with concrete shared commitments.
4. **Memory Hygiene Guardrails**: (a) `is_grounded()` strict grounding guard preventing 1–2 char Chinese entity substring collisions; (b) 6-hour catchphrase/state cooldown preventing self-echo; (c) source isolation (`user` vs. `her_reply` vs. `system_state` vs. `local_diary`) and monotonic soft-forget isolation (`suppressed` items blocked across both hot retrieval and cold dream/association paths); (d) 0-API `attention_gate` routing low-information turns (`哦`, `嗯`, `在吗`) to `[SKIP]` or minimal budgets.
5. **Pluggable Engine Boundary**: Exposed via a minimal 5-method Core SDK (`ingest`, `assemble_tail`, `gate`, `soft_forget`, `consolidate_offline`), with thin adapters for LangGraph `BaseStore`, OpenAI-Compatible Memory Proxy (for SillyTavern/chat bots), and MCP Server (for OpenClaw/OpenFish).

**Hot-Path Performance (200-Turn Stress Test, 11 Modules Active)**: Median orchestration latency `P50 = 4.01 ms`, `P99 = 6.55 ms`; budget overflow = `0`, guest privacy leak = `0`, blank-turn mis-injection = `0`. On a 30k-item store, hybrid retrieval dropped from `1,249.14 ms` to `45.24 ms` (`27.6×` speedup; FTS5 candidate prefilter `0.85 ms`).

---

## 4. In-the-Wild Failure Analysis & 30-Day Cold-Path Stress Test

Rather than reporting only post-hoc synthetic benchmarks, we audit our own system against **1,865 real human turns** (from 5,183 raw `traces` over 53 days) and a **30-day continuous cold-path replay**. Table 1 documents every major failure class discovered in the wild and its verified post-fix state (`82f90a9` / `3f2797e`, 364 CI tests green in 23s Ubuntu CI).

| Failure Class | Pre-Fix In-the-Wild / 30-Day Replay Measurement | Root Cause | Post-Fix Verified Measurement |
|---|---|---|---|
| **Rule-based bi-temporal extractor precision** | `4.55%` (`2/44`, raw `3.57%`) on 1,865 real turns *(after scoring `100%` on 50 self-authored tests)* | Overbroad regexes misfiring on Chinese irony, ellipsis, and quoted speech | **`100.0%` (`2/2`, `0 FP`)** via modality gate + cross-speaker guard *(proves rules must run in a tiered cascade, not solo)* |
| **1–2 char Chinese entity `is_grounded()` leak** | `7/7` (`100%` leak) | Naive substring matching collided with common 1–2 char words | **`0/7` (`0%` leak)** |
| **Production `persona_lint` alert FP** | `80%` FP on 100 real replies (`FAIL = 4`, 3 FP) | Unstripped `[THOUGHT: ...]` / `\|\|\|` markup & uncalibrated thresholds | **`FAIL = 1` (`100%` genuine raw `THOUGHT:` leak)**; 500-reply / 822-bubble baseline: `P50 = 10.0`, `P90 = 17.0`, `P99 = 28.8` chars; `PASS 95.8% (479/500)`, `WARN 3.6% (18)`, `FAIL 0.6% (3)` |
| **Soft-forget resurrection (dreams & edges)** | Resurrected on **`23/23` nights** via dreams + association edge `id=103` | Cold-path dream sampler & graph traversal did not filter `status = suppressed` | **`0` resurrections** across 30-day replay |
| **Demoted old book overtaking new book** | Demoted rows outranked fresh memories | `_degrade_row` inadvertently updated `last_accessed`; `_reinforce` was dead code | **`0` inversions**; `_reinforce` wired & tested |
| **Guest / foreign / self-reply contamination** | Cross-speaker & self-echo leakage observed | Missing strict `speaker_id` & `source` write/read isolation | **`0`** guest cross-contamination, **`0`** foreign-text penetration, **`0`** reply self-pollution |
| **Opinion drift false pairings** | **`85.7%`** false pairings | Shallow keyword overlap paired unrelated quotes as stance reversals | **`0`** false drift in 30-day replay |
| **Hippocampus latency drift** | `91×` slowdown; 551-item median `340.85 ms` | Unindexed pairwise scans during nocturnal consolidation | **`43.17 ms`** (**`7.9×` speedup**) |

**Key Engineering Lesson**: High scores on author-crafted tests (`100%` on 50 questions) are actively misleading when real colloquial precision is `4.55%`. Tightening rules to `100.0% (2/2, 0 FP)` eliminates false pollution at the cost of low recall—confirming that deterministic rules belong as a **Tier-0 high-precision gate** in a **tiered cascade** alongside LLM extraction, never as a solo recall replacement.

---

## 5. Cross-Architecture Empirical Evaluation on OpenFish `mem_item`

To verify that our findings generalize beyond our own codebase, we ran two isolated, reproducible benchmarks directly on **OpenFish's native `mem_item` SQLite schema** (`id, content, kind, status, created_at, superseded_by, embedding_blob`) with `1,299` active rows (`905` searchable + `394` empty ghost rows), `FTS5` (`tokenize='unicode61'`, space-separated 2-grams), and a 0-API local 512-dim `quentinz/bge-small-zh-v1.5` encoder (`fresh_vs_stored_cosine_mean = 0.999999`).

### 5.1 Experiment 1: Low-Overlap Colloquial Chinese Retrieval (`low_overlap_100.json`, $n = 100$)

Queries were drawn from real de-identified colloquial turns with severe lexical mismatch against target memory items (2-gram Jaccard: `mean = 0.0599`, `median = 0.0533`, `p95 = 0.125`, `max = 0.1481`, `all < 0.15`, `43/100 < 0.05`).

| Arm / Ablation | R@1 | R@3 | R@5 | MRR@5 | Retrieval P50 (P95) | End-to-End P50 (P95) |
|---|---:|---:|---:|---:|---|---|
| **Arm A**: Pure Lexical FTS5 (raw overlap) | `0.16` | `0.34` | `0.38` | `0.2490` | `1.725 ms` (`2.989 ms`) | `1.725 ms` (`2.989 ms`) |
| **Arm B**: Hybrid (`0.55` BM25 + `0.45` Dense, `top-50 ∪ top-50`) | **`0.35`** (+19pp) | `0.52` | **`0.58`** (+20pp) | `0.4407` | `1.939 ms` (`2.661 ms`) | `17.024 ms` (`23.9 ms`, 0 API) |
| *Ablation*: `ablation_bm25_only` | `0.31` | `0.49` | `0.55` | `0.4047` | — | — |
| *Ablation*: `ablation_dense_only` | **`0.56`** | **`0.73`** | **`0.77`** | **`0.6440`** | — | — |

- **Statistical Significance (Arm A vs. Arm B, Exact McNemar)**: `R@1`: $b = 19, c = 0$, **$p = 3.81 \times 10^{-6}$**; `R@5`: $b = 20, c = 0$, **$p = 1.91 \times 10^{-6}$**; **0 regressions**.
- **Critical Negative Ablation Finding**: On low-overlap colloquial queries, fixed linear `0.55 / 0.45` fusion actively **degrades** pure dense retrieval (`R@1`: `0.56 → 0.35`; `R@5`: `0.77 → 0.58`) because noisy low-coverage BM25 scores overpower cosine similarity. We therefore recommend **Lexical-Coverage-Adaptive RRF**:
  $$S_{\text{RRF}}(d) = \frac{w_{\text{lex}}(c)}{k + \text{rank}_{\text{FTS}}(d)} + \frac{1 - w_{\text{lex}}(c)}{k + \text{rank}_{\text{dense}}(d)}, \quad w_{\text{lex}}(c) = w_{\min} + (w_{\max} - w_{\min}) \cdot c$$
  where $c \in [0, 1]$ measures query 2-gram coverage in the lexical candidate set, down-weighting noisy lexical ranks when $c$ is small while preserving exact-match precision when $c \to 1$.

### 5.2 Experiment 2: `extract.ts` Deduplication Scaling (`1k → 30k`, Full Batch-100, Zero Extrapolation)

Measured with `dup_threshold = 0.7`, `fts_top_k = 50`, `fts_query_term_limit = 16`, comparing brute-force full-table Jaccard (**A**) against FTS5 2-gram prefilter + 1-hop pruning (**B**):

| Scale | A Single P50 | B Single P50 | A Batch-100 | B Batch-100 | A RAM | B RAM | B Recall vs. A |
|---|---:|---:|---:|---:|---:|---:|---:|
| **1k** | **`3.80 ms`** | `19.18 ms` | **`341.4 ms`** | `1,526.5 ms` | `7.52 MB` | `1.56 MB` | `1.00` (100/100) |
| **5k** | `16.65 ms` | **`11.40 ms`** | `1,774.6 ms` | **`1,548.2 ms`** | `38.52 MB` | `2.83 MB` | `1.00` (100/100) |
| **10k** | `34.43 ms` | **`11.45 ms`** | `3,560.8 ms` | **`1,658.3 ms`** | `77.11 MB` | `4.22 MB` | `1.00` (100/100) |
| **30k** | `103.38 ms` | **`16.72 ms`** (**`6.18×`**) | `10,640.4 ms` | **`2,576.8 ms`** (**`4.13×`**) | `235.81 MB` | **`9.92 MB`** (**`23.8×`**) | `1.00` (decision agreement `1.00`) |

- **Inflection & Honest Cost Accounting**: Brute-force **A** is faster at `1k` (`3.80 ms` vs. `19.18 ms`), with the crossover occurring between **`1k → 5k`**. At `30k`, **B** requires a one-time offline FTS build of `28.73 s` and `34.08 MB` disk overhead, reaching break-even at **`~410`** single writes. Production implementations should therefore **threshold-gate** FTS5 prefiltering at `activeCount >= 2,000`.

---

## 6. 53-Day Longitudinal 4-Arm Timeline Replay Protocol & Results

To evaluate end-to-end cost, cache efficiency, memory hygiene, and persona fidelity without off-policy drift or strawman baselines, we execute `replay_53day_benchmark.py` across the 53-day de-identified stream (`1,865` Teacher-Forced write turns with ~52 simulated nocturnal boundaries, `80` stratified single-turn probes across 5 categories × 16, and `20` closed-loop 3–5 turn micro-windows with checkpoint rollback). All four arms share identical base chat model, decoding parameters, static persona prompt, and a strict `≤450`-char dynamic memory injection budget.

| Arm | Total Write+Read Cost (RMB) | KV Cache Hit Rate | Probe R@1 | Conflict Win Rate | Soft-Forget Resurrection | Pollution Rate | Abstention Acc | 10-Dim Blind Rubric (/20) |
|---|---|---|---|---|---|---|---|---|
| **Arm 0**: Bare LLM (`K=20` window) | `[TBD: backfill after replay_53day_benchmark.py]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| **Arm 1**: Standard RAG / Mem0-style | `[TBD: backfill after replay_53day_benchmark.py]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| **Arm 2**: OpenFish-v1-style (FTS5 + `guard`) | `[TBD: backfill after replay_53day_benchmark.py]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |
| **Arm 3**: Xiaoyu Biomimetic Engine | `[TBD: backfill after replay_53day_benchmark.py]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` |

*Statistical protocol*: Exact McNemar's test with Holm-Bonferroni correction on paired binary probes; 10,000-resample Paired Bootstrap 95% CIs on continuous deltas; 3 blind human raters requiring Fleiss'/Cohen's $\kappa \ge 0.75$.

---

## 7. Limitations, Ethical Considerations & Reproducibility

- **Single-Dyad Scope (`N = 1`)**: Our 53-day dataset reflects one continuous human–agent dyad. It is positioned as an **in-the-wild diagnostic and longitudinal replay case study**, not a population-generalizable leaderboard.
- **Rule-Extractor Recall Ceiling**: Tightening zero-API rules to `100.0% (2/2, 0 FP)` eliminates false pollution but leaves implicit/metaphorical facts uncaptured; high-recall extraction still requires a tiered LLM cascade.
- **Privacy & Third-Party Consent**: All unconsented third-party WeChat group messages are stripped prior to slicing. Private entities are replaced via irreversible **equal-length Chinese pseudonyms** to preserve 1–2 char tokenization and grounding difficulty without exposing personal identity.
- **Reproducibility Manifest**: Commits `82f90a9` / `3f2797e` (364 CI tests passing in 23s), `exp12_results.json`, `low_overlap_100.json`, `persona_lint_v2.py`, `eval_adversarial_grok_30.json`, `eval_multiturn_trajectories_20.json`, and `REPLAY_53DAY_SPEC.md`.
