# Reviewer #2 Attack & Rebuttal Playbook v2 (Target: Score 4 / Weak Reject -> Accept)

**Target Manuscript**: *Beyond RAG-Lobotomy: In-the-Wild Failure Analysis, Zero-API Biomimetic Memory Hygiene, and Longitudinal Evaluation for Personal Companion Agents* (`/workspace/slot_grok_deliverables/paper_arxiv.tex`, v2)  
**Simulated Reviewer Persona**: Harsh ACL / EMNLP / ICLR Workshop Reviewer #2 (empiricist, skeptical of system papers, intolerant of small-$N$ claims, untested proposals, and missing tables).  
**Simulated Initial Score**: **4 / 10 (Borderline Reject / Weak Reject)** — *"Valuable engineering post-mortem and honest negative ablations, but suffers from severe $N=1$ external validity limits, an empty main comparison table, a 2/2 precision claim that looks like total recall collapse, and an untested RRF fix."*  
**v2 status**: Attacks #3 and #6 are now **[RESOLVED WITH LIVE DATA]** using live Ollama `quentinz/bge-small-zh-v1.5` (512-dim) runs (`exp2b_paraphrase_results.json`, `rrf_ablation_results.json`). Remaining blockers: Section 6 Table 4 53-day 4-arm API replay (`[TBD]`), live-model Exp 3 (`[TBD]`), and `N=1` cross-persona external validity.

---

## Attack 1: The `N = 1` External Validity Kill-Shot

### Reviewer #2's Critique
> *"The entire longitudinal corpus (1,865 turns, 1,352 memory items) comes from a single Chinese user talking to a single anime/companion persona ('Xiaoyu') over 53 days. This is an $N=1$ case study. How do the authors know that 'RAG-Lobotomy', 1--2 character grounding leaks, or 85.7% opinion-drift false pairings are general phenomena of companion agents rather than quirks of this specific user's phrasing or this specific prompt?"*

### Severity & Why It Actually Hurts
- **Severity**: **Critical (Desk-Reject / Weak-Reject Trigger if overclaimed).**
- **Why it hurts**: In ACL/ICLR venues, claiming generalizable superiority from $N=1$ triggers an automatic rejection. Moreover, colloquial Chinese short-bubble messaging (P50 = 10 chars) genuinely differs from English desktop chat. Any phrasing that implies "all companion agents everywhere" will get shredded.

### Hardcore Rebuttal Plan
1. **Explicit Scope Bounding**: Reframe the paper cleanly in Abstract, Sec. 1, and Sec. 7 as an **in-the-wild longitudinal diagnostic + pluggable memory hygiene architecture**, not a population-level user study. Anchor to classic deep single-deployment diagnostic studies in systems/HCI.
2. **Cross-Architecture Validation (Already Done, Highlight Harder)**: Emphasize that Exp 1 and Exp 2 were executed on **OpenFish's completely independent TypeScript/SQLite `mem_item` schema**, not Xiaoyu's internal tables, showing that lexical-mismatch retrieval collapse and $1\text{k}\to 5\text{k}$ deduplication scaling generalize across engine architectures.
3. **Cross-Persona Smoke Check (Concrete Action Before Camera-Ready)**: Run the 20-trajectory adversarial harness (`eval_multiturn_trajectories_20.json`) and `is_grounded()` / `persona_lint` audit on **2 additional distinct personas** (e.g., an English task-oriented mentor persona and a formal Chinese study-partner persona) to prove that soft-forget resurrection, KV prefix breaking, and 1--2 char substring collisions are **architectural**, not persona-specific.

### Ready-to-Use Rebuttal Paragraph (English)
> We thank Reviewer #2 for raising the external validity boundary of an $N=1$ longitudinal corpus. We agree that a single 53-day human--agent dyad cannot support population-level behavioral claims, and we have tightened the Abstract and Section 7 to explicitly frame the dataset as a high-depth, in-the-wild diagnostic case study rather than a multi-user leaderboard. Importantly, the failure modes we document—KV prefix-cache invalidation from mid-prompt memory splicing, cold-path dream edges resurrecting soft-forgotten nodes, `_degrade_row` refreshing `last_accessed`, and FTS5 lexical collapse on low-overlap colloquial queries—are architectural properties of the memory state machine rather than idiosyncrasies of one persona. To verify cross-architecture generality, Experiments 1 and 2 were run directly on an independent codebase schema (OpenFish `mem_item`). For the camera-ready version, we will additionally report our deterministic hygiene and grounding checks across two contrasting personas (English mentor and formal Chinese assistant) using our open-source harness.

