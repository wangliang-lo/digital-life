# Supplementary Appendices and Datasheet

Markdown companion to `appendix_arxiv.tex` (Appendices A--D). Every number below comes from the live benchmark JSONs, `docs/PAPER_ARTIFACT_GUIDE.md`, `/workspace/slot_grok_v3/paper_arxiv.tex`, the longitudinal corpus inventory (`docs/LONGITUDINAL_RESEARCH_VALUE.md`), or the repository source at commits `82f90a9`, `3f2797e`, `c8545d4` (latest checked revision `8d03c63`).

The LaTeX appendix is included from `paper_arxiv.tex` with the appendix command followed by `\input{appendix_arxiv}`, either directly before the bibliography style declaration or directly after `\bibliography{references}`.

---

## Appendix A: Complete Architecture and Hyperparameter Registry

| Module | Role | Deterministic hyperparameters (verified) | Source |
|---|---|---|---|
| Static-prefix KV cache layout | Day-stable static prefix (persona core, colloquial style rules, memory constitution) + dynamic tail | Prompt LCP across turns 200 -> 2,294 chars after restructuring; cross-persona N=3 static-prefix LCP ratio 100.0% | main paper Sec. 3; `biomimetic_sdk.py` |
| Dynamic tail orchestrator | Per-turn tail under a hard character budget, line-level cooldown, dedup, owner/guest privacy filter | `max_budget_chars = 450`; overflow blocks suppressed (`budget_exhausted` / `budget_insufficient`); blank turns inject nothing; assembly order P1 bi-temporal facts, P2 opinion drift, P3 emotional residue, P4 social impression card (max 110 chars), P5 weekly milestone (owner only, max 220 chars); 2-gram dedup vs. prior retrieved memory at overlap >= 0.65 for P1, P2, P5 | `biomimetic_orchestrator.py`, `biomimetic_sdk.py` |
| Emotional afterglow (residue) | Numberless mood carry-over | Half-lives: hurt 150 min, warm 90 min, annoyed 45 min, amused 35 min, groggy 25 min; zeroing/prune `CLEANUP_THRESHOLD = 0.12`; rendering `RENDER_THRESHOLD = 0.22`; reset in nightly step 3 | `emotional_residue.py` |
| Pet-phrase / state cooldown | Stops catchphrase repetition | `phrase_gate(cooldown_hours=6.0, daily_max=2)`: used within 6 h -> `suppress`; used >= 2 times in last 24 h -> `inject_with_hint` (soft hint, not a hard block); `nightly_forget(keep_days=7)` drops timestamps older than 7 days; `persona_lint`: `CATCHPHRASE_COOLDOWN_H = 6`, `CATCHPHRASE_DAY_MAX = 2` | `attention_gate.py`, `persona_lint.py` |
| Offline hippocampus consolidation | Retention scoring, cross-day association edges, opinion-drift pairing | `R(t) = exp(-dt / S)`, `S = S0 (1 + 0.6 ln(1 + rehearsal)) (1 + salience)`, `S0 = 10.0`; tiers vivid >= 0.55, fading >= 0.20, dormant < 0.20; edges over 7-day window, `top_k = 3`, `min_score = 0.18`, near-duplicate cut `dup_threshold = 0.92`, 1-hop expansion; edge score = 0.5 cosine + 0.5 overlap; incremental merge keeps older edges and drops edges touching `suppressed` rows; opinion drift needs polarity reversal >= `min_gap_days = 2` apart and >= 2 shared anchors without explicit topics | `sleep_hippocampus.py` |
| Nocturnal cold-path cycle | 7-step offline loop, source DB read-only | (1) bi-temporal fact extraction, (2) hippocampus consolidation, (3) emotional residue reset, (4) pet-phrase nightly forget, (5) Sunday weekly milestone rollup, (6) daily experiment log, (7) social impression card refresh (rule fallback by default) | `biomimetic_orchestrator.py` |
| Bi-temporal fact ledger | Latest-state facts with validity intervals and `superseded_by` | Subject-only matches get a low base score; predicate / synonym hits +6 to +8; owner/guest speaker guard; unfinished-state items decay after 14 days | `bitemporal_facts.py`, `fact_extractor_offline.py`, `unfinished_state.py` |
| Conflict guard (Exp 2B) | merge duplicate / keep distinct / conflict supersede | Jaccard tau = 0.50; dense cosine tau = 0.78; hybrid tau = 0.72; `fts_top_k = 30` | `exp2b_paraphrase_results.json`, `bench_paraphrase_dedup.py` |
| Hybrid retrieval (Exp 1/2) | FTS5 character 2-gram BM25 + 512-dim dense cosine | `fts_top_k = 50`, `dense_top_k = 50`, `fts_query_term_limit = 16`, weights 0.55 BM25 / 0.45 dense; Exp 2 duplicate threshold 0.7; FTS5 prefilter gating recommended at activeCount >= 2,000 | `exp12_results.json` |
| Coverage-Adaptive RRF | Lexical-coverage weighted RRF | `w_lex = alpha + 0.45 * c`, `c = min(1, lexicalHitTerms(FTS top-1) / |q_grams|)`; `k = 60`; default alpha 0.20; grid {0.10, 0.20, 0.30}; high-overlap set requires 2-gram Jaccard >= 0.35 | `rrf_ablation_results.json` |
| `persona_lint` v2.1 | Output-side persona / repetition checker | Bubble length warn 35 / max 50 chars (group 30 / 40); bubbles per turn warn 3 / max 4; 3-gram overlap warn 0.35 / fail 0.55 over 5-reply window; catchphrase cooldown 6 h, day max 2 | `persona_lint.py` |

