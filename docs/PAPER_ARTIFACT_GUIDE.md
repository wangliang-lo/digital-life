# Paper Artifact Guide (`Table 1–6` & `Figure 1–6`)

One-page reproducibility index mapping every paper Table and Figure in [`paper/paper_arxiv.tex`](../paper/paper_arxiv.tex) to its exact source JSON artifact, one-line reproduction command, and verified headline numbers.

> **Honesty Rule**: Every number below comes from verified repository artifacts or `run_tests.py` (`408 tests / 0 failures`). Unexecuted cloud API experiments are explicitly marked `[TBD]`.

---

## 1. Quick Mapping: Paper Tables → Source JSON → Reproduction Command

| Paper Ref | Content | Source Artifact (Relative Path) | Exact Reproduction Command | Key Measured Numbers |
|---|---|---|---|---|
| **Table 1** (`tab:audit`) | In-the-wild audit (1,865 human turns) & 30-day cold-path replay | [`paper/paper_arxiv.tex`](../paper/paper_arxiv.tex) & [`docs/BENCHMARK_REPORT.md`](BENCHMARK_REPORT.md) | `python run_tests.py` | Rule prec. **4.55% → 100.0%** (2/2, 0 FP); 1–2 char leak **7/7 → 0/7**; dream resurrection **23/23 → 0**; opinion-drift FP **85.7% → 0**; hippocampus **340.85 → 43.17 ms** (**7.9×**); LCP **200 → 2,294 chars** |
| **Table 2** (`tab:exp1`) | OpenFish `mem_item` Exp 1: low-overlap colloquial retrieval (`n=100`) | [`benchmarks/openfish_v2/exp12_results.json`](../benchmarks/openfish_v2/exp12_results.json) | `python benchmarks/openfish_v2/bench_openfish_v2.py` | FTS5 R@1 **0.16** / R@5 **0.38**; Hybrid (0.55/0.45) R@1 **0.35** / R@5 **0.58** (McNemar `p=3.81e-6`, 0 reg.); BM25-only **0.31**; Dense-only **0.56** |
| **Table 2B / 3** (`tab:rrf-ablation`) | Bidirectional Coverage-Adaptive RRF ablation (`n=150`: 100 low + 50 high) | [`benchmarks/openfish_v2/rrf_ablation_results.json`](../benchmarks/openfish_v2/rrf_ablation_results.json) | `python benchmarks/openfish_v2/bench_rrf_ablation.py --provider ollama` | Set 1 R@1: A **0.16**, B **0.35**, C **0.56**, D **0.48**, E(`α=0.20`) **0.53**, E(`α=0.10`) **0.54**; Set 2 R@1: C **0.90** vs A/B/D/E **0.96**; Combined R@1: **0.6800** (`102/150` at `α=0.10`) |
| **Table 3 / 4** (`tab:exp2`) | OpenFish `extract.ts` dedup scaling (`1k → 30k`, full batch-100) | [`benchmarks/openfish_v2/exp12_results.json`](../benchmarks/openfish_v2/exp12_results.json) | `python benchmarks/openfish_v2/bench_openfish_v2.py` | 30k: Single P50 **103.38 → 16.72 ms** (**6.18×**); Batch-100 **10,640.4 → 2,576.8 ms** (**4.13×**); RAM **235.81 → 9.92 MB** (**23.8×**); Recall **1.00**; break-even **~410** writes |
| **Table 3B / 5** (`tab:exp2b-paraphrase`) | Exp 2B paraphrase dedup vs. polarity-flip conflict guard (`n=120` + 1k distractors) | [`benchmarks/openfish_v2/exp2b_paraphrase_results.json`](../benchmarks/openfish_v2/exp2b_paraphrase_results.json) | `python benchmarks/openfish_v2/bench_paraphrase_dedup.py --provider ollama` | M2 dense false-merge **13.33%** (4/30) → M3 guard **0.00%** (0/30); 3-state acc **50.83% → 60.83%** (McNemar `p=0.0075`); Dedup P **1.0000**, Conflict Det. R **40.00%** |
| **Table 6 (Exp 3)** | LIVE `qwen2.5:14b` tiered write-path cascade Pareto (`n=120`) | [`benchmarks/openfish_v2/cascade_pareto_results.json`](../benchmarks/openfish_v2/cascade_pareto_results.json) | `python benchmarks/openfish_v2/bench_cascade_pareto.py --provider ollama` | `S0_all_cloud_llm`: 120 calls, F1 **0.884**, Trap FP **20.0%**; `S1_pure_rules_only`: 0 calls, F1 **0.459**; `S2_cascade_recall`: **39** calls (**-67.5%**), **-64.6%** tokens, F1 **0.929** (**+4.5 pt**), Trap FP **0.0%**; `S3_local_ollama_only`: 47 calls, F1 **0.916** |
| **Table `replay`** (`tab:replay`) | 53-day longitudinal 4-arm timeline replay (1,865 turns, 80 probes) | [`docs/REPLAY_53DAY_SPEC.md`](REPLAY_53DAY_SPEC.md) | *Pending cloud API budget execution* | **`[TBD]`** — zero fabricated scores |
| **Cross-Persona (`N=3`)** | Generalization check across 3 personas / 2 languages (20 turns each) | [`benchmarks/cross_persona_n3/cross_persona_n3_results.json`](../benchmarks/cross_persona_n3/cross_persona_n3_results.json) | `python benchmarks/cross_persona_n3/bench_cross_persona_n3.py --tools-dir chat_bridge/tools --strict-repo` | `all_pass=True`, LCP **100.0%**, Resurrection **0.0%**, Short-entity leak **0.0%** (EN leak fixed **40% → 0%**), Conflict Win **100.0%**, Cooldown **100.0%**, max **P95 = 0.958 ms** |