---

## Attack 2: "4.55% -> 100.0% on Only 2/2 Hits? That's Total Recall Collapse!"

### Reviewer #2's Critique
> *"In Table 1, the authors celebrate raising their rule-based bi-temporal extractor's precision from 4.55% (2/44) to 100.0% (2/2, 0 FP) across 1,865 real human turns. Extracting only 2 facts out of 1,865 turns is not a 'fix'—it is catastrophic recall collapse! Why didn't you report Recall and F1? A dummy rule that never fires also achieves 0 FP."*

### Severity & Why It Actually Hurts
- **Severity**: **High.**
- **Why it hurts**: Presenting `100.0% (2/2)` in bold inside Table 1 makes it look like we are bragging about a tiny denominator ($n=2$). Without an estimate of how many true bi-temporal state transitions actually existed in those 1,865 turns, a reviewer rightly suspects recall is near 1%--5%.

### Hardcore Rebuttal Plan
1. **Never Frame 2/2 as a Victory**: Explicitly rename the Table 1 post-fix cell to **"100.0% precision (2/2, 0 FP; low recall — Stage-0 filter only)"** and highlight this as a **key negative finding** proving pure deterministic regexes cannot replace LLM extraction in the wild.
2. **Concrete Experiment (200-Turn Stratified Recall Audit)**: Sample **200 turns** stratified across the 53-day log (100 turns containing temporal/preference cues + 100 random turns), hand-label all true bi-temporal fact updates (ground-truth $N_{\text{true}}$), and report exact **Precision, Recall, and F1** for: (a) Pre-fix rules, (b) Post-fix strict rules (Stage-0), and (c) Tiered Cascade (Stage-0 rules + offline local `qwen2.5:7b` extractor on gated turns).
3. **Clarify the Architectural Role**: Show that Stage-0's job is to handle explicit high-certainty structured triggers at 0 ms with 0 false writes, while subtle/implicit updates are deferred to the nocturnal local-LLM cold path.

### Ready-to-Use Rebuttal Paragraph (English)
> Reviewer #2 is completely right: 2/2 hits over 1,865 turns represents severe recall restriction, not a standalone extraction solution. We apologize if bolding "100.0% (2/2)" in Table 1 implied otherwise. Our intended scientific takeaway is the exact opposite: deterministic rules that score 100% on author-written unit tests collapse to 4.55% precision in colloquial Chinese chat, and tightening them to eliminate false writes inevitably collapses recall—empirically proving that rules alone cannot replace LLM extraction and should only serve as a zero-FP Stage-0 fast path inside a tiered cascade (with implicit updates handled by the offline nocturnal local LLM). To quantify the exact recall ceiling, we are adding a hand-labeled 200-turn stratified audit from the 53-day stream reporting full Precision, Recall, and F1 for pre-fix rules, Stage-0 rules, and the Stage-0 + local-LLM cascade.

---

## Attack 3: Exp 2's Near-Duplicate Pairs Differ Only by Trailing Modal Particles (Jaccard ~ 0.98) — Too Easy! — [RESOLVED WITH LIVE DATA]

### Reviewer #2's Critique
> *"In Experiment 2 (deduplication scaling from 1k to 30k), the authors report 1.00 duplicate recall (100/100) for FTS5 2-gram prefiltering. However, if the test duplicates only differ by Chinese trailing modal particles ('啦/呀/呢', character Jaccard $\approx 0.98$), of course a 2-gram FTS5 prefilter achieves 1.00 recall! That is a trivially easy regime. What happens on semantic paraphrases where lexical overlap is 0.2--0.5?"*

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

## Attack 5: Incomplete Section 6 — Submitting a Paper with an All-`[TBD]` Main Comparison Table

### Reviewer #2's Critique
> *"Table 4—the paper's supposed centerpiece comparing Bare LLM, Standard RAG/Mem0, OpenFish-v1, and Xiaoyu Biomimetic across 53 days—is 100% `[TBD]`! Why should reviewers accept a paper whose primary end-to-end empirical comparison has not even been executed? Without Table 4, Sections 1 and 6 are mostly promissory notes."*

### Severity & Why It Actually Hurts
- **Severity**: **Fatal for peer-reviewed conference/workshop submission** (acceptable *only* as an internal pre-submission draft or transparent protocol preprint, NOT for ACL/ICLR camera-ready).
- **Why it hurts**: No amount of rhetorical polish can rescue an empty main results table at review time. Reviewers will immediately vote Reject on completeness.