### Adaptive RRF alpha grid (parsed live from `rrf_ablation_results.json`)

Live Ollama `quentinz/bge-small-zh-v1.5`, 512-dim; slope 0.45; `k = 60`. Set 1 = low-overlap colloquial (n=100); Set 2 = high-overlap exact (n=50); combined n=150.

| alpha | w_lex range | Set1 R@1 | Set1 R@3 | Set1 R@5 | Set1 MRR@5 | Set2 R@1 | Comb R@1 | Comb R@3 | Comb R@5 | Comb MRR@5 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.10 | [0.10, 0.55] | 0.5400 (54/100) | 0.7300 | 0.7700 | 0.6345 | 0.9600 (48/50) | 0.6800 (102/150) | 0.8200 | 0.8467 | 0.7497 |
| 0.20 | [0.20, 0.65] | 0.5300 (53/100) | 0.6900 | 0.7700 | 0.6195 | 0.9600 (48/50) | 0.6733 (101/150) | 0.7933 | 0.8467 | 0.7397 |
| 0.30 | [0.30, 0.75] | 0.4900 (49/100) | 0.6800 | 0.7300 | 0.5810 | 0.9600 (48/50) | 0.6467 (97/150) | 0.7867 | 0.8200 | 0.7140 |

Combined R@1 is best at alpha = 0.10 (102/150). Alpha was swept on the same 150 queries, so 0.10 is a tuned value pending held-out validation; its one-query lead over dense-only is not statistically significant.

---

## Appendix B: Taxonomy of 14 In-the-Wild Cold-Path Failure Modes

The main paper states that the 53-day audit and 30-day cold-path replay exposed 14 state-machine landmines, but no repository document enumerates all 14 as a numbered list (the launch-post notes say the same). The 14 rows below are reconstructed from the regression tests added by the P0/P1 cold-path fix (`tests/test_p0_p1_coldpath_fixes.py`, `tests/test_memory_p0_fixes.py`, `tests/test_unfinished_state_v2.py`), the audit table (`tab:audit`), and the cross-persona N=3 test. Chinese examples are given as English glosses or pinyin.

