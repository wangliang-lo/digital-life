# OpenFish 即发终稿打包 V2（三件套 · 去美颜硬核版）

> 所有数字均严格对照 `ts_scaling_results.json`、`exp12_results.json`、`rrf_ablation_results.json`、`exp2b_paraphrase_results.json`、`cascade_pareto_results.json` 与 `HOLDOUT_DIRTY_DUAL_TRACK_REPORT.md` 核对。
> 发送纪律：任何内容发出或 PR 提交前，都需要你本人确认。蓝图与提案均建议先发数据讨论，得到作者回应后再分拆提交小 PR。
> 下文保留 `openfish_v2_pr_kit` AI 交接链接与精确的 Holdout-100 配对统计。

---

## Piece 1：英文 GitHub Discussion / Issue 正文

**Suggested title:** `Reproducible measurements on the mem_item schema: dedup scaling, adaptive RRF, polarity guard, tiered extraction`

<!-- PIECE1_START -->
Hi! We ran a few reproducible measurements on OpenFish's native `mem_item` schema and on standalone ESM prototypes of two optional changes. Sharing the numbers in case they are useful; skipping any PR is completely fine.

**Dedup scaling (native Node.js v26.13.0).** A 2-gram inverted-index prefilter vs. brute-force Jaccard, 50 queries per scale:

| N | Brute-force P50 | Prefilter P50 | Speedup |
|---:|---:|---:|---:|
| 1,000 | 0.2847 ms | 0.0546 ms | 5.22x |
| 5,000 | 1.3149 ms | 0.1645 ms | 8.00x |
| 10,000 | 2.8804 ms | 0.2497 ms | 11.54x |
| 30,000 | 9.7879 ms | 0.7582 ms | 12.91x |

The prefilter is faster from N = 1,000 in this Node run, and decision agreement is 1 at every scale. Our earlier Python SQLite FTS5 run behaved differently: brute force was faster at 1k (3.80 ms vs 19.18 ms), with the crossover between 1k and 5k; at 30k it gave a 6.18x single-write speedup and 23.8x lower peak RAM (235.81 MB to 9.92 MB).

**Retrieval.** On 100 low lexical-overlap Chinese queries, R@1 is 0.16 for FTS5 and 0.35 for a fixed 0.55/0.45 hybrid, but 0.56 for dense-only. Coverage-adaptive RRF reaches 0.53 (exact McNemar vs FTS5: 37 wins / 0 losses, p = 1.46e-11) and keeps 0.96 on 50 high-overlap exact queries, where dense-only drops to 0.90. On the low-overlap set it does not significantly beat dense-only (6 wins / 9 losses, p = 0.607).

**Polarity.** Dense-only dedup falsely merged 13.33% (4/30) of polarity/state-flip pairs; a small conflict guard brings this to 0.00%. Caveat: the guard detects only 40% (12/30) of conflicts.

**Write path.** On a constructed 120-item diagnostic set (local `qwen2.5:14b`), a tiered cascade cut model calls by 67.5% (120 to 39) while F1 went from 0.8837 to 0.9286, and trap false writes from 3/15 to 0/15. On 100 real human-labeled turns from 53 days of logs (only `n_pos = 10` positives; 9/10 are open-ended relational anchors rather than profile slots), narrow biographical extraction collapsed to 0.10 recall; widening to a dual-track prompt raised recall to 0.60 but triggered an all-LLM hallucination avalanche (28 FP, Acc 0.68, P 0.176, F1 0.273). Deterministic gating cuts calls by 86.0% (100 to 14) and significantly beats all-LLM accuracy: `S2_cascade_balanced` reaches Acc 0.89 / F1 0.421 (`23 vs 2`, exact McNemar `p = 1.94e-5`), and 0-API `S1_pure_rules` reaches Acc 0.92 / P 1.000 / F1 0.333 (`28 vs 4`, `p = 1.93e-5`). Caveat: because `n_pos = 10`, the difference between `S2_cascade_balanced` and `S1_pure_rules` is not statistically significant (`2 vs 5`, `p = 0.453`, overlapping Wilson 95% CIs); we plan to expand the positive set to 50–100 turns next.

To verify the prototypes locally — including native `node:sqlite` FTS5 `mem_item` E2E (13 tests, zero `npm install`):

```bash
node --test test_openfish_v2_pr.mjs test_bench_ts_scaling.mjs test_e2e_mem_item_sqlite.mjs
```

Everything (ESM code, TypeScript `.d.ts`, `node:sqlite` E2E wiring, raw URLs, and a concise `AGENT_HANDOFF.md` your own coding agent can inspect directly) is self-contained here:
https://github.com/wangliang-lo/digital-life/tree/master/benchmarks/openfish_v2/openfish_v2_pr_kit

Thanks for your time.
<!-- PIECE1_END -->

---

## Piece 2：PR #1 正文描述

**Title:** `feat(memory): optional EmbeddingProvider + adaptive RRF in search.ts`

~~~markdown
## Summary
Adds an optional `EmbeddingProvider` and coverage-adaptive Reciprocal Rank Fusion (RRF) to `src/memory/search.ts`.
When no provider is supplied, search behaves exactly as before. The fusion weight depends on lexical coverage:
`wLex = alpha + slope * coverage` (measured with alpha = 0.20, slope = 0.45, rrf_k = 60), so low-overlap
paraphrase queries lean on dense retrieval while exact lexical queries keep FTS5 precision.

## Backward Compatibility
- **Zero-cost when provider unset:** if `embedProvider` is not supplied, the function returns the original FTS5
  results in the original order and does not load embeddings.
- If `embedProvider.embed()` throws or exceeds the timeout, the search falls back to the FTS5 results.
- No new runtime dependency is required; the provider is injected by the caller.
- No database migration.