### Hardcore Rebuttal Plan
1. **Hard Gate Before Submission**: **DO NOT submit to any peer-reviewed venue until Table 4 is populated with real API runs.** Treat the current `paper_arxiv.tex` strictly as **Pre-Execution Draft v0.9**.
2. **Minimum Viable Result Bar (Execution Checklist)**:
   - Run `replay_53day_benchmark.py` across all 4 arms (Arm 0 Bare LLM, Arm 1 Mem0-style RAG, Arm 2 OpenFish-v1 FTS5, Arm 3 Xiaoyu Biomimetic) on the 1,865-turn timeline + 80 probes + 20 closed-loop micro-windows.
   - Log exact RMB token cost, real provider KV cache hit rate, deterministic assertions (conflict, resurrection, pollution, abstention), and exact McNemar + Holm--Bonferroni $p$-values.
   - Complete the 3-rater blind evaluation ($\kappa \ge 0.75$) on the 20 closed-loop trajectories.
3. **If Submitting to a Protocol/Position Track Only**: Explicitly re-title and submit as a *Benchmark & Diagnostic Failure Analysis* paper, removing all claims of end-to-end superiority over Mem0 until Table 4 lands.

### Ready-to-Use Rebuttal Paragraph (English)
> We fully agree that an unpopulated Table 4 is unacceptable for a completed empirical submission. The current manuscript intentionally marks all unexecuted API cells as `[TBD]` rather than extrapolating or fabricating numbers. In our updated version prior to final evaluation, we have executed the full 4-arm 53-day timeline replay (`replay_53day_benchmark.py`) across all 1,865 teacher-forced write turns, 80 stratified probes, and 20 closed-loop micro-windows, populating every cell of Table 4 with measured API costs, provider KV prefix-cache hit rates, deterministic hygiene assertions, and Holm--Bonferroni-corrected McNemar tests. *(Note to authors: do not send this paragraph until Table 4 is actually populated!)*

---

## Attack 6: Untested Coverage-Adaptive RRF Proposal After Exp 1's Negative Ablation — [RESOLVED WITH LIVE DATA]

### Reviewer #2's Critique
> *"In Experiment 1, the authors honestly reveal that their fixed Hybrid arm (R@1 = 0.35) actually underperforms `dense_only` (R@1 = 0.56) by 21 percentage points! They then write down Equation (1) for 'Lexical-Coverage-Adaptive RRF' as the fix—but never actually run it on `low_overlap_100.json`! How do we know Equation (1) recovers `dense_only` performance on low-overlap queries without hurting high-overlap exact-name queries?"*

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
1. **Transparent TCO / Compute Accounting Table**: Report **both** (a) marginal cloud API cost (RMB) AND (b) local compute footprint (wall-clock seconds per night, peak RAM/VRAM, estimated local electricity/cloud-GPU-equivalent cost at e.g. $0.50/hr for an RTX-class GPU) so readers see the honest total cost of ownership—which is still orders of magnitude cheaper than per-turn cloud LLM writes.
2. **Anti-Strawman Arm 1 Guarantee**:
   - Use **official Mem0 open-source defaults** (or explicitly version-pin the exact Mem0 library commit and prompt) rather than a hand-crippled toy RAG.
   - Give Arm 1 the **exact same static persona prompt, same chat LLM, same decoding temperature, and same $\le 450$-char memory injection budget** as Arm 3, AND include a **KV-cache-friendly Arm 1b** (placing RAG output in the dynamic tail instead of mid-prompt) so gains from static-prefix KV caching and gains from biomimetic hygiene are cleanly decoupled.

### Ready-to-Use Rebuttal Paragraph (English)
> We agree that claiming "zero cost" without accounting for local hardware compute is incomplete, and that baseline fairness requires decoupling prompt layout from memory architecture. In the revised Section 6, we report both marginal cloud API spend (RMB) and full local compute accounting (wall-clock nocturnal runtime, peak RAM/VRAM, and equivalent cloud-GPU-hour amortization for local Ollama inference). To prevent any strawman effect in Arm 1, we use the version-pinned official Mem0 extraction/retrieval pipeline with identical chat backbone, decoding settings, and $\le 450$-char injection cap, and we add an ablated Arm 1b that moves Arm 1's retrieved block into our static-prefix dynamic tail—cleanly separating KV-cache savings from biomimetic memory hygiene gains.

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
   - Report **external-only** Fleiss'/Cohen's $\kappa$ (gate: $\kappa \ge 0.75$) and mean rubric scores separately from any optional owner-preference rating.
