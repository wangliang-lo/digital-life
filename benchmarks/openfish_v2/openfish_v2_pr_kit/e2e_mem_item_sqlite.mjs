/**
 * @fileoverview OpenFish v2 — Native Node.js `node:sqlite` FTS5 `mem_item` E2E Demo
 *
 * Pure native ESM, zero external dependencies (`npm install` NOT required).
 * Uses Node's built-in `node:sqlite` (`DatabaseSync` + FTS5) when available,
 * and degrades gracefully on older Node runtimes without crashing.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

/**
 * Dynamically load `DatabaseSync` from `node:sqlite` if supported by this Node runtime.
 *
 * @returns {Promise<typeof import("node:sqlite").DatabaseSync | null>}
 */
export async function loadDatabaseSync() {
  try {
    const mod = await import("node:sqlite");
    return typeof mod.DatabaseSync === "function" ? mod.DatabaseSync : null;
  } catch {
    return null;
  }
}

/**
 * Dynamically resolve and load `adaptive_rrf.mjs` and `segmented_dedup.mjs`
 * from the OpenFish v2 PR kit without hardcoding a single environment layout.
 */
export async function loadPrKit() {
  const candidates = [
    HERE,
    path.join(HERE, "openfish_v2_pr_kit"),
    path.resolve(HERE, "..", "openfish_v2_pr_kit"),
  ];

  for (const dir of candidates) {
    const rrfPath = path.join(dir, "adaptive_rrf.mjs");
    const dedupPath = path.join(dir, "segmented_dedup.mjs");
    if (fs.existsSync(rrfPath) && fs.existsSync(dedupPath)) {
      const rrfMod = await import(pathToFileURL(rrfPath).href);
      const dedupMod = await import(pathToFileURL(dedupPath).href);
      return {
        dir,
        toBigrams: rrfMod.toBigrams,
        hybridSearchRrf: rrfMod.hybridSearchRrf,
        cosineSimilarity: rrfMod.cosineSimilarity,
        decideMemoryMerge: dedupMod.decideMemoryMerge,
        hasPolarityConflict: dedupMod.hasPolarityConflict,
      };
    }
  }

  throw new Error(
    "Could not locate openfish_v2_pr_kit (adaptive_rrf.mjs & segmented_dedup.mjs)."
  );
}

// ---------------------------------------------------------------------------
// Deterministic semantic vector helper (stores real Float32 BLOBs in SQLite)
// ---------------------------------------------------------------------------

/**
 * Produce a normalized 8-dim Float32Array encoding coarse topic semantics
 * for reproducible offline E2E verification (zero network calls).
 *
 * Dimensions:
 *   0: morning coffee / iced americano
 *   1: hot barley tea / warm drink replacement
 *   2: Python backend engineering
 *   3: evening running / exercise
 *   4: editor dark mode preference
 *   5..7: minor deterministic noise
 *
 * @param {string} text
 * @returns {Float32Array}
 */
export function deterministicEmbed(text) {
  const s = String(text ?? "");
  const vec = new Float32Array(8);

  if (/冰美式|凉咖啡|冷咖啡|咖啡|提神|脑子转不动/.test(s)) {
    vec[0] += 1.0;
  }
  if (/热大麦茶|大麦茶|喝什么热的|热的|热茶|胃反酸/.test(s)) {
    vec[1] += 1.15;
    vec[0] += 0.55;
  }
  if (/python|后端|backend/i.test(s)) {
    vec[2] += 1.0;
  }
  if (/夜跑|操场|跑步/.test(s)) {
    vec[3] += 1.0;
  }
  if (/dark\s*mode|深色模式/i.test(s)) {
    vec[4] += 1.0;
  }

  // Deterministic low-magnitude jitter so all vectors remain well-defined
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  vec[5] = ((h & 0xff) / 255) * 0.05 + 0.01;
  vec[6] = (((h >>> 8) & 0xff) / 255) * 0.05 + 0.01;
  vec[7] = (((h >>> 16) & 0xff) / 255) * 0.05 + 0.01;

  let normSq = 0;
  for (let i = 0; i < vec.length; i++) normSq += vec[i] * vec[i];
  const norm = Math.sqrt(normSq) || 1;
  for (let i = 0; i < vec.length; i++) vec[i] /= norm;
  return vec;
}

/**
 * Convert a Float32Array to a Uint8Array suitable for SQLite BLOB storage.
 *
 * @param {Float32Array} vec
 * @returns {Uint8Array}
 */
export function vecToBlob(vec) {
  return new Uint8Array(vec.buffer, vec.byteOffset, vec.byteLength).slice();
}

// ---------------------------------------------------------------------------
// OpenFish `mem_item` + `mem_item_fts` SQLite Store
// ---------------------------------------------------------------------------

