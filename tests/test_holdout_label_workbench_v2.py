#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated pure-stdlib unit tests for holdout_label_workbench_v2.html."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
HTML_PATH = (_HERE / "holdout_label_workbench_v2.html") if (_HERE / "holdout_label_workbench_v2.html").exists() else (_HERE.parent / "benchmarks" / "holdout_dirty" / "holdout_label_workbench_v2.html")


def _extract_core_js(html_text: str) -> str:
    start_marker = "/* __CORE_LOGIC_START__ */"
    end_marker = "/* __CORE_LOGIC_END__ */"
    start = html_text.find(start_marker)
    end = html_text.find(end_marker)
    if start == -1 or end == -1 or end <= start:
        raise AssertionError("Core JS markers not found in HTML")
    return html_text[start + len(start_marker) : end].strip()


class TestHoldoutLabelWorkbenchV2(unittest.TestCase):
    def setUp(self) -> None:
        self.html = HTML_PATH.read_text(encoding="utf-8")

    def test_html_structure_and_zero_external_cdn(self) -> None:
        self.assertIn("<!DOCTYPE html>", self.html)
        self.assertIn("</html>", self.html)
        self.assertIsNone(
            re.search(r"https?://", self.html, re.IGNORECASE),
            "HTML must remain 100% offline with zero http(s):// references",
        )

    def test_zero_privacy_leaks_in_static_html(self) -> None:
        banned = [
            "C:\\" + "Users\\",
            "C:\\" + "aihuman\\",
            "sk-" + "proj-",
            "wang" + "liang-lo",
        ]
        for token in banned:
            self.assertNotIn(token, self.html, f"Found banned token: {token}")
        self.assertIsNone(
            re.search(r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b", self.html),
            "HTML must not contain LAN IP addresses",
        )

    def test_core_hooks_shortcuts_and_data_contracts(self) -> None:
        # Dual-track fact_type
        self.assertIn("fact_type", self.html)
        self.assertIn("relational_anchor", self.html)
        self.assertIn("biographical", self.html)
        # Merge deduplication
        self.assertIn("mergeRecordsByKey", self.html)
        self.assertIn("trace_id", self.html)
        self.assertIn("sampling_bucket", self.html)
        self.assertIn("stratified_blind", self.html)
        self.assertIn("positive_enriched", self.html)
        # Sanitization preview & public export gate
        self.assertIn("sanitizeRecordForPublic", self.html)
        self.assertIn("scanForPrivacyLeaks", self.html)
        self.assertIn("holdout_dirty_200_labeled.jsonl", self.html)
        self.assertIn("holdout_dirty_200_public_sanitized.jsonl", self.html)
        # Keyboard shortcuts & localStorage
        self.assertIn("localStorage", self.html)
        self.assertIn('ev.key === "0"', self.html)
        self.assertIn('ev.key === "t"', self.html)
        self.assertIn('ev.key === "1"', self.html)
        self.assertIn('ev.key === "n"', self.html)
        self.assertIn("ArrowLeft", self.html)
        self.assertIn("ArrowRight", self.html)
        self.assertIn("Ctrl+Enter", self.html)

    def test_core_js_logic_with_node_if_available(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node executable not available on this host")

        core_js = _extract_core_js(self.html)
        driver = """
const assert = require('assert');
const core = require('./core_mod.js');

// 1. Merge deduplication by id / trace_id
const merged = core.mergeRecordsByKey(
  [{ id: 'HD-001', text: 'a' }, { trace_id: 'T-2', text: 'b' }],
  [{ id: 'HD-001', text: 'dup' }, { trace_id: 'T-2', text: 'dup2' }, { id: 'HD-003', text: 'c' }]
);
assert.strictEqual(merged.items.length, 3);
assert.strictEqual(merged.added, 1);
assert.strictEqual(merged.skipped, 2);

// 2. Equal-length Chinese pseudonym replacement & synced gold_facts sanitization
const terms = ['张三', '星城'];
const rec = {
  id: 'HD-099',
  raw_text: 'should be deleted',
  text: '[微信消息] 张三昨天搬去星城了',
  notes: '提到张三',
  gold_facts: [{ subject: '张三', predicate: '居住地', value: '搬去星城', fact_type: 'biographical' }]
};
const san = core.sanitizeRecordForPublic(rec, terms);
assert.strictEqual(Object.prototype.hasOwnProperty.call(san, 'raw_text'), false);
assert.strictEqual(san.sanitized, true);
assert.ok(!san.text.includes('[微信消息]'));
assert.ok(!san.text.includes('张三'));
assert.ok(!san.text.includes('星城'));
assert.ok(!san.notes.includes('张三'));
assert.ok(!san.gold_facts[0].subject.includes('张三'));
assert.ok(!san.gold_facts[0].value.includes('星城'));
const pseudoMap = core.buildPseudonymMap(terms);
assert.strictEqual(pseudoMap['张三'].length, '张三'.length);
assert.strictEqual(pseudoMap['星城'].length, '星城'.length);
assert.strictEqual(core.scanForPrivacyLeaks([san], terms).length, 0);

// 3. Leak scanner catches IPv4, Windows path, and unredacted term
const badPath = 'C:' + '\\\\' + 'Users' + '\\\\' + 'demo' + '\\\\' + 'note.txt';
const badIp = ['192', '168', '1', '2'].join('.');
const leaks = core.scanForPrivacyLeaks([{ id: 'X-1', text: badPath + ' ' + badIp + ' 张三' }], terms);
const kinds = leaks.map(h => h.kind);
assert.ok(kinds.includes('windows_path'));
assert.ok(kinds.includes('ipv4'));
assert.ok(kinds.includes('secret_term'));

console.log(JSON.stringify({ ok: true, leak_kinds: kinds }));
"""
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "core_mod.js").write_text(core_js, encoding="utf-8")
            driver_path = tdir / "run_check.js"
            driver_path.write_text(driver, encoding="utf-8")
            proc = subprocess.run(
                [node_bin, str(driver_path)],
                cwd=str(tdir),
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
            payload = json.loads(proc.stdout.strip())
            self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
