# Reviewer #2 Attack & Rebuttal Playbook v7 (De-Bloated Camera-Ready Submission) (Target: Score 4 / Weak Reject -> Accept)

**Target Manuscript**: *Beyond RAG-Lobotomy: In-the-Wild Failure Analysis, Zero-API Biomimetic Memory Hygiene, and Longitudinal Evaluation for Personal Companion Agents* (`/workspace/slot_grok_v7/paper_arxiv.tex`, v7, with `/workspace/slot_grok_appendix/appendix_arxiv.tex` included after the bibliography)  
**Simulated Reviewer Persona**: Harsh ACL / EMNLP / ICLR Workshop Reviewer #2 (empiricist, skeptical of system papers, intolerant of small-$N$ claims, untested proposals, and missing tables).  
**Simulated Initial Score**: **4 / 10 (Borderline Reject / Weak Reject)** -- *"Valuable engineering post-mortem and honest negative ablations, but suffers from severe $N=1$ external validity limits, an empty main comparison table, a 2/2 precision claim that looks like total recall collapse, and an untested RRF fix."*  
**v4 status**: 4/8 original attacks remain **[RESOLVED WITH LIVE DATA]**: #1 (cross-persona $N=3$, Table 6), #2 (live Exp 3 tiered cascade, Table 5), #3 (Exp 2B, Table 3B), #6 (Adaptive RRF, Table 2B). v4 adds four new empirical pillars (Attacks 9--12 below): 53-day 8-week anti-drift telemetry, Bilingual-60 grounding, a deterministic KV prefix-cache simulation, and native Node.js V8 scaling. **Empirically closed in v4**: Attacks 1, 2, 3, 6 and the new Attacks 9--12 (with the caveats stated in each). **v5 status**: Attack 2 is upgraded to **[RESOLVED WITH HONEST IN-THE-WILD NEGATIVE/DOMAIN-SHIFT EVIDENCE]** by the Holdout-100 in-the-wild audit (Section "v5 Resolution" under Attack 2): the cascade and the all-LLM arm both fall to recall 0.100 on real production turns, with identical decisions (McNemar discordant = 0, p = 1.0), because 9/10 human-valued memories are relational rather than fixed biographical slots. **v6 status**: Attack 2 is upgraded to **[RESOLVED WITH DIAGNOSE-FIX-VERIFY HOLDOUT-100 EVIDENCE]**. The Holdout-100 audit now forms a diagnose-fix-verify loop: diagnose (`bio`, recall falls from 0.8667 on the constructed set to 0.100 on real turns) -> fix (`dual_track`: open relational anchors plus system-wrapper stripping) -> real-world verify on the same 100 turns (recall 0.600; 0-API `S1_pure_rules` F1 0.333 > `S0_all_llm` 0.273; `S2_cascade_balanced` uses 86.0% fewer calls and reaches F1 0.421 vs 0.273, exact McNemar on correctness 23 vs 2, p = 1.9e-5). Ceiling caveat: 0.421 remains far below the diagnostic-set 0.9286, and the fix was designed after the diagnosis on the same sample. **Only remaining unrun items**: (a) the Section 6 Table 4 53-day 4-arm cloud API replay (all 32 cells placeholder), and (b) the 3-person external blind human evaluation (Attack 8). Open method/cost items: #4 and #7.

**v7 status (de-bloating)**: The empty Table 4 and every placeholder cell were removed from the paper; Section 6 is now one paragraph, "Ongoing Work: 4-Arm Cloud Timeline Replay Protocol", describing only the open-sourced protocol and its anti-drift design (`REPLAY_53DAY_SPEC.md`). Case-insensitive count of the placeholder token in `paper_arxiv.tex`: 0 (v6: 37). The unexecuted 3-rater agreement promise was removed from the paper. The 53-day telemetry section contains no `access_count` mention (count 0). The unreconciled 30k hybrid-retrieval speedup sentence (27.6x; 1,249.14 ms -> 45.24 ms) was removed; only the reconciled 6.18x (Python SQLite FTS5, duplicate recall 1.00) and 12.91x (native Node V8, agreement 1.00) speedups remain. Holdout-100 headline: the biographical-vs-relational recall cliff (recall 0.8667 on the constructed diagnostic set -> 0.100 on real turns; 9/10 human-valued memories are open relational anchors), and deterministic gating suppressing the all-LLM false-write avalanche (28 FP, accuracy 0.68): exact McNemar on per-item correctness, `S2_cascade_balanced` vs `S0_all_llm` 23 vs 2, p = 1.94e-5; `S1_pure_rules` vs `S0_all_llm` 28 vs 4, p = 1.93e-5. `S2_cascade_balanced` vs `S1_pure_rules` is not significant (2 vs 5, p = 0.453); with n_pos = 10 the sample lacks power to separate them, and expanding the positive sample to 50-100 turns is the concrete next step. **Still unrun**: the 53-day 4-arm cloud replay and the external blind human evaluation. Neither is promised in the paper.

---

## Attack 1: The `N = 1` External Validity Kill-Shot -- [RESOLVED WITH LIVE DATA]

### Reviewer #2's Critique
> *"The entire longitudinal corpus (1,865 turns, 1,352 memory items) comes from a single Chinese user talking to a single anime/companion persona ('Xiaoyu') over 53 days. This is an $N=1$ case study. How do the authors know that 'RAG-Lobotomy', 1--2 character grounding leaks, or 85.7% opinion-drift false pairings are general phenomena of companion agents rather than quirks of this specific user's phrasing or this specific prompt?"*

### Severity & Why It Actually Hurts
- **Severity (v1/v2)**: **Critical if overclaimed.** **Status (v3)**: **Resolved for architectural invariants** via the cross-persona $N=3$ run (paper Table 6, `tab:cross-persona-n3`); **not resolved** for multi-user longitudinal behavior, which stays out of scope.
- **Why it hurts**: Population-level claims from $N=1$ get rejected. Colloquial Chinese short-bubble chat (P50 = 10 chars) differs from English technical chat, so persona/language dependence is a fair worry.

### Resolution with Live Data (Cross-Persona $N=3$, `module_mode=repo`, `cross_persona_n3_results.json`)
Three personas x 20 turns each, run against the repository modules:

| Persona | Lang | Prefix LCP | Soft-Forget Resurr. | Short-Entity Leak | Own-Echo False Rej. | Conflict Supersede | Cooldown Suppr. | P95 (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `P1_zh_companion` | zh | 100.0% | 0.0% (0/9) | 0.0% (0/5) | 0.0% (0/3) | 100.0% (5/5) | 100.0% (2/2) | 0.814 |
| `P2_zh_formal_tutor` | zh | 100.0% | 0.0% (0/9) | 0.0% (0/5) | 0.0% (0/3) | 100.0% (5/5) | 100.0% (2/2) | 0.958 |
| `P3_en_tech_mentor` | en | 100.0% | 0.0% (0/9) | 0.0% (0/5) | 0.0% (0/3) | 100.0% (5/5) | 100.0% (2/2) | 0.728 |

- Aggregate: all personas pass; max hot-path P95 `0.958 ms`; privacy scan hits `0`.
- **Bug found, then fixed**: before commit `c8545d4`, the English persona leaked short entities `Go` and `CLI` from external text in `2/5 = 40.0%` of P3 grounding cases (reproduced on the box with the pre-fix `memory.py`). The ASCII content-word coverage guard in `memory.py:is_grounded()` brings this to `0/5 = 0.0%`. Cross-persona testing therefore acted as a bug finder, not just a pass/fail check.

### Honest Remaining Limitations
1. $N=3$ validates **architectural invariants** across language and persona style. It does **not** provide multi-user longitudinal behavioral statistics, and it does not show that "RAG-Lobotomy" occurs for other users.
2. Probe counts per persona are small (9 soft-forget checks, 5 external grounding cases, 3 own-echo cases, 5 conflict pairs, 2 cooldown checks).
3. The personas are constructed probe suites, not real users.
4. The longitudinal 53-day corpus remains a single dyad; the paper keeps that scope statement.

### Ready-to-Use Rebuttal Paragraph (English)
> We thank Reviewer #2 for pressing on external validity. We keep the 53-day longitudinal corpus explicitly scoped as a single-dyad, in-the-wild diagnostic case study. To test whether the memory-hygiene guarantees are tied to one persona, we added a cross-persona $N=3$ stress test on the repository modules (Table 6): a colloquial Chinese companion, a formal Chinese study partner, and an English task-oriented tech mentor, each with 20 turns. All three reach 100.0% static-prefix LCP, 0.0% soft-forget resurrection (0/9 each), 0.0% external short-entity leakage (0/5), 0.0% own-echo false rejection (0/3), 100.0% conflict supersession (5/5), and 100.0% six-hour cooldown suppression (2/2), with maximum hot-path P95 of 0.958 ms. The test also found a real bug: before the fix, the English persona leaked short entities such as "Go" and "CLI" in 2/5 (40.0%) of external-grounding cases because English stopwords diluted character 2-gram coverage; an ASCII content-word guard reduces this to 0/5. We state the limit plainly: $N=3$ supports architectural invariance across personas and languages, not multi-user behavioral generalization.

---

## Attack 2: "4.55% -> 100.0% on Only 2/2 Hits? That's Total Recall Collapse!" -- [RESOLVED WITH DIAGNOSE-FIX-VERIFY HOLDOUT-100 EVIDENCE]

### Reviewer #2's Critique
> *"In Table 1, the authors celebrate raising their rule-based bi-temporal extractor's precision from 4.55% (2/44) to 100.0% (2/2, 0 FP) across 1,865 real human turns. Extracting only 2 facts out of 1,865 turns is not a 'fix'--it is catastrophic recall collapse! Why didn't you report Recall and F1? A dummy rule that never fires also achieves 0 FP."*

### Severity & Why It Actually Hurts
- **Severity (v1/v2)**: **High.** **Status (v3)**: **Resolved on a constructed diagnostic benchmark** by live Experiment 3 (paper Table 5, `tab:exp3-cascade-pareto`), which reports full Precision/Recall/F1 for rules, all-LLM, and the tiered cascade. **Status (v5)**: **[RESOLVED WITH HONEST IN-THE-WILD NEGATIVE/DOMAIN-SHIFT EVIDENCE]**. The former P2 follow-up (open-domain held-out recall audit) has now been run on Holdout-100, a blind-labeled sample of 100 real production turns. The result is a negative domain-shift finding, reported honestly below: recall collapses on real traffic for the all-LLM arm and the cascade alike.

### Resolution with Live Data (Exp 3, `provider=ollama`, paired shared cache, `n=120`)
Set composition: 60 chitchat / 20 explicit rules / 25 implicit / 15 trap negatives (`cascade_gold_120.json`).

| Strategy | LLM Calls | Call Saved | Token Saved | P | R | F1 | Trap FP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `S0_all_cloud_llm` | 120 | 0.0% | 0.0% | 0.9268 | 0.8444 | 0.8837 | 20.0% (3/15) |
| `S1_pure_rules_only` | 0 | 100.0% | 100.0% | 0.8750 | 0.3111 | 0.4590 | 13.3% (2/15) |
| `S2_cascade_balanced` | 27 | 77.5% | 74.2% | 1.0000 | 0.8000 | 0.8889 | 0.0% (0/15) |
| `S2_cascade_recall` | 39 | 67.5% | 64.6% | 1.0000 | 0.8667 | 0.9286 | 0.0% (0/15) |
| `S3_local_ollama_only` | 47 | 60.8% | 55.8% | 1.0000 | 0.8444 | 0.9157 | 0.0% (0/15) |

- Pure rules again show the recall ceiling (R `0.3111`), confirming the 2/2 finding rather than contradicting it.
- The tiered cascade (`recall` profile) strictly Pareto-dominates all-LLM: 39 vs 120 calls, F1 `0.9286` vs `0.8837` (+4.5 points), trap FP `3/15 -> 0/15`.

### Honest Remaining Limitations
1. `cascade_gold_120.json` is a **constructed diagnostic benchmark**, not sampled open-domain traffic. **[v5: tested; see Holdout-100 below.]** The held-out audit confirms the concern: on real traffic the cascade falls to recall 0.100, so the Exp 3 numbers are diagnostic-set results only and must not be read as production recall.
2. The JSON records `provider=ollama` but not the model name; `qwen2.5:14b` comes from the commit message. Despite the name, `S0_all_cloud_llm` ran on the same local provider, and RMB costs are DeepSeek-price estimates.
3. The all-LLM baseline itself has precision `0.9268` and writes 3/15 traps, so the cascade's precision gain partly comes from Stage-0 keeping traps away from the LLM.
4. No significance test is reported for Experiment 3.

### v5 Resolution: In-the-Wild Holdout-100 Audit [RESOLVED WITH HONEST IN-THE-WILD NEGATIVE/DOMAIN-SHIFT EVIDENCE]
**Sample design.** 100 real noisy production turns drawn strictly read-only (`?mode=ro`) from the 53-day deployment log, balanced across 5 strata of 20 turns (`short_casual`, `state_change_candidate`, `quote_or_forward`, `sarcasm_or_hypothetical`, `long_multiclause`), blind-labeled by the owner and never used for tuning. Live `qwen2.5:14b` via local Ollama, 0 cloud fee, 12m31s wall time. Only aggregate counts are reported; no raw chat text appears here or in the paper.

**Persistent-memory density.** Only 10/100 (10.0%; Wilson 95% CI [0.055, 0.174]) contain facts or anchors the human considers worth long-term retention; the other 90/100 are casual banter, persona ribbing, system-context wrappers, external meme/slang injection wrappers, and media JSON wrappers.

| Arm | LLM calls | Calls saved | TP/FP/FN/TN | Precision [Wilson 95% CI] | Recall [Wilson 95% CI] | F1 | Trap FP | Exact McNemar vs S0 |
| :--- | ---: | ---: | :--- | :--- | :--- | ---: | :--- | :--- |
| `S0_all_llm` | 100 | 0.0% | 1/1/9/89 | 0.500 [0.095, 0.905] | 0.100 [0.018, 0.404] | 0.167 | 0.0% (0/3) | -- |
| `S1_pure_rules` | 0 | 100.0% | 0/0/10/90 | n/a (0/0, 0 writes) | 0.000 [0.000, 0.278] | 0.000 | 0.0% (0/3) | -- |
| `S2_cascade_balanced` | 12 | 88.0% | 0/0/10/90 | n/a (0/0, 0 writes) | 0.000 [0.000, 0.278] | 0.000 | 0.0% (0/3) | -- |
| `S2_cascade_recall` | 66 | 34.0% (23.5% tokens) | 1/1/9/89 | 0.500 [0.095, 0.905] | 0.100 [0.018, 0.404] | 0.167 | 0.0% (0/3) | discordant = 0, p = 1.0 |

Notes on conventions and rounding (independently recomputed in Python):
- Precision for `S1_pure_rules` and `S2_cascade_balanced` is **0/0 (undefined)** because neither wrote anything. The run summary reports it as a vacuous 1.000; we report it as n/a with "0 writes" so it is not read as perfect precision. Their TP/FP/FN/TN follow from 0 writes and 10 positives.
- F1 0.1667 rounds to 0.167. Stated CIs match three-decimal rounding of the exact Wilson intervals: precision [0.0945, 0.9055] -> [0.095, 0.905]; recall [0.0179, 0.4042] -> [0.018, 0.404]. For the zero-write arms, recall 0/10 has Wilson 95% CI [0.0000, 0.2775].
- `S2_cascade_recall` vs `S0_all_llm`: 100/100 agreement on write decisions, 0 discordant pairs, exact McNemar p = 1.0.

**Biographical-vs-relational recall cliff.**
1. **Near-zero noise false writes.** Across the 89 non-fact noise/wrapper turns, the single FP was itself a genuine personal sleep-habit statement excluded under conservative labeling. The true noise/wrapper false-write rate is 0/89 (0.0%). The failure on real traffic is missed memories, not spurious writes.
2. **Recall cliff.** The same model (`qwen2.5:14b`) and cascade reached F1 = 0.9286 (recall = 0.8667) on the constructed 12-slot biographical diagnostic set `cascade_gold_120.json`, but dropped, together with `S0_all_llm`, to recall = 0.100 on Holdout-100. The cascade did not filter out true facts (`S2_cascade_recall` vs `S0_all_llm`: 0 discordant pairs, p = 1.0). Instead, 9/10 human-valued long-term memories do not fit fixed biographical slots (`drink`, `city`, `allergy`); they are open-ended relational and ritual anchors: shared secret codewords, inside-joke response rituals, origin/identity narratives, platform slang conventions, social-graph friend edges, micro-commitments, and self-honesty behavioral vows.
3. **Architectural corollary.** Structured bi-temporal fact ledgers (`bitemporal_facts`) and episodic narrative memory (`books` + offline hippocampus association) are complementary, not interchangeable. Replacing episodic narrative memory with fixed-slot structured extraction alone (Mem0-style) would miss 9/10 of the relationship-defining memories in this sample.

**Remaining scope limits.** Holdout-100 is one owner-labeled sample of 100 turns from one dyad; 10 positives give wide intervals (recall 0.100 has Wilson 95% CI [0.018, 0.404]). It audits write-path extraction, not end-to-end conversation quality. The Table 4 53-day 4-arm cloud API replay and the 3-person blind human evaluation remain unrun.

### v7 Update: Headline, Complete Table, and Statistical Power
The paper's Holdout-100 table (Section 5.6, `tab:holdout100`) now lists TP/FP/FN/TN, accuracy, precision, recall and F1 for all eight rows, plus all five exact two-tailed McNemar tests on `dual_track` per-item correctness:

| Config. | Arm | LLM calls | TP/FP/FN/TN | Acc | Precision [Wilson 95% CI] | Recall [Wilson 95% CI] | F1 |
| :--- | :--- | ---: | :--- | ---: | :--- | :--- | ---: |
| `bio` | `S0_all_llm` | 100 | 1/1/9/89 | 0.90 | 0.500 [0.095, 0.905] | 0.100 [0.018, 0.404] | 0.167 |
| `bio` | `S1_pure_rules` | 0 | 0/0/10/90 | 0.90 | n/a (0/0, 0 writes) | 0.000 [0.000, 0.278] | 0.000 |
| `bio` | `S2_cascade_balanced` | 12 | 0/0/10/90 | 0.90 | n/a (0/0, 0 writes) | 0.000 [0.000, 0.278] | 0.000 |
| `bio` | `S2_cascade_recall` | 66 | 1/1/9/89 | 0.90 | 0.500 [0.095, 0.905] | 0.100 [0.018, 0.404] | 0.167 |
| `dual_track` | `S0_all_llm` | 100 | 6/28/4/62 | 0.68 | 0.176 [0.084, 0.335] | 0.600 [0.313, 0.832] | 0.273 |
| `dual_track` | `S1_pure_rules` | 0 | 2/0/8/90 | 0.92 | 1.000 [0.342, 1.000] | 0.200 [0.057, 0.510] | 0.333 |
| `dual_track` | `S2_cascade_balanced` | 14 | 4/5/6/85 | 0.89 | 0.444 [0.189, 0.733] | 0.400 [0.168, 0.687] | 0.421 |
| `dual_track` | `S2_cascade_recall` | 65 | 6/26/4/64 | 0.70 | 0.188 [0.089, 0.353] | 0.600 [0.313, 0.832] | 0.286 |

| Exact McNemar (A vs B), `dual_track` | A only correct | B only correct | Two-tailed p | Interpretation |
| :--- | ---: | ---: | ---: | :--- |
| `S2_cascade_balanced` vs `S0_all_llm` | 23 | 2 | 1.94e-5 | balanced significantly more correct |
| `S1_pure_rules` vs `S0_all_llm` | 28 | 4 | 1.93e-5 | rules significantly more correct |
| `S2_cascade_balanced` vs `S1_pure_rules` | 2 | 5 | 0.453 | **not significant** |
| `S2_cascade_recall` vs `S0_all_llm` | 2 | 0 | 0.500 | not significant |
| `S2_cascade_recall` vs `S1_pure_rules` | 4 | 26 | 5.95e-5 | rules significantly more correct |

Accuracy for the `bio` rows is computed from the verified v5 confusion counts ((TP+TN)/100 = 0.90 for all four). All `dual_track` values come from `holdout_dirty_dual_track_results.json`.

**Statistical power.** Only n_pos = 10 of the 100 turns are positive. This limits power for comparing `S2_cascade_balanced` with `S1_pure_rules`: they differ by 2 TP and 5 FP, their Wilson 95% intervals overlap heavily (precision [0.189, 0.733] vs [0.342, 1.000]), and the paired test gives p = 0.453. We do not claim that the balanced cascade beats the zero-API rules. The concrete next step is to expand the positive sample to 50-100 turns, ideally in a fresh holdout not used to design the fix. Because 90/100 turns are negative, the correctness-based McNemar tests mostly measure avoidance of false writes.

### Ready-to-Use Rebuttal Paragraph (English, v7)
> Our central in-the-wild finding is a biographical-vs-relational recall cliff: the cascade that reaches recall 0.8667 on a constructed biographical diagnostic set falls to recall 0.100 on 100 blind-labeled real production turns, because 9 of the 10 memories the owner values are open relational and ritual anchors rather than fixed biographical slots. After adding relational anchors and stripping wrapper shells, recall rises to 0.600, but the all-LLM arm then writes 28 false positives on noise (accuracy 0.68, F1 0.273). Deterministic balanced cascade gating, with 14 LLM calls (86.0% fewer), reduces false positives to 5 and raises accuracy to 0.89 and F1 to 0.421; on per-item correctness it is significantly better than the all-LLM arm (exact McNemar, 23 vs 2 discordant turns, p = 1.94e-5), as is the zero-API rule arm (28 vs 4, p = 1.93e-5). We do not claim that the balanced cascade beats the rules: that comparison is not significant (2 vs 5, p = 0.453), and with only 10 positive turns the sample has little power to separate them. Expanding the positive sample to 50-100 turns is our next step. The best real-world F1, 0.421, remains well below 0.9286 on the constructed set, which supports treating structured fact ledgers and episodic narrative memory as complementary.

### v6 Resolution: Holdout-100 Diagnose -> Fix -> Real-World Verify [RESOLVED WITH DIAGNOSE-FIX-VERIFY HOLDOUT-100 EVIDENCE]
Source: `holdout_dirty_dual_track_results.json` (provider `ollama`, model `qwen2.5:14b`, `prompt_mode = dual_track`, `anonymized_report = true`, N = 100), checked against its Markdown report. Every metric, Wilson interval, token saving and reported McNemar value below was recomputed in Python from the JSON with 0 mismatches. The `bio` block is the verified v5 aggregate. Only aggregate counts are used; no raw chat text appears here or in the paper.

| Config. | Arm | LLM calls | Calls saved | Tokens saved | TP/FP/FN/TN | Precision [Wilson 95% CI] | Recall [Wilson 95% CI] | F1 | Trap FP |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- | ---: | :--- |
| `bio` | `S0_all_llm` | 100 | 0.0% | 0.0% | 1/1/9/89 | 0.500 [0.095, 0.905] | 0.100 [0.018, 0.404] | 0.167 | 0.0% (0/3) |
| `bio` | `S1_pure_rules` | 0 | 100.0% | 100.0% | 0/0/10/90 | n/a (0/0, 0 writes) | 0.000 [0.000, 0.278] | 0.000 | 0.0% (0/3) |
| `bio` | `S2_cascade_balanced` | 12 | 88.0% | n/r | 0/0/10/90 | n/a (0/0, 0 writes) | 0.000 [0.000, 0.278] | 0.000 | 0.0% (0/3) |
| `bio` | `S2_cascade_recall` | 66 | 34.0% | 23.5% | 1/1/9/89 | 0.500 [0.095, 0.905] | 0.100 [0.018, 0.404] | 0.167 | 0.0% (0/3) |
| `dual_track` | `S0_all_llm` | 100 | 0.0% | 0.0% | 6/28/4/62 | 0.176 [0.084, 0.335] | 0.600 [0.313, 0.832] | 0.273 | 0.0% (0/3) [0.0%, 56.1%] |
| `dual_track` | `S1_pure_rules` | 0 | 100.0% | 100.0% | 2/0/8/90 | 1.000 [0.342, 1.000] | 0.200 [0.057, 0.510] | 0.333 | 0.0% (0/3) [0.0%, 56.1%] |
| `dual_track` | `S2_cascade_balanced` | 14 | 86.0% | 85.9% | 4/5/6/85 | 0.444 [0.189, 0.733] | 0.400 [0.168, 0.687] | 0.421 | 0.0% (0/3) [0.0%, 56.1%] |
| `dual_track` | `S2_cascade_recall` | 65 | 35.0% | 27.1% | 6/26/4/64 | 0.188 [0.089, 0.353] | 0.600 [0.313, 0.832] | 0.286 | 0.0% (0/3) [0.0%, 56.1%] |

**Exact paired McNemar on per-item correctness (`dual_track`).**

| Comparison (A vs B) | A only correct | B only correct | Discordant | Two-tailed p | Source |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `S2_cascade_recall` vs `S0_all_llm` | 2 | 0 | 2 | 0.500 | JSON |
| `S2_cascade_recall` vs `S1_pure_rules` | 4 | 26 | 30 | 5.9e-5 | JSON |
| `S2_cascade_balanced` vs `S0_all_llm` | 23 | 2 | 25 | 1.9e-5 | computed from `per_item_correctness` |
| `S1_pure_rules` vs `S0_all_llm` | 28 | 4 | 32 | 1.9e-5 | computed from `per_item_correctness` |
| `S2_cascade_balanced` vs `S1_pure_rules` | 2 | 5 | 7 | 0.453 | computed from `per_item_correctness` |
| `S2_cascade_balanced` vs `S2_cascade_recall` | 21 | 2 | 23 | 6.6e-5 | computed from `per_item_correctness` |

**Narrative.**
1. **Diagnose (`bio`).** F1 0.9286 (recall 0.8667) on the constructed diagnostic set `cascade_gold_120.json` drops to recall 0.100 on real turns for both `S2_cascade_recall` and `S0_all_llm` (identical decisions, discordant = 0, p = 1.0). 9/10 human-valued memories are open relational and ritual anchors outside fixed biographical slots.
2. **Fix (`dual_track`).** Keep biographical slots, add open relational anchors, strip system/wrapper shells (`strip_system_wrappers`), and add a deterministic relational-anchor rule extractor (`extract_relational_anchors`) for the 0-API arm.
3. **Verify: 6x recall jump.** `S0_all_llm` and `S2_cascade_recall` recall rises from 0.100 to 0.600.
4. **Verify: all-LLM false writes.** `S0_all_llm` writes 28 false positives on the 90 non-target turns; precision falls to 0.176 and F1 is only 0.273. `S2_cascade_recall`: 26 FP, F1 0.286.
5. **Verify: 0-API rules.** `S1_pure_rules` (0 LLM calls) has precision 1.000 (0 FP), recall 0.200, F1 0.333 > 0.273, and beats `S2_cascade_recall` on correctness (26 vs 4 discordant, p = 5.9e-5). Caveat: with 90/100 negatives, correctness mostly rewards not writing, so this is mainly a precision result.
6. **Verify: cascade gating as precision filter.** `S2_cascade_balanced` uses 14 LLM calls (-86.0% calls, -85.9% tokens) and reaches the best F1, 0.421 (+0.148 absolute, +54.4% relative over 0.273), precision 0.444 (about 2.5x `S0_all_llm`), trap FP 0/3. Computed exact McNemar vs `S0_all_llm`: 23 vs 2 discordant, p = 1.9e-5. Against `S1_pure_rules` the correctness difference is not significant (p = 0.453); the balanced cascade's advantage over the rules is F1 (0.421 vs 0.333) and recall (0.400 vs 0.200).

**Honest ceiling and design caveat.** The best real-world F1 after the fix is 0.421, far below 0.9286 on the constructed diagnostic set; with only 10 positives all intervals are wide. The dual-track fix was designed in response to the `bio` diagnosis on the same 100 turns, so the `dual_track` block is a check on the development sample, not an independent held-out confirmation. Structured bi-temporal fact ledgers and episodic narrative memory (`books`) remain complementary.

### Ready-to-Use Rebuttal Paragraph (English, v6 Diagnose-Fix-Verify)
> We agree that results on constructed sets need an in-the-wild check, and we now report a complete diagnose-fix-verify loop on Holdout-100, 100 blind-labeled real production turns from our 53-day log, evaluated live with local qwen2.5:14b. Diagnose: the cascade that reaches F1 0.9286 on the constructed biographical diagnostic set falls to recall 0.100 on real turns, with decisions identical to the all-LLM arm (exact McNemar, 0 discordant pairs, p = 1.0), because 9 of the 10 memories the owner values are open relational and ritual anchors rather than fixed biographical slots. Fix: we added open relational anchors next to the biographical slots, stripped system and wrapper shells, and gave the rule arm a deterministic relational-anchor extractor. Verify: recall rises six-fold to 0.600, but the all-LLM arm then writes 28 false positives on noise (precision 0.176, F1 0.273). The zero-API rule arm makes no LLM calls, writes no false positives, and reaches F1 0.333; it is correct on more turns than the recall-profile cascade (26 vs 4 discordant, exact McNemar p = 5.9e-5), largely because it avoids false writes. The balanced cascade is the best operating point: 14 LLM calls (86.0% fewer calls, 85.9% fewer tokens), F1 0.421, which is 0.148 absolute and 54.4% relative above the all-LLM arm, precision 0.444, and 0/3 trap false writes; on per-item correctness it beats the all-LLM arm 23 vs 2 discordant turns (exact McNemar p = 1.9e-5, computed from the per-item records). We state two limits plainly. The best real-world F1, 0.421, is still far below 0.9286 on the constructed set, and the fix was designed after diagnosing this same sample, so an independent fresh holdout is still needed. We therefore keep our conclusion that structured fact ledgers and episodic narrative memory are complementary.

### Ready-to-Use Rebuttal Paragraph (English, v5 Holdout-100)
> We thank Reviewer #2 for questioning whether results on constructed sets generalize. We have now run an in-the-wild holdout audit and report its negative result in the paper (Section 5, Holdout-100). We drew 100 real production turns read-only from the 53-day deployment log, balanced across five strata of 20, blind-labeled by the owner and never used for tuning, and evaluated them live with local qwen2.5:14b. Only 10/100 turns contain memories the human judge considers worth long-term retention. On this sample the all-LLM arm and the recall-profile cascade both reach precision 0.500 (Wilson 95% CI [0.095, 0.905]), recall 0.100 (Wilson 95% CI [0.018, 0.404]) and F1 0.167, far below the cascade's F1 0.9286 on the constructed diagnostic set. The cascade is not responsible for the loss: it makes the same write decision as the all-LLM arm on all 100 turns (exact paired McNemar, 0 discordant pairs, p = 1.0) while saving 34.0% of LLM calls and 23.5% of tokens, and it keeps trap false writes at 0/3. The pure-rules and balanced arms write nothing, so their precision is undefined (0/0) rather than perfect. The single false positive was a genuine personal habit statement excluded by conservative labeling, giving a true noise/wrapper false-write rate of 0/89. The misses have a clear structure: 9 of the 10 human-valued memories are not fixed biographical slots but open-ended relational and ritual anchors, such as shared codewords, inside-joke rituals, origin narratives and social-graph edges. We therefore revise our claim: structured bi-temporal fact ledgers and episodic narrative memory are complementary, not interchangeable, and fixed-slot extraction alone would miss most relationship-defining memories in real companionship. We also state the limits: one owner-labeled sample from one dyad, and the end-to-end 53-day 4-arm replay and the three-person blind human evaluation remain future work.

### Ready-to-Use Rebuttal Paragraph (English)
> Reviewer #2 is right that 2/2 hits over 1,865 turns is recall collapse, and we present it as a negative finding: rules alone cannot replace LLM extraction. We have now measured the tiered alternative directly. In live Experiment 3 (local Ollama provider, paired shared cache, Table 5) on a 120-item diagnostic set (60 chitchat, 20 explicit-rule, 25 implicit, 15 trap negatives), pure rules reach only recall 0.3111 (F1 0.4590). The tiered cascade in its recall profile uses 39 LLM calls instead of 120 (-67.5% calls, -64.6% tokens) and improves precision from 0.9268 to 1.0000, recall from 0.8444 to 0.8667, and F1 from 0.8837 to 0.9286, while trap false writes drop from 3/15 to 0/15. The balanced profile uses 27 calls (-77.5%) at F1 0.8889 with 0/15 trap writes. We note that this diagnostic set is constructed, that the all-LLM baseline itself makes errors on it, and that an open-domain held-out evaluation on real turns remains future work. [v5 update: that held-out evaluation has now been run; see the v5 Holdout-100 rebuttal paragraph above.]

---

## Attack 3: Exp 2's Near-Duplicate Pairs Differ Only by Trailing Modal Particles (Jaccard ~ 0.98) -- Too Easy! -- [RESOLVED WITH LIVE DATA]

### Reviewer #2's Critique
> *"In Experiment 2 (deduplication scaling from 1k to 30k), the authors report 1.00 duplicate recall (100/100) for FTS5 2-gram prefiltering. However, if the test duplicates only differ by Chinese trailing modal particles ('la/ya/ne', character Jaccard $\approx 0.98$), of course a 2-gram FTS5 prefilter achieves 1.00 recall! That is a trivially easy regime. What happens on semantic paraphrases where lexical overlap is 0.2--0.5?"*

### Severity & Why It Actually Hurts
- **Severity (v1)**: **Medium-High.** **Status (v2)**: **Resolved for the semantic-paraphrase question** via live Exp 2B; the narrower Exp 2 threshold-boundary stress test (Jaccard $[0.70, 0.85]$) is still open as a P2 item.
- **Why it hurts**: If a reader thinks Exp 2 claims "FTS5 solves semantic deduplication at 30k," the claim is false. OpenFish's `extract.ts` computes Jaccard `similar(a, b) >= 0.7`, so Exp 2 benchmarks an **exact algorithmic acceleration** of `similar() >= 0.7`, not semantic paraphrase deduplication. v2 now measures the semantic case directly.

### Resolution with Live Data (Exp 2B, live Ollama `quentinz/bge-small-zh-v1.5`, 512-dim)
- **Setup**: `paraphrase_dedup_120.json` = 120 pairs (30 low-overlap paraphrases, 30 mid-overlap colloquial paraphrases, 30 polarity/state-flip updates, 30 same-topic distinct facts) + 1,000 distractors = **1,120 items**. Thresholds `jaccard_tau=0.5`, `dense_tau=0.78`, `hybrid_tau=0.72`, `fts_top_k=30`.
- **M0 brute-force Jaccard / M1 FTS5 + Jaccard**: dedup P `0.8000`, R `0.0667`, F1 `0.1231`, low-overlap recall `0.0000`, polarity false-merge `3.33% (1/30)`, conflict detection `0.00%`, 3-state accuracy `28.33% (34/120)`. Lexical dedup is safe but blind to paraphrases.
- **M2 dense cosine only**: dedup P `0.8857`, R `0.5167`, F1 `0.6526`, low-overlap recall `0.0333`, **polarity false-merge `13.33% (4/30)`**, conflict detection `0.00%`, 3-state accuracy `50.83% (61/120)`.
- **M3 hybrid + polarity-conflict guard**: dedup P `1.0000`, R `0.5167`, F1 `0.6813`, low-overlap recall `0.1333`, **polarity false-merge `0.00% (0/30)`**, conflict detection `40.00% (12/30)`, 3-state accuracy **`60.83% (73/120)`**.
- **Exact McNemar (3-state)**: M3 vs M0/M1 `b=40, c=1` (JSON stores `p = 0.0`; exact two-sided $p = 3.82 \times 10^{-11}$); M3 vs M2 `b=15, c=3, p = 0.0075`. Conflict protection alone M3 vs M2: `b=4, c=0, p = 0.125` (not significant; only 30 conflict pairs).

### Honest Remaining Caveats
1. **Conflict recall is only 40.00% (12/30)**: 18 of 30 polarity flips are kept as distinct instead of being linked by `superseded_by`. They are not falsely merged, but the state update is not recorded as a supersession, so subtle transitions still need write-path LLM/cascade adjudication.
2. **Low-overlap paraphrase recall stays low** (`0.1333` for M3, `0.0333` for M2): dense similarity at `dense_tau=0.78` misses most low-overlap paraphrases.
3. **Latency**: dense methods cost P50 `38.564 ms` (M2) / `40.973 ms` (M3) per decision vs `1.436 ms` (M0) / `0.251 ms` (M1).
4. The Exp 2 threshold-boundary regime (Jaccard $[0.70, 0.85]$) is a separate question about `similar()` prefiltering and has not been re-run.

### Ready-to-Use Rebuttal Paragraph (English)
> We agree that Experiment 2 only measures an exact acceleration of OpenFish's lexical near-duplicate operator (`similar(a, b) >= 0.7`), and we now say so explicitly. To answer the harder semantic question, we added Experiment 2B with live local Ollama `quentinz/bge-small-zh-v1.5` embeddings: 120 labeled pairs (30 low-overlap paraphrases, 30 mid-overlap colloquial paraphrases, 30 polarity/state-flip updates, 30 same-topic distinct facts) plus 1,000 distractors, i.e., 1,120 items. Lexical deduplication is safe but nearly blind to paraphrases (dedup recall 0.0667; low-overlap recall 0.0000). Dense-cosine deduplication raises recall to 0.5167 but falsely merges 13.33% (4/30) of polarity-flipped state updates. Adding a lightweight polarity-conflict guard removes these false merges (0.00%, 0/30), reaches dedup precision 1.0000, and raises three-state accuracy from 50.83% to 60.83% (exact McNemar b=15, c=3, p=0.0075 vs. dense-only; b=40, c=1 vs. lexical). We also report the limits plainly: the guard detects only 40.00% (12/30) of conflicts, low-overlap paraphrase recall remains 0.1333, and the conflict-protection comparison alone is not significant (b=4, c=0, p=0.125).

---

## Attack 4: Data Contamination & De-Identification Distortion Between 30-Day Simulation and 53-Day Replay

### Reviewer #2's Critique
> *"The authors tuned their P0/P1 fixes (regexes, `is_grounded()`, opinion-drift thresholds, and `persona_lint`) by auditing the 1,865 turns from the 53-day log and a 30-day cold-path simulation, and then propose evaluating the 4-arm benchmark on the exact same 53-day stream! Isn't that textbook train-test contamination? Furthermore, replacing real names with Chinese pseudonyms could alter tokenization, character lengths, and embedding distances."*

### Severity & Why It Actually Hurts
- **Severity**: **High.**
- **Why it hurts**: Tuning heuristics on a 53-day log and scoring on the same 53-day log is a classic data-leakage flaw. Even if the 80 probes are new, the underlying stream was inspected during bug-fixing.

### Hardcore Rebuttal Plan
1. **Strict Temporal Holdout Split (Concrete Action)**: Partition the timeline cleanly:
   - **Dev / Audit Split (Days 1--35)**: Used for failure analysis, P0/P1 hardening, and threshold calibration.
   - **Held-Out Evaluation Split (Days 36--53 + new post-Dec-19 turns)**: Strictly frozen; zero rule/threshold tuning permitted after inspecting Days 36--53. Report Table 4 metrics **separately** for Full-53d and Held-Out Days 36--53.
2. **Quantify De-Identification Shift (Concrete Measurement)**: Run a quick script comparing before vs. after equal-length Chinese pseudonymization on 100 real turns: report exact character-length delta ($\Delta = 0$), BPE token-count delta, FTS5 2-gram overlap delta, and `bge-small-zh-v1.5` cosine similarity between original and pseudonymized embeddings (target: mean cosine $> 0.97$).

### Ready-to-Use Rebuttal Paragraph (English)
> Reviewer #2 raises a crucial methodological point regarding audit-to-evaluation leakage and pseudonymization fidelity. To eliminate train--test contamination, we will enforce a strict temporal split in the 53-day replay: Days 1--35 serve as the diagnostic/hardening split where P0/P1 fixes were calibrated, while Days 36--53 (plus newly collected post-freeze turns) serve as a strictly held-out test horizon on which no thresholds or regexes are tuned; we will report both overall and held-out-only scores in Table 4. Regarding de-identification, our pipeline maps private entities to equal-length Chinese pseudonyms to preserve 1--2 character boundary behavior; we will add a verification table measuring exact token-length delta and `bge-small-zh-v1.5` embedding cosine shift between raw and pseudonymized turns to confirm negligible retrieval distortion.

---

## Attack 5: Incomplete Section 6 -- Submitting a Paper with an All-Placeholder Main Comparison Table -- [ADDRESSED IN v7 BY REMOVAL]

### Reviewer #2's Critique
> *"Table 4--the paper's supposed centerpiece comparing Bare LLM, Standard RAG/Mem0, OpenFish-v1, and Xiaoyu Biomimetic across 53 days--is 100% unfilled! Why should reviewers accept a paper whose primary end-to-end empirical comparison has not even been executed? Without Table 4, Sections 1 and 6 are mostly promissory notes."*

### v7 Resolution
- The empty results table (32 placeholder cells in v6) is deleted. Section 6 is now one paragraph, **"Ongoing Work: 4-Arm Cloud Timeline Replay Protocol"**, which describes only the open-sourced protocol and its anti-drift design (`REPLAY_53DAY_SPEC.md`): shared chat model and decoding, shared static persona prompt, shared de-identified inputs and seed, a shared injected-memory cap of at most 450 characters, and SQLite checkpoint rollback between micro-windows.
- The paper states that no results from this replay are reported and makes no end-to-end superiority claim. The contributions list and conclusion were updated to match.
- Status: the 53-day 4-arm cloud replay is **OPEN / UNRUN**. It is described as ongoing work, not as a result.

### Ready-to-Use Rebuttal Paragraph (English)
> Reviewer #2 is right that an empty comparison table weakens a submission. We removed the unfilled 53-day 4-arm results table entirely. Section 6 now describes, in one paragraph, the open-sourced replay protocol and its anti-drift controls, and states that the replay is ongoing work with no reported results. The paper's empirical claims rest only on executed experiments, and we make no end-to-end superiority claim over other memory systems.

## Attack 6: Untested Coverage-Adaptive RRF Proposal After Exp 1's Negative Ablation -- [RESOLVED WITH LIVE DATA]

### Reviewer #2's Critique
> *"In Experiment 1, the authors honestly reveal that their fixed Hybrid arm (R@1 = 0.35) actually underperforms `dense_only` (R@1 = 0.56) by 21 percentage points! They then write down Equation (1) for 'Lexical-Coverage-Adaptive RRF' as the fix--but never actually run it on `low_overlap_100.json`! How do we know Equation (1) recovers `dense_only` performance on low-overlap queries without hurting high-overlap exact-name queries?"*

### Severity & Why It Actually Hurts
- **Severity (v1)**: **High.** **Status (v2)**: **Resolved**: Equation (1) has been run with live embeddings on both query regimes (paper Table 2B, `tab:rrf-ablation`).
- **Why it hurts**: An untested fix proposed right after a negative ablation reads as incomplete. The live run answers it, with caveats below.

### Resolution with Live Data (live Ollama `quentinz/bge-small-zh-v1.5`, 512-dim)
- **Corpus**: read-only `xiaoyu.db` snapshot, **1,307 total rows, 913 searchable** (905 searchable in Exp 1; the live DB grew by 8 searchable rows). Implemented formula: `topCoverage = min(1, lexicalHitTerms(FTS top-1) / |q_grams|)`, `wLex = alpha + 0.45 * topCoverage`, `rrf_k = 60`.
- **Queries**: Set 1 = 100 low-overlap (`low_overlap_100.json`, mean Jaccard `0.0599`); Set 2 = **50** high-overlap exact-lexical queries (mean Jaccard `0.7315`, min `0.3529`). Note: the planned high-overlap set was 100 queries; the live run used 50.

| Arm | Set 1 R@1 | Set 1 R@5 | Set 1 MRR@5 | Set 2 R@1 | Combined R@1 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| A: Pure FTS5 | 0.16 (16/100) | 0.38 | 0.2490 | 0.96 (48/50) | 0.4267 (64/150) |
| B: Fixed 0.55/0.45 | 0.35 (35/100) | 0.58 | 0.4423 | 0.96 (48/50) | 0.5533 (83/150) |
| C: Dense-Only | 0.56 (56/100) | 0.77 | 0.6440 | 0.90 (45/50) | 0.6733 (101/150) |
| D: Std RRF 0.5/0.5 | 0.48 (48/100) | 0.71 | 0.5662 | 0.96 (48/50) | 0.6400 (96/150) |
| E: Adaptive RRF (alpha=0.20) | 0.53 (53/100) | 0.77 | 0.6195 | 0.96 (48/50) | 0.6733 (101/150) |
| E: Adaptive RRF (alpha=0.10) | 0.54 (54/100) | 0.77 | 0.6345 | 0.96 (48/50) | **0.6800 (102/150)** |

- **Exact McNemar (R@1, Arm E alpha=0.20)**: Set 1 vs A `b=37, c=0` (JSON `0.0`; exact two-sided $p = 2^{-36} = 1.46 \times 10^{-11}$); vs B `b=20, c=2, p = 0.000121`; vs C `b=6, c=9, p = 0.607`. Set 2 vs C `b=3, c=0, p = 0.25`; vs A/B `b=c=0`. Combined vs A `b=37, c=0`; vs B `b=20, c=2, p = 0.000121`; vs C `b=9, c=9, p = 1.00`.
- **Alpha sweep** (same 150 queries): alpha 0.10 / 0.20 / 0.30 give Set 1 R@1 `0.54 / 0.53 / 0.49`, Set 2 R@1 `0.96 / 0.96 / 0.96`, combined R@1 `0.6800 / 0.6733 / 0.6467`.

### Honest Remaining Caveats
1. **Adaptive RRF does not fully recover dense-only on low-overlap queries**: Set 1 R@1 is 0.53 (alpha=0.20) / 0.54 (alpha=0.10) vs 0.56; 9 Set 1 queries regress vs dense-only at alpha=0.20. The rebuttal must claim bidirectional robustness, not low-overlap dominance.
2. **Combined lead is one query** (102 vs 101 of 150) and not significant at alpha=0.20 (vs dense-only `b=9, c=9, p=1.00`); no per-query McNemar was recorded for alpha=0.10.
3. **Alpha sensitivity / tuning leakage**: alpha was swept on the evaluation queries, so alpha=0.10 needs held-out validation before being presented as a default.
4. **Set 2 has n=50**, so the 3-query exact-match advantage over dense-only is not significant (`p = 0.25`).

### Ready-to-Use Rebuttal Paragraph (English)
> We thank Reviewer #2 for pushing us to test Equation (1). We have now run Coverage-Adaptive RRF with live local Ollama `quentinz/bge-small-zh-v1.5` (512-dim) embeddings over 913 searchable real memories and 150 queries: the original 100 low-overlap colloquial queries plus 50 high-overlap exact-lexical queries (Table 2B). On low-overlap queries, Adaptive RRF raises R@1 from 0.16 (FTS5) and 0.35 (fixed 0.55/0.45 fusion) to 0.53 (alpha=0.20) and 0.54 (alpha=0.10); exact McNemar gives b=37, c=0 (p = 1.46e-11) vs. FTS5 and b=20, c=2, p=0.000121 vs. fixed fusion. On high-overlap exact queries it keeps R@1 = 0.96 (48/50) with zero regressions, whereas dense-only drops to 0.90 (45/50). Combined R@1 is best for alpha=0.10 at 102/150 = 0.6800, versus 101/150 for alpha=0.20 and dense-only. We do not claim dominance on low-overlap queries alone, where dense-only remains slightly higher (0.56), nor statistical significance over dense-only overall (combined b=9, c=9, p=1.00 at alpha=0.20); the measured benefit is that Adaptive RRF stays competitive in both regimes. Because alpha was swept on these same queries, we will validate alpha=0.10 on held-out queries.

---

## Attack 7: Baseline Fairness ("Strawman Arm 1") & Hidden Local Compute Costs

### Reviewer #2's Critique
> *"The paper trumpets '0 cloud API cost' on the write path and nocturnal cold path, yet relies on local Ollama (`bge-small-zh-v1.5` and local 7B/14B LLMs) for embeddings and nocturnal consolidation. Ignoring local GPU/CPU hardware amortization, electricity, and latency while billing Arm 1 (Mem0/RAG) at cloud API rates is an apples-to-oranges cost comparison. Moreover, how do we know Arm 1 wasn't handicapped by weak default prompts?"*

### Severity & Why It Actually Hurts
- **Severity**: **Medium-High.**
- **Why it hurts**: Systems reviewers immediately spot "free local compute" accounting tricks, and NLP reviewers immediately suspect strawman baselines when authors re-implement Mem0 themselves.

### Hardcore Rebuttal Plan
1. **Transparent TCO / Compute Accounting Table**: Report **both** (a) marginal cloud API cost (RMB) AND (b) local compute footprint (wall-clock seconds per night, peak RAM/VRAM, estimated local electricity/cloud-GPU-equivalent cost at e.g. $0.50/hr for an RTX-class GPU) so readers see the honest total cost of ownership--which is still orders of magnitude cheaper than per-turn cloud LLM writes.
2. **Anti-Strawman Arm 1 Guarantee**:
   - Use **official Mem0 open-source defaults** (or explicitly version-pin the exact Mem0 library commit and prompt) rather than a hand-crippled toy RAG.
   - Give Arm 1 the **exact same static persona prompt, same chat LLM, same decoding temperature, and same $\le 450$-char memory injection budget** as Arm 3, AND include a **KV-cache-friendly Arm 1b** (placing RAG output in the dynamic tail instead of mid-prompt) so gains from static-prefix KV caching and gains from biomimetic hygiene are cleanly decoupled.

### Ready-to-Use Rebuttal Paragraph (English)
> We agree that claiming "zero cost" without accounting for local hardware compute is incomplete, and that baseline fairness requires decoupling prompt layout from memory architecture. In the revised Section 6, we report both marginal cloud API spend (RMB) and full local compute accounting (wall-clock nocturnal runtime, peak RAM/VRAM, and equivalent cloud-GPU-hour amortization for local Ollama inference). To prevent any strawman effect in Arm 1, we use the version-pinned official Mem0 extraction/retrieval pipeline with identical chat backbone, decoding settings, and $\le 450$-char injection cap, and we add an ablated Arm 1b that moves Arm 1's retrieved block into our static-prefix dynamic tail--cleanly separating KV-cache savings from biomimetic memory hygiene gains.

---

## Attack 8: Human Blind Evaluation Validity & Author-Bias Risk ("Daddy" as Rater / Persona Co-Author)

### Reviewer #2's Critique
> *"In a personal companion setting where the primary user ('Daddy') co-designed the persona and lived through the 53-day history, having the user or authors rate the 10-dimension blind rubric introduces severe familiarity and stylistic confirmation bias (favoring Xiaoyu's idiosyncratic phrasing over genuinely helpful responses). Even with anonymized outputs, can't the user instantly recognize Xiaoyu's voice?"*

### Severity & Why It Actually Hurts
- **Severity**: **High.**
- **Why it hurts**: Persona-style leakage breaks blinding. If Arm 3 sounds slightly more like Xiaoyu's known catchphrases because of memory cues, a familiar rater can de-anonymize Arm 3 and unconsciously score it higher on subjective dimensions.

### Hardcore Rebuttal Plan
1. **Strict Rater Separation**:
   - **Never include the primary user or paper authors as the sole/majority blind raters.** Recruit **3 independent external native-Chinese raters** who have never interacted with Xiaoyu, provided with the identical 1-page persona card, conversation context, and 10-dimension rubric (`bionic_memory_blind_rubric_10.md`).
   - Report **external-only** inter-rater agreement and mean rubric scores separately from any optional owner-preference rating.
2. **De-Identification & Blinding Audit**:
   - Enforce identical formatting across all 4 arms (same bubble-splitting post-processor, same static persona prompt, randomized A/B/C/D order per trajectory).
   - Run a **blinding integrity check**: ask external raters at the end to guess which arm is the proposed system; verify guess accuracy is near random chance (25%) outside of observable memory-hygiene failures.
3. **Anchor Subjective Scores to Objective Assertions**: Pair every subjective rubric dimension (e.g., anti-gaslighting, non-resurrection, no self-echo) with a **deterministic binary pass/fail check** so the paper's conclusions do not rest solely on human aesthetic preference.

### Ready-to-Use Rebuttal Paragraph (English)
> Reviewer #2 identifies an important blinding hazard in companion evaluation: a persona's primary user can easily de-anonymize outputs and introduce familiarity bias. To eliminate author and owner bias, a future external blind evaluation would use three independent external native-Chinese annotators unfamiliar with the deployment, each supplied with the same persona specification, anonymized context, and 10-dimension rubric under randomized arm order and identical bubble formatting. No such human evaluation has been run, and the paper reports none; until it is run, we anchor every companion-hygiene claim (soft-forget non-resurrection, anti-gaslighting stance retention, self-echo cooldown, and guest isolation) to deterministic binary assertions alongside the blind human rubric.

---

---

## Attack 9: "Your Longitudinal Story Has No Deployment Telemetry, and Any Stability You Show Is Confounded" (v4) -- [ADDRESSED WITH TELEMETRY + CONFOUNDER DISCLOSURE]

### Reviewer #2's Critique
> *"You claim the persona does not drift into verbose AI-assistant style, but you show no week-by-week production evidence. And if you changed code and prompts during the 53 days, any stability curve is confounded."*

### Resolution with Live Data (`growth_53day_telemetry.json`, Figure 7)
- Window `2026-10-28` to `2026-12-19`, 53 days; 5,192 traces, 2,738 valid human turns, 2,454 filtered non-human traces. The earlier extractor audit used 5,183 raw traces and a stricter 1,865 pure-human subset; the telemetry JSON does not record its filter predicate, so both counts are reported as recorded.
- 1,365 four-state memories: detail 643 (47.11%), summary 272 (19.93%), ghost 393 (28.79%), suppressed 57 (4.18%). The earlier inventory had 1,352 (detail 630); the difference is confined to `detail`.
- Eight weeks (W1--W8): weekly single-bubble P50 is 10.0--13.0 characters and weekly P90 is 15.0--25.0; global P50 = 11.0, P90 = 19.0, P99 = 39.0 over 4,827 bubbles. No drift toward long customer-service-style replies is visible in P50/P90. Caveat: weekly P99 reached 54.89 in W1, and weekly reply volume fell from 783 turns (W1) to 44 (W8).
- **Confounder Disclosure** (from the JSON): code, prompts and memory-gate policies were continuously iterated during the 53 days, so this is anti-drift deployment telemetry, not an unconfounded causal ablation.

### Ready-to-Use Rebuttal Paragraph (English)
> We added aggregate production telemetry for the full 53-day deployment (Figure 7). Across eight consecutive weeks, single-bubble reply length stays short (weekly P50 10.0--13.0 characters; global P50 = 11.0, P90 = 19.0 over 4,827 bubbles), with no visible drift toward verbose assistant-style replies in the median or P90. We disclose explicitly that code, prompts and memory gates were iterated during this period, so we present this as anti-drift deployment telemetry rather than a causal ablation.

---

## Attack 10: "Grounding Was Only Tested on Chinese Short Entities" (v4) -- [RESOLVED WITH LIVE DATA, SMALL-n CAVEAT]

### Reviewer #2's Critique
> *"Your `is_grounded()` evidence is a 7-case Chinese short-entity test plus one English persona probe. What about code-switched Chinese/English forwarding, the realistic attack for a bilingual user?"*

### Resolution with Live Data (`bilingual_grounding_results.json`)
- 60 adversarial cases on live `memory.py:is_grounded()`: 20 Chinese, 20 English, 20 code-switched zh/en; 30 gold-grounded and 30 gold-not-grounded.
- Recorded result: 60/60 (100.0%), FP = 0, FN = 0, external leak rate 0.0%, own false-reject rate 0.0%; each stratum 20/20; empty failure autopsy.
- Median latency 38.75 us overall (P95 81.40 us). Note: the overall median is **not** below 25 us; only the Chinese stratum median is close (27.05 us).
- Small-n caveat: Wilson 95% CI for accuracy is [0.9398, 1.0]; for the leak rate [0, 0.1135].
- Source caveat: the JSON records only this final run. It does not contain an initial 58/60 run or the case IDs of pre-fix code-switched forwarding leaks (e.g., a Rust/K8s blog or a SQLite WAL article), so the rebuttal does not cite pre-fix Bilingual-60 numbers until that record is provided.

### Ready-to-Use Rebuttal Paragraph (English)
> We added a Bilingual-60 adversarial grounding stress test on the live guard: 20 Chinese, 20 English and 20 code-switched cases. The recorded run passes 60/60 (100.0%) with zero external leaks and zero false rejections, at a median latency of 38.75 microseconds. Because n = 60, the Wilson 95% lower bound on accuracy is 0.9398, and we state this bound rather than claiming perfect generalization.

---

## Attack 11: "KV Prefix-Cache Protection Is Only an LCP Anecdote" (v4) -- [ADDRESSED WITH SIMULATION, NOT PROVIDER BILLING]

### Reviewer #2's Critique
> *"You report prompt LCP growing from 200 to 2,294 characters, but never quantify cache hits, cache breaks, or cost across sessions."*

### Resolution (`kv_cache_prefix_results.json`, Figure 8)
- **Deterministic 64-token block-level simulation**, 100 turns over 7 simulated days; not live provider billing.

| Architecture | Overall hit | Warm-turn hit | Cache breaks | Sim. cost reduction vs A (0.1x cached) | (0.5x cached) |
|---|---:|---:|---:|---:|---:|
| A: header clock + mid-prompt RAG | 0.00% | 0.00% | 99 | 0.00% | 0.00% |
| B: tail clock + uncapped RAG | 60.98% | 61.51% | 3 | 56.83% | 33.49% |
| C: prefix lock + immediate redact | 91.48% | 92.21% | 9 | 86.53% | 58.65% |
| D (ours): prefix lock + deferred redact | **91.67%** | **92.41%** | 6 | **86.68%** | **58.77%** |

- Caveats: the JSON has no separate count of mid-session forgetting-induced breaks. Arch B has fewer breaks (3) than D (6) but a far lower hit ratio. Real provider KV hit rates remain part of the unrun Table 4.

### Ready-to-Use Rebuttal Paragraph (English)
> We added a deterministic 64-token block-level prefix-cache simulation over 100 turns and 7 simulated days (Figure 8). Our layout (static prefix lock, dynamic tail of at most 450 characters, deferred redaction) reaches a 91.67% overall and 92.41% warm-turn prefix-cache hit rate with 6 cache breaks, versus 0.00% and 99 breaks for a header-clock, mid-prompt-RAG layout; simulated input cost falls by 86.68% under 0.1x cached pricing and 58.77% under 0.5x cached pricing. We label these as simulation results; provider-measured KV hit rates belong to the pending Table 4 replay.

---

## Attack 12: "Scaling Results Are Python-Only and Not Portable" (v4) -- [RESOLVED WITH LIVE DATA]

### Reviewer #2's Critique
> *"Experiment 2 is a Python measurement. Does the prefilter speedup survive a native Node.js port, and do the two runtimes agree numerically?"*

### Resolution (`ts_scaling_results.json`)
- Native Node.js `v26.13.0` (V8 build recorded in the results JSON), 50 queries per scale.

| Scale | BF P50 (ms) | PF P50 (ms) | Speedup | Polarity false merges | Decision agreement |
|---:|---:|---:|---:|---:|---:|
| 1,000 | 0.2847 | 0.0546 | 5.22x | 0 | 1.00 |
| 5,000 | 1.3149 | 0.1645 | 8.00x | 0 | 1.00 |
| 10,000 | 2.8804 | 0.2497 | 11.54x | 0 | 1.00 |
| 30,000 | 9.7879 | 0.7582 | 12.91x | 0 | 1.00 |

- At 30k, P50 drops from 9.79 ms to 0.76 ms (12.91x). Unlike Python Exp 2, the native prefilter is already faster at 1k.
- Parity: the scaling JSON records no Python/JS parity measurement. The repository test `tests/test_py_js_parity.py` requires Adaptive RRF coverage, weights and scores to agree within 1e-6 and passed on our verification box under Node.js v24.24.0 (not v26).

### Ready-to-Use Rebuttal Paragraph (English)
> We ported the write-path deduplication prefilter to native Node.js and ran it on Node.js v26.13.0. At 30k items, P50 latency drops from 9.79 ms to 0.76 ms (12.91x speedup), with zero polarity-conflict false merges and decision agreement 1.00 at every scale from 1k to 30k. Cross-runtime parity of Adaptive RRF is checked separately by the repository parity test (tolerance 1e-6), which passed on our verification machine under Node.js v24.24.0.

---

## Remaining Priority Matrix (v7)

**Resolved: 4/8 original attacks (#1, #2, #3, #6) + 4/4 new v4 pillars (#9--#12, with stated caveats).** v6 adds the `dual_track` fix and real-world verify step to Attack 2. **Still OPEN / UNRUN**: the 53-day 4-arm cloud API replay and the 3-person blind human evaluation. Suggested new follow-up (P2): rerun `dual_track` on a fresh, untouched holdout sample.

| Priority | Attack | Status | Concrete Action | Effort | Cost |
| :--- | :--- | :--- | :--- | :--- | :--- |
| -- | Attack 1 ($N=1$ external validity) | **RESOLVED WITH LIVE DATA** (Table 6, $N=3$) | Done: 3 personas x 20 turns, all six invariants pass; English short-entity leak found and fixed. Scope: architectural invariants only | -- | -- |
| -- | Attack 2 (2/2 recall collapse) | **[RESOLVED WITH DIAGNOSE-FIX-VERIFY HOLDOUT-100 EVIDENCE]** (Table 5 + Holdout-100 `bio` and `dual_track`) | Done: live cascade Pareto on constructed 120-item diagnostic set; v5 adds the Holdout-100 audit, which shows a negative domain shift (recall 0.100; cascade identical to all-LLM, McNemar discordant = 0, p = 1.0) | -- | -- |
| -- | Attack 3 (Exp 2 near-duplicates too easy) | **RESOLVED WITH LIVE DATA** (Exp 2B, Table 3B) | Done. Follow-up (P2): Exp 2 Jaccard [0.70, 0.85] boundary stress test; improve 40% conflict recall | -- | -- |
| -- | Attack 6 (Untested Adaptive RRF) | **RESOLVED WITH LIVE DATA** (Table 2B) | Done. Follow-up (P2): validate alpha=0.10 on held-out queries | -- | -- |
| **P0 (Remaining unrun item 1)** | Attack 5 (empty Section 6 table) | **OPEN / UNRUN**; empty table removed in v7, replay described as ongoing work | Execute 53-day 4-arm formal cloud API replay (+ Arm 1b); no results reported | ~1 day | Cloud API budget |
| **P1 (Method)** | Attack 4 (Train/Test Leak & Pseudonyms) | OPEN | Split Days 1--35 (dev) vs. 36--53 (held-out) + log embedding cosine shift | ~2 hrs | **0 RMB** (local) |
| **P0 (Remaining unrun item 2)** | Attack 8 (3-person blind human evaluation) | **OPEN / UNRUN**; not promised in the paper | Use 3 independent external Chinese raters and report agreement | ~1 day | Rater stipend |
| **P2 (Cost)** | Attack 7 (Local Compute Accounting) | OPEN | Add local compute TCO row (incl. local 14B inference latency) | ~1 hr | Minimal |
| -- | Attack 2 follow-up | **DONE (v5 diagnose, v6 fix + verify)**: Holdout-100 diagnose-fix-verify loop | Open-domain held-out recall audit for the cascade on 100 blind-labeled real turns | Done | 0 cloud fee (local Ollama) |
| **P2 (Tuning)** | Attack 6 follow-up | OPEN | Held-out alpha validation | ~1 hr | **0 RMB** (local) |
| **P2 (Stress)** | Attack 3 follow-up | OPEN | Jaccard $[0.70, 0.85]$ perturbations to Exp 2 | ~1 hr | **0 RMB** (local) |
| -- | Attack 9 (longitudinal telemetry) | ADDRESSED (v4 telemetry + confounder disclosure) | Done: 8-week P50/P90 stability reported as telemetry, not causal ablation | -- | -- |
| -- | Attack 10 (bilingual grounding) | RESOLVED WITH LIVE DATA (Bilingual-60 60/60) | Done; small-n Wilson bound stated; pre-fix 58/60 record not in JSON | -- | -- |
| -- | Attack 11 (KV prefix cache) | ADDRESSED (deterministic simulation) | Done; provider-measured KV hit awaits the unrun replay | -- | -- |
| -- | Attack 12 (native Node scaling) | RESOLVED WITH LIVE DATA (Node v26.13.0) | Done: 12.91x at 30k; parity from separate test under Node v24.24.0 | -- | -- |
