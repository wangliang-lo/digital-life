# OpenFish Exp 3：真实脏对话留出集（Holdout-200）评测报告

- **运行模式**：`provider=ollama` | **模型**：`qwen2.5:14b` | **Prompt 模式**：`dual_track`
- **评测集**：`holdout_200_public_sanitized.jsonl`（`N = 200`） | **脱敏报告模式**：`true`

## 1. 策略总览（含 Wilson 95% CI）

| 策略 | LLM 调用 | TP | FP | FN | TN | Acc (95% CI) | Precision (95% CI) | Recall (95% CI) | F1 | Trap FP% (95% CI) |
|---|---:|---:|---:|---:|---:|---|---|---|---:|---|
| `S0_all_llm` | 200 | 19 | 54 | 6 | 121 | 0.700 [0.633, 0.759] | 0.260 [0.173, 0.371] | 0.760 [0.566, 0.885] | 0.388 | 0.0% [0.0%, 49.0%] |
| `S1_pure_rules` | 0 | 3 | 0 | 22 | 175 | 0.890 [0.839, 0.926] | 1.000 [0.439, 1.000] | 0.120 [0.042, 0.300] | 0.214 | 0.0% [0.0%, 49.0%] |
| `S2_cascade_balanced` | 38 | 8 | 9 | 17 | 166 | 0.870 [0.816, 0.910] | 0.471 [0.262, 0.690] | 0.320 [0.172, 0.516] | 0.381 | 0.0% [0.0%, 49.0%] |
| `S2_cascade_recall` | 152 | 18 | 51 | 7 | 124 | 0.710 [0.644, 0.768] | 0.261 [0.172, 0.375] | 0.720 [0.524, 0.857] | 0.383 | 0.0% [0.0%, 49.0%] |

> **小正例样本提示**：`n_pos = 25 < 30`。类别严重不平衡下，Accuracy 与 F1 均受小正例样本量限制，置信区间存在重叠，需以更大正例留出集复核。

## 2. Exact McNemar 双尾配对显著性检验

| 对比组 (A vs B) | A 独对 | B 独对 | 分歧样本数 | 双尾 p 值 |
|---|---:|---:|---:|---:|
| `S2_cascade_balanced vs S0_all_llm` | 45 | 11 | 56 | 5.38e-06 |
| `S2_cascade_balanced vs S1_pure_rules` | 5 | 9 | 14 | 0.4239502 |
| `S1_pure_rules vs S0_all_llm` | 54 | 16 | 70 | 5.85e-06 |
| `S2_cascade_recall vs S0_all_llm` | 3 | 1 | 4 | 0.625 |
| `S2_cascade_recall vs S1_pure_rules` | 15 | 51 | 66 | 1.01e-05 |

## 3. 5 桶分层错误拆解（`S2_cascade_recall`）

| 分层桶 | 样本数 | TP | FP | FN | TN | Trap FP | LLM 调用 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `short_casual` | 20 | 1 | 0 | 0 | 19 | 0/0 | 1 |
| `state_change_candidate` | 20 | 2 | 5 | 1 | 12 | 0/0 | 12 |
| `quote_or_forward` | 20 | 0 | 8 | 1 | 11 | 0/3 | 18 |
| `sarcasm_or_hypothetical` | 20 | 3 | 5 | 1 | 11 | 0/0 | 17 |
| `long_multiclause` | 20 | 0 | 10 | 1 | 9 | 0/0 | 17 |
| `relational_anchor_cue` | 25 | 7 | 3 | 2 | 13 | 0/0 | 17 |
| `bio_state_change_cue` | 2 | 1 | 0 | 0 | 1 | 0/0 | 1 |
| `social_tie_and_pref_cue` | 37 | 1 | 10 | 0 | 26 | 0/0 | 37 |
| `hard_negative_control` | 36 | 3 | 10 | 1 | 22 | 0/1 | 32 |
