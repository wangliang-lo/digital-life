import test from "node:test";
import assert from "node:assert/strict";

import {
  toBigrams,
  computeLexCoverage,
  adaptiveRrfWeights,
  hybridSearchRrf,
} from "./adaptive_rrf.mjs";
import {
  hasPolarityConflict,
  decideMemoryMerge,
} from "./segmented_dedup.mjs";

const EPS = 1e-12;

// 1. No embedProvider -> 100% preserves original FTS5 ordering
test("1. preserves exact FTS5 order when no embedProvider is supplied", async () => {
  const ftsCandidates = [
    { id: 10, content: "周末去图书馆复习数学分析", score: 1.0 },
    { id: 2, content: "周五晚上吃火锅", score: 0.8 },
    { id: 7, content: "周日跑步五公里", score: 0.6 },
  ];

  const res = await hybridSearchRrf({
    query: "图书馆",
    ftsCandidates,
    topK: 3,
  });

  assert.equal(res.mode, "fts_only");
  assert.equal(res.fallbackUsed, false);
  assert.equal(res.fallbackReason, null);
  assert.deepEqual(
    res.results.map((r) => r.id),
    [10, 2, 7]
  );
});

// 2. embedProvider throws or times out -> graceful fallback to FTS5
test("2a. gracefully falls back to FTS5 when embedProvider throws", async () => {
  const ftsCandidates = [
    { id: 1, content: "第一条记忆" },
    { id: 2, content: "第二条记忆" },
  ];
  const badProvider = {
    async embed() {
      throw new Error("network unavailable");
    },
  };

  const res = await hybridSearchRrf({
    query: "第一",
    ftsCandidates,
    embedProvider: badProvider,
    topK: 2,
  });

  assert.equal(res.mode, "fts_only");
  assert.equal(res.fallbackUsed, true);
  assert.equal(res.fallbackReason, "embed_error");
  assert.deepEqual(
    res.results.map((r) => r.id),
    [1, 2]
  );
});

test("2b. gracefully falls back to FTS5 when embedProvider times out", async () => {
  const ftsCandidates = [
    { id: 5, content: "alpha memory" },
    { id: 9, content: "beta memory" },
  ];
  const slowProvider = {
    async embed() {
      await new Promise((resolve) => setTimeout(resolve, 250));
      return new Float32Array([1, 0]);
    },
  };

  const res = await hybridSearchRrf({
    query: "alpha",
    ftsCandidates,
    embedProvider: slowProvider,
    embedTimeoutMs: 30,
    topK: 2,
  });

  assert.equal(res.mode, "fts_only");
  assert.equal(res.fallbackUsed, true);
  assert.equal(res.fallbackReason, "embed_timeout");
  assert.deepEqual(
    res.results.map((r) => r.id),
    [5, 9]
  );
});

// 3. Low lexical overlap query -> Adaptive RRF raises wDense and pulls synonym to Rank 1
test("3. low lexical overlap raises wDense and promotes semantic vector hit to Rank 1", async () => {
  const ftsCandidates = [
    { id: 101, content: "噪音词法命中完全无关内容", lexicalHitTerms: 0 },
    { id: 102, content: "另一条无关记录", lexicalHitTerms: 0 },
  ];
  const denseCandidates = [
    { id: 202, content: "每天早上必来一杯浓缩黑咖提神" },
    { id: 203, content: "午后偶尔泡点绿茶" },
  ];

  const res = await hybridSearchRrf({
    query: "早晨想喝咖啡醒脑",
    ftsCandidates,
    denseCandidates,
    alpha: 0.20,
    rrfK: 60,
    topK: 2,
  });

  assert.equal(res.mode, "hybrid_rrf");
  assert.equal(res.fallbackUsed, false);
  assert.ok(Math.abs(res.weights.topCoverage - 0) < EPS);
  assert.ok(Math.abs(res.weights.wLex - 0.20) < EPS);
  assert.ok(Math.abs(res.weights.wDense - 0.80) < EPS);
  assert.equal(res.results[0].id, 202);
});

// 4. High lexical overlap exact query -> Adaptive RRF keeps exact match at Rank 1
test("4. high lexical overlap keeps exact FTS5 match at Rank 1", async () => {
  const query = "OpenVLA LIBERO Spatial 实验记录";
  const qSize = toBigrams(query).size;
  const ftsCandidates = [
    { id: 301, content: "OpenVLA LIBERO Spatial 实验记录 汇总报告", lexicalHitTerms: qSize },
    { id: 304, content: "其它实验清单", lexicalHitTerms: 1 },
  ];
  const denseCandidates = [
    { id: 302, content: "普通视觉模型笔记" },
    { id: 303, content: "无关候选" },
  ];

  const res = await hybridSearchRrf({
    query,
    ftsCandidates,
    denseCandidates,
    alpha: 0.20,
    rrfK: 60,
    topK: 2,
  });

  assert.equal(res.mode, "hybrid_rrf");
  assert.ok(Math.abs(res.weights.topCoverage - 1) < EPS);
  assert.ok(Math.abs(res.weights.wLex - 0.65) < EPS);
  assert.ok(Math.abs(res.weights.wDense - 0.35) < EPS);
  assert.equal(res.results[0].id, 301);
});

