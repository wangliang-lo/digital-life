# OpenFish 作者合作沟通与 PR 落地实战手册

> 用途：把 OpenFish v2 的 5 组可复现实验，转化为作者愿意审阅的小型 TypeScript PR。
> 数据口径：本文所有数字均来自 \`exp12_results.json\`、\`rrf_ablation_results.json\`、\`exp2b_paraphrase_results.json\`、\`cascade_pareto_results.json\` 与 \`OPENFISH_V2_TS_PR_BLUEPRINT.md\`。
> 发送纪律：**任何消息发出前都需要你本人确认**。蓝图要求：先发技术提案（\`OPENFISH_V2_PROPOSAL_DRAFT.md\`）并拿到作者明确认可，再按作者偏好的风格分拆提交极小 PR（先 PR 1，合入后再 PR 2）；绝不发不请自来的 Mega-PR。

---

## 0. 一页速览：可以摆上台面的事实

| 主题 | 事实 | 来源 |
|---|---|---|
| 原生 Schema | \`mem_item\`: \`id, content, kind, status, created_at, superseded_by, embedding_blob\`；已存 \`embedding_blob\` 为 512 维 | exp12 \`experiment1.corpus\` |
| 已存向量可直接复用 | 8 次探针，fresh vs stored cosine min 0.999998 / mean 0.999999，维度一致 | exp12 \`stored_embedding_probe\` |
| Exp 1 低重叠集 | \`low_overlap_100.json\`，n=100，mean Jaccard 0.0599 | exp12 \`experiment1.dataset\` |
| Exp 1 三臂 R@1 | 纯词法 FTS5 0.16 → 固定 0.55 BM25 + 0.45 Dense 0.35（McNemar p = 3.81e-06，19 胜 / 0 负）→ 纯向量 0.56 | exp12 \`experiment1.arms\`、\`mcnemar_R_at_1\` |
| Adaptive RRF（E 臂）低重叠 R@1 | 0.53（FTS5 0.16，固定线性 0.35，标准 RRF 0.48，纯向量 0.56） | rrf \`subsets.low_overlap.arms\` |
| Adaptive RRF 高重叠集 R@1 | 0.96，与 FTS5 相同；E vs A 在该集 0 胜 / 0 负 | rrf \`subsets.high_overlap\` |
| Adaptive RRF 合并集 R@1 | 0.6733，与纯向量 0.6733 持平；E vs C 9 胜 / 9 负 | rrf \`subsets.combined\` |
| **诚实点** | 低重叠集上 E vs 纯向量为 6 胜 / 9 负，p = 0.60723877：Adaptive RRF **没有**显著超过纯向量 | rrf \`low_overlap.mcnemar_r1.E_vs_C\` |
| Exp 2 拐点 | 1k：暴力 3.80 ms 快于 FTS5 预筛 19.18 ms；拐点在 1k → 5k | exp12 \`experiment2.ascii_curve\` |
| Exp 2 30k | 单写 103.38 ms → 16.72 ms（6.18×）；batch-100 4.13×；内存 235.81 MB → 9.92 MB（23.8×）；召回率与决策一致率均 1.00 | blueprint §2.1、exp12 \`experiment2.rows[3]\` |
| Exp 2B 极性 | 纯向量去重 fatal conflict merge 4/30 = 0.1333；加冲突守卫后 0 | exp2b \`metrics.M2/M3\` |
| Exp 3 级联 | All-LLM 陷阱误写率 20.0%（3/15），F1 0.8837；recall 档级联减少 67.5% LLM 调用，陷阱误写 0.0%，F1 0.9286 | cascade \`results\` |

---

## 1. 黄金沟通原则

1. **绝不推销我们的仓库。** 不说「我们有一个 6 万行的 Python 项目，建议你参考」。作者关心的是他自己的 \`mem_item\` 表和 TypeScript 代码，不是我们的架构。
2. **绝不居高临下教作者写代码。** 用「我在你的 Schema 上测了一下」「数据是这样的」「如果你觉得有用」；不用「你应该」「正确做法是」。
3. **切入句式固定为：**
   > 「我在你的 \`mem_item\` Schema 上跑了 5 组可复现实验，发现两个有趣数据，并写了 2 个 <80 行的零侵入 TS PR。」
4. **先给数据，再给代码，最后才提 PR。** 第一封消息里不附 PR 链接；等作者回复「有兴趣看看」再发。
5. **主动亮负面结果。** 例如固定混合权重在低重叠口语上 R@1 0.35，低于纯向量 0.56；Adaptive RRF 也没有显著超过纯向量。先说局限，可信度更高。
6. **零侵入可验证。** 每个 PR 都要能回答：「不开启新选项时，行为和现在逐字节一致吗？」答案必须是「是」。
7. **尊重作者的取舍。** 作者说「先不做」就停在 Discussion 数据分享，不强推。

---

## 2. 三种可直接发送的开场消息模板（英文）

> 以下模板中的数字均已对照 JSON 核对。方括号为发送前需替换的链接占位符。

### 2.1 GitHub Discussion 帖

**Title:** Reproducible retrieval & dedup measurements on the native \`mem_item\` schema (data + two small opt-in TS patches)

~~~markdown
Hi! I've been running memory-retrieval experiments directly on the native \`mem_item\` schema
(\`id, content, kind, status, created_at, superseded_by, embedding_blob\`), against a read-only copy of
a real store. Sharing the numbers in case they're useful; happy to be corrected on anything.

**Finding 1 — low lexical-overlap Chinese queries (n=100, mean query/target 2-gram Jaccard 0.0599):**
- Pure FTS5 lexical: R@1 = 0.16, R@5 = 0.38
- Fixed 0.55 BM25 + 0.45 dense: R@1 = 0.35 (exact McNemar p = 3.81e-06 vs FTS5, 19 wins / 0 losses)
- Dense only: R@1 = 0.56, R@5 = 0.77

So the naive fixed-weight hybrid actually trails dense-only on paraphrased queries, because the
BM25 weight amplifies noisy lexical matches. A coverage-adaptive RRF (lexical weight = 0.20 + 0.45 × top
coverage, rrf_k = 60) gets R@1 = 0.53 on the same set, and keeps R@1 = 0.96 on a high-overlap set (n=50),
identical to FTS5 there. To be upfront: on the low-overlap set it is not significantly different from
dense-only (6 wins / 9 losses, p = 0.607); its value is keeping exact-match precision while recovering
most of the dense recall.

**Finding 2 — paraphrase dedup vs polarity conflicts (120 pairs):**
Dense-cosine-only dedup falsely merged 13.33% of polarity/state-conflict pairs (4 of 30). Adding a small
deterministic conflict guard (state-flip words, asymmetric negation) brought fatal conflict merges to 0,
with dedup precision 1.0. Caveat: the guard's conflict-detection recall is only 0.4, and it mislabels
3 true duplicates as conflicts, so it lowers mid-overlap duplicate recall from 1.0 to 0.9.

The stored \`embedding_blob\` values match freshly computed bge-small-zh-v1.5 vectors
(cosine min 0.999998 over 8 probes), so no re-embedding would be needed.

I drafted two small, opt-in TypeScript patches (each under 80 lines, no new runtime dependency required):
one for \`search.ts\` (optional \`EmbeddingProvider\`; if none is configured, behavior is unchanged) and one
for \`extract.ts\` (FTS5 2-gram prefilter for \`similar()\`/\`consolidate()\`, only active at >= 2000 rows).
I won't open PRs unless you'd like to see them. Scripts and raw JSON are here: [link to reproducible artifacts].

Thanks for building this!
~~~

### 2.2 简短 GitHub Issue

**Title:** Data point: fixed-weight hybrid trails dense-only on low-overlap queries (n=100), plus optional patch sketch

~~~markdown
Hi, a small measurement on the \`mem_item\` schema, read-only DB, reproducible scripts available.

Low-overlap Chinese queries (n=100, mean Jaccard 0.0599), R@1:
- FTS5 lexical: 0.16
- fixed 0.55 BM25 + 0.45 dense: 0.35
- dense only: 0.56
- coverage-adaptive RRF: 0.53 (high-overlap set n=50: 0.96, same as FTS5)

I have a <80-line optional \`search.ts\` patch (no provider configured = current behavior). Would you be
interested in seeing the data or the patch? If not, feel free to close.
~~~

### 2.3 Twitter/X DM 或邮件

**Subject (email):** Two measurements on your \`mem_item\` schema (reproducible)

~~~text
Hi, engineer-to-engineer note. I ran 5 reproducible experiments on the native mem_item schema.

Two results that surprised me:
1) On low-overlap Chinese queries (n=100), fixed 0.55/0.45 hybrid R@1 = 0.35, below dense-only 0.56.
2) Dense-only dedup falsely merged 13.33% of polarity-conflict pairs; a small deterministic guard took that to 0.

I wrote two opt-in TS patches, each under 80 lines; with the new options unset, nothing changes.
No pressure at all. If useful I can share the JSON and patches; if not, no reply needed.

Thanks!
~~~

---

## 3. 作者最可能提出的 5 大架构反驳与拆招预案

### 3.1 「不想加 Embedding 依赖」

**作者的合理顾虑：** 引入模型运行时会增加安装体积、启动时间和平台兼容问题。

**回应要点：**
- PR 1 不引入任何 Embedding 库。它只定义一个接口：
  \`\`\`ts
  export interface EmbeddingProvider { embed(text: string): Promise<Float32Array>; }
  \`\`\`
  由调用方自行注入本地 Ollama、transformers.js 或远程服务。
- \`provider\` 未传入时，函数第一时间 \`return ftsRows.slice(0, limit)\`，不加载向量、不调用 \`loadActiveEmbeddings\`。
- 已存 \`embedding_blob\` 可直接复用（fresh vs stored cosine min 0.999998），不需要迁移或重算。
- \`embed\` 抛错或超过 \`timeoutMs\`（默认 800 ms）时静默回退 FTS5。

**退一步的最小方案：** 只合入接口定义与「无 provider 时走原路径」的分支，不附带任何 provider 实现；Adaptive RRF 的融合代码可以放在同一文件的独立函数里，默认不调用。

### 3.2 「我的用户库只有 500 条」

**作者的合理顾虑：** 小库上预筛反而更慢。

**回应要点：** 数据支持这个顾虑。1k 规模时暴力单写 3.80 ms，FTS5 预筛 19.18 ms，暴力更快；拐点在 1k → 5k。因此蓝图把切换门槛设为 \`activeCount >= 2000\`，小库继续走原暴力分支。

**退一步的最小方案：** 把 \`prefilterMinRows\` 暴露为选项，默认值设成极大（例如 \`Infinity\`），等价于永不启用预筛；作者以后库变大了再自行下调。30k 时的收益（单写 6.18×、内存 23.8×）只作为参考，不作为小库用户的理由。

### 3.3 「不想多维护极性规则」

**作者的合理顾虑：** 规则词表会随语言和领域膨胀，维护成本高，且有误伤。

**回应要点（如实说明收益与代价）：**
- 收益：纯向量去重 fatal conflict merge rate 0.1333（4/30），加守卫后 0.0；去重 precision 从 0.8857 到 1.0。
- 代价一：守卫的 conflict_detect_recall 只有 0.4，仍有大量冲突未被识别为冲突（但它们也没有被误并）。
- 代价二：守卫把 3 个真重复误判为冲突（P-MID-08、P-MID-18、P-MID-29，触发词为「换了」「搬到」），mid_overlap_recall 从 1.0 降到 0.9。
- 冲突保护的配对检验 p = 0.125，样本小，不能宣称统计显著。

**退一步的最小方案：**
- 守卫默认关闭，作为可选回调 \`conflictGuard?: (a: string, b: string) => boolean\` 注入；作者可以提供自己的实现。
- 或者只做「不合并、标记待审」而不是自动 supersede：命中冲突信号时保留两条并打标，把最终决定交给上层或人工。

### 3.4 「Python 和 TS 分词对不上」

**作者的合理顾虑：** 实验在 Python 中完成，TS 的 Unicode 处理、标点集合可能不同，导致 Jaccard 或覆盖率有偏差。

**回应要点：**
- 蓝图中的 TS 分词是字符 2-gram：先 \`replace(/[\s\p{P}]+/gu, "")\`，再滑窗取 2 字，和 FTS 表中「空格分隔 2-gram」的存储方式对应。
- 需要用跨语言一致性测试来证明，而不是口头保证。

**退一步的最小方案：**
- 在 PR 中附一组固定的中英混合样例（含标点、emoji、单字、空串），分别在 Python 与 TS 中导出 2-gram 集合并逐项比对。
- 若发现差异，优先复用 OpenFish 现有的 FTS 写入分词函数，而不是新增一套分词逻辑。
- 单字与空串输入直接返回 \`[]\`，避免拼出非法 FTS5 \`MATCH ''\`。

### 3.5 「我不想改写整个检索管道」

**作者的合理顾虑：** 检索是核心路径，大改动风险高。

**回应要点：**
- PR 1 是一个包装函数，输入为已有的 \`ftsSearch\` 回调和 \`loadActiveEmbeddings\` 回调，不改 FTS 查询本身。
- PR 1 与 PR 2 完全解耦，可以只合其一。
- Adaptive RRF 在高重叠集上 R@1 0.96，与 FTS5 相同（E vs A 0 胜 / 0 负）。

**退一步的最小方案：**
- 只加一个「影子模式」：计算混合排序并写入日志，但实际返回仍是原 FTS5 结果。作者可以在自己的数据上观察一段时间再决定。
- 或者只合入超时回退与空内容过滤这类纯防御性改动。

---

## 4. 三阶段递进 PR 路线图

> 顺序：PR #1 合入并稳定后，再提 PR #2；PR #3 仅在作者主动表示兴趣时提出。

### PR #1：\`search.ts\` 可选 \`EmbeddingProvider\` + Adaptive RRF

| 项目 | 内容 |
|---|---|
| 改动范围 | 仅 \`src/memory/search.ts\`（新增接口、2-gram、cosine、融合函数）；可选新增一个测试文件 |
| 代码量预算 | < 80 行（蓝图口径） |
| 默认行为 | \`provider\` 未配置时直接返回 \`ftsRows.slice(0, limit)\`，0 改动 |
| 参数 | \`candidateK = 50\`，\`rrfK = 60\`，\`wLex = 0.20 + 0.45 × topCoverage\`，\`timeoutMs = 800\` |
| 回滚安全性 | 纯新增代码路径；回滚即删除新增函数或停止传入 provider，无 DB 迁移 |

**验收标准：**
1. \`provider === undefined\`：返回结果与顺序和原 \`ftsSearch\` 逐项一致，\`loadActiveEmbeddings\` 零调用。
2. 低重叠口语回归：覆盖率低时 \`wLex\` 下压至约 0.20，语义同义记忆可升至首位。
3. 高重叠精确词/专名：\`topCoverage === 1\` 时 FTS5 首位不被向量结果顶掉。
4. \`content === ""\` 或 \`embeddingBlob === null\` 的行被安全跳过。
5. \`embed\` 抛错或超时 > 800 ms 时回退 FTS5，不抛异常。
6. 离线复现：在 \`low_overlap_100.json\` 上 E 臂 R@1 接近 0.53，在高重叠集（n=50）上 R@1 = 0.96。

### PR #2：\`extract.ts\` 2k 分段门控 + 极性冲突守卫

| 项目 | 内容 |
|---|---|
| 改动范围 | \`src/memory/extract.ts\` 中 \`similar()\` / \`consolidate()\` 的候选获取；可选的 FTS5 2-gram 虚表；可选冲突守卫回调 |
| 代码量预算 | 预筛部分 < 60 行（蓝图口径）；冲突守卫作为独立可选函数，建议控制在数十行内并默认关闭 |
| 默认行为 | \`activeCount < 2000\` 时走原 \`listAllActive()\` 暴力分支；冲突守卫默认关闭 |
| 参数 | \`dupThreshold = 0.7\`（与 v1 一致），\`ftsTopK = 50\`，\`ftsTermLimit = 16\`，\`prefilterMinRows = 2000\` |
| 回滚安全性 | 虚表使用 \`CREATE VIRTUAL TABLE IF NOT EXISTS\`，幂等；回滚后旧逻辑不依赖虚表 |

**验收标准：**
1. 边界 \`activeCount = 999 / 1999 / 2000 / 5000\`：1999 走暴力，2000 走预筛，二次精确 Jaccard 校验结果一致。
2. \`dupThreshold = 0.7\` 下，去重决策与暴力基线一致率 = 1.00（Exp 2 各规模实测均为 1.0）。
3. 空串或单字输入返回 \`[]\`，不产生非法 FTS5 查询。
4. 冲突守卫开启时，在 \`paraphrase_dedup_120.json\` 上 fatal conflict merge count = 0；同时报告 conflict_detect_recall（实测 0.4）和 3 个被误判为冲突的真重复，作为已知局限。
5. 守卫关闭时，输出与 PR #2 之前完全一致。

### PR #3：可选级联提取门控

| 项目 | 内容 |
|---|---|
| 改动范围 | 写入路径前增加可选的确定性预筛（Stage 0 过滤闲聊、Stage 1 规则命中、Stage 2 才调用 LLM）；默认关闭 |
| 代码量预算 | 建议控制在 100 行以内，规则表外置为可配置文件 |
| 默认行为 | 未开启时保持现有提取流程 |
| 回滚安全性 | 纯前置判断；关闭开关即回到原流程，不改已写入数据 |

**实测依据（\`cascade_pareto_results.json\`，120 条金标，15 条陷阱）：**

| 配置 | LLM 调用 | 调用减少 | 陷阱误写率 | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| S0 All-LLM | 120 | 0.0% | 20.0% | 0.9268 | 0.8444 | 0.8837 |
| S1 纯规则 | 0 | 100.0% | 13.33% | 0.875 | 0.3111 | 0.459 |
| S2 ultra_strict | 11 | 90.83% | 0.0% | 1.0 | 0.4667 | 0.6364 |
| S2 strict | 11 | 90.83% | 0.0% | 1.0 | 0.5556 | 0.7143 |
| S2 balanced | 27 | 77.5% | 0.0% | 1.0 | 0.8 | 0.8889 |
| S2 recall | 39 | 67.5% | 0.0% | 1.0 | 0.8667 | 0.9286 |
| S2 wide | 78 | 35.0% | 6.67% | 0.975 | 0.8667 | 0.9176 |
| S3 local ollama only | 47 | 60.83% | 0.0% | 1.0 | 0.8444 | 0.9157 |

**验收标准：**
1. 开关关闭时，提取结果与现有流程一致。
2. recall 档在同一金标集上复现：LLM 调用 39 次，陷阱误写 0/15，F1 0.9286。
3. 明确披露：门控越严格召回越低（ultra_strict recall 0.4667），默认推荐 recall 档需由作者确认。
4. 金标集规模只有 120 条，且来源单一，需在 PR 描述中注明不代表所有用户分布。

---

## 5. 发送前自检

- [ ] 消息中没有推销我们自己的仓库或代码规模。
- [ ] 每个数字都能在第 0 节表格中找到来源。
- [ ] 已主动写出 Adaptive RRF 未显著超过纯向量、冲突守卫 recall 仅 0.4 这两点局限。
- [ ] 第一封消息未附 PR。
- [ ] 已由本人确认后再发送。
