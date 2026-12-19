# 社区硬核发布稿（EN / ZH）

> 所有数字均来自只读参考源，核对表见 \`DELIVERY_NOTES.md\`。
> 发布前需要你本人确认；本文档不执行任何发布动作。
> **Table 4（53 天云端 4 臂回放）：协议与代码已开源，4 臂实跑待执行。**

---

## Post 1：Show HN（Hacker News）

**Title:** Show HN: Memory retrieval and write-gating experiments on a local SQLite companion agent

**Body:**

~~~text
I ran five reproducible experiments on the native mem_item schema of a local SQLite memory store (read-only DB access). Three results were counterintuitive.

1) All-LLM memory extraction is not safe on traps. On a 120-item gold set with 15 trap negatives, calling the LLM for every item wrote 3 of 15 traps (20.0% trap false-positive rate), F1 0.8837. A deterministic cascade in its recall profile cut LLM calls by 67.5% (120 to 39) and still raised F1 to 0.9286, with 0 trap false positives and precision 1.0. Caveat: stricter cascade profiles lose recall (ultra_strict recall 0.4667).

2) Hybrid retrieval can be worse than dense-only. On 100 low lexical-overlap Chinese queries (mean 2-gram Jaccard 0.0599), pure FTS5 got R@1 0.16, a fixed 0.55 BM25 + 0.45 dense hybrid got 0.35, and dense-only got 0.56. Coverage-adaptive RRF reached 0.53 there and kept 0.96 on a high-overlap set (n=50), same as FTS5. It did not significantly beat dense-only on the low-overlap set (p = 0.607).

3) Pure vector dedup merges polarity reversals. On 120 paraphrase/conflict pairs, dense-cosine-only dedup fatally merged 13.33% of conflict pairs, such as quit-and-switch preference reversals. A small deterministic conflict guard reduced fatal merges to 0, but its conflict-detection recall is only 0.4.

Everything runs locally with bge-small-zh-v1.5 embeddings. Scripts and raw JSON are linked. Criticism welcome.
~~~

---

## Post 2：r/LocalLLaMA

**Title:** Local bge-small-zh-v1.5 + Ollama: memory dedup polarity guard and extraction-cascade Pareto numbers, zero cloud API cost

~~~markdown
Sharing local-only measurements on a SQLite memory store for a companion agent. Embeddings: local \`quentinz/bge-small-zh-v1.5\` via Ollama. The cascade run is recorded as \`provider=ollama\`; the local-only arm \`S3_local_ollama_only\` has \`est_cost_rmb = 0.0\`.

**Polarity guard for dedup (Exp 2B, 120 pairs, bge-small-zh-v1.5):**

| Method | Dedup precision | Dedup recall | Fatal conflict merge rate | 3-state accuracy |
|---|---:|---:|---:|---:|
| Jaccard brute force | 0.8 | 0.0667 | 0.0333 | 0.2833 |
| FTS5 + Jaccard | 0.8 | 0.0667 | 0.0333 | 0.2833 |
| Dense cosine only | 0.8857 | 0.5167 | 0.1333 | 0.5083 |
| Hybrid + conflict guard | 1.0 | 0.5167 | 0.0 | 0.6083 |

Honest caveats: the guard's conflict-detection recall is 0.4, and it flagged 3 true duplicates as conflicts, so mid-overlap duplicate recall drops from 1.0 to 0.9. The conflict-protection McNemar test is p = 0.125 (small sample).

**Extraction cascade Pareto (120 gold items, 15 traps):**

| Config | LLM calls | Call reduction | Trap FP rate | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| All-LLM | 120 | 0.0% | 20.0% | 0.9268 | 0.8444 | 0.8837 |
| Rules only | 0 | 100.0% | 13.33% | 0.875 | 0.3111 | 0.459 |
| Cascade balanced | 27 | 77.5% | 0.0% | 1.0 | 0.8 | 0.8889 |
| Cascade recall | 39 | 67.5% | 0.0% | 1.0 | 0.8667 | 0.9286 |
| Local Ollama only | 47 | 60.83% | 0.0% | 1.0 | 0.8444 | 0.9157 |

**Retrieval (low-overlap Chinese queries, n=100):** FTS5 R@1 0.16, fixed hybrid 0.35, dense-only 0.56, coverage-adaptive RRF 0.53.

**Dedup at scale:** at 30k rows, FTS5 2-gram prefiltering cuts single-write p50 from 103.38 ms to 16.72 ms and peak memory from 235.81 MB to 9.92 MB, with decision agreement 1.00. At 1k rows brute force is faster (3.80 ms vs 19.18 ms), so the prefilter only kicks in at >= 2000 active rows.

**Cross-persona check (N=3, 20 turns each):** soft-forget resurrection rate 0.0, short-entity pollution rate 0.0, conflict supersede accuracy 1.0 for all three personas; max hot-path p95 0.958 ms.

**Quick local setup (commands copied from the repo docs):**

Pluggable package:
~~~bash
pip install -e .
biomimetic-doctor
~~~

SillyTavern / any OpenAI-compatible bot, via the local proxy:
~~~bash
biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765
~~~
Point SillyTavern's Custom OpenAI Endpoint to the local proxy's \`/v1\` on port 8765.

Claude Desktop / Cursor via MCP:
~~~bash
biomimetic-mcp --data-dir ./memory_data
~~~

Core app:
~~~bash
pip install -r requirements.txt
python3 run_tests.py
~~~

Raw JSON and scripts are in the repo. Happy to hear where the methodology is weak.
~~~

---

## Post 3：知乎 / 微信公众号深度技术复盘

### 3.1 长文骨架

1. **开头**：一个反直觉的问题——为什么给数字生命做「检索刷分」会让它越来越不像它自己。
2. **第一部分：把数字生命当 RAG 刷分的三个代价**
   - 合成基准与真实口语的差距（Precision 4.55%、短实体 7/7）。
   - 写入成本与人格稀释（引用 README 的设计主张，不引入未核实数字）。
   - 检索指标不等于陪伴体验。
3. **第二部分：53 天真实养成与冷路径地雷**
   - 数据规模：2026-10-28 → 2026-12-19，1,865 条纯人类对话，1,352 条记忆 4 态。
   - 30 天冷路径模拟暴露 14 个地雷；只引用文档中明确记录的内容。
4. **第三部分：OpenFish 原生 Schema 上的 5 组实验**
   - Exp 1 / Adaptive RRF / Exp 2 / Exp 2B / Exp 3 级联。
5. **第四部分：N=3 跨人格压测**
   - 如实报告结果；说明参考文件中没有记录「双语泄漏」事件。
6. **第五部分：还没做完的事**
   - Table 4 待执行；N=1；缺少版本指纹。
7. **结尾**：邀请复现与挑刺。

### 3.2 完整成稿

# 为什么把数字生命当 RAG 刷分，会杀死人格

## 一、先说结论

数字生命不是一道检索题。把陪伴系统当成 RAG 来优化，最容易发生的事情是：召回率上去了，回答越来越像数据库查询结果，成本也越来越高。我们在一个本地运行的数字生命项目上做了一轮真实数据审计和 5 组可复现实验，结论并不都是好消息，但每一条都有原始 JSON 可以对照。

## 二、真实数据先给了我们一巴掌

合成基准（例如由 LLM 角色扮演生成的长对话，或拼接出来的会话）语法工整、实体清晰，很少出现反讽、省略主语、深夜敷衍的单字回复。我们的纵向数据覆盖 2026-10-28 到 2026-12-19，连续 53 个自然日，单一真实用户、单一人格。原始 traces 共 5,183 条，清洗掉系统触发、探针和小游戏后，剩下 **1,865 条纯人类对话**。记忆库 \`books\` 共 1,352 条，自然分化为 4 态：detail 630、summary 272、ghost 393、suppressed 57。

在这 1,865 条真实对话上：

- 一个自测 100% 的纯正则双时态抽取器，Precision 跌到 **4.55%**；
- \`is_grounded\` 的短实体检查被打穿 **7/7**。

这就是「实验室里全对，真实对话里失效」的直接证据。它也说明：只在合成数据上刷分，无法证明系统在真实陪伴中可靠。

同时必须承认局限：这是 **N=1** 的数据，单一用户、单一人格，不能代表更广泛的人群。更合适的定位是「真实野外长尾失效诊断集」，而不是通用榜单。

## 三、冷路径上的地雷

纵向评估文档记录：30 天冷路径模拟暴露了 **14 个地雷**。文档中提到的例子包括「未加冷却前口头禅复读如何发生」。这类问题的共同点是：它们不在热路径的单轮测试里出现，而是在跨天、跨夜间巩固的长时间运行中才暴露，

有一点需要诚实说明：纵向评估文档只写到「30 天冷路径模拟如何暴露 14 个地雷」，没有列出这 14 个地雷的完整清单，任务描述中提到的若干具体案例在该文档中也找不到对应记录。因此本文不逐条复述案例细节；如需展开，应以原始冷路径审计记录为准，并先确认记录内容。

前 53 天还有一个研究上的硬伤：期间频繁修改 Prompt 和代码，却没有记录 \`git_commit\` / \`prompt_hash\`。所以这 53 天的数据适合做工程复盘，不适合直接画人格漂移曲线并做因果归因。

## 四、在 OpenFish 原生 Schema 上的 5 组实验

我们在 \`mem_item\` 原生表结构（\`id, content, kind, status, created_at, superseded_by, embedding_blob\`）上，以只读方式运行实验。

**实验 1：低重叠口语检索（n=100，mean Jaccard 0.0599）**

| 方法 | R@1 | R@5 |
|---|---:|---:|
| 纯词法 FTS5 | 0.16 | 0.38 |
| 固定 0.55 BM25 + 0.45 Dense | 0.35 | 0.58 |
| 纯向量 | 0.56 | 0.77 |

固定权重混合显著优于纯词法（McNemar p = 3.81e-06，19 胜 0 负），但反而低于纯向量。原因是在低重叠查询上，BM25 权重放大了噪声词法匹配。

**Adaptive RRF**

用词法覆盖率动态调整权重（\`wLex = 0.20 + 0.45 × topCoverage\`，\`rrf_k = 60\`）：

- 低重叠集 R@1 = 0.53；
- 高重叠集（n=50）R@1 = 0.96，与 FTS5 相同；
- 合并集（n=150）R@1 = 0.6733，与纯向量 0.6733 持平。

诚实地说，低重叠集上 Adaptive RRF 对纯向量是 6 胜 9 负，p = 0.60723877，没有显著胜出。它的价值在于同时照顾口语同义查询和精确词查询。

**实验 2：去重规模拐点**

- 1k 规模：暴力单写 3.80 ms，FTS5 预筛 19.18 ms，暴力更快；
- 拐点在 1k → 5k；
- 30k 规模：单写 103.38 ms → 16.72 ms（6.18×），内存 235.81 MB → 9.92 MB（23.8×），决策一致率 1.00。

所以预筛以 \`activeCount >= 2000\` 为门槛，小库零成本，大库不爆内存。

**实验 2B：改写去重与极性冲突（120 对）**

纯向量去重会把极性或状态反转的记忆对误并为重复，fatal conflict merge rate 为 **0.1333**（4/30）。加入确定性冲突守卫后，这一比例降为 **0.0**，去重 precision 为 1.0。

代价同样要写出来：守卫的 conflict_detect_recall 只有 **0.4**；它把 3 个真重复误判为冲突，使 mid_overlap_recall 从 1.0 降到 0.9；冲突保护的配对检验 p = 0.125。

**实验 3：级联提取门控（120 条金标，15 条陷阱）**

- All-LLM：陷阱误写率 **20.0%**（3/15），F1 0.8837；
- recall 档级联：LLM 调用从 120 次降到 39 次（减少 **67.5%**），陷阱误写率 0.0%，F1 **0.9286**；
- 本地 Ollama 档：47 次调用，F1 0.9157，估算成本 0.0 元。

越严格的门控越省调用，但也越容易漏写：ultra_strict 的 recall 只有 0.4667。

## 五、N=3 跨人格压测

我们用 3 个人格各跑 20 轮：中文轻松陪伴人格、正式中文学术/学习伙伴人格、英文任务型技术导师人格。结果文件 \`cross_persona_n3_results.json\` 显示：

- \`all_pass: true\`；
- 三个人格的软遗忘复活率、短实体污染率、自身回声误拒率均为 0.0；
- 冲突覆写准确率均为 1.0；
- 动态尾部泄漏 \`dynamic_tail_leaks\` 均为 0；
- 热路径 p95 最大值为 0.958 ms；
- \`privacy_scan_hits: 0\`。

需要说明：任务描述中提到「给英文人格跑压测时抓出真实双语泄漏 Bug」，但在本次提供的 7 份参考文件中，没有找到这一事件的记录；跨人格结果文件记录的是各项泄漏为 0。因此本文不描述该事件的细节，待补充原始记录后再写。

## 六、还没做完的事

- **Table 4（53 天云端 4 臂回放）：协议与代码已开源，4 臂实跑待执行。** 在结果出来之前，我们不会给出任何回放对比数字。
- 回放需要处理 Off-Policy Drift：主轨使用 Teacher-Forced 写入加探针评估，副轨使用 3–5 轮闭环微窗口。
- 纵向动力学研究需要从第 54 天起记录版本指纹，并维持 14–30 天 Prompt 冻结窗口。

## 七、结语

真实数据会打脸，冷路径会藏雷，混合检索不一定比纯向量好。把这些如实写出来，比多贴一张刷分截图更有价值。欢迎复现，也欢迎挑刺。
