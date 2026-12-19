# OpenFish v2 记忆演进提案（中英双语 · 终稿）

> **定位**：可直接发在 GitHub Discussion / Issue 的开源同行交流稿。零推销，只拿跑在 `OpenFish` 原生 `mem_item` Schema 与本仓库记忆模块上的可复现数据说话。
> **数据来源**：`benchmarks/openfish_v2/` 下的 `exp12_results.json`、`rrf_ablation_results.json`、`exp2b_paraphrase_results.json`、`cascade_pareto_results.json`，全部实测，0 编造。

---

## 中文版

**标题建议**：`[Benchmark & Discussion] OpenFish mem_item 上的五组实测：混合检索、去重扩展、极性冲突与分级抽取`

你好！我们也在做长期陪伴型个人 Agent，很佩服 OpenFish 在轻量本地工程上的克制：`FTS5`、`superseded_by` 版本链、`guard.ts` 和两段式压缩已经提前堵掉了大部分常见坑。**我们不是来推销框架的**，只是把手里 53 天真实中文日志（1,865 轮纯人类对话）上跑出的五组实测结果整理给你参考：

### 1. 五组实测
- **① 扩展点 A · `src/memory/search.ts`（Exp 1，可选 `EmbeddingProvider`）**：100 条低字面重叠口语追问（2-gram Jaccard 均值 `0.0599`）上，纯 `FTS5` 与本机 512 维 `bge-small-zh-v1.5` 固定混合对比：**`R@1: 0.16 → 0.35`、`R@5: 0.38 → 0.58`，精确 McNemar `b=19, c=0, p = 3.81e-06`**。但 `dense-only` 达到 `R@1 = 0.56`，说明固定 `0.55/0.45` 权重会拖累向量排序。
- **② Coverage-Adaptive RRF 双向消融（实时 Ollama 向量，913 条可检索记忆 × 150 条查询）**：低重叠 R@1 提升到 **`0.53（α=0.20）/ 0.54（α=0.10）`**；相对 FTS5 精确 McNemar `b=37, c=0, p = 1.46e-11`，相对固定混合 `b=20, c=2, p = 0.000121`。高字面精确查询上保持 **`0.96 (48/50)`**，而 `dense-only` 为 `0.90 (45/50)`。合并 R@1：`α=0.10` 为 `102/150 = 0.6800`，`α=0.20` 与 dense-only 为 `101/150 = 0.6733`。坦白说，低重叠单集上它仍略低于 dense-only，α 也是在同一批查询上扫出来的。
- **③ 扩展点 B · `src/memory/extract.ts`（Exp 2，1k→30k 去重扩展）**：暴力 Jaccard 单写 P50 为 `3.80 → 103.38 ms`，FTS5 2-gram 预筛为 `19.18 → 16.72 ms`；拐点在 **1k→5k 之间**；30k 档单写 **6.18×**、批 100 **4.13×**、内存在线峰值 **23.8×**（`235.81 MB → 9.92 MB`）收益（代价：离线建索引 `28.73s`、FTS 磁盘 `34.08 MB`，约 410 次写入回本）。
- **④ Exp 2B 改写查重 vs 极性冲突（120 对 × 1,000 干扰项）**：纯向量余弦查重会把 **`13.33% (4/30)`** 的极性/状态反转更新误当重复合并；加轻量极性冲突守卫后误并为 **`0.00%`**，三态准确率 **`60.83%`**（相对纯向量精确 McNemar `p = 0.0075`）。守卫只检出 `40% (12/30)` 的冲突，其余仍需写入端进一步裁决。
- **⑤ 写入端分级抽取（Exp 3，本机 Ollama，`cascade_gold_120.json` 构造诊断集 120 条）**：纯规则 Recall 只有 `0.3111`；分级级联 `recall` 档只需 **39 次**模型调用（比逐条调用少 `67.5%`，token 少 `64.6%`），F1 **`0.9286`**，高于逐条调用的 `0.8837`，陷阱误写从 `3/15` 降到 `0/15`。规则适合放在级联里做前置过滤，而不是单独承担抽取。注意：这是构造的诊断集，开放域留出评估仍是后续工作。

### 2. 我们自己踩过的坑
纯规则抽取在自写 50 题上 100%，放到 1,865 条真实口语后 Precision 掉到 **4.55%（2/44）**；收紧到 **100.0%（2/2）** 后召回极低。所以规则只适合做分层级联的前置过滤。