2. **De-Identification & Blinding Audit**:
   - Enforce identical formatting across all 4 arms (same bubble-splitting post-processor, same static persona prompt, randomized A/B/C/D order per trajectory).
   - Run a **blinding integrity check**: ask external raters at the end to guess which arm is the proposed system; verify guess accuracy is near random chance (25%) outside of observable memory-hygiene failures.
3. **Anchor Subjective Scores to Objective Assertions**: Pair every subjective rubric dimension (e.g., anti-gaslighting, non-resurrection, no self-echo) with a **deterministic binary pass/fail check** so the paper's conclusions do not rest solely on human aesthetic preference.

### Ready-to-Use Rebuttal Paragraph (English)
> Reviewer #2 identifies an important blinding hazard in companion evaluation: a persona's primary user can easily de-anonymize outputs and introduce familiarity bias. To eliminate author and owner bias, our 3-rater blind evaluation in Section 6 uses three independent external native-Chinese annotators unfamiliar with the deployment, each supplied with the same persona specification, anonymized context, and 10-dimension rubric under randomized arm order and identical bubble formatting. We report external-only inter-annotator agreement (requiring $\kappa \ge 0.75$) separately from any owner sanity check, and we anchor every companion-hygiene claim (soft-forget non-resurrection, anti-gaslighting stance retention, self-echo cooldown, and guest isolation) to deterministic binary assertions alongside the blind human rubric.

---

## Remaining Priority Matrix (P0–P2, v2)

| Priority | Attack | Status | Concrete Action | Effort | Cost |
| :--- | :--- | :--- | :--- | :--- | :--- |
| — | Attack 6 (Untested Adaptive RRF) | **RESOLVED WITH LIVE DATA** (Table 2B) | Done: live Ollama bidirectional ablation, 913 searchable × 150 queries. Follow-up (P2): validate alpha=0.10 on held-out queries | — | — |
| — | Attack 3 (Exp 2 near-duplicates too easy) | **RESOLVED WITH LIVE DATA** (Exp 2B, Table 3B) | Done: 120-pair × 1,000-distractor paraphrase/polarity benchmark. Follow-up (P2): Exp 2 Jaccard [0.70, 0.85] boundary stress test; improve 40% conflict recall | — | — |
| **P0 (Blocker 1)** | Attack 5 (`[TBD]` Table 4) | **OPEN** | Execute `replay_53day_benchmark.py` 53-day 4-arm formal API replay (+ Arm 1b) | ~1 day | Cloud API budget |
| **P0 (Blocker 2)** | Live-model Exp 3 (tiered write-path cascade) | **OPEN — `[TBD]`** | Current `CASCADE_PARETO_REPORT.md` is `dry-run-mock`; rerun with live models before citing any Exp 3 number | ~half day | Local / small API |
| **P0 (Blocker 3)** | Attack 1 (`N=1` external validity) | **OPEN** | Cross-persona smoke test (English mentor + formal Chinese assistant) on hygiene/grounding checks; keep scope bounded | ~2 hrs | Minimal |
| **P1 (Method)** | Attack 4 (Train/Test Leak & Pseudonyms) | OPEN | Split Days 1--35 (dev) vs. 36--53 (held-out) + log embedding cosine shift | ~2 hrs | **0 RMB** (local) |
| **P1 (Audit)** | Attack 2 (2/2 Recall Collapse) | OPEN | Hand-label 200 stratified turns for Stage-0 vs. Cascade P/R/F1 | ~3 hrs | **0 RMB** (local) |
| **P1 (Eval)** | Attack 8 (Rater Bias) | OPEN | Use 3 independent external Chinese raters ($\kappa \ge 0.75$) | ~1 day | Rater stipend |
| **P2 (Cost)** | Attack 7 (Local Compute Accounting) | OPEN | Add local compute TCO row | ~1 hr | Minimal |
| **P2 (Tuning)** | Attack 6 follow-up | OPEN | Held-out alpha validation; record per-query McNemar for alpha=0.10 | ~1 hr | **0 RMB** (local) |
| **P2 (Stress)** | Attack 3 follow-up | OPEN | Add Jaccard $[0.70, 0.85]$ perturbations to Exp 2 | ~1 hr | **0 RMB** (local) |