export function initMemItemSchema(db) {
  db.exec(`
    CREATE TABLE IF NOT EXISTS mem_item (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      content TEXT NOT NULL,
      kind TEXT NOT NULL DEFAULT 'fact',
      status TEXT NOT NULL DEFAULT 'active',
      created_at TEXT NOT NULL DEFAULT '',
      superseded_by INTEGER,
      embedding_blob BLOB
    );

    CREATE VIRTUAL TABLE IF NOT EXISTS mem_item_fts USING fts5(
      content,
      tokenize='unicode61'
    );
  `);
}

function buildFtsMatchExpr(tokens, maxTerms = 16) {
  const arr = [...tokens].slice(0, maxTerms);
  if (arr.length === 0) return "";
  return arr.map((tok) => `"${String(tok).replaceAll('"', '""')}"`).join(" OR ");
}

function ftsText(toBigrams, text) {
  return [...toBigrams(text)].join(" ");
}

function insertMemItemRow(db, kit, content, kind = "fact") {
  const emb = deterministicEmbed(content);
  const blob = vecToBlob(emb);
  const now = new Date().toISOString();

  const res = db
    .prepare(
      "INSERT INTO mem_item (content, kind, status, created_at, embedding_blob) VALUES (?, ?, 'active', ?, ?)"
    )
    .run(content, kind, now, blob);

  const id = Number(res.lastInsertRowid);
  db.prepare("INSERT INTO mem_item_fts (rowid, content) VALUES (?, ?)").run(
    id,
    ftsText(kit.toBigrams, content)
  );
  return id;
}

function queryActiveFts(db, kit, query, topK = 50) {
  const qGrams = kit.toBigrams(query);
  const matchExpr = buildFtsMatchExpr(qGrams, 16);
  if (!matchExpr) return [];

  const rows = db
    .prepare(
      `SELECT m.id, m.content, m.status, m.superseded_by, m.embedding_blob,
              bm25(mem_item_fts) AS bm25_score
       FROM mem_item_fts f
       JOIN mem_item m ON m.id = f.rowid
       WHERE m.status = 'active' AND mem_item_fts MATCH ?
       ORDER BY bm25(mem_item_fts)
       LIMIT ?`
    )
    .all(matchExpr, topK);

  return rows.map((r) => {
    const docGrams = kit.toBigrams(r.content);
    let hitTerms = 0;
    for (const g of qGrams) {
      if (docGrams.has(g)) hitTerms++;
    }
    return {
      id: Number(r.id),
      content: r.content,
      status: r.status,
      supersededBy: r.superseded_by,
      embeddingBlob: r.embedding_blob ? new Uint8Array(r.embedding_blob) : null,
      lexicalHitTerms: hitTerms,
      bm25: Number(r.bm25_score),
    };
  });
}

function listActiveCorpus(db) {
  const rows = db
    .prepare(
      "SELECT id, content, status, superseded_by, embedding_blob FROM mem_item WHERE status = 'active' ORDER BY id"
    )
    .all();

  return rows.map((r) => ({
    id: Number(r.id),
    content: r.content,
    status: r.status,
    supersededBy: r.superseded_by,
    embeddingBlob: r.embedding_blob ? new Uint8Array(r.embedding_blob) : null,
  }));
}

function writeMemoryWithDedupAndGuard(db, kit, incomingText, options = {}) {
  const activeRow = db
    .prepare("SELECT COUNT(*) AS cnt FROM mem_item WHERE status = 'active'")
    .get();
  const activeCount = Number(activeRow.cnt);
  const incomingEmbedding = deterministicEmbed(incomingText);

  // Pull candidate pool via SQLite FTS5 2-gram index (or active table when empty)
  const ftsCands = queryActiveFts(db, kit, incomingText, 50);
  const candidates = ftsCands.map((c) => ({
    id: c.id,
    content: c.content,
    cosine: c.embeddingBlob
      ? kit.cosineSimilarity(incomingEmbedding, c.embeddingBlob)
      : undefined,
  }));

  const decision = kit.decideMemoryMerge({
    incomingText,
    candidates,
    activeCount,
    scaleThreshold: options.scaleThreshold ?? 2000,
    jaccardThreshold: options.jaccardThreshold ?? 0.55,
    cosineThreshold: options.cosineThreshold ?? 0.78,
    ftsPrefilter: () => candidates,
  });

  if (decision.action === "merge_duplicate") {
    return { decision, insertedId: null, supersededId: null };
  }

  if (decision.action === "conflict_supersede" && decision.targetId !== null) {
    db.exec("BEGIN");
    try {
      const newId = insertMemItemRow(db, kit, incomingText, "fact");
      db.prepare(
        "UPDATE mem_item SET status = 'superseded', superseded_by = ? WHERE id = ?"
      ).run(newId, decision.targetId);
      db.exec("COMMIT");
      return { decision, insertedId: newId, supersededId: decision.targetId };
    } catch (err) {
      db.exec("ROLLBACK");
      throw err;
    }
  }

  const newId = insertMemItemRow(db, kit, incomingText, "fact");
  return { decision, insertedId: newId, supersededId: null };
}

// ---------------------------------------------------------------------------
// Complete 5-scenario End-to-End Demo
// ---------------------------------------------------------------------------