## Benchmarks
Read-only experiments on the native `mem_item` schema with local bge-small-zh-v1.5 embeddings.

Low lexical-overlap Chinese queries (n = 100, mean 2-gram Jaccard 0.0599), R@1:

| Method | R@1 | R@5 |
|---|---:|---:|
| FTS5 lexical | 0.16 | 0.38 |
| Fixed 0.55 BM25 + 0.45 dense | 0.35 | 0.58 |
| Dense only | 0.56 | 0.77 |
| Standard RRF | 0.48 | 0.71 |
| Coverage-adaptive RRF (alpha = 0.20) | 0.53 | 0.77 |
| Coverage-adaptive RRF (alpha = 0.10) | 0.54 | 0.77 |

- Adaptive RRF (alpha = 0.20) vs FTS5 on low-overlap: 37 wins / 0 losses, exact McNemar p = 1.46e-11.
- High-overlap exact queries (n = 50), R@1: adaptive RRF 0.96 (48/50), same as FTS5; dense-only 0.90 (45/50).
- Combined (n = 150), R@1: alpha = 0.10 gives 0.6800 (102/150); alpha = 0.20 and dense-only give 0.6733 (101/150).
- **Caveat:** on the low-overlap set alone, adaptive RRF does not significantly beat dense-only
  (6 wins / 9 losses, p = 0.607). Its benefit is keeping exact-match precision while recovering most dense recall.
- **Caveat:** alpha was swept on the same queries.

## Test Plan
- [ ] No provider: results and order identical to the current FTS5 search; embedding loader not called.
- [ ] Provider throws: falls back to FTS5.
- [ ] Provider times out: falls back to FTS5.
- [ ] Low lexical overlap: dense weight increases and a semantic match can reach rank 1.
- [ ] High lexical overlap: exact FTS5 match stays at rank 1.
- [ ] Weight formula matches for alpha = 0.10 and 0.20.
- [ ] Prototype verification (standalone ESM kit, 13 tests across the kit):
      `node --test test_openfish_v2_pr.mjs test_bench_ts_scaling.mjs test_e2e_mem_item_sqlite.mjs`
~~~

---

## Piece 3：PR #2 正文描述

**Title:** `feat(memory): 2k segmented dedup + polarity conflict guard in extract.ts`

~~~markdown
## Summary
Adds a segmented dedup strategy and an optional polarity-conflict guard to `src/memory/extract.ts`.
Below a row threshold (`activeCount < 2000`), dedup keeps the existing full comparison. At or above the
threshold, a 2-gram inverted-index prefilter narrows candidates before the exact similarity check.
The polarity guard refuses to merge pairs that look similar but reverse polarity or state.

## Backward Compatibility
- Below 2,000 active rows, the existing comparison path is used.
- The duplicate threshold stays at the existing value used by the current logic.
- The polarity guard is optional and off unless enabled.
- Any index table is created idempotently; no destructive migration.

## Benchmarks

### Native Node.js V8 scaling (Node.js v26.13.0, 50 queries per scale)

| N | Brute-force P50 (ms) | Prefilter P50 (ms) | Speedup (P50) | Index build (ms) | Heap delta (MB) | Polarity false merges | Decision agreement |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 0.2847 | 0.0546 | 5.22x | 4.248 | 1.06 | 0 | 1 |
| 5,000 | 1.3149 | 0.1645 | 8.00x | 16.665 | 4.54 | 0 | 1 |
| 10,000 | 2.8804 | 0.2497 | 11.54x | 36.434 | 22.66 | 0 | 1 |
| 30,000 | 9.7879 | 0.7582 | 12.91x | 105.763 | 12.30 | 0 | 1 |

Note: in this Node run the prefilter is already faster at N = 1,000. The 2,000-row gate follows the earlier
Python SQLite FTS5 measurement, where brute force was faster at 1k (3.80 ms vs 19.18 ms) and the crossover
was between 1k and 5k. At 30k, that Python run showed a 6.18x single-write speedup and 23.8x lower peak RAM
(235.81 MB to 9.92 MB), with duplicate recall and decision agreement of 1.00.

### Polarity-conflict guard (120 paraphrase/conflict pairs, 1,000 distractors)

| Method | Dedup precision | Dedup recall | Fatal conflict merge rate | 3-state accuracy |
|---|---:|---:|---:|---:|
| Jaccard brute force | 0.8 | 0.0667 | 0.0333 | 0.2833 |
| FTS5 + Jaccard | 0.8 | 0.0667 | 0.0333 | 0.2833 |
| Dense cosine only | 0.8857 | 0.5167 | 0.1333 (4/30) | 0.5083 |
| Hybrid + conflict guard | 1.0 | 0.5167 | **0.00 (0/30)** | 0.6083 |

- **0 fatal polarity merges** with the guard on this set.
- **Caveat:** the guard detects only 40% (12/30) of conflicts, and it labelled 3 true duplicates as conflicts,
  lowering mid-overlap duplicate recall from 1.0 to 0.9. The conflict-protection paired test gives p = 0.125.

## Test Plan
- [ ] `activeCount` below 2000: existing full comparison path.
- [ ] `activeCount` at or above 2000: prefilter path, with identical merge decisions (agreement 1).
- [ ] High-similarity paraphrase without conflict: merged.
- [ ] Polarity reversal in Chinese and English: not merged.
- [ ] Similar topic but distinct facts below threshold: both kept.
- [ ] Empty or single-character input: no invalid FTS query.
- [ ] Prototype verification:
      `node --test test_openfish_v2_pr.mjs test_bench_ts_scaling.mjs test_e2e_mem_item_sqlite.mjs`
~~~