---

## 2. Quick Mapping: Paper Figures (`paper/figures/`) → Source Data

| Figure | SVG File | Source JSON / Spec | Key Visual Takeaway |
|---|---|---|---|
| **Fig 1** | [`paper/figures/fig1_architecture.svg`](../paper/figures/fig1_architecture.svg) | [`paper/paper_arxiv.tex`](../paper/paper_arxiv.tex) Sec. 3 | Dual hot (`<5 ms`, 0 cloud writes) / cold (nocturnal local Ollama) architecture with static-prefix KV cache |
| **Fig 2** | [`paper/figures/fig2_openfish_exp1_recall.svg`](../paper/figures/fig2_openfish_exp1_recall.svg) | [`benchmarks/openfish_v2/exp12_results.json`](../benchmarks/openfish_v2/exp12_results.json) & [`rrf_ablation_results.json`](../benchmarks/openfish_v2/rrf_ablation_results.json) | Low-overlap R@1 jump (`0.16 → 0.35 → 0.53/0.54`) and high-overlap exact preservation (`0.96` vs dense `0.90`) |
| **Fig 3** | [`paper/figures/fig3_openfish_exp2_scaling.svg`](../paper/figures/fig3_openfish_exp2_scaling.svg) | [`benchmarks/openfish_v2/exp12_results.json`](../benchmarks/openfish_v2/exp12_results.json) | `1k → 5k` inflection point; `6.18×` speedup and `23.8×` RAM reduction at 30k |
| **Fig 4** | [`paper/figures/fig4_wild_hardening_before_after.svg`](../paper/figures/fig4_wild_hardening_before_after.svg) | [`paper/paper_arxiv.tex`](../paper/paper_arxiv.tex) Table 1 | Pre-fix vs. post-fix elimination of all 5 pollution/resurrection failure classes |
| **Fig 5** | [`paper/figures/fig5_exp2b_paraphrase_vs_conflict.svg`](../paper/figures/fig5_exp2b_paraphrase_vs_conflict.svg) | [`benchmarks/openfish_v2/exp2b_paraphrase_results.json`](../benchmarks/openfish_v2/exp2b_paraphrase_results.json) | Polarity false-merge cut `13.33% → 0.00%` and 3-state accuracy lift `50.83% → 60.83%` |
| **Fig 6** | [`paper/figures/fig6_exp3_cascade_pareto.svg`](../paper/figures/fig6_exp3_cascade_pareto.svg) | [`benchmarks/openfish_v2/cascade_pareto_results.json`](../benchmarks/openfish_v2/cascade_pareto_results.json) | LIVE `qwen2.5:14b` Pareto frontier: `S2_cascade_recall` beats `S0_all_cloud_llm` (`0.929` vs `0.884`) at `-67.5%` calls |

LaTeX/PGFPlots source for print builds: [`paper/figures/figures_pgfplots.tex`](../paper/figures/figures_pgfplots.tex).

---

## 3. Offline Zero-API Quick Verification (No GPU / No Ollama Required)

```bash
# 1. Full unit & integration regression suite (408 tests / 0 failures)
python run_tests.py

# 2. Cross-persona generalization suite (N=3) strictly bound to repo modules
python benchmarks/cross_persona_n3/bench_cross_persona_n3.py --tools-dir chat_bridge/tools --strict-repo

# 3. Exp 3 tiered cascade pipeline smoke test (mock provider, 0 API)
python benchmarks/openfish_v2/bench_cascade_pareto.py --dry-run-mock

# 4. Exp 2B paraphrase/conflict guard pipeline check (offline simulated vectors)
python benchmarks/openfish_v2/bench_paraphrase_dedup.py --offline-sim

# 5. Exp 1B Adaptive RRF pipeline check (quick mode)
python benchmarks/openfish_v2/bench_openfish_v2.py --quick
```

---

## 4. Full Local Ollama Reproduction (`bge-small-zh-v1.5` + `qwen2.5:14b`)

Ensure local Ollama is running with both models pulled:

```bash
ollama pull quentinz/bge-small-zh-v1.5
ollama pull qwen2.5:14b

# Exp 1 & Exp 2 (live 512-dim embeddings + 1k-30k scaling)
python benchmarks/openfish_v2/bench_openfish_v2.py

# Exp 1B (bidirectional Coverage-Adaptive RRF ablation, n=150)
python benchmarks/openfish_v2/bench_rrf_ablation.py --provider ollama

# Exp 2B (paraphrase dedup vs. polarity-conflict guard, n=120 + 1,000 distractors)
python benchmarks/openfish_v2/bench_paraphrase_dedup.py --provider ollama

# Exp 3 (tiered write-path cascade Pareto curve, live qwen2.5:14b)
python benchmarks/openfish_v2/bench_cascade_pareto.py --provider ollama
```

## 5. Standalone Package Verification

```bash
pip install -e packages/biomimetic_memory
biomimetic-doctor
```
