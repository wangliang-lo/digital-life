# OpenFish v2 实证敲门包：实验 1 & 实验 2

**One-page abstract (English).** We ran two falsifiable, read-only A/B experiments on a minimal `mem_item`-compatible SQLite schema with a 2-gram FTS5 sidecar. On 100 anonymized real-memory probes (mean target–query Chinese 2-gram Jaccard = **0.0599**, all **< 0.15**), a pure lexical baseline (Arm A, raw matched-2-gram count) reached **R@1 = 16%** while the FTS5-BM25 + real local-embedding hybrid (Arm B) reached **R@1 = 35%** (paired exact McNemar b=19, c=0, two-sided **p = 3.81e-6**; R@5 38% → 58%). A dense-only ablation reached **R@1 = 56%**, so the tested fixed 0.55/0.45 hybrid weights are not optimal—this is a real negative result we report rather than hide. In the dedup scale test (1k→30k synthetic memories with 5% known near-duplicate pairs), brute-force full-scan Jaccard scales roughly linearly in N per write; the FTS5 rare-term Top-K + offline 1-hop adjacency index overtakes it between 1k and 5k, and at 30k is **6.2× faster** for single-write dedup P50 (**16.7 ms vs 103.4 ms**), **4.1× faster** for a 100-item consolidate batch (**2.58 s vs 10.64 s**), with **23.8× lower online tracemalloc peak** (9.92 MB vs 235.81 MB), at the cost of a one-time offline build (28.7 s adjacency + 11.2 s FTS load; 252.98 MB transient build peak) and 34.08 MB FTS disk. Known-pair recall vs brute force was **1.00** on sampled pairs at every scale. Details, failure cases, and limitations follow.

---

## 1. 合规、环境与可复现性

- **只读红线**：源记忆库以 SQLite `file:...?mode=ro`、`uri=True` 打开；脚本不执行任何写库语句。
- **源库 SHA-256 前后校验（本次 full 运行）**：
  - before: `3a374723093b9b4c20b0c0f2a327a691e492db8fdf87af55184a463fa6ca61d6`
  - after:  `3a374723093b9b4c20b0c0f2a327a691e492db8fdf87af55184a463fa6ca61d6`
  - **unchanged = true**（见 `exp12_results.json` 的 `meta.source_db_sha256_before/after/source_db_unchanged`）
- **时间**：full run 生成于 `2026-12-19T05:27:28Z`（本地 13:27:28）；Python **3.13.9**，numpy **2.3.5**，Windows `nt`。
- **编号簿**：`bench_openfish_v2.py`；原始结构化数据：`exp12_results.json`；脱敏查询集：`low_overlap_100.json`。
- **全部数字来自本机真实运行**；脚本不含随机假向量、不调用云端 API、不伪造检索分数。
- **本地模型（实测，非猜）**：
  - 先用只读方式解析生产 `books.embedding`：**512 维**、JSON float 文本；用本机 Ollama 的 `quentinz/bge-small-zh-v1.5` 对 8 条原始记忆重新编码（输入 `summary + " " + content`，截断 2000 字符），fresh 与库内旧向量余弦 **min = 0.999998，mean = 0.999999**，维度完全匹配 → 确定为同款模型、同款输入口径。
  - 低重叠口语查询改写：本机 Ollama `qwen2.5vl:3b`（prompt 生成 + 确定性同义词兜底；失败时试过本机 `qwen2.5:14b`，仅数据集构建用，不参与检索打分）。
  - 实验 1 对脱敏后的 searchable 语料重新编码（512 维，L2 归一）；每条 query 在计时循环内实时调用本机 Ollama 嵌入（`/api/embed`），不用预计算向量冒充在线延迟。
- **脱敏**：
  - 从真实库的 `folder_user` 与 `X说：` 模式派生敏感中文人名，不落盘明文映射；全部替换为**等长中文假名**（2 字用 `阿明/老林/小周` 风格，3 字用 `姓+名+名` 风格），绝不使用英文占位符。
  - 链接、邮箱、IP、Windows 路径、艾特账号、长十六进制串、长数字串替换为中文替身；查询集逐个做隐私扫描（原始人名/URL/IP/路径/账号模式）**0 命中**；报告与查询集不含本机路径、账号、IP、真实人名。
  - 公开作者名也按等长中文假名处理。
