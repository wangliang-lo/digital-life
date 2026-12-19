# 5 分钟 Lightning Talk / 大创答辩实战包（中英双语）

> 数字口径：所有实测数字均对照 `paper_arxiv.tex`、`PAPER_ARTIFACT_GUIDE.md`、`BIOMIMETIC_MEMORY_WHITEPAPER.md` 与 5 份基准 JSON 核对。
> 图文件：`paper/figures/` 下共 6 张 SVG，文件名与内容已逐一核对（见下表）。
> **Table 4（53 天云端 4 臂回放）：协议与代码已开源，4 臂实跑待执行。** 演讲中不得给出任何 Table 4 结果。
> 本文件不执行任何发布或提交动作。

---

## 1. 8 页 Slide 精确编排表（合计 300 秒）

| 页 | 标题 | 配图（真实文件名） | 停留 | 核心金句 | 必须亮出的核对后数字 |
|---|---|---|---:|---|---|
| 1 | 把数字生命当 RAG 刷分，会杀死人格 | `fig1_architecture.svg`（双路径架构 + 静态前缀 KV Cache） | 30 s | 「长期陪伴里最主要的失败，不是记不住事实，而是记忆卫生坏了。」 | 53 天；1,865 条纯人类对话；抽取器线上精确率 4.55%；短实体泄漏 7/7；冷路径 14 个地雷；梦境复活 23/23 晚 |
| 2 | 双路径架构：热路径 0 云端写入，冷路径夜间本地巩固 | `fig1_architecture.svg` | 35 s | 「把重计算移出主脑，同时守住人格和账单。」 | 热路径编排 <5 ms；动态尾部 ≤450 字；公共前缀 200 → 2,294 字 |
| 3 | 真实数据审计：修复前 vs 修复后 | `fig4_wild_hardening_before_after.svg` | 45 s | 「先公开失败，再证明修复。」 | 五类污染与复活失败修复后为 0；7/7 → 0/7；85.7% → 0；夜间巩固 340.85 → 43.17 ms（7.9×） |
| 4 | OpenFish `mem_item` 上的检索：固定混合不如纯向量 | `fig2_openfish_exp1_recall.svg` | 40 s | 「混合不一定更好，融合权重要看词法覆盖率。」 | 低重叠 R@1：FTS5 0.16 / 固定混合 0.35 / 纯向量 0.56；Adaptive RRF 0.53；高重叠 0.96 vs 纯向量 0.90 |
| 5 | 去重规模：1k → 30k | `fig3_openfish_exp2_scaling.svg` | 30 s | 「小库不必预筛，大库不能全扫。」 | 拐点 1k → 5k；30k 单写 6.18×；内存 23.8×（235.81 → 9.92 MB）；重复召回 1.00 |
| 6 | 改写去重 vs 极性冲突 | `fig5_exp2b_paraphrase_vs_conflict.svg` | 35 s | 「语义相似不等于可以合并。」 | 极性误并 13.33%（4/30）→ 0.00%（0/30）；三态准确率 50.83% → 60.83%；冲突检测召回 40.00% |
| 7 | 写入级联：更少调用，更高 F1 | `fig6_exp3_cascade_pareto.svg` | 40 s | 「省调用不等于降质量，前提是先挡住陷阱。」 | All-LLM 陷阱误写 20.0%，F1 0.8837；recall 档 120 → 39 次（−67.5%），F1 0.9286，陷阱误写 0.0% |
| 8 | 跨人格、边界与下一步 | 无新图（可复用 `fig4_wild_hardening_before_after.svg` 作背景，或纯文字页） | 45 s | 「协议已开源，结果待实测。」 | N=3 各 20 轮，六项不变量全部通过；英文短实体泄漏 40% → 0%；Table 4 协议与代码已开源，4 臂实跑待执行 |

**秒数核对：** 30 + 35 + 45 + 40 + 30 + 35 + 40 + 45 = **300 秒**。

**图内容核对（取自各 SVG 的 `<title>` / `<desc>` 与 `PAPER_ARTIFACT_GUIDE.md` 图映射表）：**

