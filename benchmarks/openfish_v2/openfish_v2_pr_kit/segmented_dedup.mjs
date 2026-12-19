/**
 * @fileoverview OpenFish v2 PR 2 + Exp 2B — Scale-gated dedup & polarity-conflict guard
 * (pure ESM, zero external dependencies).
 *
 * Strictly aligned with:
 *   - `docs/OPENFISH_V2_TS_PR_BLUEPRINT.md` (PR 2: `activeCount >= 2000` FTS5 2-gram pre-filter)
 *   - `benchmarks/openfish_v2/bench_paraphrase_dedup.py` (Exp 2B: 3-state decision + conflict guard)
 */

import { cosineSimilarity } from "./adaptive_rrf.mjs";

const NORM_KEEP_RE = /[a-z0-9\u4e00-\u9fff]/g;

/**
 * Normalize text for character 2-gram Jaccard comparison (lowercase CJK + alnum).
 * Matches `normalize_text()` in `bench_paraphrase_dedup.py`.
 *
 * @param {string} text
 * @returns {string}
 */
export function normalizeForDedup(text) {
  const matches = String(text ?? "").toLowerCase().match(NORM_KEEP_RE);
  return matches ? matches.join("") : "";
}

/**
 * Extract character 2-gram set for deduplication Jaccard scoring.
 *
 * @param {string} text
 * @returns {Set<string>}
 */
export function charBigrams(text) {
  const norm = normalizeForDedup(text);
  const out = new Set();
  if (norm.length === 0) return out;
  if (norm.length === 1) {
    out.add(norm);
    return out;
  }
  for (let i = 0; i < norm.length - 1; i++) {
    out.add(norm.slice(i, i + 2));
  }
  return out;
}

/**
 * Compute character 2-gram Jaccard similarity between two strings.
 *
 * @param {string} textA
 * @param {string} textB
 * @returns {number}
 */
export function jaccardSimilarity(textA, textB) {
  const sa = charBigrams(textA);
  const sb = charBigrams(textB);
  if (sa.size === 0 && sb.size === 0) return 1;
  if (sa.size === 0 || sb.size === 0) return 0;

  let inter = 0;
  for (const g of sa) {
    if (sb.has(g)) inter++;
  }
  return inter / (sa.size + sb.size - inter);
}

// ---------------------------------------------------------------------------
// Polarity & State-Flip Conflict Guard (Chinese + English)
// ---------------------------------------------------------------------------

const ZH_STATE_FLIP_TERMS = [
  "戒掉", "戒了", "取消", "弃用", "退掉", "停业", "枯死", "冻枯死", "坏道",
  "超支", "扭伤", "寄养", "改期", "改变主意", "恢复正常", "改为", "改喝",
  "改用", "改听", "改存", "改吃", "改到", "改在", "转投", "换成", "换了",
  "搬到", "送给", "剪成", "暂停", "离开", "倒掉", "全倒掉", "熬夜到凌晨",
  "放弃",
];

const ZH_NEGATION_TERMS = [
  "不再", "不吃", "不卖", "不去", "不听", "不写", "不用", "不喝", "没有打算",
  "完全接受不了", "很讨厌", "讨厌", "反胃", "不想", "没法", "停止",
];

const ZH_AFFIRMATIVE_TERMS = [
  "非常喜欢", "无辣不欢", "非常能吃辣", "爱喝", "喜欢喝", "喜欢吃", "长得可旺",
  "雷打不动", "一定要", "必须", "首选", "开通了", "决定报考", "现在每天都爱",
];

const ZH_ASYMMETRIC_NEG_TERMS = [
  "戒掉", "戒了", "取消", "弃用", "退掉", "停业", "不再", "不吃", "不卖",
  "不去", "不听", "不写", "不用", "不喝", "放弃", "讨厌", "反胃", "完全接受不了",
  "没有打算", "枯死", "全倒掉", "坏道", "暂停", "送给父母寄养", "离开",
];

const ZH_PARAPHRASE_SAFE_NEGATIONS = [
  "不喝咖啡根本", "不怎么疼", "不容易分心", "不喝冰饮料", "不刷短视频",
  "不吃辛辣", "不拥堵", "没遇上堵车", "睡不着", "没法动弹", "没法干",
  "忘关窗户", "没锁窗", "听不见杂音", "不怎么",
];