| ID & Failure Mode | Root Cause | Engineering Fix | Measured After-Fix State |
|---|---|---|---|
| F01 Soft-forget dream resurrection | Dream sampler explicitly preferred `status = suppressed` rows | Dream sampling restricted to `status NOT IN ('suppressed', 'superseded')` | 23/23 nights resurrected before; 0 resurrections in 30-day replay |
| F02 Association-edge resurrection (`id=103`) | Hippocampus edges / graph traversal did not filter `suppressed` endpoints | Incremental edge merge drops edges touching suppressed rows; soft-forget cleans link and retention sidecars | `id=103` no longer revives the forgotten memory; 0 resurrections in 30-day replay; cross-persona soft-forget 0/9 per persona |
| F03 Demoted old book overtaking newer memory | `_degrade_row` wrote current time into `last_accessed` on detail -> summary -> ghost | Degradation preserves `last_accessed` | 0 inversions; both degradation steps tested |
| F04 Dead reinforcement (`_reinforce`) | `_reinforce` read `hit.id`, but retrieval hits carry `book_id` | Reads `hit.book_id` with legacy `id` fallback | `_reinforce` active and tested |
| F05 Guest overwriting owner facts | Trace sync lacked a speaker guard | Visitor guard via user id and `books` speaker label; unknown speakers skipped | 0 guest cross-contamination |
| F06 External text penetration | Forwarded / quoted third-party text and bridged shells extracted as owner facts | External shells stripped; forwarded content excluded | 0 foreign-text penetration |
| F07 Self-reply pollution | Companion's own replies could be mined as user facts | Reply extraction off by default (opt-in) | 0 reply self-pollution |
| F08 Echo "koushui" (saliva / sip of water) misclassified as drink habit | Drink regex matched "he koushui" (drink a sip of water); pre-fix value "koushui" | Drink-value cleaning and verb-pattern tightening | **Partially fixed**: re-run on the box gives morning-drink value "shui" (water), so a spurious drink fact is still produced; question forms are gated |
| F09 Same-subject facts crowding out Day-1 allergy anchor | All facts of one subject scored equally | Predicate / synonym / value hits +6 to +8; subject-only hits low base score | Day-1 low-frequency hard fact still in top 3 at Day 30 (code design target; regression test passes) |
| F10 Stale structured source overriding newer fact | Older structured state file could overwrite newer ledger fact | Stale-timestamp check | Newer fact retained; newer structured updates still apply |
| F11 2-gram spurious opinion drift | Shallow keyword / 2-gram overlap paired unrelated quotes as stance reversals | Anchors restricted; >= 2 shared anchors without explicit topics; suppressed rows excluded | 85.7% false pairings before; 0 false drift in 30-day replay |
| F12 Nightly hippocampus edge rebuild latency (91x drift) | Unindexed pairwise scans; nightly full overwrite erased older cross-day edges | Inverted-index candidate pruning; incremental edge merge | 91x slowdown before; 551-item median 340.85 ms -> 43.17 ms (7.9x) |
| F13 1-2 char Chinese entity `is_grounded()` leak | Substring collision with common 1-2 char words | Strict short-entity grounding guard | 7/7 (100%) -> 0/7 (0%) |
| F14 Production `persona_lint` alert false positives | Unstripped `[THOUGHT: ...]` / `|||` markup; loose thresholds | Markup stripping, bubble splitting, recalibrated thresholds | 80% FP on 100 real replies (`FAIL = 4`, 3 FP) -> `FAIL = 1` (genuine raw `THOUGHT:` leak) |

**Additional modes in the fix commit:** bare "jiao" ("called") name false positives; modal gates for questions, hypotheticals and jokes; unfinished-state items lacking 14-day decay; suppressed topics rebounding through recent-speech summaries.

**English short-entity leak found by cross-persona testing:** before `c8545d4`, `Go` and `CLI` leaked from external text in 2/5 = 40.0% of the English persona's external-grounding cases (English stopwords diluted character 2-gram coverage). `c8545d4` adds an ASCII content-word coverage guard; after the fix 0/5 = 0.0%.

**Related audit result:** rule bi-temporal extractor 100% on 50 self-authored tests but 4.55% precision (2/44) on 1,865 real turns; after modality + cross-speaker gates 100.0% (2/2, 0 FP) at low recall, motivating the Exp 3 tiered cascade.

---

## Appendix C: Datasheet and Ethics Statement (Gebru et al., 2021 style)

Follows the structure of Gebru et al. (2021), "Datasheets for Datasets" (plain-text citation; the bibliography has no entry for it, so no `\cite` key is used).

**Motivation.** Created by operating one personal companion agent continuously for 53 calendar days (2026-10-28 to 2026-12-19). Diagnostic, not a general benchmark: it exposes long-horizon memory-hygiene failures that synthetic multi-session QA benchmarks do not test.

**Composition.**

| Asset | Count and notes |
|---|---|
| Deployment window | 53 consecutive days, 2026-10-28 to 2026-12-19; one real user, one persona |
| Raw traces | 5,183; 1,865 pure human turns after removing system triggers, probes and mini-games |
| Memory books | 1,352: detail 630 / summary 272 / ghost 393 / suppressed 57 |
| Diaries | 107 |
| Dream logs | 44 nights |
| Solver channel | 1,931 entries |
| Life events | 2,219 entries |
| Verbatim opinion ledger | 120 entries |
| Reading logs | 111 entries covering 1,095 chapters |
| Drawings | 98 images |

**Collection and single-user consent.** Records come from normal use by the owner, who is also the system's creator and operator, and who consented to internal audit and aggregate reporting. No other person was recruited; no crowd workers.

**Third-party group-chat hard exclusion.** Original messages from third parties in group chats (no written authorization) must not appear in any public dataset, paper appendix or open-source repository, even with nicknames changed. They are hard-excluded from any release and from the evaluation sets; only de-identified derived features or rewritten synthetic controls may be used.