- **运行复现**（在本交付目录执行，路径不外泄）：
  ```text
  python bench_openfish_v2.py --quick
  python bench_openfish_v2.py
  ```
  `--quick` 是自检模式（较小实验 2 规模），不写入最终 full 结果；full 默认写 `exp12_results.json`。`--build-dataset` 会重跑本地生成器（受模型随机性影响，固定数据集以交付的 `low_overlap_100.json` 为准）。

### 1.1 最小 `mem_item` 兼容 Schema

```sql
CREATE TABLE mem_item (
  id INTEGER PRIMARY KEY,
  content TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'fact',
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL DEFAULT '',
  superseded_by INTEGER,
  embedding_blob BLOB
);
CREATE VIRTUAL TABLE mem_item_fts USING fts5(
  content,
  tokenize='unicode61'
);
-- mem_item_fts.content 存空格分隔的中文 2-gram（外加英文/数字词）；
-- mem_item_fts.rowid == mem_item.id；embedding_blob 为 float32 little-endian BLOB。
```

---

## 2. 实验 1：低字面重叠 R@1 对决（纯词法 vs 混合向量）

### 2.1 数据集：`low_overlap_100.json`

- 只读生产库当时共 **1,299 条** `status NOT IN ('suppressed','superseded')` 活跃行；其中 **905 条**有非空文本（detail 或 summary 回退），**394 条**是内容为空的 ghost 行（保留在 `mem_item` 中但不进 FTS/向量矩阵）。
- 目标抽样前置规则（不看任何检索结果，纯隐私/质量过滤）：原文长度 15–300 字符；来源为日常对话/短记忆（`chat`/`short`）；不含 ASCII 字母数字、URL、`@`、工具/SOLVER/自由时间/图片表情/系统壳、方括号标签等。满足条件的 eligible 池 **213 条**，以固定种子 `20261219` 均匀随机抽 **100 条**。目标状态：detail 65、summary 35；origin：chat 78、short 22。
- 查询构造：对脱敏后的目标记忆（截断前 220 字）用本地小模型改写成日常中文口语追问，要求点出语义但尽量换词；后处理剥离模型标签/英数/引号；若 Jaccard ≥0.15，用确定性同义词表降重叠；模型失败时用确定性“截取问句/片段 + 换词”兜底（最终 1 条走兜底，已人工复核并修正为自然问句）；**没有按 Arm A/B 的胜负挑选 query**。
- 硬约束实测：中文 2-gram 集合 Jaccard（target 全文 vs query）= 交集/并集；**mean 0.0599、median 0.0533、P95 0.125、max 0.1481；100/100 < 0.15；43/100 < 0.05**。
- 存储字段：`sample_no, target_id, target_text (脱敏), query, jaccard_overlap, target_chars, query_chars, target_status, target_kind`。

### 2.2 双臂定义（预先写死，见脚本与结果 JSON）

| 臂 | 定义 |
|---|---|
| **Arm A 纯词法（OpenFish v1 风格）** | FTS5 2-gram OR 召回候选；打分 = query 不同 2-gram 在文档中命中的**原始个数**（无向量）；BM25 只作同分 tie-breaker。 |
| **Arm B Hybrid（待验证提案）** | 候选 = FTS5 BM25 Top-50 ∪ 稠密余弦 Top-50；`score = 0.55 * minmax_bestBM25 + 0.45 * ((cos+1)/2)`。BM25 提供 TF 饱和 + 文档长度归一；向量由本地真实 bge-small-zh-v1.5 生成。 |
| 诊断 ablation BM25-only | 只按 SQLite FTS5 `bm25()` 排序（同 2-gram），用于拆出“BM25 饱和”的贡献。 |
| 诊断 ablation dense-only | 只用 512 维真实向量余弦排序（同矩阵），用于拆出“向量”的贡献。 |

延迟口径：每条 query 单次检索的墙钟时间；Arm B 的 `retrieval_only` 不含 query 嵌入；`end_to_end` 为 `retrieval_only + 实时 Ollama query 嵌入`。P50/P95 用线性插值分位数（numpy percentile 等价）。

### 2.3 核心结果（n = 100）

