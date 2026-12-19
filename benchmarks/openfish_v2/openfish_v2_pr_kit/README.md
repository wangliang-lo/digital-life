# OpenFish v2 — Zero-Dependency Drop-In Reference Kit (ESM + TypeScript `.d.ts` + `node:sqlite` FTS5)

> **Built for both humans and AI coding agents (Claude Code / Cursor / Codex / Antigravity).**
> Zero `npm install`. Pure Node.js ESM (`v22.13+` / `v24+` / `v26+`). Every algorithm here is self-contained, typed via `index.d.ts`, verified by **13 native `node --test` cases**, and backed by reproducible benchmarks on OpenFish's native `mem_item` schema.

---

## 30-Second Local Verification (Zero Dependencies)

```bash
git clone --depth 1 https://github.com/wangliang-lo/digital-life.git
cd digital-life/benchmarks/openfish_v2/openfish_v2_pr_kit
node --test test_openfish_v2_pr.mjs test_bench_ts_scaling.mjs test_e2e_mem_item_sqlite.mjs
```

Expected: **13 / 13 passing** (~300 ms), including real `node:sqlite` FTS5 `mem_item` + `mem_item_fts` end-to-end dedup, polarity-flip `superseded_by` sealing, and coverage-adaptive RRF retrieval.

---

## Direct Prompt for Your AI Coding Agent

If you are working inside the OpenFish repository with Claude Code / Cursor / Codex, you can paste this directly to your agent:

```text
Inspect https://github.com/wangliang-lo/digital-life/tree/master/benchmarks/openfish_v2/openfish_v2_pr_kit
(start with AGENT_HANDOFF.md, adaptive_rrf.mjs, segmented_dedup.mjs, index.d.ts, and e2e_mem_item_sqlite.mjs).
Evaluate which parts cleanly fit our src/memory/search.ts and src/memory/extract.ts:
1. Optional EmbeddingProvider + coverage-adaptive RRF in search.ts (zero-cost no-op when unset, fallback to FTS5 on error/timeout).
2. 2k-row segmented prefilter + optional polarity-conflict guard in extract.ts (refuses to merge state flips like "quit coffee -> drink tea").
3. Optional bilingual grounding guard (blocks external webpage/tool snippets from polluting personal memory) and dual-track write gating.
Keep all existing OpenFish tests green and introduce zero new heavy dependencies.
```

---

## What Is Inside This Folder (Direct Raw Links for AI Agents)

| File | Purpose | Target in OpenFish | Raw URL |
|---|---|---|---|
| `AGENT_HANDOFF.md` | Concise porting checklist, invariants & non-goals for AI agents | Read first | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/AGENT_HANDOFF.md) |
| `adaptive_rrf.mjs` | `toBigrams`, `computeLexCoverage`, `adaptiveRrfWeights`, `hybridSearchRrf` (~77 lines core) | `src/memory/search.ts` | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/adaptive_rrf.mjs) |
| `segmented_dedup.mjs` | `hasPolarityConflict` (ZH+EN) + `decideMemoryMerge` (`<2000` bruteforce / `>=2000` prefilter) | `src/memory/extract.ts` | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/segmented_dedup.mjs) |
| `index.d.ts` | Clean TypeScript interfaces & signatures | TS types | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/index.d.ts) |
| `e2e_mem_item_sqlite.mjs` | Full `mem_item` + `mem_item_fts` wiring on native `node:sqlite` (`DatabaseSync`) | Wiring reference | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/e2e_mem_item_sqlite.mjs) |
| `test_openfish_v2_pr.mjs` | 11 native `node:test` unit tests (fallback, timeout, RRF, polarity, 2k switch) | Test reference | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/test_openfish_v2_pr.mjs) |
| `test_e2e_mem_item_sqlite.mjs` | 5-scenario SQLite FTS5 E2E test (`superseded_by` + low-overlap retrieval) | E2E test | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/test_e2e_mem_item_sqlite.mjs) |
| `bench_ts_scaling.mjs` | Native Node.js V8 `1k -> 30k` scaling benchmark + `ts_scaling_results.json` | Perf proof | [raw](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/benchmarks/openfish_v2/openfish_v2_pr_kit/bench_ts_scaling.mjs) |

---

## Summary of Verified Numbers (All Reproducible in This Repo)

| Module / Experiment | Measured Result | Honest Caveat |
|---|---|---|
| **Native Node.js V8 Dedup Scaling** (`bench_ts_scaling.mjs`) | 30k rows: `9.79 ms -> 0.76 ms` (**12.91x**), `0` polarity false merges | Python SQLite FTS5 crossover was between `1k` and `5k` (`6.18x` & `23.8x` RAM at 30k) |
| **Coverage-Adaptive RRF** (`rrf_ablation_results.json`) | Low-overlap R@1: `0.16 -> 0.53` (`p = 1.46e-11`); high-overlap stays `0.96` (dense-only drops to `0.90`) | Does not beat dense-only on low-overlap alone (`p = 0.607`); `alpha` tuned on same set |
| **Polarity Conflict Guard** (`exp2b_paraphrase_results.json`) | Fatal state-flip false merges: `13.33% (4/30) -> 0.00% (0/30)` (`p = 0.0075`) | Detects `40%` of conflicts deterministically; remaining conflicts still need write-path adjudication |
| **Write-Path Cascade (Constructed 120)** (`cascade_pareto_results.json`) | `qwen2.5:14b`: `-67.5%` calls, F1 `0.884 -> 0.929`, trap FP `20.0% -> 0.0%` | Constructed diagnostic set |
| **Write-Path Cascade (Real 53-Day Holdout-100)** (`benchmarks/holdout_dirty/`) | Dual-track balanced cascade: `-86.0%` calls (`100 -> 14`), **F1 `0.421` vs All-LLM `0.273`** (+54% relative, 2.5x precision) | Real chat is ~90% noise and open-ended relational rituals; structured extraction complements (never replaces) episodic memory |

---

## Three Additional Patterns Borrowable From the Same Repo (<50 Lines Each in TS)

1. **Bilingual External-Text Grounding Guard (`is_grounded`)** — [memory.py](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/memory.py): blocks forwarded articles, tool outputs, and short 1–3 char entities (`Go`, `K8s`, `CLI`, `枫`) from leaking into personal memory (`60/60 = 100%` across ZH / EN / code-switching).
2. **Dual-Track System Wrapper Stripping & Relational Anchors** — [fact_extractor_offline.py](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/chat_bridge/tools/fact_extractor_offline.py): strips injected encyclopedia/media/context wrappers and captures explicit `remember:` directives, shared codewords, and behavioral boundaries at zero API cost (`1.000` precision on real Holdout-100).
3. **KV-Cache-Friendly Deferred Redaction Queue (`redact_queue`)** — [memory_governance.py](https://raw.githubusercontent.com/wangliang-lo/digital-life/master/chat_bridge/tools/memory_governance.py): queues mid-session forget requests into an append-only JSONL, filters them in the dynamic prompt tail without mutating SQLite mid-session, and flushes at session/nightly boundaries (up to `91.7%` cached prefix tokens in 100-turn simulation).