**Equal-length Chinese pseudonymization.** Identifying Chinese entities are replaced by pseudonyms with the same number of Chinese characters. This is mandatory because (1) retrieval uses SQLite FTS5 character 2-grams, so a longer placeholder changes the 2-gram set, BM25 document-length statistics and query-document overlap; and (2) `is_grounded()` and the 1-2 char short-entity leak tests depend on entity character length, so replacing a two-character name with a long ASCII placeholder would remove those cases and distort benchmark difficulty. The longitudinal privacy guidance explicitly warns against this.

**Distribution and non-release policy.** All code, synthetic stress suites, sanitized query benchmarks and aggregate telemetry are open-sourced; raw private dialogue logs are permanently withheld. Diaries, dream logs, drawings and opinion ledgers may at most contribute structured statistics or owner-reviewed de-identified subsets.

**Maintenance.** Fixed snapshot of the first 53 days; from Day 54, stamp each trace with code commit, prompt hash and active book count.

---

## Appendix D: Reproducibility Checklist and Artifact Mapping

**Models and runtime registry.**

- Embeddings: open-weight `quentinz/bge-small-zh-v1.5`, 512-dim, local Ollama; fresh-vs-stored cosine min 0.999998, mean 0.999999, dimension match true.
- Exp 1 query generation: `qwen2.5vl:3b`.
- Exp 3: `provider=ollama`; the commit message names `qwen2.5:14b`, the JSON records only the provider.
- Exp 1/2 metadata: Python 3.13.9, numpy 2.3.5; source DB opened read-only, SHA-256 unchanged before/after.
- Hardware: no CPU/GPU specification is recorded in the artifacts.
- Cross-runtime: the repo's Python/Node.js parity test (`tests/test_py_js_parity.py`) requires Adaptive RRF coverage, weights and scores to agree within absolute tolerance 1e-6; passed on the verification box with Node.js v24.24.0. A Node.js v26 run is not recorded in the artifacts.

**Table -> JSON -> command mapping (from `docs/PAPER_ARTIFACT_GUIDE.md`).**

| Paper ref | Source artifact | Command |
|---|---|---|
| `tab:audit` | `paper_arxiv.tex`, `docs/BENCHMARK_REPORT.md` | `python run_tests.py` |
| `tab:exp1` | `benchmarks/openfish_v2/exp12_results.json` | `python benchmarks/openfish_v2/bench_openfish_v2.py` |
| `tab:rrf-ablation` | `benchmarks/openfish_v2/rrf_ablation_results.json` | `python benchmarks/openfish_v2/bench_rrf_ablation.py --provider ollama` |
| `tab:exp2` | `benchmarks/openfish_v2/exp12_results.json` | `python benchmarks/openfish_v2/bench_openfish_v2.py` |
| `tab:exp2b-paraphrase` | `benchmarks/openfish_v2/exp2b_paraphrase_results.json` | `python benchmarks/openfish_v2/bench_paraphrase_dedup.py --provider ollama` |
| `tab:exp3-cascade-pareto` | `benchmarks/openfish_v2/cascade_pareto_results.json` | `python benchmarks/openfish_v2/bench_cascade_pareto.py --provider ollama` |
| `tab:replay` | `docs/REPLAY_53DAY_SPEC.md` | Pending cloud API budget; result cells remain [TBD] |
| `tab:cross-persona-n3` | `benchmarks/cross_persona_n3/cross_persona_n3_results.json` | `python benchmarks/cross_persona_n3/bench_cross_persona_n3.py --tools-dir chat_bridge/tools --strict-repo` |

Figures 1-6: SVG files `fig1_architecture.svg` ... `fig6_exp3_cascade_pareto.svg`, PGFPlots sources in `figures_pgfplots.tex`.

**Offline zero-API checks:** `python run_tests.py`; the cross-persona command; `bench_cascade_pareto.py --dry-run-mock`; `bench_paraphrase_dedup.py --offline-sim`; `bench_openfish_v2.py --quick`. Live runs: `ollama pull quentinz/bge-small-zh-v1.5`, `ollama pull qwen2.5:14b`. Standalone package: `pip install -e packages/biomimetic_memory`, then `biomimetic-doctor`.

**Test suite and anti-drift gatekeeper.** The artifact guide reports `run_tests.py` at 408 tests / 0 failures. On the verification box the latest revision ran 448 tests with 0 assertion failures; 5 modules failed to import only because `pytest` is not installed, and 6 tests were skipped. `paper/verify_paper_numbers.py` (stdlib) checks JSON integrity and anti-mock contamination, LaTeX static health, cross-file metric consistency, SVG validity and privacy; latest revision: 64 PASS, 4 WARN, 0 FAIL (warnings are string-match misses in the proposal and Figure 6, not numeric disagreements).
