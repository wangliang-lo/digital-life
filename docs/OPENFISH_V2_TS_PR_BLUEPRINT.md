# OpenFish v2 Minimal TypeScript PR Blueprint (`search.ts` + `extract.ts`)

> **工程原则**：零重依赖、严格 TypeScript 类型、未配置新选项时 100% 字节级兼容原有逻辑。PR 1 与 PR 2 **完全解耦**，可独立合入或只选其一。
> **沟通纪律（发 PR 前必读）**：**务必先发送 `OPENFISH_V2_PROPOSAL_DRAFT.md`**，拿到 OpenFish 作者明确认可后，再按作者偏好的风格**分拆提交两个极小 PR**（先 PR 1，合入后再 PR 2）。绝不发不请自来的 Mega-PR。

---

## PR 1：`src/memory/search.ts` — 可选 `EmbeddingProvider` 激活 + 词法覆盖率自适应 RRF

### 1.1 为什么用「词法覆盖率自适应 RRF」而不是固定 `0.55 / 0.45` 线性加权？
- 来自 Experiment 1（`low_overlap_100.json`, $n=100$）的**关键负向消融证据**：
  - 纯词法 FTS5（Arm A）：`R@1 = 0.16`, `R@5 = 0.38`
  - 固定 `0.55 BM25 + 0.45 Dense`（Arm B）：`R@1 = 0.35`（Exact McNemar $p = 3.81\times10^{-6}$, 0 regressions）
  - 纯向量消融（`ablation_dense_only`）：**`R@1 = 0.56`, `R@5 = 0.77`**
- **结论**：在低重叠中文口语查询（`mean Jaccard = 0.0599`）上，固定 `0.55` BM25 权重会把噪声词法分放大，反而拖累纯向量 21pp！用 **RRF（无需跨尺度分数归一化）+ 词法覆盖率 $c$ 动态调权**，既能在低重叠口语里释放向量召回，又能在精确词/专名查询（$c \to 1$）里保住 FTS5 精度。

### 1.2 核心 TypeScript 实现（`< 80` 行，零外部依赖）

```ts
export interface EmbeddingProvider {
  embed(text: string): Promise<Float32Array>;
}

export interface MemSearchRow {
  id: number;
  content: string;
  embeddingBlob?: Uint8Array | null;
  lexicalHitTerms?: number;
}

export interface HybridSearchOptions {
  limit?: number;
  candidateK?: number;
  rrfK?: number;
  timeoutMs?: number;
}

const toBigrams = (s: string): Set<string> => {
  const clean = s.replace(/[\s\p{P}]+/gu, "");
  const out = new Set<string>();
  for (let i = 0; i < clean.length - 1; i++) out.add(clean.slice(i, i + 2));
  return out;
};

const cosine = (a: Float32Array, blob: Uint8Array): number => {
  const b = new Float32Array(blob.buffer, blob.byteOffset, blob.byteLength / 4);
  let dot = 0, na = 0, nb = 0;
  for (let i = 0; i < a.length && i < b.length; i++) {
    dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i];
  }
  return na > 0 && nb > 0 ? dot / Math.sqrt(na * nb) : 0;
};

export async function searchMemItems(
  query: string,
  ftsSearch: (q: string, k: number) => MemSearchRow[],
  loadActiveEmbeddings: () => MemSearchRow[],
  provider?: EmbeddingProvider,
  opts: HybridSearchOptions = {},
): Promise<MemSearchRow[]> {
  const limit = opts.limit ?? 5;
  const candK = opts.candidateK ?? 50;
  const ftsRows = ftsSearch(query, candK);
  if (!provider) return ftsRows.slice(0, limit); // 零开销 100% 保持原 FTS5 行为

  let qVec: Float32Array;
  try {
    qVec = await Promise.race([
      provider.embed(query),
      new Promise<never>((_, rej) => setTimeout(() => rej(new Error("embed_timeout")), opts.timeoutMs ?? 800)),
    ]);
  } catch {
    return ftsRows.slice(0, limit); // 超时或异常静默回退 FTS5
  }

  const denseRows = loadActiveEmbeddings()
    .filter((r) => r.content.trim().length > 0 && r.embeddingBlob && r.embeddingBlob.byteLength >= 4)
    .map((row) => ({ row, sim: cosine(qVec, row.embeddingBlob!) }))
    .sort((x, y) => y.sim - x.sim)
    .slice(0, candK);

  const qGrams = toBigrams(query);
  const topCoverage = ftsRows[0] && qGrams.size > 0
    ? Math.min(1, (ftsRows[0].lexicalHitTerms ?? 0) / qGrams.size) : 0;
  const wLex = 0.20 + 0.45 * topCoverage; // 低重叠偏向 dense (0.20/0.80)，高重叠回升至 (0.65/0.35)
  const wDense = 1 - wLex;
  const k = opts.rrfK ?? 60;

  const scores = new Map<number, { row: MemSearchRow; score: number }>();
  ftsRows.forEach((row, idx) => scores.set(row.id, { row, score: wLex / (k + idx + 1) }));
  denseRows.forEach(({ row }, idx) => {
    const prev = scores.get(row.id);
    scores.set(row.id, { row, score: (prev?.score ?? 0) + wDense / (k + idx + 1) });
  });
  return [...scores.values()].sort((a, b) => b.score - a.score).slice(0, limit).map((x) => x.row);
}
```

