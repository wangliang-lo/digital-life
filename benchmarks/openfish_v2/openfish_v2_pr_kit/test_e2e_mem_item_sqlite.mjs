import test from "node:test";
import assert from "node:assert/strict";

import {
  loadDatabaseSync,
  runOpenFishV2SqliteDemo,
} from "./e2e_mem_item_sqlite.mjs";

const DatabaseSync = await loadDatabaseSync();

test("OpenFish v2 SQLite FTS5 mem_item E2E (5 scenarios)", async (t) => {
  if (!DatabaseSync) {
    t.skip(`node:sqlite (DatabaseSync) is unavailable in Node ${process.version}`);
    return;
  }

  const demo = await runOpenFishV2SqliteDemo();
  assert.equal(demo.skipped, false);

  // Scenario 1: initial bilingual memories seeded cleanly
  assert.equal(demo.seedIds.length, 4);

  // Scenario 2: paraphrase duplicate triggers merge_duplicate with no redundant row
  assert.equal(demo.paraphrase.decision.action, "merge_duplicate");
  assert.equal(demo.paraphrase.decision.targetId, demo.icedAmericanoId);
  assert.equal(demo.paraphrase.insertedId, null);
  assert.equal(demo.paraphrase.activeCountAfter, 4);

  // Scenario 3: polarity reversal triggers conflict_supersede inside transaction
  assert.equal(demo.conflict.decision.action, "conflict_supersede");
  assert.equal(demo.conflict.supersededId, demo.icedAmericanoId);
  assert.equal(demo.conflict.oldRow.status, "superseded");
  assert.equal(demo.conflict.oldRow.supersededBy, demo.conflict.insertedId);
  assert.equal(demo.conflict.newRow.status, "active");
  assert.equal(demo.conflict.newRow.supersededBy, null);
  assert.ok(demo.conflict.newRow.content.includes("热大麦茶"));

  // Total rows: 4 seed + 1 new conflict row = 5 (no paraphrase duplicate row)
  assert.equal(demo.allRows.length, 5);

  // Scenario 4: low lexical overlap query promotes hot barley tea to Rank 1
  //             and excludes superseded iced americano row
  assert.equal(demo.lowOverlapSearch.mode, "hybrid_rrf");
  assert.equal(demo.lowOverlapSearch.fallbackUsed, false);
  assert.equal(demo.lowOverlapSearch.results[0].id, demo.conflict.insertedId);
  assert.ok(demo.lowOverlapSearch.results[0].content.includes("热大麦茶"));
  assert.equal(
    demo.lowOverlapSearch.results.some((r) => r.id === demo.icedAmericanoId),
    false,
    "superseded row must be excluded from hybrid search results"
  );

  // Scenario 5a: no embedProvider -> zero-overhead FTS5-only pass-through
  assert.equal(demo.ftsOnlySearch.mode, "fts_only");
  assert.equal(demo.ftsOnlySearch.fallbackUsed, false);
  assert.equal(demo.ftsOnlySearch.results[0].id, demo.pythonBackendId);

  // Scenario 5b: throwing embedProvider -> graceful fallback to FTS5
  assert.equal(demo.fallbackSearch.mode, "fts_only");
  assert.equal(demo.fallbackSearch.fallbackUsed, true);
  assert.equal(demo.fallbackSearch.fallbackReason, "embed_error");
  assert.equal(demo.fallbackSearch.results[0].id, demo.pythonBackendId);
});