| 文件 | 内容 |
|---|---|
| `fig1_architecture.svg` | Dual-Path Memory Architecture with Static Prefix KV Cache Lock |
| `fig2_openfish_exp1_recall.svg` | OpenFish Experiment 1: Low-Overlap Retrieval Recall |
| `fig3_openfish_exp2_scaling.svg` | OpenFish Experiment 2: Scaling Latency and Online Peak Memory |
| `fig4_wild_hardening_before_after.svg` | Wild Red-Team Audit & 30-Day Cold-Path Hardening (Before vs After) |
| `fig5_exp2b_paraphrase_vs_conflict.svg` | Exp 2B: Paraphrase Dedup vs. Polarity-Conflict Safety |
| `fig6_exp3_cascade_pareto.svg` | Exp 3: Cost-Quality Pareto Frontier (Tiered Cascade) |

> 说明：`fig2` 的图内描述只列出 Pure FTS5、Fixed Hybrid、Dense-Only 三组；Adaptive RRF 数字来自 `rrf_ablation_results.json`，讲第 4 页时可口头补充。

---

## 2. 中文 5 分钟完整逐字稿

<!-- ZH_SCRIPT_START -->
各位老师好。今天我想先抛一个判断：把数字生命当成 RAG 刷分题，会杀死它的人格。每轮把检索到的旧事实塞进提示词，陪伴者就会变成背数据库的助手，还会在被带节奏时轻易改口。我们连续 53 天真实养成一个本地数字生命，清洗后得到 1,865 条纯人类对话。真实数据很快揭了底：自测 100% 的规则抽取器，线上精确率只有 4.55%；一到两个字的短实体防污染检查，7 次全部漏穿；30 天冷路径回放炸出 14 个状态机地雷，其中被软遗忘的记忆通过梦境边，在 23 个夜晚里 23 晚复活。

我们的结论是：长期陪伴里最主要的失败，不是记不住事实，而是记忆卫生坏了。论文把这类现象称为 RAG 失魂症：过度提示旧事实、话题切换时情绪摩擦被瞬间清零、重复套话，以及在被质疑时顺着错误前提认输。

架构上，我们把记忆拆成两条路。热路径是确定性规则加单文件 SQLite，写入和读取都不调用云端 API，编排延迟控制在 5 毫秒以内，动态尾部不超过 450 字。冷路径放到夜间，用本地 Ollama 做离线巩固。系统提示词分成按天稳定的静态前缀和动态尾部，公共前缀长度从 200 字扩展到 2,294 字，为 KV 前缀缓存创造条件。

修复之后，五类污染与复活失败全部降到 0。梦境复活在 30 天回放中为 0；短实体泄漏从 7/7 降到 0/7；立场漂移误配对从 85.7% 降到 0；夜间巩固从 340.85 毫秒降到 43.17 毫秒，提速 7.9 倍。

为了检验这些思路能否走出我们自己的代码，我们在 OpenFish 原生的 mem_item 表结构上做了只读实验。低重叠中文口语查询共 100 条，纯 FTS5 的 R@1 是 0.16，固定权重混合检索是 0.35，纯向量是 0.56。固定混合虽然显著优于纯词法，却不如纯向量。于是我们改用按词法覆盖率调权的自适应 RRF：低重叠 R@1 达到 0.53，高重叠精确查询保持 0.96，而纯向量在高重叠集上降到 0.90。需要说明，低重叠集上它并没有显著超过纯向量，它的价值是两头兼顾。

另外，把收紧后的规则单独使用，精确率能回到 100%，但召回极低，所以规则只适合作为级联里的高精度前置过滤，不能单独替代抽取。规模方面，去重预筛的拐点在 1k 到 5k 之间。到 30k 条时，单次写入提速 6.18 倍，内存下降 23.8 倍，重复召回保持 1.00。

去重还有一个语义陷阱。在 120 对改写与冲突样本上，纯向量去重把 13.33% 的极性反转状态更新误并为重复；加上轻量极性冲突守卫后，这一比例降到 0.00%，三态准确率从 50.83% 提升到 60.83%。但守卫只能识别 40% 的冲突，细微的状态变化仍需要写入路径进一步裁决。

