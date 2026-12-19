# AI Agent Handoff Guide — Porting OpenFish v2 PR Kit

This file is written specifically for an AI coding agent (Claude Code, Cursor, Codex, Antigravity) inspecting this kit on behalf of the OpenFish maintainer.

## 1. Hard Compatibility Invariants (Do Not Violate)
1. **Zero new heavy runtime dependencies**: Keep everything pure TypeScript / Node stdlib / existing SQLite driver.
2. **Zero-cost opt-in**:
   - In `search.ts`: when `embedProvider` is `undefined`, return the exact existing FTS5 ranking without calling any vector logic.
   - If `embedProvider.embed()` throws or exceeds `embedTimeoutMs` (default `800 ms`), catch and fall back silently to FTS5 (`fallbackUsed: true`).
3. **Preserve existing behavior below scale**:
   - In `extract.ts`: when `activeCount < scaleThreshold` (default `2000`), keep the existing full comparison path so small libraries incur zero extra overhead.
4. **Never merge polarity/state flips**:
   - Before merging two high-similarity items (`merge_duplicate`), run `hasPolarityConflict(incomingText, candidateText)`.
   - If polarity flips (e.g., `"quit coffee, switched to tea"` vs `"drinks iced coffee every morning"`), return `"conflict_supersede"` and seal the old row via `status = 'superseded', superseded_by = <new_id>` inside a SQLite transaction instead of merging.
5. **Respect `status` filtering everywhere**:
   - Retrieval and dedup candidates must strictly exclude `status IN ('suppressed', 'superseded')`.

## 2. Exact Functions to Port

### Target A: `src/memory/search.ts` (see `adaptive_rrf.mjs` + `index.d.ts`)
- `toBigrams(text: string): Set<string>` — CJK 2-grams + lowercased ASCII word tokens (`>=2` chars). Matches Python `lex_tokens` with `<1e-6` RRF parity.
- `computeLexCoverage(queryTokens: Set<string>, docText: string): number` — overlap ratio in `[0, 1]`.
- `adaptiveRrfWeights(topCoverage: number, alpha = 0.20): { wLex: number; wDense: number }`:
  - `wLex = Math.min(0.95, alpha + 0.45 * topCoverage)`
  - `wDense = 1 - wLex`
- `hybridSearchRrf(opts)`:
  - Combines FTS5 rank `1 / (rrfK + rankFts)` and dense cosine rank `1 / (rrfK + rankDense)` (`rrfK = 60`).

### Target B: `src/memory/extract.ts` (see `segmented_dedup.mjs` + `index.d.ts`)
- `hasPolarityConflict(textA: string, textB: string): boolean` — lightweight ZH+EN transition/negation guard (`戒了/改喝/不再/改用/quit/stopped/switched from ... to ...`).
- `decideMemoryMerge(opts)` — returns `{ action: 'merge_duplicate' | 'conflict_supersede' | 'distinct_keep_both', targetId, strategy, reason, scores }`.

### Reference Wiring: `e2e_mem_item_sqlite.mjs`
- Shows exact `CREATE TABLE mem_item` + `CREATE VIRTUAL TABLE mem_item_fts USING fts5(...)` + transactional `superseded_by` update + post-supersede hybrid search on native `node:sqlite`.

## 3. Verification Checklist After Porting Into OpenFish
1. Run existing OpenFish unit tests — 100% must still pass unchanged.
2. Add 6 minimal tests mirroring `test_openfish_v2_pr.mjs`:
   - `embedProvider` unset -> identical FTS5 order, 0 embedding calls.
   - `embedProvider` throws / times out -> graceful FTS5 fallback.
   - Low lexical overlap query -> dense candidate promoted to Rank 1.
   - High lexical overlap query -> exact FTS5 match stays Rank 1.
   - `activeCount < 2000` vs `>= 2000` -> segmented strategy switch.
   - Polarity-flip pair (ZH + EN) -> `conflict_supersede`, never `merge_duplicate`.

## 4. Non-Goals (Keep PRs Small & Clean)
- Do **not** bundle an embedding model or add Python bridges into OpenFish.
- Do **not** rewrite OpenFish's prompt builder or storage engine.
- Ship as 2 independent, small PRs (<80 lines each) behind optional flags.
