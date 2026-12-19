/**
 * @fileoverview OpenFish v2 PR 1 — Adaptive RRF hybrid search (pure ESM, zero dependencies).
 *
 * Strictly aligned with `benchmarks/openfish_v2/bench_rrf_ablation.py`:
 *   - `toBigrams(text)` matches Python `lex_tokens(text)` (CJK 2-grams + lowercase `[a-z0-9]{2,}`).
 *   - `adaptiveRrfWeights(topCoverage, alpha)`:
 *       wLex   = clamp(alpha + 0.45 * clamp(topCoverage, 0, 1), 0, 0.95)
 *       wDense = 1 - wLex
 *   - Zero overhead when neither `embedProvider` nor `denseCandidates` is supplied.
 *   - Graceful fallback to FTS5 when `embedProvider.embed()` throws or times out.
 */

const CJK_RE = /[\u4e00-\u9fa5]+/g;
const ALNUM_RE = /[a-z0-9]{2,}/g;

/**
 * Extract Chinese character 2-grams and lowercase ASCII alphanumeric tokens (>= 2 chars).
 * Matches Python `lex_tokens(text)` in `bench_rrf_ablation.py`.
 *
 * @param {string} text
 * @returns {Set<string>}
 */
export function toBigrams(text) {
  const s = String(text ?? "");
  const out = new Set();

  for (const match of s.matchAll(CJK_RE)) {
    const chunk = match[0];
    if (chunk.length >= 2) {
      for (let i = 0; i < chunk.length - 1; i++) {
        out.add(chunk.slice(i, i + 2));
      }
    }
  }

  const lower = s.toLowerCase();
  for (const match of lower.matchAll(ALNUM_RE)) {
    out.add(match[0]);
  }

  return out;
}

/**
 * Compute lexical coverage of query tokens against a document's text.
 * Returns `min(1, hitCount / queryTokenCount)`, or `0` when query tokens are empty.
 *
 * @param {Iterable<string>} queryTokens
 * @param {string} docText
 * @returns {number}
 */
export function computeLexCoverage(queryTokens, docText) {
  const qSet = queryTokens instanceof Set ? queryTokens : new Set(queryTokens ?? []);
  if (qSet.size === 0) return 0;

  const docGrams = toBigrams(docText);
  if (docGrams.size === 0) return 0;

  let hits = 0;
  for (const tok of qSet) {
    if (docGrams.has(tok)) hits++;
  }
  return Math.min(1, hits / qSet.size);
}

/**
 * Compute coverage-adaptive RRF weights.
 *
 * Formula:
 *   wLex   = clamp(alpha + 0.45 * clamp(topCoverage, 0, 1), 0, 0.95)
 *   wDense = 1 - wLex
 *
 * @param {number} topCoverage
 * @param {number} [alpha=0.20]
 * @returns {{ topCoverage: number, wLex: number, wDense: number }}
 */
export function adaptiveRrfWeights(topCoverage, alpha = 0.20) {
  const cov = Math.max(0, Math.min(1, Number(topCoverage) || 0));
  const wLex = Math.max(0, Math.min(0.95, alpha + 0.45 * cov));
  const wDense = 1 - wLex;
  return { topCoverage: cov, wLex, wDense };
}

/**
 * Compute cosine similarity between two numeric vectors (or Float32Array / Uint8Array blob).
 *
 * @param {ArrayLike<number>} a
 * @param {ArrayLike<number> | Uint8Array} b
 * @returns {number}
 */
export function cosineSimilarity(a, b) {
  if (!a || !b) return 0;
  const vecB =
    b instanceof Uint8Array
      ? new Float32Array(b.buffer, b.byteOffset, Math.floor(b.byteLength / 4))
      : b;

  const len = Math.min(a.length, vecB.length);
  if (len === 0) return 0;

  let dot = 0;
  let normA = 0;
  let normB = 0;
  for (let i = 0; i < len; i++) {
    const x = Number(a[i]);
    const y = Number(vecB[i]);
    dot += x * y;
    normA += x * x;
    normB += y * y;
  }
  return normA > 0 && normB > 0 ? dot / Math.sqrt(normA * normB) : 0;
}

/**
 * Compare candidate IDs deterministically for tie-breaking (ascending order).
 *
 * @param {number|string} a
 * @param {number|string} b
 * @returns {number}
 */
function compareIds(a, b) {
  if (typeof a === "number" && typeof b === "number") return a - b;
  const sa = String(a);
  const sb = String(b);
  if (sa < sb) return -1;
  if (sa > sb) return 1;
  return 0;
}

/**
 * Run an async embed call with a timeout race and clean timer disposal.
 *
 * @param {{ embed(text: string): Promise<Float32Array | number[]> }} provider
 * @param {string} query
 * @param {number} timeoutMs
 * @returns {Promise<Float32Array | number[]>}
 */
