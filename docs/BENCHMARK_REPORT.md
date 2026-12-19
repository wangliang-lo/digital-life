# 仿生记忆全栈基准压测报告（BENCHMARK_REPORT）
> 生成时间：2026-12-19T10:54:01+08:00 | 总耗时：2.8754s | 外部 API 成本：**$0.00**

## 运行环境
- Python `3.13.9` | SQLite `3.51.0` (FTS5=True)
- NumPy `2.3.5` | CPU 核数 `20` | `Windows-11-10.0.26300-SP0`

## 汇总表
| 基准项 | 关键指标 | 实测值 | 状态 |
|---|---|---:|---|
| Bench 1: 编排器延迟 (200 轮) | P50 / P95 / P99 | 4.0078 / 5.1476 / 6.5531 ms | PASS |
| Bench 1: 硬红线校验 | 预算溢出 / 访客泄漏 / 留白非空 | 0 / 0 / 0 | PASS |
| Bench 2: 离线海马体 (1000 条) | 总整理耗时 / 联想边 / 1-hop 均值 | 1.5286s / 354 条 / 1.8257 ms | PASS |
| Bench 3: Grounding Guard (10 题) | Precision / Recall / F1 / Acc | 1.0 / 1.0 / 1.0 / 1.0 | PASS |
| Bench 3: 双时态 CR (15 题) | 抽取覆盖 / 触发 superseded | 6 / 1 (40.0%) | INFO |
| Bench 3: Grok 对抗集 (30 题) | Good 通过率 / Bad 检出率 | 100.0% / 100.0% | INFO |
