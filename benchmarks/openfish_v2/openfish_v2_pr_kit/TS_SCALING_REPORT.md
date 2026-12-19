# OpenFish v2 — Native Node.js V8 Scaling Benchmark Report

- **Mode**: `full` (`queries=50`, `topK=40`, `termLimit=16`)
- **Node.js**: `v26.13.0` (`win32/x64`)
- **Host**: 20 vCPU, 23.73 GB RAM
- **Generated**: `2026-12-19T08:45:58.809Z`

## 1. Latency & Heap Scaling Comparison

| Scale (`N`) | BF P50 (ms) | BF P95 (ms) | BF Batch50 (ms) | PF P50 (ms) | PF P95 (ms) | PF Batch50 (ms) | Speedup (P50) | Index Build (ms) | Heap Delta (MB) | Polarity False Merges |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 0.2847 | 0.6675 | 16.478 | 0.0546 | 0.1231 | 2.882 | **5.22×** | 4.248 | 1.06 | 0 |
| 5000 | 1.3149 | 1.7353 | 67.146 | 0.1645 | 0.2828 | 8.900 | **8.00×** | 16.665 | 4.54 | 0 |
| 10000 | 2.8804 | 3.6948 | 143.932 | 0.2497 | 0.5011 | 14.748 | **11.54×** | 36.434 | 22.66 | 0 |
| 30000 | 9.7879 | 11.4656 | 467.271 | 0.7582 | 1.4445 | 41.783 | **12.91×** | 105.763 | 12.30 | 0 |

## 2. Key Findings

- **Crossover**: 2-gram inverted-index pre-filter outperforms brute-force Jaccard starting at `N = 1000` (**5.22×** P50 speedup).
- **Top scale (`N = 30000`)**: P50 latency drops from **9.7879 ms** to **0.7582 ms** (**12.91×**), with index build taking **105.763 ms** and heap delta **12.30 MB**.
- **Polarity-conflict guard**: **0** false merges across all tested scales (`polarity_false_merge_count === 0`).
- **Compatibility**: Zero `npm install`, pure native ESM. Safe to gate pre-filtering at `activeCount >= 2000` in OpenFish `src/memory/extract.ts`.