### 3. 零压力的下一步
复现脚本与脱敏数据：`https://github.com/wangliang-lo/digital-life/tree/master/benchmarks/openfish_v2`
如果有参考价值，我们可以按你的 TypeScript 风格提一个极小、零新增重依赖的 PR，也可以只留一份对照测试笔记；**只看数据、不接 PR 也完全没问题**。

---

## English Version

**Suggested Title**: `[Benchmark & Discussion] Five measurements on OpenFish's mem_item schema: hybrid retrieval, dedup scaling, polarity conflicts, and tiered extraction`

Hi — we also build a long-term personal companion agent, and we respect how restrained OpenFish's local design is: `FTS5`, `superseded_by`, `guard.ts`, and two-stage compression already avoid most common memory bugs. **We are not pitching a framework.** We ran five measurements using 53 days of real Chinese logs (1,865 pure human turns) and share them for reference:

### 1. Five Measurements
- **(1) `src/memory/search.ts` (Exp 1, optional `EmbeddingProvider`)**: On 100 low-overlap colloquial queries (mean 2-gram Jaccard `0.0599`), pure `FTS5` vs. a fixed hybrid with local 512-dim `bge-small-zh-v1.5`: **`R@1: 0.16 → 0.35`, `R@5: 0.38 → 0.58`, exact McNemar `b=19, c=0, p = 3.81e-06`**. But `dense-only` reached `R@1 = 0.56`, so the fixed `0.55/0.45` weighting drags dense ranking down.
- **(2) Coverage-Adaptive RRF, bidirectional ablation (live Ollama embeddings, 913 searchable memories × 150 queries)**: Low-overlap R@1 rises to **`0.53 (α=0.20) / 0.54 (α=0.10)`**; exact McNemar `b=37, c=0, p = 1.46e-11` vs. FTS5 and `b=20, c=2, p = 0.000121` vs. fixed hybrid. On high-overlap exact queries it keeps **`0.96 (48/50)`**, vs. `0.90 (45/50)` for `dense-only`. Combined R@1: `102/150 = 0.6800` at `α=0.10`; `101/150 = 0.6733` for `α=0.20` and dense-only. Honestly, it is still slightly below dense-only on the low-overlap set alone, and α was swept on the same queries.
- **(3) `src/memory/extract.ts` (Exp 2, 1k→30k dedup scaling)**: Brute-force Jaccard single-write P50 `3.80 → 103.38 ms` vs. FTS5 2-gram prefilter `19.18 → 16.72 ms`; the crossover is **between 1k and 5k**; at 30k: **6.18×** single-write, **4.13×** batch-100, **23.8×** online RAM (`235.81 MB → 9.92 MB`, cost: `28.73s` offline index build, `34.08 MB` FTS disk, ~410 writes to break even).
- **(4) Exp 2B paraphrase dedup vs. polarity conflicts (120 pairs × 1,000 distractors)**: Pure dense-cosine dedup falsely merges **`13.33% (4/30)`** of polarity/state-flip updates; a lightweight polarity-conflict guard brings false merges to **`0.00%`** with **`60.83%`** three-state accuracy (exact McNemar `p = 0.0075` vs. dense-only). The guard detects only `40% (12/30)` of conflicts, so the rest still need write-path adjudication.
- **(5) Tiered write-path extraction (Exp 3, local Ollama, constructed 120-item diagnostic set `cascade_gold_120.json`)**: Pure rules reach only `0.3111` recall. The cascade `recall` profile needs **39** model calls (`67.5%` fewer calls, `64.6%` fewer tokens) and reaches F1 **`0.9286`**, above `0.8837` for calling the model on every item, with trap false writes falling from `3/15` to `0/15`. Rules fit best as a pre-filter inside a cascade. Note: this is a constructed diagnostic set; open-domain held-out evaluation is future work.

### 2. A Lesson We Learned the Hard Way
Pure rule extraction scored 100% on our own 50 questions, then fell to **4.55% precision (2/44)** on 1,865 real colloquial turns; tightening it to **100.0% (2/2)** left very low recall. Rules belong as a pre-filter in a tiered cascade.

### 3. Zero-Pressure Next Step
Reproduction scripts and sanitized data: `https://github.com/wangliang-lo/digital-life/tree/master/benchmarks/openfish_v2`
If useful, we can open a minimal PR matching your TypeScript style with no new heavy dependencies, or just leave a comparison note. **Looking only at the data and skipping any PR is completely fine.**