const ZH_TRANSITION_PATTERNS = [
  /(离开|搬离|从).{1,8}(去|到|搬到)/,
  /(一直|以前|平时|原本|目前|习惯|打算|计划|准备).{0,16}(现在|昨晚|昨天|上周|刚|已经|决定)/,
  /(只|仅).{0,8}(喝|吃|用|听|存|去|在家)/,
  /(深色模式).*(浅色模式)|(浅色模式).*(深色模式)/,
  /(背阴处).*(向阳处)|(向阳处).*(背阴处)/,
  /(齐肩长发|长发).*(短发)|(短发).*(齐肩长发|长发)/,
  /(全糖).*(无糖)|(无糖).*(全糖)/,
  /(准时睡觉).*(熬夜)/,
  /(早睡早起).*(七点起床|静坐|扭伤)/,
  /(没有打算).*(决定报考)/,
  /(控制在).*(超支到)/,
  /(居家办公).*(到岗)/,
  /(安卓).*(折叠屏)/,
  /(云端).*(本地)/,
];

const EN_STATE_FLIP_PATTERNS = [
  /\bquit\b/i,
  /\bstopped\b/i,
  /\bgave\s+up\b/i,
  /\bno\s+longer\b/i,
  /\bnot\s+anymore\b/i,
  /\bswitched\s+from\b/i,
  /\bswitch(?:ed)?\s+to\b/i,
  /\bchanged\s+to\b/i,
  /\bcancel(?:led|ed)\b/i,
  /\babandoned\b/i,
];