/**
 * Run the full 5-scenario OpenFish v2 SQLite FTS5 end-to-end integration demo.
 *
 * @param {{ dbPath?: string }} [options]
 */
export async function runOpenFishV2SqliteDemo(options = {}) {
  const DatabaseSync = await loadDatabaseSync();
  if (!DatabaseSync) {
    return {
      skipped: true,
      reason: "node:sqlite (DatabaseSync) is not available in this Node.js runtime",
      nodeVersion: process.version,
    };
  }

  const kit = await loadPrKit();
  const db = new DatabaseSync(options.dbPath ?? ":memory:");

  try {
    initMemItemSchema(db);

    // 1. Seed initial bilingual memories
    const seedTexts = [
      "早起必须喝冰美式",
      "用 Python 写后端",
      "每周三晚上去西区操场夜跑",
      "User prefers dark mode in the editor",
    ];
    const seedIds = seedTexts.map((t) => insertMemItemRow(db, kit, t));
    const icedAmericanoId = seedIds[0];
    const pythonBackendId = seedIds[1];

    // 2. Paraphrase duplicate write -> merge_duplicate (no extra row inserted)
    const paraphraseResult = writeMemoryWithDedupAndGuard(
      db,
      kit,
      "早上离了冰美式脑子转不动"
    );
    const activeCountAfterParaphrase = Number(
      db.prepare("SELECT COUNT(*) AS cnt FROM mem_item WHERE status = 'active'").get().cnt
    );

    // 3. Polarity reversal write -> conflict_supersede inside SQLite transaction
    const conflictResult = writeMemoryWithDedupAndGuard(
      db,
      kit,
      "最近胃反酸把冰美式戒了，改喝热大麦茶"
    );
    const oldRowAfterConflict = db
      .prepare("SELECT id, content, status, superseded_by FROM mem_item WHERE id = ?")
      .get(icedAmericanoId);
    const newRowAfterConflict = db
      .prepare("SELECT id, content, status, superseded_by FROM mem_item WHERE id = ?")
      .get(conflictResult.insertedId);

    // 4. Low lexical overlap semantic query -> hybridSearchRrf promotes hot barley tea to Rank 1
    //    and excludes superseded row automatically
    const lowOverlapQuery = "早上不喝凉咖啡改喝什么热的？";
    const activeCorpus = listActiveCorpus(db);
    const ftsForLowOverlap = queryActiveFts(db, kit, lowOverlapQuery, 50);
    const embedProvider = {
      async embed(q) {
        return deterministicEmbed(q);
      },
    };
    const lowOverlapSearch = await kit.hybridSearchRrf({
      query: lowOverlapQuery,
      ftsCandidates: ftsForLowOverlap,
      corpus: activeCorpus,
      embedProvider,
      alpha: 0.20,
      rrfK: 60,
      topK: 5,
    });

    // 5a. No embedProvider -> zero-overhead FTS5-only pass-through
    const exactQuery = "Python 后端";
    const ftsForExact = queryActiveFts(db, kit, exactQuery, 50);
    const ftsOnlySearch = await kit.hybridSearchRrf({
      query: exactQuery,
      ftsCandidates: ftsForExact,
      topK: 5,
    });

    // 5b. Throwing embedProvider -> graceful fallback to FTS5
    const throwingProvider = {
      async embed() {
        throw new Error("simulated embed failure");
      },
    };
    const fallbackSearch = await kit.hybridSearchRrf({
      query: exactQuery,
      ftsCandidates: ftsForExact,
      corpus: activeCorpus,
      embedProvider: throwingProvider,
      topK: 5,
    });

    const allRows = db
      .prepare("SELECT id, content, status, superseded_by FROM mem_item ORDER BY id")
      .all()
      .map((r) => ({
        id: Number(r.id),
        content: r.content,
        status: r.status,
        supersededBy: r.superseded_by === null ? null : Number(r.superseded_by),
      }));

    return {
      skipped: false,
      nodeVersion: process.version,
      prKitDir: kit.dir,
      seedIds,
      icedAmericanoId,
      pythonBackendId,
      paraphrase: {
        decision: paraphraseResult.decision,
        insertedId: paraphraseResult.insertedId,
        activeCountAfter: activeCountAfterParaphrase,
      },
      conflict: {
        decision: conflictResult.decision,
        insertedId: conflictResult.insertedId,
        supersededId: conflictResult.supersededId,
        oldRow: {
          id: Number(oldRowAfterConflict.id),
          status: oldRowAfterConflict.status,
          supersededBy: Number(oldRowAfterConflict.superseded_by),
        },
        newRow: {
          id: Number(newRowAfterConflict.id),
          content: newRowAfterConflict.content,
          status: newRowAfterConflict.status,
          supersededBy: newRowAfterConflict.superseded_by,
        },
      },
      lowOverlapSearch,
      ftsOnlySearch,
      fallbackSearch,
      allRows,
    };
  } finally {
    db.close();
  }
}

const isMain =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const result = await runOpenFishV2SqliteDemo();
  console.log(JSON.stringify(result, null, 2));
}
