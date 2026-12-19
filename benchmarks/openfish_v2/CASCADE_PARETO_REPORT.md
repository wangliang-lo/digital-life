# OpenFish 实验 3：写入路径分级级联（Tiered Cascade）Cost-Quality Pareto 报告

- **运行模式**：`dry-run-mock`
- **评测集规模**：`120` 条（60 闲聊 / 20 明确规则 / 25 隐晦需模型 / 15 陷阱负样本）
- **计价基准**：DeepSeek-chat 公开参考单价 ¥2.0/1M input，¥8.0/1M output（缓存未命中保守估算）

## 1. 策略对比总表（含 5 个级联 Pareto 工作点）

| 策略 / 档位 | LLM 调用 | 调用削减 % | 总 Tokens | Token 节省 % | 估算账单 (¥) | Precision | Recall | F1 | 陷阱误写 FP% | 均耗时 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `S0_all_cloud_llm` | 120 | 0.0% | 17691 | 0.0% | 0.05527 | 1.000 | 0.956 | 0.977 | 0.0% | 420.0 |
| `S1_pure_rules_only` | 0 | 100.0% | 0 | 100.0% | 0.00000 | 1.000 | 0.444 | 0.615 | 0.0% | 0.0 |
| `S2_cascade_ultra_strict` | 9 | 92.5% | 1558 | 91.2% | 0.00535 | 1.000 | 0.444 | 0.615 | 0.0% | 31.5 |
| `S2_cascade_strict` | 9 | 92.5% | 1558 | 91.2% | 0.00535 | 1.000 | 0.622 | 0.767 | 0.0% | 31.5 |
| `S2_cascade_balanced` | 25 | 79.2% | 4331 | 75.5% | 0.01501 | 1.000 | 0.956 | 0.977 | 0.0% | 87.5 |
| `S2_cascade_recall` | 34 | 71.7% | 5556 | 68.6% | 0.01849 | 1.000 | 0.956 | 0.977 | 0.0% | 119.0 |
| `S2_cascade_wide` | 72 | 40.0% | 10700 | 39.5% | 0.03311 | 1.000 | 0.956 | 0.977 | 0.0% | 252.0 |
| `S3_local_ollama_only` | 47 | 60.8% | 7659 | 56.7% | 0.00000 | 1.000 | 0.822 | 0.902 | 0.0% | 25.5 |

## 2. ASCII Cost-Quality Pareto 图（横轴：LLM 调用数，纵轴：F1）

```text
F1 1.0
│                                                       
│           c   d                e                    0 
│                     L                                 
│                                                       
│    b                                                  
│1   a                                                  
│                                                       
│                                                       
│                                                       
│                                                       
│                                                       
│                                                       
│                                                       
└───────────────────────────────────────────────────────
       0                                      LLM Calls (120)
Legend:
  0 = S0_all_cloud_llm (calls=120, F1=0.977, P=1.000, R=0.956)
  1 = S1_pure_rules_only (calls=0, F1=0.615, P=1.000, R=0.444)
  a = S2_cascade_ultra_strict (calls=9, F1=0.615, P=1.000, R=0.444)
  b = S2_cascade_strict (calls=9, F1=0.767, P=1.000, R=0.622)
  c = S2_cascade_balanced (calls=25, F1=0.977, P=1.000, R=0.956)
  d = S2_cascade_recall (calls=34, F1=0.977, P=1.000, R=0.956)
  e = S2_cascade_wide (calls=72, F1=0.977, P=1.000, R=0.956)
  L = S3_local_ollama_only (calls=47, F1=0.902, P=1.000, R=0.822)
```

## 3. 阶段分流统计（Stage 0 / Stage 1 / Stage 2）

| 策略 / 档位 | Stage 0 拦截 | Stage 1 规则命中 | Stage 2 模型升级 | 断路器触发 |
|---|---:|---:|---:|---|
| `S0_all_cloud_llm` | 0 | 0 | 120 | NO |
| `S1_pure_rules_only` | 0 | 20 | 0 | NO |
| `S2_cascade_ultra_strict` | 99 | 12 | 9 | NO |
| `S2_cascade_strict` | 91 | 20 | 9 | NO |
| `S2_cascade_balanced` | 75 | 20 | 25 | NO |
| `S2_cascade_recall` | 66 | 20 | 34 | NO |
| `S2_cascade_wide` | 28 | 20 | 72 | NO |
| `S3_local_ollama_only` | 73 | 0 | 47 | NO |