| 臂 | R@1 | R@3 | R@5 | MRR@5 | 单次检索 P50 (ms) | P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| **A 纯词法 raw-overlap** | **0.16** | **0.34** | **0.38** | **0.2490** | **1.725** | **2.989** |
| **B Hybrid BM25 + dense** | **0.35** | **0.52** | **0.58** | **0.4407** | **1.939** | **2.661** |
| B end-to-end（含实时 query embedding） | — | — | — | — | **17.024** | **23.900** |
| 诊断：BM25-only | 0.31 | 0.49 | 0.55 | 0.4047 | — | — |
| 诊断：dense-only | **0.56** | **0.73** | **0.77** | **0.6440** | — | — |

- Arm B 的候选数：mean 83.1，P50 86，max 96（= FTS Top-50 ∪ dense Top-50 的实际并集，重叠后约 80–96）。
- **配对 McNemar 精确检验（双侧二项；按 R@1 正确性）**：
  - `b = A 错 B 对 = 19`，`c = A 对 B 错 = 0`，discordant = 19，**p = 3.81e-06**
  - 复核 R@5：`b = 20, c = 0`, **p = 1.91e-06**
  - 结论：在这 100 条低字面重叠 probes 上，hybrid 的 R@1 显著优于纯词法；但注意下面 2.4 的诚实反例与 dense-only 消融。
- 延迟：Arm B 仅检索自身比 A 约 +0.2 ms P50（1.939 vs 1.725 ms）；但**端到端实时 query embedding 约 15 ms P50**（Ollama 调用），因此如果按在线单次延迟算，A 仍然显著更便宜；向量应做缓存/批量化，不能假装 0 成本。

### 2.4 退化案例与诚实负面结果

- **Arm B 输给 Arm A 的 R@1 案例（c 方向）= 0 个；R@5 也为 0 个**。Arm B 赢下 19 条 R@1（全部 19 条列在 `exp12_results.json` 的 `arm_b_win_cases`）。
- **但 dense-only 消融达到 R@1=0.56（Arm B 只有 0.35）**：固定 0.55/0.45 词法权重让 BM25 的错配/噪声候选压过了向量排序。这是一个必须写进 Limitations 的负面结果：**“加了 BM25 的 hybrid”不是理所当然优于纯向量；warm-up/权重/自适应门控需要调参**。Arm B 相对 Arm A 的显著提升，不能外推成“已找到最优 hybrid”。
- 典型 Arm B 赢下的低字面重叠案例（已脱敏；完整列表见结果 JSON）：

| Query（脱敏） | Target 片段（脱敏） | 2-gram Jaccard | Arm A rank | Arm B rank |
|---|---|---:|---:|---:|
| 你当天进食橘子了吗？ | 嗯…不好说啊，我今天上午刚吃橘子🍊 | 0.048 | 2 | **1** |
| 今天早些时候，你想吃早饭吗？ | 早。今天想做点什么？早饭记得吃。…早饭就免了，我不饿 | 0.067 | 2 | **1** |
| 那你有没有回复他一句？ | 他重复了同一句话，你正在看书，回他一句短的。我回了他一句短的，继续看书。 | 0.074 | >5 | **1** |

> 失败/负例也包含数据本身：少量 query 由 3B 本地模型生成后偏模糊或措辞不自然（例如有些只是泛问句）；这些是“模型改写质量”的限制，不应被掩盖。我们没有把这类 query 事后删除来刷高分数。

---

## 3. 实验 2：`similar()` / `consolidate()` 查重扩容压测（1k → 5k → 10k → 30k）

### 3.1 数据与两法定义

- **种子**：905 条脱敏、非空、真实活跃记忆。
- **确定性中文扰动扩增**：`base + "。后来补充第<中文数字>回的日常片段：" + 确定性后缀`（全中文，无英文数字；后缀池 10 条、中文数字编码索引，保证每个 N 条唯一）。
- **5% 已知近重复对**：`num_pairs = round(0.05 × N)`；对前 `num_pairs` 条原文，在索引 `num_pairs + i` 处生成近重复副本（只在句末加一个中文语气词“呀/呢/啊/嘛/啦”）。实测已知对 Jaccard：均值 0.9793–0.9821，min 0.9667，max 1.0，全部高于阈值 **0.70**。
  - N=1,000：50 对；N=5,000：250 对；N=10,000：500 对；N=30,000：1,500 对。
  - 召回验证从已知对中确定性均匀抽：N=1k 抽 50 对；其余三档各抽 100 对（上限 100，避免把压测拖成数小时；全量对数见 JSON）。