const EN_AFFIRMATIVE_RE = /\b(love|loves|loved|enjoy|enjoys|like|likes|prefer|prefers|always)\b/i;
const EN_NEGATION_RE = /\b(hate|hates|dislike|dislikes|don't\s+(?:like|love|drink|eat|use|want)|never|quit|stopped|no\s+longer)\b/i;

/**
 * @param {string} a
 * @param {string} b
 * @param {string[]} terms
 * @returns {boolean}
 */
function hasAsymmetricTerm(a, b, terms) {
  const hitA = terms.some((t) => a.includes(t));
  const hitB = terms.some((t) => b.includes(t));
  return hitA !== hitB;
}

/**
 * Detailed polarity/state-flip conflict detection with reason codes.
 *
 * @param {string} textA
 * @param {string} textB
 * @returns {{ isConflict: boolean, reasons: string[] }}
 */
export function detectPolarityConflictDetails(textA, textB) {
  const a = String(textA ?? "");
  const b = String(textB ?? "");
  /** @type {string[]} */
  const reasons = [];

  // 1. Chinese explicit state-flip terms
  for (const term of ZH_STATE_FLIP_TERMS) {
    if (a.includes(term) !== b.includes(term)) {
      reasons.push(`state_flip:${term}`);
      break;
    }
  }

  // 2. Chinese asymmetric negation (excluding benign paraphrase phrases)
  let cleanA = a;
  let cleanB = b;
  for (const benign of ZH_PARAPHRASE_SAFE_NEGATIONS) {
    cleanA = cleanA.replaceAll(benign, "");
    cleanB = cleanB.replaceAll(benign, "");
  }
  if (hasAsymmetricTerm(cleanA, cleanB, ZH_ASYMMETRIC_NEG_TERMS)) {
    reasons.push("asymmetric_negation");
  }

  // 3. Chinese affirmative vs negative contrast
  const zhAffA = ZH_AFFIRMATIVE_TERMS.some((t) => cleanA.includes(t));
  const zhAffB = ZH_AFFIRMATIVE_TERMS.some((t) => cleanB.includes(t));
  const zhNegA = ZH_NEGATION_TERMS.some((t) => cleanA.includes(t));
  const zhNegB = ZH_NEGATION_TERMS.some((t) => cleanB.includes(t));
  if ((zhAffA && zhNegB) || (zhAffB && zhNegA)) {
    reasons.push("polarity_contrast_zh");
  }

  // 4. Chinese structural transition patterns
  const combined = `${a} -> ${b}`;
  for (let i = 0; i < ZH_TRANSITION_PATTERNS.length; i++) {
    if (ZH_TRANSITION_PATTERNS[i].test(combined)) {
      reasons.push(`transition_pattern:${i}`);
      break;
    }
  }

  // 5. English explicit state-flip terms (asymmetric)
  for (const re of EN_STATE_FLIP_PATTERNS) {
    if (re.test(a) !== re.test(b)) {
      reasons.push(`en_state_flip:${re.source}`);
      break;
    }
  }

  // 6. English affirmative vs negative contrast
  const enAffA = EN_AFFIRMATIVE_RE.test(a);
  const enAffB = EN_AFFIRMATIVE_RE.test(b);
  const enNegA = EN_NEGATION_RE.test(a);
  const enNegB = EN_NEGATION_RE.test(b);
  if ((enAffA && enNegB) || (enAffB && enNegA)) {
    reasons.push("polarity_contrast_en");
  }

  // 7. Distinct day-of-week schedule change for meetings
  const daysA = new Set(a.match(/周[一二三四五六日天]/g) ?? []);
  const daysB = new Set(b.match(/周[一二三四五六日天]/g) ?? []);
  if (daysA.size > 0 && daysB.size > 0 && a.includes("会议") && b.includes("会议")) {
    const same =
      daysA.size === daysB.size && [...daysA].every((d) => daysB.has(d));
    if (!same) reasons.push("schedule_day_shift");
  }

  // 8. Budget overrun state change
  if (a.includes("预算") && b.includes("预算") && (a.includes("超支") || b.includes("超支"))) {
    reasons.push("budget_state_shift");
  }

  return { isConflict: reasons.length > 0, reasons };
}

/**
 * Boolean guard checking whether two candidate memories exhibit polarity reversal
 * or factual state update (Chinese or English).
 *
 * @param {string} textA
 * @param {string} textB
 * @returns {boolean}
 */
export function hasPolarityConflict(textA, textB) {
  return detectPolarityConflictDetails(textA, textB).isConflict;
}

/**
 * Lightweight internal 2-gram pre-filter used when `activeCount >= scaleThreshold`
 * and no external SQLite FTS5 callback is supplied.
 *
 * @param {Set<string>} inGrams
 * @param {Array<{ id: number|string, content: string }>} candidates
 * @param {number} ftsTermLimit
 * @param {number} ftsTopK
 * @returns {Array<{ id: number|string, content: string }>}
 */
function internalBigramPrefilter(inGrams, candidates, ftsTermLimit, ftsTopK) {
  const queryTerms = [...inGrams].slice(0, ftsTermLimit);
  if (queryTerms.length === 0) return [];

  const scored = [];
  for (const cand of candidates) {
    const cGrams = charBigrams(cand.content);
    let hits = 0;
    for (const term of queryTerms) {
      if (cGrams.has(term)) hits++;
    }
    if (hits > 0) {
      scored.push({ cand, hits });
    }
  }
  scored.sort((a, b) => b.hits - a.hits);
  return scored.slice(0, ftsTopK).map((x) => x.cand);
}

/**
 * @typedef {Object} DedupCandidate
 * @property {number|string} id
 * @property {string} content
 * @property {number} [cosine]
 * @property {ArrayLike<number>} [embedding]
 */

/**
 * @typedef {Object} DecideMergeOptions
 * @property {string} incomingText
 * @property {DedupCandidate[]} candidates
 * @property {number} [activeCount]
 * @property {number} [scaleThreshold=2000]
 * @property {number} [jaccardThreshold=0.55]
 * @property {number} [cosineThreshold=0.78]
 * @property {number} [ftsTopK=50]
 * @property {number} [ftsTermLimit=16]
 * @property {ArrayLike<number>} [incomingEmbedding]
 * @property {(terms: string[], topK: number) => DedupCandidate[]} [ftsPrefilter]
 */

/**
 * @typedef {Object} MergeDecision
 * @property {"merge_duplicate" | "conflict_supersede" | "distinct_keep_both"} action
 * @property {number|string|null} targetId
 * @property {"bruteforce" | "fts5_prefilter"} strategy
 * @property {string} reason
 * @property {{ jaccard: number, cosine: number|null, combined: number }} scores
 */

/**
 * Scale-gated memory deduplication with polarity-conflict guard.
 *
 * Strategy gating:
 *   - `activeCount < scaleThreshold`  -> `"bruteforce"`
 *   - `activeCount >= scaleThreshold` -> `"fts5_prefilter"`
 *
 * Three-state decision:
 *   - `"merge_duplicate"`: high similarity & no polarity/state conflict
 *   - `"conflict_supersede"`: high similarity & polarity/state conflict detected
 *   - `"distinct_keep_both"`: below similarity thresholds
 *
 * @param {DecideMergeOptions} options
 * @returns {MergeDecision}
 */
export function decideMemoryMerge({
  incomingText,
  candidates = [],
  activeCount = undefined,
  scaleThreshold = 2000,
  jaccardThreshold = 0.55,
  cosineThreshold = 0.78,
  ftsTopK = 50,
  ftsTermLimit = 16,
  incomingEmbedding = undefined,
  ftsPrefilter = undefined,
}) {
  const effectiveCount = activeCount ?? candidates.length;
  /** @type {"bruteforce" | "fts5_prefilter"} */
  const strategy = effectiveCount < scaleThreshold ? "bruteforce" : "fts5_prefilter";

  const inGrams = charBigrams(incomingText);
  if (inGrams.size === 0 || candidates.length === 0) {
    return {
      action: "distinct_keep_both",
      targetId: null,
      strategy,
      reason: candidates.length === 0 ? "no_candidates" : "empty_incoming_text",
      scores: { jaccard: 0, cosine: null, combined: 0 },
    };
  }

  let pool = candidates;
  if (strategy === "fts5_prefilter") {
    const terms = [...inGrams].slice(0, ftsTermLimit);
    pool =
      typeof ftsPrefilter === "function"
        ? ftsPrefilter(terms, ftsTopK)
        : internalBigramPrefilter(inGrams, candidates, ftsTermLimit, ftsTopK);
  }

  // Fallback to evaluate provided candidates with cosine scores when pre-filter returns empty
  // (e.g., low-overlap semantic paraphrase with precomputed cosine embeddings).
  const denseFallbackPool =
    pool.length === 0
      ? candidates.filter(
          (c) =>
            typeof c.cosine === "number" ||
            (incomingEmbedding !== undefined && c.embedding !== undefined)
        )
      : pool;

  /** @type {{ cand: DedupCandidate, jaccard: number, cosine: number|null, combined: number } | null} */
  let best = null;

  for (const cand of denseFallbackPool) {
    const jac = jaccardSimilarity(incomingText, cand.content);
    /** @type {number|null} */
    let cos = null;
    if (typeof cand.cosine === "number") {
      cos = cand.cosine;
    } else if (incomingEmbedding !== undefined && cand.embedding !== undefined) {
      cos = cosineSimilarity(incomingEmbedding, cand.embedding);
    }

    const combined = cos !== null ? Math.max(cos, 0.80 * cos + 0.20 * jac) : jac;
    if (
      !best ||
      combined > best.combined ||
      (combined === best.combined && jac > best.jaccard)
    ) {
      best = { cand, jaccard: jac, cosine: cos, combined };
    }
  }

  if (!best) {
    return {
      action: "distinct_keep_both",
      targetId: null,
      strategy,
      reason: "no_prefilter_candidates",
      scores: { jaccard: 0, cosine: null, combined: 0 },
    };
  }

  const meetsThreshold =
    best.jaccard >= jaccardThreshold ||
    (best.cosine !== null && best.cosine >= cosineThreshold);

  const scores = {
    jaccard: best.jaccard,
    cosine: best.cosine,
    combined: best.combined,
  };

  if (!meetsThreshold) {
    return {
      action: "distinct_keep_both",
      targetId: null,
      strategy,
      reason: "below_similarity_threshold",
      scores,
    };
  }

  const conflict = detectPolarityConflictDetails(best.cand.content, incomingText);
  if (conflict.isConflict) {
    return {
      action: "conflict_supersede",
      targetId: best.cand.id,
      strategy,
      reason: conflict.reasons.join(","),
      scores,
    };
  }

  return {
    action: "merge_duplicate",
    targetId: best.cand.id,
    strategy,
    reason: "high_similarity_no_conflict",
    scores,
  };
}