### 1.3 PR 1 最小单测清单（Vitest / Jest）
1. `provider === undefined`：断言返回结果与顺序与原 `ftsSearch` **逐项一致**，且 `loadActiveEmbeddings` 零调用。
2. **低重叠口语中文回归**：当 `qGrams` 重合度 `< 0.05` 时，`wLex` 自动下压至 `~0.20`，验证语义同义记忆能跃升至 R@1。
3. **高重叠精确 ID/专名保护**：当查询与目标精确命中（`topCoverage === 1`）时，FTS5 排名首位不被向量漂移顶掉。
4. **空内容 / Ghost 行过滤**：`content === ""` 或 `embeddingBlob === null` 的行安全跳过不抛异常。
5. **超时 / 异常优雅降级**：mock `provider.embed` 抛错或超时 `> 800 ms`，断言自动回退到 `ftsRows.slice(0, limit)` 零崩溃。

---

## PR 2：`src/memory/extract.ts` — 阈值门控 FTS5 2-gram 预筛（`similar()` / `consolidate()`）

### 2.1 为什么加 `activeCount >= 2000` 阈值门控？
- 来自 Experiment 2（`1k / 5k / 10k / 30k` 全量 batch-100 实测）的**拐点证据**：
  - `1k` 规模时暴力全表 Jaccard 更快（`3.80 ms` vs `19.18 ms`），没必要走 FTS5 预筛；
  - 拐点落在 **`1k → 5k`**；到 `30k` 时，FTS5 2-gram 预筛（`fts_top_k = 50`, `fts_query_term_limit = 16`, `dup_threshold = 0.7`）带来 **`6.18×` 单次提速**（`103.38 ms → 16.72 ms`）、**`4.13×` batch-100 提速**、**`23.8×` 内存下降**（`235.81 MB → 9.92 MB`），且重复对召回率与决策一致率均为 **`1.00`**。
  - 30k 一次性建索引耗时 `28.73 s`、磁盘占用 `34.08 MB`（约 `410` 次单写回本），因此以 **`activeCount >= 2000`** 作为自动切换门槛，小库零成本、大库不炸内存。

### 2.2 核心 TypeScript 实现（`< 60` 行，严格类型）

```ts
export interface MemCandidate {
  id: number;
  content: string;
}

export interface SimilarStoreAdapter {
  countActive(): number;
  listAllActive(): MemCandidate[];
  queryFtsBigrams(terms: string[], topK: number): MemCandidate[];
}

export interface SimilarOptions {
  dupThreshold?: number;     // 默认 0.70（与 OpenFish v1 保持一致）
  prefilterMinRows?: number; // 默认 2000（Experiment 2 1k->5k 拐点）
  ftsTopK?: number;          // 默认 50
  ftsTermLimit?: number;     // 默认 16
}

const bigrams = (text: string): Set<string> => {
  const s = text.replace(/[\s\p{P}]+/gu, "");
  const out = new Set<string>();
  for (let i = 0; i < s.length - 1; i++) out.add(s.slice(i, i + 2));
  return out;
};

const jaccard = (a: Set<string>, b: Set<string>): number => {
  if (a.size === 0 || b.size === 0) return 0;
  let inter = 0;
  for (const g of a) if (b.has(g)) inter++;
  return inter / (a.size + b.size - inter);
};

export function findSimilarMemItems(
  incomingText: string,
  store: SimilarStoreAdapter,
  opts: SimilarOptions = {},
): Array<MemCandidate & { score: number }> {
  const threshold = opts.dupThreshold ?? 0.7;
  const minRows = opts.prefilterMinRows ?? 2000;
  const inGrams = bigrams(incomingText);
  if (inGrams.size === 0) return [];

  const candidates = store.countActive() < minRows
    ? store.listAllActive()
    : store.queryFtsBigrams([...inGrams].slice(0, opts.ftsTermLimit ?? 16), opts.ftsTopK ?? 50);

  const hits: Array<MemCandidate & { score: number }> = [];
  for (const c of candidates) {
    const score = jaccard(inGrams, bigrams(c.content));
    if (score >= threshold) hits.push({ ...c, score });
  }
  return hits.sort((a, b) => b.score - a.score);
}
```

### 2.3 PR 2 向后兼容与验收清单
1. **DB 迁移幂等性**：FTS5 2-gram 虚表建表使用 `CREATE VIRTUAL TABLE IF NOT EXISTS`，已有老库升级零破坏；`activeCount < 2000` 时 even if FTS 表为空也直接走原暴力分支。
2. **阈值一致性**：`dupThreshold = 0.7` 保持与 OpenFish v1 完全一致，确保去重决策一致率 `= 1.00`。
3. **边界回归测试**：覆盖 `activeCount = 999 / 1999 / 2000 / 5000` 四个边界，验证 `1999` 走 `listAllActive()`、`2000` 切到 `queryFtsBigrams(terms<=16, topK=50)` 且精确 Jaccard 二次校验结果一致。
4. **空串 / 单字保护**：输入为空或仅 1 个汉字（无 2-gram）时安全返回 `[]`，不拼出非法 FTS5 `MATCH ''` 语法错误。