- **Method A（暴力全表扫 Jaccard）**：构建时对每条存 2-gram `set`；单条写入查重遍历全部 N 条（长度比安全剪枝），精确 Jaccard，阈值 0.70；批量 100 条对同一 N 条 store 顺序检查（不改变 store，避免方法间因去重合并产生不同增长；100 ≪ N，影响可忽略）。
- **Method B（FTS5 2-gram Top-K + 离线海马体 1-hop 邻接剪枝）**：
  1. 离线邻接：`build_hippocampus_adjacency`：稀有 2-gram 倒排（df∈[2, max_df=2%N]，每 doc 6 个锚点，每 token posting 上限 64）→ 精确 Jaccard → 每节点 top-3 无向邻接；N=30k 时约 **59,046 条无向边**（覆盖 28,400 节点）。
  2. 在线查重：对 query 2-gram 按 DF 从稀有到常见排序，只用 **前 16 个在库中存在的 2-gram** 组成 FTS5 OR 查询，BM25 Top-50 为种子 → 并上每个种子的 1-hop 邻接 → 对候选按需从 SQLite 取文本算精确 Jaccard（阈值 0.70），去重。
  3. FTS5 2-gram 表与 `mem_item` 同库；`token_df` 只为选稀有 query 词，不保留全量文档 token set（内存更省）。
- **计时/内存口径**：
  - 单写延迟：20 条确定性新写入 probe（不在 store 中）逐条计时；报告 P50/P95。
  - 批量：固定 100 条 probe 顺序查重总耗时（所有 4 档都完整跑了 100 条，**没有触发 55s 提前停止/外推**；JSON 中 `budget_early_stop=false`）。
  - 内存：`tracemalloc` Python 峰值。Method A 峰值包含全量文档 token sets；Method B **online** 峰值包含 `token_df`、邻接表与 FTS 表加载/在线候选；Method B 离线邻接构建的瞬态峰值另行报告（不混入在线峰值）。SQLite FTS5 的 C 层内存不被 tracemalloc 统计，FTS 文件磁盘大小单独列。

### 3.2 核心对比表

**表 2A：延迟（ms）与查重加速**

| N | A 单写 P50 | A 单写 P95 | B 单写 P50 | B 单写 P95 | A 批 100 总耗时 | B 批 100 总耗时 | 批加速 B/A |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 3.80 | 4.76 | 19.18 | 26.78 | 341.4 | 1,526.5 | 0.22×（B 慢） |
| 5,000 | 16.65 | 20.47 | **11.40** | 34.12 | 1,774.6 | **1,548.2** | **1.15×** |
| 10,000 | 34.43 | 38.69 | **11.45** | 53.39 | 3,560.8 | **1,658.3** | **2.15×** |
| 30,000 | **103.38** | 120.14 | **16.72** | 45.72 | **10,640.4** | **2,576.8** | **4.13×** |

- 30,000 档单写 P50：A 103.38 ms → B 16.72 ms，**6.18×** 加速；A 均值 99.84 ms，B 均值 24.93 ms。
- 30,000 档批 100：A 10.64 s → B 2.58 s；A 每条 106.40 ms，B 每条 25.77 ms（P50 20.20 vs 106.45 ms）。
- 1,000 档 B 反而更慢（单写 19.18 vs 3.80 ms；批 1.53 s vs 0.34 s）——小规模下 FTS/候选固定的常数开销不划算，这是真实拐点前的负结果。

**表 2B：内存、召回一致率与索引开销**

| N | A online tracemalloc 峰值 (MB) | B online 峰值 (MB) | B 离线邻接构建峰值 (MB) | 已知对 Jaccard 均值 | B 召回一致率（采样对） | 原始重复命中原对一致率 | FTS DB (MB) | 邻接无向边 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 7.52 | **1.56** | 8.66 | 0.9793 | **1.00** (50/50) | 1.00 | 1.13 | 1,816 |
| 5,000 | 38.52 | **2.83** | 41.70 | 0.9813 | **1.00** (100/100) | 1.00 | 5.57 | 8,809 |
| 10,000 | 77.11 | **4.22** | 82.97 | 0.9810 | **1.00** (100/100) | 1.00 | 11.71 | 19,056 |
| 30,000 | 235.81 | **9.92** | 252.98 | 0.9821 | **1.00** (100/100) | 1.00 | 34.08 | 59,046 |