写入方面，我们测试了分级级联。在 120 条构造诊断集上，全部交给 LLM 的基线陷阱误写率为 20.0%，F1 为 0.884。召回档级联把调用从 120 次降到 39 次，减少 67.5%，F1 提升到 0.929，陷阱误写降为 0。这个集合是构造的诊断集，不是开放域流量。

跨人格方面，三个不同人格、两种语言各跑 20 轮，六项记忆卫生不变量全部通过。跨人格测试本身还发现并修复了一个英文短实体泄漏，修复前泄漏率为 40%，修复后为 0%。

工程接入上，项目提供可插拔包，支持 Python SDK、面向 SillyTavern 等客户端的 OpenAI 兼容代理、MCP 服务和 LangGraph 存储适配，核心依赖保持在单文件 SQLite。最后是边界。53 天数据来自单一用户与单一人格，我们把它定位为真实野外诊断案例。53 天云端四臂回放的协议与代码已开源，四臂实跑待执行，在测出结果之前我们不做端到端优越性结论。谢谢大家。
<!-- ZH_SCRIPT_END -->

---

## 3. English 5-Minute Lightning Talk Script

<!-- EN_SCRIPT_START -->
Good afternoon. Let me start with a claim: treating a digital life as a RAG leaderboard problem kills its persona. When retrieved facts are stuffed into every turn, a companion starts reciting a database, over-cues old details, and capitulates when the user pushes back with a false premise.

We ran a local companion agent, backed by SQLite and optional local models, continuously for 53 days, from October 28 to December 19, 2026. After cleaning, that gave us 1,865 pure human turns and 1,352 memory items that naturally split into four lifecycle states. Real data exposed failures that self-written tests never showed. A rule-based extractor that scored 100 percent on a 50-question self-authored suite fell to 4.55 percent precision in the wild. Short-entity grounding leaked 7 out of 7 times. A 30-day cold-path replay uncovered 14 state-machine landmines, including soft-forgotten memories resurrecting through dream edges on 23 of 23 nights. Our main finding is that the dominant failures were not missing facts, but broken memory hygiene. The paper calls the resulting behavior RAG-Lobotomy: over-cueing old facts, resetting emotional friction when topics shift, repeating canned state lines, and capitulating under gaslighting.

The architecture separates two paths. The hot path uses deterministic rules and single-file SQLite, with zero cloud API calls on reads and writes, orchestration under 5 milliseconds, and a dynamic tail capped at 450 characters. The cold path runs nocturnal consolidation on local Ollama. The prompt is split into a day-stable static prefix and a dynamic tail, which expanded the longest common prefix from 200 to 2,294 characters.

After targeted fixes, all five pollution and resurrection failure classes dropped to zero. Dream resurrection fell to zero in the 30-day replay, short-entity leaks went from 7 of 7 to 0 of 7, false opinion-drift pairings went from 85.7 percent to zero, and nocturnal consolidation dropped from 340.85 to 43.17 milliseconds, a 7.9 times speedup.

To test generality, we ran read-only experiments on OpenFish's native mem_item schema. On 100 low lexical-overlap Chinese queries, pure FTS5 reached R at 1 of 0.16, a fixed-weight hybrid reached 0.35, and dense-only reached 0.56. The fixed hybrid beat lexical search but trailed dense-only. Coverage-adaptive reciprocal rank fusion reached 0.53 on low-overlap queries, and kept 0.96 on high-overlap exact queries, where dense-only dropped to 0.90. On the low-overlap set it does not significantly beat dense-only; its strength is robustness in both directions.

Also, tightening the rules alone restores 100 percent precision, but only on two remaining predictions, so deterministic rules belong as a high-precision first stage inside a cascade, not as a standalone replacement for extraction. For deduplication scale, the inflection point lies between 1k and 5k items. At 30k items, FTS5 two-gram prefiltering gives a 6.18 times single-write speedup and a 23.8 times memory reduction, with duplicate recall of 1.00.

