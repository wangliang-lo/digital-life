# OpenFish v2 记忆演进提案草稿 v2（中英双语 · 1 页克制版）

> **定位**：可直接发在 GitHub Discussion / Issue 或邮件的开源同行交流稿。零推销、不夹带私货、只拿跑在 `OpenFish` 原生 `mem_item` Schema 上的可复现数据说话。
> **数据来源**：扩展点 A/B 的基础数据来自 `benchmarks/openfish_v2/exp12_results.json`；v2 新增的双向 Coverage-Adaptive RRF 消融与 Exp 2B 改写查重/极性冲突基准来自本机实时 Ollama `quentinz/bge-small-zh-v1.5`（512 维）实跑的 `rrf_ablation_results.json` 与 `exp2b_paraphrase_results.json`，0 编造。

---

## 中文版（建议发 GitHub Discussion / 微信・邮件首触）

**标题建议**：`[Benchmark & Discussion] 在 53 天真实陪伴日志上测试 OpenFish mem_item 的两点实测观察（附 1 分钟复现脚本）`

你好！我们也在做长期陪伴型个人 Agent，读完 OpenFish 的记忆实现后非常佩服你在轻量级本地工程上的克制：`FTS5`、`superseded_by` 版本链、`guard.ts` 防护和两段式压缩这四块已经把 80% 的常见坑提前堵死了。先说明一下——**我们完全不是来推销什么 Python 大框架的**。我们手里正好有一份连续 53 天积累的真实中文日常对话日志（1,865 轮纯人类对话），最近直接照着 OpenFish 原生的 `mem_item` 表结构跑了两组隔离基准测试，想把观察到的两个拐点分享给你参考：

### 1. 两个极轻量的 TypeScript 扩展点实测
- **扩展点 A · `src/memory/search.ts`（可选 `EmbeddingProvider` 混合检索）**：在 100 条真实记忆改写的低字面重叠口语追问上（2-gram Jaccard 均值 `0.0599`，100/100 `< 0.15`），纯 `FTS5` 词法与接入本机 0-API 512 维 `bge-small-zh-v1.5` 混合检索的实测对比为：**`R@1: 0.16 → 0.35 (+19pp)`、`R@5: 0.38 → 0.58 (+20pp)`、`MRR@5: 0.249 → 0.4407`，配对 McNemar 精确检验 `b=19, c=0, p = 3.81e-06`（0 退化案例）**。负面消融里 **`dense-only` 跑到 `R@1 = 0.56`**，说明固定 `0.55/0.45` 线性词法权重在低重叠口语上会往下拽向量排序。
  我们随后用**本机实时 Ollama `quentinz/bge-small-zh-v1.5`（512 维）**补跑了**双向 Coverage-Adaptive RRF 消融**（913 条可检索真实记忆 × 150 条查询 = 100 条低重叠口语 + 50 条高字面精确查询）：低重叠 R@1 从纯 FTS5 的 `0.16`、固定混合的 `0.35` 提升到 **`0.53（α=0.20）/ 0.54（α=0.10）`**；相对纯 FTS5 的精确 McNemar 为 `b=37, c=0, p = 1.46e-11`，相对固定混合为 `b=20, c=2, p = 0.000121`（均为 α=0.20）。高字面精确查询上，自适应 RRF 保持 **`R@1 = 0.96 (48/50)`、0 退化**，而 `dense-only` 掉到 `0.90 (45/50)`，漏掉 3 条精确实体查询。150 条合并 R@1 上 **`α=0.10` 以 `102/150 = 0.6800` 居首**（`α=0.20` 与 dense-only 均为 `101/150 = 0.6733`），同时优于纯词法与纯向量。坦白讲：低重叠单集上自适应 RRF 仍略低于 dense-only（0.53/0.54 vs 0.56），合并优势也只有 1 条查询，且 α 是在同一批 150 条上扫出来的；它的价值在于**两种查询类型都不掉队**。`EmbeddingProvider` 仍保持可插拔，未配置时零开销回退纯 FTS5。