- 30,000 档 **online tracemalloc 峰值：B 比 A 低 23.8×**（9.92 vs 235.81 MB）；但 **B 离线构建峰值 252.98 MB**（一次性、不是查询时），必须如实计入总成本。
- **离线构建/加载成本**（setup，不计入单次在线延迟）：30,000 档 A 建 token sets **4.40 s**；B 离线邻接构建 **28.73 s**、FTS 插入+邻接加载 **11.25 s**。B 的 FTS DB 34.08 MB。
- 召回一致率：BF 在所有采样已知对上都判为重复（N=1k 50/50；5k/10k/30k 各 100/100）；B 也全都判为重复，且命中的就是原对侧（`original_recall_hybrid_vs_bruteforce = 1.0`）。详见 JSON `recall_vs_bruteforce`。
- ⚠️ 这不是“B 在所有重复上永远 100%”：已知对刻意构造为仅末尾语气词差异（Jaccard≈0.98，极易），且没有人工标注的负例集；B 只是 A 精确 Jaccard 的候选子集（阈值相同），所以相对 A 不会多报正例，但可能漏掉更难（低于 FTS Top-50 且不在 1-hop 邻接内）的语义重复。真实 paraphrase 重复的 recall 需要单独标注集验证。

### 3.3 ASCII 趋势曲线

单写 P50（ms；每行左侧 A，右侧 B，`#` 数量按该行最大值归一化）：

```text
N= 1000  A ###                     3.80 | B ################ 19.18
N= 5000  A ##############         16.65 | B ###########      11.40
N=10000  A ####################   34.43 | B ##########       11.45
N=30000  A ######################################## 103.38 | B ####### 16.72
```

批 100 总耗时（ms；同一行 A vs B 归一化）：

```text
N= 1000  A ######################################## 341.4 | B ##################################### 1526.5
N= 5000  A ############ 1774.6 | B ############ 1548.2
N=10000  A #################### 3560.8 | B ########## 1658.3
N=30000  A ######################################## 10640.4 | B ############ 2576.8
```

（批 100 的 ASCII 条形被该行最大值缩放，跨行不可直观看倍数；以表 2A 数字为准。）

### 3.4 复杂度拐点结论

1. **拐点位置**：单写 P50 在 N=1,000 时 B 慢于 A（3.80→19.18 ms），在 N=5,000 时 B 反超（16.65→11.40 ms）；批 100 也在 1k→5k 之间反超（341→1527 ms 到 1775→1548 ms）。粗略交叉区间 **N≈2k–5k**（依赖机器/缓存/权重，不应当作普适常数）；到 30k 优势稳定为单写 **6.2×**、批 **4.1×**、在线内存 **23.8×**。
2. **缩放形态**：Method A 单写随 N 近似线性（3.80→103.38 ms，30× 数据约 27.2× 延迟；批 100 341→10640 ms，约 31.2×），符合每次查重 O(N·平均 token 数) 的全表扫；**批 100 是 O(B·N)，不是 N² 全表两两**——真正 O(N²) 的是“把整库自己与自己全比较”的全量 consolidate；本报告的 100 条 batch 口径下 A 的实测增长是线性，因此不能宣称“在 30k 观察到了二次爆炸”。Method B 单写 19.18→11.40→11.45→16.72 ms（增长远慢于 N；P95 受候选并集和 cache/GC 抖动影响更大，10k/30k P95 53/46 ms），批 100 1527→2577 ms（30× 数据仅 1.69×），受 FTS 词项预算 + top-K + 1-hop 上限约束，**超出常数后近似被候选预算截断**，但 FTS BM25 本身仍随匹配规模增长，不是严格 O(1)。
3. **B 的代价与 break-even**：30k B 的一次性离线成本约 28.73 s（邻接）+11.25 s（FTS 插入/加载）+34.08 MB 磁盘，相对 A 的初始化多约 35.6 s；相比 A 每次单写节省约 86.7 ms、每批 100 节省约 8.06 s。按表值粗略算，30k 仅从读写延迟回收增量构建成本需要约 **410 次单写**或 **约 5 批 100**（约 440 条；未计 tracemalloc 离线峰值 253 MB 和运维复杂度）；因此它适合**长期在线写、频繁查重的服务**，不适合一次性/小规模或极低写入量场景。1k 档应直接用暴力或更轻索引。
4. **工程旋钮的负面教训**：Method B 最初把 query 的全部 2-gram 放进 FTS5 OR，30k 单写反而慢于暴力（FTS5 要算大量高频 posting）；改为按 DF 优先的 **16 个稀有 2-gram** 后才得到表中 30k 优势。因此 FTS5 的 query-term 预算、Top-K、邻接剪枝与阈值必须一起做消融，不能只拿“用了向量/FTS”当结论。

