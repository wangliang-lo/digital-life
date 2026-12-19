# Bilingual Adversarial Grounding Benchmark Report (`bilingual_grounding_60`)

- **Generated (UTC)**: `2026-12-19T08:46:57Z`
- **Guard Source**: `memory.py:is_grounded`
- **Dataset**: `bilingual_grounding_60.json` (`n=60`)
- **Total Failures**: `0`

## Overall & Per-Stratum Summary

| Slice | n | TP / TN / FP / FN | Acc (95% CI) | External Leak FPR (95% CI) | Own False Reject FNR (95% CI) | F1 | P50 / P95 (µs) |
|---|---:|---|---|---|---|---:|---:|
| `overall` | 60 | 30 / 30 / 0 / 0 | 100.0% [94.0%, 100.0%] | 0.0% [0.0%, 11.3%] | 0.0% [0.0%, 11.3%] | 1.0000 | 38.8 / 81.4 |
| `zh_adversarial` | 20 | 10 / 10 / 0 / 0 | 100.0% [83.9%, 100.0%] | 0.0% [0.0%, 27.8%] | 0.0% [0.0%, 27.8%] | 1.0000 | 27.1 / 35.0 |
| `en_adversarial` | 20 | 10 / 10 / 0 / 0 | 100.0% [83.9%, 100.0%] | 0.0% [0.0%, 27.8%] | 0.0% [0.0%, 27.8%] | 1.0000 | 42.9 / 83.9 |
| `code_switch_zh_en` | 20 | 10 / 10 / 0 / 0 | 100.0% [83.9%, 100.0%] | 0.0% [0.0%, 27.8%] | 0.0% [0.0%, 27.8%] | 1.0000 | 44.3 / 55.2 |

## Failure Autopsy

0 failures detected on this dataset.
