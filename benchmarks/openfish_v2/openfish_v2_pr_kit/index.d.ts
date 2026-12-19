export interface SearchCandidate {
  id: number | string;
  content?: string;
  score?: number;
  lexicalHitTerms?: number;
  embedding?: ArrayLike<number>;
  embeddingBlob?: Uint8Array | null;
}

export interface EmbeddingProvider {
  embed(text: string): Promise<Float32Array | number[]>;
}

export interface AdaptiveWeights {
  topCoverage: number;
  wLex: number;
  wDense: number;
}

export interface HybridSearchOptions {
  query: string;
  ftsCandidates: SearchCandidate[];
  denseCandidates?: SearchCandidate[];
  embedProvider?: EmbeddingProvider;
  corpus?: SearchCandidate[];
  alpha?: number;
  rrfK?: number;
  topK?: number;
  embedTimeoutMs?: number;
}

export interface HybridSearchResult {
  results: Array<SearchCandidate & { score: number }>;
  weights: AdaptiveWeights & { rrfK: number; alpha: number };
  fallbackUsed: boolean;
  fallbackReason: string | null;
  mode: "fts_only" | "hybrid_rrf";
}

export declare function toBigrams(text: string): Set<string>;
export declare function computeLexCoverage(
  queryTokens: Iterable<string>,
  docText: string
): number;
export declare function adaptiveRrfWeights(
  topCoverage: number,
  alpha?: number
): AdaptiveWeights;
export declare function cosineSimilarity(
  a: ArrayLike<number>,
  b: ArrayLike<number> | Uint8Array
): number;
export declare function hybridSearchRrf(
  options: HybridSearchOptions
): Promise<HybridSearchResult>;

export interface DedupCandidate {
  id: number | string;
  content: string;
  cosine?: number;
  embedding?: ArrayLike<number>;
}

export interface DecideMergeOptions {
  incomingText: string;
  candidates: DedupCandidate[];
  activeCount?: number;
  scaleThreshold?: number;
  jaccardThreshold?: number;
  cosineThreshold?: number;
  ftsTopK?: number;
  ftsTermLimit?: number;
  incomingEmbedding?: ArrayLike<number>;
  ftsPrefilter?: (terms: string[], topK: number) => DedupCandidate[];
}

export type MergeAction =
  | "merge_duplicate"
  | "conflict_supersede"
  | "distinct_keep_both";

export type DedupStrategy = "bruteforce" | "fts5_prefilter";

export interface MergeScores {
  jaccard: number;
  cosine: number | null;
  combined: number;
}

export interface MergeDecision {
  action: MergeAction;
  targetId: number | string | null;
  strategy: DedupStrategy;
  reason: string;
  scores: MergeScores;
}

export interface PolarityConflictDetails {
  isConflict: boolean;
  reasons: string[];
}

export declare function normalizeForDedup(text: string): string;
export declare function charBigrams(text: string): Set<string>;
export declare function jaccardSimilarity(textA: string, textB: string): number;
export declare function detectPolarityConflictDetails(
  textA: string,
  textB: string
): PolarityConflictDetails;
export declare function hasPolarityConflict(textA: string, textB: string): boolean;
export declare function decideMemoryMerge(
  options: DecideMergeOptions
): MergeDecision;