---

## 4. Limitations（诚实报告）

1. **数据集不是人工金标**：100 条 query 来自本地 3B 模型改写 + 确定性同义词兜底（1 条兜底经人工复核修正）；少量 query 仍然措辞重复/偏模糊或只是泛问句，未做独立双人标注/一致性校验。低重叠是硬阈值（max 0.1481），但它衡量的是字面 2-gram 重叠，不等于“语义难度”；短 target 的 Jaccard 易偏低。
2. **抽样总体有限且源库是活的**：目标只从 213 条符合质量/隐私过滤的 chat/short 活跃记忆中抽 100；不是全部 1,299 活跃行。全量语料运行瞬间是 1,299 行（905 可检索 + 394 空 ghost）；运行期间生产服务通过 WAL 可能新增少量行，因此重跑时语料可能略有漂移；本报告数字以 `exp12_results.json` 的 full run 与 SHA 前后一致记录为准。
3. **嵌入模型局限**：仅实测了本机 `quentinz/bge-small-zh-v1.5`（512 维，与生产库旧向量 8 条探针余弦≈1.0）。这是较小的 BERT 模型；`bge-m3`/更大模型或 OpenFish TypeScript 运行时的结果可能不同。Arm B 端到端延迟包含实时 Ollama HTTP/模型调用（P50 17.0 ms，嵌入自身 P50 15.1 ms），单进程单机、受 Ollama 缓存/负载影响；没有做多轮重复实验/置信区间/GPU 指纹。复现依赖本机 Ollama 可用，脚本会在嵌入失败时抛错而不是退回假向量。
4. **Hybrid 权重未调优**：固定 0.55 BM25 + 0.45 dense 下，dense-only R@1 0.56 明显高于 hybrid 0.35；说明词法分数在不少 query 上引入错配/挤掉正确项。McNemar 只比较 Arm A 与 Arm B，p 值显著并不等于 hybrid 最优；p=3.81e-6 是 R@1 的精确双侧二项，未做多重比较校正；n=100 仍然小。
5. **实验 2 数据是扰动扩增而非真实 30k 库**：种子是 905 条真实记忆，但每个规模用确定性中文后缀/中文数字扩增，包含大量同源变体；5% 已知近重复对是“句末加语气词”的低难度变体（Jaccard≈0.98），因此召回一致率 1.00 偏乐观，不能代表真实改写/OCR/摘要/跨语言重复。没有人工负例标注；BF 在已知对上是上界正例，B 的 decisions 是 BF 的候选子集（同阈值），不会多报但可能漏报。
6. **内存/延迟口径**：内存是 Python tracemalloc，不包含 SQLite FTS5 的 C 层缓存；FTS DB 磁盘大小另列。Method B 的离线邻接构建瞬态峰值（30k 252.98 MB）高于 A online 峰值（235.81 MB），只是不计入线上查重；一次性构建时间也明显高于 A。Method A 存的是预计算 Python token sets（对 Python 友好的优化），不是 OpenFish TypeScript 实现的字面复刻；不同语言/缓存/GC 会影响绝对毫秒数和拐点。所有 4 档完整跑了 100 条 batch，没有使用 30k 外推；但只做了单次 run，P50/P95 是 20 单写 probes 或 100 批内事务的分布，不是跨日重复。
7. **报告与数据边界**：本报告只使用脱敏/合成数据与真实运行的结构化汇总；未写入生产库、生产代码、公开仓；源库 SHA-256 前后一致。所有原始逐 query 字段（含脱敏 query/target 片段）在 `exp12_results.json`，查询集在 `low_overlap_100.json`。

---

## 5. 交付物清单

- `bench_openfish_v2.py`：一键可复现脚本（`--quick` / full / `--exp 1|2` / `--build-dataset`）
- `low_overlap_100.json`：100 条脱敏低字面重叠查询集（含 target_id、脱敏 target、query、Jaccard）
- `exp12_results.json`：full 运行原始结构化数据（含 per-query、McNemar、全部 Arm B 赢/退化案例、实验 2 各档明细与 SHA 前后）
- `OPENFISH_V2_EXP12_REPORT.md`：本报告
