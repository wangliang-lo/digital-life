import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SCRIPT_PATH = path.join(HERE, "bench_ts_scaling.mjs");

test("bench_ts_scaling.mjs --quick runs end-to-end with valid schema, speedup, and 0 polarity false merges", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "openfish-v2-scaling-"));
  try {
    execFileSync(process.execPath, [SCRIPT_PATH, "--quick", "--out-dir", tmpDir], {
      cwd: HERE,
      encoding: "utf8",
    });

    const jsonPath = path.join(tmpDir, "ts_scaling_results.json");
    const mdPath = path.join(tmpDir, "TS_SCALING_REPORT.md");

    assert.equal(fs.existsSync(jsonPath), true, "ts_scaling_results.json should exist");
    assert.equal(fs.existsSync(mdPath), true, "TS_SCALING_REPORT.md should exist");

    const data = JSON.parse(fs.readFileSync(jsonPath, "utf8"));
    assert.equal(data.mode, "quick");
    assert.equal(data.queries_per_scale, 20);
    assert.equal(typeof data.environment.node_version, "string");
    assert.ok(Array.isArray(data.scales));
    assert.deepEqual(
      data.scales.map((s) => s.scale),
      [500, 2000]
    );

    const requiredKeys = [
      "scale",
      "bruteforce_p50_ms",
      "bruteforce_p95_ms",
      "bruteforce_batch50_ms",
      "prefilter_p50_ms",
      "prefilter_p95_ms",
      "prefilter_batch50_ms",
      "speedup_p50_x",
      "index_build_ms",
      "heap_delta_mb",
      "polarity_false_merge_count",
    ];

    for (const row of data.scales) {
      for (const k of requiredKeys) {
        assert.equal(typeof row[k], "number", `missing numeric field ${k}`);
        assert.equal(Number.isFinite(row[k]), true, `field ${k} should be finite`);
      }
      assert.equal(
        row.polarity_false_merge_count,
        0,
        `expected 0 polarity false merges at N=${row.scale}`
      );
    }

    const row2k = data.scales.find((s) => s.scale === 2000);
    assert.ok(row2k, "scale 2000 row missing");
    assert.ok(
      row2k.prefilter_p50_ms < row2k.bruteforce_p50_ms,
      `expected prefilter (${row2k.prefilter_p50_ms}ms) < bruteforce (${row2k.bruteforce_p50_ms}ms) at N=2000`
    );

    const md = fs.readFileSync(mdPath, "utf8");
    assert.ok(md.includes("# OpenFish v2"), "markdown title missing");
    assert.ok(md.includes(data.environment.node_version), "node version missing from report");
    assert.ok(md.includes("2000"), "scale 2000 missing from markdown table");

    // Sanity check: no local Windows user path leakage
    assert.equal(/[A-Za-z]:\\Users\\/i.test(md), false, "no user path leakage in report");
    assert.equal(
      /[A-Za-z]:\\Users\\/i.test(JSON.stringify(data)),
      false,
      "no user path leakage in json"
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