async function embedWithTimeout(provider, query, timeoutMs) {
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  let timer;
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const err = new Error("embed_timeout");
      err.name = "EmbedTimeoutError";
      reject(err);
    }, timeoutMs);
  });

  try {
    return await Promise.race([provider.embed(query), timeoutPromise]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

/**
 * @typedef {Object} SearchCandidate
 * @property {number|string} id
 * @property {string} [content]
 * @property {number} [score]
 * @property {number} [lexicalHitTerms]
 * @property {ArrayLike<number>} [embedding]
 * @property {Uint8Array|null} [embeddingBlob]
 */

/**
 * @typedef {Object} EmbeddingProvider
 * @property {(text: string) => Promise<Float32Array | number[]>} embed
 */

/**
 * @typedef {Object} HybridSearchOptions
 * @property {string} query
 * @property {SearchCandidate[]} ftsCandidates
 * @property {SearchCandidate[]} [denseCandidates]
 * @property {EmbeddingProvider} [embedProvider]
 * @property {SearchCandidate[]} [corpus]
 * @property {number} [alpha=0.20]
 * @property {number} [rrfK=60]
 * @property {number} [topK=5]
 * @property {number} [embedTimeoutMs=800]
 */

/**
 * @typedef {Object} HybridSearchResult
 * @property {Array<SearchCandidate & { score: number }>} results
 * @property {{ topCoverage: number, wLex: number, wDense: number, rrfK: number, alpha: number }} weights
 * @property {boolean} fallbackUsed
 * @property {string|null} fallbackReason
 * @property {"fts_only" | "hybrid_rrf"} mode
 */

/**
 * Coverage-adaptive Reciprocal Rank Fusion (RRF) hybrid search.
 *
 * Behavior:
 *   1. If neither `embedProvider` nor `denseCandidates` is provided:
 *      100% zero-overhead pass-through returning `ftsCandidates.slice(0, topK)`.
 *   2. If `denseCandidates` is provided: fuse directly with `ftsCandidates`.
 *   3. If `embedProvider` is provided without `denseCandidates`:
 *      call `embedProvider.embed(query)` with timeout; on error/timeout, fall back
 *      gracefully to FTS5 ordering with `fallbackUsed: true`.
 *
 * @param {HybridSearchOptions} options
 * @returns {Promise<HybridSearchResult>}
 */
export async function hybridSearchRrf({
  query,
  ftsCandidates = [],
  denseCandidates = undefined,
  embedProvider = undefined,
  corpus = undefined,
  alpha = 0.20,
  rrfK = 60,
  topK = 5,
  embedTimeoutMs = 800,
}) {
  const ftsList = Array.isArray(ftsCandidates) ? ftsCandidates : [];

  // Zero-overhead FTS5 pass-through when no dense source or provider is configured.
  if (!embedProvider && denseCandidates === undefined) {
    return {
      results: ftsList.slice(0, topK).map((row) => ({ ...row })),
      weights: { topCoverage: 0, wLex: 1, wDense: 0, rrfK, alpha },
      fallbackUsed: false,
      fallbackReason: null,
      mode: "fts_only",
    };
  }

  /** @type {SearchCandidate[]} */
  let denseList = [];

  if (denseCandidates !== undefined) {
    denseList = Array.isArray(denseCandidates) ? denseCandidates : [];
  } else if (embedProvider) {
    /** @type {Float32Array | number[]} */
    let qVec;
    try {
      qVec = await embedWithTimeout(embedProvider, query, embedTimeoutMs);
    } catch (err) {
      const isTimeout =
        err instanceof Error &&
        (err.name === "EmbedTimeoutError" || err.message === "embed_timeout");
      return {
        results: ftsList.slice(0, topK).map((row) => ({ ...row })),
        weights: { topCoverage: 0, wLex: 1, wDense: 0, rrfK, alpha },
        fallbackUsed: true,
        fallbackReason: isTimeout ? "embed_timeout" : "embed_error",
        mode: "fts_only",
      };
    }

    const pool = Array.isArray(corpus) ? corpus : ftsList;
    denseList = pool
      .filter((row) => {
        const hasContent =
          row.content === undefined || String(row.content).trim().length > 0;
        const hasVec = Boolean(
          row.embedding || (row.embeddingBlob && row.embeddingBlob.byteLength >= 4)
        );
        return hasContent && hasVec;
      })
      .map((row) => ({
        row,
        sim: cosineSimilarity(qVec, row.embedding ?? row.embeddingBlob),
      }))
      .sort((a, b) => {
        if (b.sim !== a.sim) return b.sim - a.sim;
        return compareIds(a.row.id, b.row.id);
      })
      .map((entry) => entry.row);
  }

  const qGrams = toBigrams(query);
  let topCoverage = 0;
  if (ftsList.length > 0 && qGrams.size > 0) {
    const topRow = ftsList[0];
    if (typeof topRow.lexicalHitTerms === "number") {
      topCoverage = Math.min(1, topRow.lexicalHitTerms / qGrams.size);
    } else {
      topCoverage = computeLexCoverage(qGrams, topRow.content ?? "");
    }
  }

  const { wLex, wDense } = adaptiveRrfWeights(topCoverage, alpha);

  /** @type {Map<number|string, { row: SearchCandidate, score: number }>} */
  const scoreMap = new Map();

  for (let i = 0; i < ftsList.length; i++) {
    const row = ftsList[i];
    const add = wLex / (rrfK + i + 1);
    const prev = scoreMap.get(row.id);
    if (prev) {
      prev.score += add;
    } else {
      scoreMap.set(row.id, { row, score: add });
    }
  }

  for (let i = 0; i < denseList.length; i++) {
    const row = denseList[i];
    const add = wDense / (rrfK + i + 1);
    const prev = scoreMap.get(row.id);
    if (prev) {
      prev.score += add;
    } else {
      scoreMap.set(row.id, { row, score: add });
    }
  }

  const fused = [...scoreMap.values()]
    .sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      return compareIds(a.row.id, b.row.id);
    })
    .slice(0, topK)
    .map(({ row, score }) => ({ ...row, score }));

  return {
    results: fused,
    weights: { topCoverage, wLex, wDense, rrfK, alpha },
    fallbackUsed: false,
    fallbackReason: null,
    mode: "hybrid_rrf",
  };
}