- **扩展点 B · `src/memory/extract.ts`（`similar()` / `consolidate()` 规模拐点）**：在 `1k / 5k / 10k / 30k` 四档全量 batch 100 无外推压测下，暴力全表扫 Jaccard 单写 P50 曲线为 **`3.80 / 16.65 / 34.43 / 103.38 ms`**（批 100 耗时 `341 → 10,640 ms`，在线内存峰值 `7.52 → 235.81 MB`）；而 FTS5 2-gram 预筛 + 1-hop 邻接剪枝单写 P50 为 **`19.18 / 11.40 / 11.45 / 16.72 ms`**（批 100 耗时 `1,527 → 2,577 ms`，在线内存 `1.56 → 9.92 MB`）。**拐点落在 1k→5k 之间**（1k 档暴力扫反而更快，不必过早优化）；到 30k 档可带来单写 **6.18×**、批处理 **4.13×** 与在线内存 **23.8×** 收益（诚实代价：30k 全量离线建索引 `28.73s` + FTS 磁盘 `34.08 MB`，约 410 次写入回本）。
  另外补一句 Exp 2B（120 对 × 1,000 干扰项 = 1,120 条，实时 Ollama 向量）：纯向量余弦查重会把 **`13.33% (4/30)`** 的极性/状态反转更新误当重复合并（例如“以前很讨厌喝黑咖啡”被并进“现在每天都爱喝无糖黑咖啡”），所以语义查重需要一个轻量极性冲突守卫，把矛盾交给 `superseded_by` 而不是合并（误并 **`0.00%`**，三态准确率 **`60.83%`**，相对纯向量精确 McNemar `p = 0.0075`）；不过守卫只检出 `40% (12/30)` 的冲突，其余仍需写入端进一步裁决。
- *（可选远期方向：`src/life/proactive.ts` 的 6 小时重复口头禅冷却与衰减盲测，这部分偏人设体感，不急着动核心。）*

### 2. 坦白我们自己踩过的坑（反过拟合教训）
也顺便分享一个我们今天刚挨的实测耳光，免得误导你：我们之前一度想用纯正则规则替代写入端 LLM 抽取，在自己写的 50 道测试题上跑了 100%，结果丢进 1,865 条真实中文口语后 Precision 直接摔到 **4.55%（2/44）**；把规则收紧到零误报后虽然回到 **100.0%（2/2, 0 FP）**，但召回极低。这直接证明：**纯规则绝不可能替代 LLM 做通用记忆抽取**，规则只适合做**分层级联（Tiered Cascade）**——高频确定性模式 0-API 拦截，长尾模糊语义照旧交给 LLM。

### 3. 极低负担的合作方式
我们把上述测试打包成了一个 1 分钟本地可复现的独立脚本与脱敏查询集：`https://github.com/wangliang-lo/digital-life/tree/master/benchmarks/openfish_v2`。
如果你觉得这两组数据有参考价值，以下两种方式哪种顺手都行：
1. 欢迎的话，我们可以严格按你现有的 TypeScript 代码风格提一个极小、零新增重依赖的 PR；
2. 或者如果你更倾向保持代码库极简，只拿走这两组 benchmark 数据、甚至一起挂个对照测试笔记也很棒——**就算直接忽略 PR 只看数据也完全没关系**，纯粹同路人交流。

---

## English Version (for GitHub Issue / Discussion / International Readers)

**Suggested Title**: `[Benchmark & Discussion] Two empirical observations on OpenFish's mem_item schema using 53 days of real companionship logs`

Hi — we're also building a long-term personal companion agent, and after reading OpenFish's memory layer we really respect how clean and pragmatic your design is: `FTS5`, `superseded_by`, `guard.ts`, and two-stage compression already eliminate most real-world memory bugs without dragging in heavy infrastructure. To be clear upfront, **we are not pitching a Python monorepo or trying to replace your stack**. We happen to have 53 continuous days of real, non-synthetic daily companionship logs (1,865 pure human turns), and we ran two isolated benchmarks directly against OpenFish's `mem_item` schema that might be useful to you:

### 1. Two Minimal TypeScript Extension Points
- **`src/memory/search.ts` (optional `EmbeddingProvider` hybrid fallback)**: On 100 real-memory colloquial queries with low lexical overlap (mean 2-gram Jaccard `0.0599`, 100/100 `< 0.15`), pure `FTS5` lexical search vs. a local zero-cloud-API 512-dim `bge-small-zh-v1.5` hybrid measured **`R@1: 0.16 → 0.35 (+19pp)`, `R@5: 0.38 → 0.58 (+20pp)`, `MRR@5: 0.249 → 0.4407` (exact paired McNemar `b=19, c=0, p = 3.81e-06`, 0 regressions)**. Our ablation showed **`dense-only` reached `R@1 = 0.56`**, so fixed linear lexical weighting (`0.55/0.45`) drags dense hits down on low-overlap queries.
  We then re-ran a **bidirectional Coverage-Adaptive RRF ablation with live local Ollama `quentinz/bge-small-zh-v1.5` (512-dim)** embeddings over **913 searchable real memories × 150 queries** (100 low-overlap colloquial + 50 high-overlap exact-lexical). Low-overlap R@1 rises from `0.16` (pure FTS5) and `0.35` (fixed hybrid) to **`0.53 (α=0.20) / 0.54 (α=0.10)`**; exact McNemar is `b=37, c=0, p = 1.46e-11` vs. FTS5 and `b=20, c=2, p = 0.000121` vs. fixed hybrid (both at α=0.20). On high-overlap exact queries, adaptive RRF keeps **`R@1 = 0.96 (48/50)` with zero regressions**, while `dense-only` drops to `0.90 (45/50)`, missing 3 exact-entity queries. On combined R@1, **`α=0.10` is best at `102/150 = 0.6800`** (`α=0.20` and dense-only: `101/150 = 0.6733`), ahead of both pure lexical and pure dense. Honestly: on the low-overlap set alone, adaptive RRF is still slightly below dense-only (0.53/0.54 vs. 0.56), the combined lead is a single query, and α was swept on these same 150 queries; its value is that it **does not fall behind in either query regime**. `EmbeddingProvider` stays pluggable, with zero-cost fallback to pure FTS5 when unconfigured.
- **`src/memory/extract.ts` (`similar()` / `consolidate()` scaling inflection)**: Across full unextrapolated batch-100 runs at `1k / 5k / 10k / 30k` items, brute-force full-table Jaccard scaled at **`3.80 / 16.65 / 34.43 / 103.38 ms`** per-write P50 (`341 → 10,640 ms` batch-100; `7.52 → 235.81 MB` online peak RAM), whereas FTS5 2-gram candidate pre-filtering + 1-hop adjacency pruning ran at **`19.18 / 11.40 / 11.45 / 16.72 ms`** (`1,527 → 2,577 ms` batch-100; `1.56 → 9.92 MB` online RAM). The **crossover sits between 1k and 5k items** (brute-force is faster at 1k), reaching **6.18× faster single writes, 4.13× faster batch-100, and 23.8× lower online RAM at 30k** (honest cost: `28.73s` offline 30k index build + `34.08 MB` FTS disk, amortizing after ~410 writes).
  One more honest note from Exp 2B (120 pairs × 1,000 distractors = 1,120 items, live Ollama embeddings): pure dense-cosine dedup fatally merges **`13.33% (4/30)`** of polarity/state-flipped updates (e.g., “previously hated black coffee” merged with “now loves sugar-free black coffee every day”), so semantic dedup needs a lightweight polarity-conflict guard that routes contradictions to `superseded_by` instead of merging them (**`0.00%`** false merges, **`60.83%`** three-state accuracy, exact McNemar `p = 0.0075` vs. dense-only); the guard still detects only `40% (12/30)` of conflicts, leaving the rest for further write-path adjudication.
- *(Optional future note: a 6-hour repetition cooldown and decay blind test in `src/life/proactive.ts`, kept strictly out of scope for now.)*

### 2. Honest Limitation (A Real-Data Lesson We Learned the Hard Way)
In the spirit of full transparency: we originally hoped pure rule-based extraction could replace write-path LLM calls. It scored 100% on our own 50-question test, then crashed to **4.55% precision (2/44)** on the 1,865 real human turns; tightening the rules restored **100.0% precision (2/2, 0 FP)** but with tiny recall. The takeaway is unambiguous: **rules cannot replace LLMs for general recall**—they only work as a **tiered cascade** alongside LLM extraction.

### 3. Zero-Pressure Next Step
Here is a 1-minute standalone script and sanitized dataset to reproduce both numbers locally: `https://github.com/wangliang-lo/digital-life/tree/master/benchmarks/openfish_v2`.
If you find this useful, we're happy to either (a) open a minimal PR strictly matching your TypeScript conventions, or (b) just share/link a short benchmark note. And if you'd rather simply take the numbers and pass on any PR, that's completely fine too—just glad to compare notes with a fellow builder.