Deduplication also has a semantic trap. On 120 paraphrase and conflict pairs, pure dense deduplication falsely merged 13.33 percent of polarity-flipped state updates. A lightweight polarity-conflict guard cut this to 0.00 percent and raised three-state accuracy from 50.83 to 60.83 percent. The guard detects only 40 percent of conflicts, so subtle transitions still need write-path adjudication.

On the write path, we evaluated a tiered cascade on a constructed 120-item diagnostic set. The all-LLM baseline wrote 20.0 percent of trap items and scored F1 0.884. The recall-profile cascade reduced LLM calls from 120 to 39, a 67.5 percent reduction, raised F1 to 0.929, and eliminated trap false writes. This is a constructed diagnostic set, not open-domain traffic.

A cross-persona test with three personas and two languages, 20 turns each, passed all six hygiene invariants, and itself found and fixed an English short-entity grounding leak, from 40 percent to 0 percent.

On engineering, the project ships a pluggable package with a Python SDK, an OpenAI-compatible memory proxy for clients such as SillyTavern, an MCP server, and a LangGraph store adapter, while keeping a single-file SQLite core. The OpenFish experiments are offered as measurements on that project's schema, not as a replacement for it. Finally, the limits. The 53-day data comes from a single user and a single persona, so we frame it as an in-the-wild diagnostic case study. For the 53-day cloud 4-arm replay, the protocol and code are open-sourced, and the 4-arm live run is pending execution. We make no end-to-end superiority claim until it is measured. Thank you.
<!-- EN_SCRIPT_END -->

---

## 4. 现场 Q&A 高频 6 问 · 20 秒秒答卡

### Q1 预算 / 成本
> 写入和读取热路径不调用云端 API，用确定性规则加单文件 SQLite；夜间巩固跑本地 Ollama，没有按次计费的云端写入，但本地推理有硬件延迟和能耗。写入级联在 120 条诊断集上把 LLM 调用从 120 次降到 39 次，减少 67.5%。端到端 53 天成本要等四臂回放实测。

### Q2 单用户 N=1 局限
> 是的，53 天数据来自单一用户与单一人格。我们不把它当作通用榜单，而是定位为真实野外诊断与纵向回放案例。跨人格 N=3 测试检查的是三种人格、两种语言下的架构不变量，不是多用户长期行为研究。

### Q3 云端 53 天 4 臂回放跑了吗？
> 还没有。Table 4 的协议与代码已开源，4 臂实跑待执行；论文表格中的结果单元格均为 [TBD]。协议包括 1,865 条 Teacher-Forced 写入、80 个分层探针和 20 个闭环微窗口，四臂为 Bare LLM、Standard RAG / Mem0、OpenFish-v1 和本项目仿生引擎。在结果出来前，我们不做端到端优越性结论。

### Q4 与 Mem0 / OpenFish 是什么关系？
> 定位不同。Mem0 等通用记忆层面向事实抽取与检索；我们关注长期陪伴中的记忆卫生、人格稳定和低写入成本。OpenFish 是我们做跨架构实验的对象：我们在它原生的 `mem_item` 表结构上只读测量，并提出可选的小型改进，不是替代它。我们没有在同一评测环境下对 Mem0 或 OpenFish 做端到端对比跑分。

### Q5 双语 / 跨人格泛化
> N=3 测试覆盖中文陪伴人格、正式中文学习伙伴人格和英文技术导师人格，各 20 轮，六项不变量全部通过。跨人格测试还发现了英文短实体 grounding 泄漏，修复前为 40%（2/5），修复后为 0%。每项不变量的探针数量较少（每个人格 2–9 次检查），所以这只说明架构不变量成立，不代表对其他用户的行为泛化。

### Q6 如何 60 秒接入？
> 安装可插拔包：
> ```bash
> pip install -e packages/biomimetic_memory
> biomimetic-doctor
> ```
> SillyTavern 等 OpenAI 兼容客户端走本地代理：
> ```bash
> biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765
> ```
> Claude Desktop / Cursor 走 MCP：
> ```bash
> biomimetic-mcp --data-dir ./memory_data
> ```
> 以上命令按仓库 README 与可插拔包文档核对。