// 5. alpha in {0.10, 0.20} weight formula exact numeric verification + clamp 0.95
test("5. adaptiveRrfWeights matches exact formula for alpha=0.10, 0.20 and clamps at 0.95", () => {
  const cases = [
    { cov: 0.0, alpha: 0.10, expectedLex: 0.10, expectedDense: 0.90 },
    { cov: 0.5, alpha: 0.10, expectedLex: 0.325, expectedDense: 0.675 },
    { cov: 1.0, alpha: 0.10, expectedLex: 0.55, expectedDense: 0.45 },
    { cov: 0.0, alpha: 0.20, expectedLex: 0.20, expectedDense: 0.80 },
    { cov: 0.4, alpha: 0.20, expectedLex: 0.38, expectedDense: 0.62 },
    { cov: 1.0, alpha: 0.20, expectedLex: 0.65, expectedDense: 0.35 },
    { cov: 1.0, alpha: 0.80, expectedLex: 0.95, expectedDense: 0.05 }, // clamped
  ];

  for (const c of cases) {
    const out = adaptiveRrfWeights(c.cov, c.alpha);
    assert.ok(Math.abs(out.wLex - c.expectedLex) < EPS, `wLex mismatch for ${JSON.stringify(c)}`);
    assert.ok(Math.abs(out.wDense - c.expectedDense) < EPS, `wDense mismatch for ${JSON.stringify(c)}`);
  }
});

// 6. activeCount < 2000 vs >= 2000 segmented gating strategy switch
test("6. switches strategy between bruteforce and fts5_prefilter at scaleThreshold=2000", () => {
  const candidates = [{ id: 1, content: "用户每天早上喜欢喝热豆浆配油条" }];

  const small = decideMemoryMerge({
    incomingText: "用户每天早上喜欢喝热豆浆配油条",
    candidates,
    activeCount: 1999,
    scaleThreshold: 2000,
  });
  assert.equal(small.strategy, "bruteforce");

  let prefilterCalled = false;
  const large = decideMemoryMerge({
    incomingText: "用户每天早上喜欢喝热豆浆配油条",
    candidates,
    activeCount: 2000,
    scaleThreshold: 2000,
    ftsPrefilter(terms, topK) {
      prefilterCalled = true;
      assert.ok(terms.length > 0 && terms.length <= 16);
      assert.equal(topK, 50);
      return candidates;
    },
  });
  assert.equal(large.strategy, "fts5_prefilter");
  assert.equal(prefilterCalled, true);
});

// 7. Paraphrase dedup -> merge_duplicate
test("7. merges high-similarity paraphrase without conflict", () => {
  const decision = decideMemoryMerge({
    incomingText: "周五下午两点要去图书馆复习线性代数",
    candidates: [
      {
        id: 42,
        content: "这周五午后两点打算去图书馆学线性代数",
        cosine: 0.89,
      },
    ],
  });

  assert.equal(decision.action, "merge_duplicate");
  assert.equal(decision.targetId, 42);
});

// 8. Polarity reversal (Chinese & English) -> conflict_supersede, never merge_duplicate
test("8. detects polarity reversal in Chinese and English and refuses to merge", () => {
  assert.equal(
    hasPolarityConflict("用户平时非常喜欢喝冰美式", "用户最近把冰美式戒了，改喝热大麦茶"),
    true
  );
  assert.equal(
    hasPolarityConflict("User loves coffee every morning", "User quit coffee last week"),
    true
  );
  assert.equal(
    hasPolarityConflict("明天去图书馆复习", "明儿去图书馆看书学习"),
    false
  );

  const zhDecision = decideMemoryMerge({
    incomingText: "已经戒了冰美式，改喝热大麦茶",
    candidates: [
      { id: 10, content: "喜欢喝冰美式", cosine: 0.86 },
    ],
  });
  assert.equal(zhDecision.action, "conflict_supersede");
  assert.equal(zhDecision.targetId, 10);

  const enDecision = decideMemoryMerge({
    incomingText: "User quit coffee last month",
    candidates: [
      { id: 11, content: "User loves coffee every morning", cosine: 0.84 },
    ],
  });
  assert.equal(enDecision.action, "conflict_supersede");
  assert.equal(enDecision.targetId, 11);
});

// 9. Same topic, distinct fact -> distinct_keep_both
test("9. keeps both when topic is similar but facts are distinct and below threshold", () => {
  const decision = decideMemoryMerge({
    incomingText: "周三晚上在西区操场练习八百米配速",
    candidates: [
      { id: 88, content: "周末清晨去滨江公园骑行二十公里", cosine: 0.42 },
    ],
  });

  assert.equal(decision.action, "distinct_keep_both");
  assert.equal(decision.targetId, null);
});

// 10. Chinese & English toBigrams boundary verification
test("10. toBigrams handles CJK 2-grams, ASCII words, punctuation, and edge cases", () => {
  assert.deepEqual([...toBigrams("")], []);
  assert.deepEqual([...toBigrams("单")], []);
  assert.deepEqual([...toBigrams("a!")], []);
  assert.deepEqual(
    [...toBigrams("中文测试, OpenVLA-7B v2!")].sort(),
    ["7b", "文测", "中文", "openvla", "v2", "测试"].sort()
  );

  const cov = computeLexCoverage(toBigrams("中文测试"), "这是中文句子");
  assert.ok(Math.abs(cov - 1 / 3) < 1e-12);
});
