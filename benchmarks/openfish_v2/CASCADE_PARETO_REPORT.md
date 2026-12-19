# OpenFish 实验 3：写入路径分级级联（Tiered Cascade）Cost-Quality Pareto 报告

- **运行模式**：`provider=ollama`
- **评测集规模**：`120` 条（60 闲聊 / 20 明确规则 / 25 隐晦需模型 / 15 陷阱负样本）
- **计价基准**：DeepSeek-chat 公开参考单价 ¥2.0/1M input，¥8.0/1M output（缓存未命中保守估算）

## 1. 策略对比总表（含 5 个级联 Pareto 工作点）

| 策略 / 档位 | LLM 调用 | 调用削减 % | 总 Tokens | Token 节省 % | 估算账单 (¥) | Precision | Recall | F1 | 陷阱误写 FP% | 均耗时 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `S0_all_cloud_llm` | 120 | 0.0% | 17043 | 0.0% | 0.05008 | 0.927 | 0.844 | 0.884 | 20.0% | 7773.6 |
| `S1_pure_rules_only` | 0 | 100.0% | 0 | 100.0% | 0.00000 | 0.875 | 0.311 | 0.459 | 13.3% | 0.1 |
| `S2_cascade_ultra_strict` | 11 | 90.8% | 1775 | 89.6% | 0.00592 | 1.000 | 0.467 | 0.636 | 0.0% | 1127.5 |
| `S2_cascade_strict` | 11 | 90.8% | 1775 | 89.6% | 0.00592 | 1.000 | 0.556 | 0.714 | 0.0% | 1127.5 |
| `S2_cascade_balanced` | 27 | 77.5% | 4398 | 74.2% | 0.01445 | 1.000 | 0.800 | 0.889 | 0.0% | 2611.3 |
| `S2_cascade_recall` | 39 | 67.5% | 6026 | 64.6% | 0.01904 | 1.000 | 0.867 | 0.929 | 0.0% | 3287.9 |
| `S2_cascade_wide` | 78 | 35.0% | 11091 | 34.9% | 0.03233 | 0.975 | 0.867 | 0.918 | 6.7% | 4921.5 |
| `S3_local_ollama_only` | 47 | 60.8% | 7529 | 55.8% | 0.00000 | 1.000 | 0.844 | 0.916 | 0.0% | 4663.4 |

## 2. ASCII Cost-Quality Pareto 图（横轴：LLM 调用数，纵轴：F1）

```text
F1 1.0
│                                                       
│                                                       
│            c    d   L            e                  0 
│                                                       
│     b                                                 
│     a                                                 
│                                                       
│1                                                      
│                                                       
│                                                       
│                                                       
│                                                       
│                                                       
└───────────────────────────────────────────────────────
       0                                      LLM Calls (120)
Legend:
  0 = S0_all_cloud_llm (calls=120, F1=0.884, P=0.927, R=0.844)
  1 = S1_pure_rules_only (calls=0, F1=0.459, P=0.875, R=0.311)
  a = S2_cascade_ultra_strict (calls=11, F1=0.636, P=1.000, R=0.467)
  b = S2_cascade_strict (calls=11, F1=0.714, P=1.000, R=0.556)
  c = S2_cascade_balanced (calls=27, F1=0.889, P=1.000, R=0.800)
  d = S2_cascade_recall (calls=39, F1=0.929, P=1.000, R=0.867)
  e = S2_cascade_wide (calls=78, F1=0.918, P=0.975, R=0.867)
  L = S3_local_ollama_only (calls=47, F1=0.916, P=1.000, R=0.844)
```

## 3. 阶段分流统计（Stage 0 / Stage 1 / Stage 2）

| 策略 / 档位 | Stage 0 拦截 | Stage 1 规则命中 | Stage 2 模型升级 | 断路器触发 |
|---|---:|---:|---:|---|
| `S0_all_cloud_llm` | 0 | 0 | 120 | NO |
| `S1_pure_rules_only` | 0 | 16 | 0 | NO |
| `S2_cascade_ultra_strict` | 99 | 10 | 11 | NO |
| `S2_cascade_strict` | 95 | 14 | 11 | NO |
| `S2_cascade_balanced` | 79 | 14 | 27 | NO |
| `S2_cascade_recall` | 67 | 14 | 39 | NO |
| `S2_cascade_wide` | 28 | 14 | 78 | NO |
| `S3_local_ollama_only` | 73 | 0 | 47 | NO |
