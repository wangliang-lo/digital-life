#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated unit tests for sample_positive_enriched_holdout.py v2 (10 tests in TemporaryDirectory)."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
SCRIPT_DIR = _HERE if (_HERE / "sample_positive_enriched_holdout.py").exists() else _HERE.parent / "benchmarks" / "holdout_dirty"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import sample_positive_enriched_holdout as mod  # noqa: E402


def _create_synthetic_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE traces (
            trace_id TEXT PRIMARY KEY,
            ts TEXT,
            sender TEXT,
            user_text TEXT,
            channel TEXT,
            is_owner INTEGER
        )
        """
    )
    rows = [
        ("T-001", "2026-11-01T10:00:00", "owner", "记住我们的暗号是松果", "private", 1),
        ("T-PROBE", "2026-11-01T10:01:00", "owner", "[EVAL-PROBE] 记住暗号", "private", 1),
        ("T-GRP", "2026-11-01T10:02:00", "other", "记住我们约定一起去吃面", "group_chat_1", 0),
        ("T-REL-1", "2026-11-02T09:00:00", "owner", "[微信私聊] 记住别忘了咱们的专属暗号和约定", "private", 1),
        ("T-REL-2", "2026-11-02T09:05:00", "owner", "以后叫我老木这个外号，拉钩纪念那天", "private", 1),
        ("T-BIO-1", "2026-11-03T11:00:00", "owner", "[系统时间 11:00] 我最近戒了熬夜，改喝黑咖啡了", "private", 1),
        ("T-BIO-2", "2026-11-03T11:10:00", "owner", "这周刚搬家顺便开始学做饭，忌口花生过敏", "private", 1),
        ("T-SOC-1", "2026-11-04T12:00:00", "owner", "我妈说我老家的猫最近特别黏她", "private", 1),
        ("T-SOC-2", "2026-11-04T12:10:00", "owner", "我的室友和我同事都是最爱打球的", "private", 1),
        ("T-HNEG-1", "2026-11-05T13:00:00", "owner", "哈哈开玩笑的，假如我真戒了熬夜呢？", "private", 1),
        ("T-HNEG-2", "2026-11-05T13:10:00", "owner", "[转发] 引用一段歌词：你记住我们的约定了吗？", "private", 1),
    ]
    conn.executemany(
        "INSERT INTO traces (trace_id, ts, sender, user_text, channel, is_owner) VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()


class TestSamplePositiveEnrichedHoldout(unittest.TestCase):
    def test_01_readonly_sampling_preserves_db_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synth.sqlite"
            out = root / "out.jsonl"
            _create_synthetic_db(db)
            before = mod.sha256_file(db)
            stats = mod.sample_enriched_holdout(db_path=db, out_path=out, count=8, seed=20261220, start_id=101)
            after = mod.sha256_file(db)
            self.assertEqual(before, after)
            self.assertEqual(stats["source_db_sha256_verified"], after)
            self.assertEqual(stats["count"], 8)

    def test_02_exclude_jsonl_and_sequential_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synth.sqlite"
            excl = root / "existing.jsonl"
            out = root / "out.jsonl"
            _create_synthetic_db(db)
            mod.write_jsonl(excl, [{"id": "HD-001", "trace_id": "T-001", "text": "记住我们的暗号是松果"}])
            mod.sample_enriched_holdout(
                db_path=db, out_path=out, exclude_jsonl=excl, count=8, seed=20261220, start_id=101
            )
            rows = mod.load_jsonl(out)
            trace_ids = {r["trace_id"] for r in rows}
            self.assertNotIn("T-001", trace_ids)
            self.assertNotIn("T-PROBE", trace_ids)
            self.assertNotIn("T-GRP", trace_ids)
            self.assertEqual([r["id"] for r in rows], [f"HD-{i:03d}" for i in range(101, 109)])
            self.assertTrue(all(r["sampling_bucket"] == "positive_enriched" for r in rows))

    def test_03_four_strata_and_hard_negative_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "synth.sqlite"
            out = root / "out.jsonl"
            _create_synthetic_db(db)
            stats = mod.sample_enriched_holdout(db_path=db, out_path=out, count=8, seed=20261220, start_id=101)
            sc = stats["strata_counts"]
            self.assertGreaterEqual(sc["relational_anchor_cue"], 1)
            self.assertGreaterEqual(sc["bio_state_change_cue"], 1)
            self.assertGreaterEqual(sc["social_tie_and_pref_cue"], 1)
            self.assertGreaterEqual(sc["hard_negative_control"], 2)

    def test_04_sanitize_equal_length_sync_across_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_p = root / "labeled.jsonl"
            out_p = root / "public.jsonl"
            aud_p = root / "audit.json"
            fake_name = "张小明"
            mod.write_jsonl(
                in_p,
                [
                    {
                        "id": "HD-101",
                        "trace_id": "T-1",
                        "stratum": "social_tie_and_pref_cue",
                        "text": f"我朋友{fake_name}最近搬家了，他很喜欢咖啡",
                        "gold_facts": [{"subject": fake_name, "predicate": "friend_city_note", "value": f"{fake_name}搬家"}],
                        "notes": f"提到{fake_name}",
                        "is_trap": False,
                        "label_status": "labeled",
                    }
                ],
            )
            audit = mod.sanitize_holdout_jsonl(in_p, out_p, aud_p, extra_names=[fake_name], seed=42)
            rows = mod.load_jsonl(out_p)
            r = rows[0]
            self.assertNotIn(fake_name, json.dumps(r, ensure_ascii=False))
            self.assertEqual(len(r["text"]), len(f"我朋友{fake_name}最近搬家了，他很喜欢咖啡"))
            sub = r["gold_facts"][0]["subject"]
            self.assertEqual(len(sub), len(fake_name))
            self.assertIn(sub, r["text"])
            self.assertIn(sub, r["gold_facts"][0]["value"])
            self.assertIn(sub, r["notes"])
            self.assertEqual(audit["privacy_hits"], 0)
            self.assertEqual(audit["positive_rows"], 1)

    def test_05_sanitize_strips_shells_and_drops_raw_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_p = root / "labeled.jsonl"
            out_p = root / "public.jsonl"
            aud_p = root / "audit.json"
            mod.write_jsonl(
                in_p,
                [
                    {
                        "id": "HD-102",
                        "trace_id": "T-2",
                        "stratum": "bio_state_change_cue",
                        "raw_text": "[微信私聊] [系统时间 12:00] 我开始早起锻炼",
                        "text": "[微信私聊] [当前状态 活跃] 我开始早起锻炼",
                        "gold_facts": [{"predicate": "habit", "value": "早起锻炼"}],
                        "notes": "",
                        "is_trap": False,
                        "label_status": "labeled",
                    }
                ],
            )
            mod.sanitize_holdout_jsonl(in_p, out_p, aud_p, extra_names=[])
            r = mod.load_jsonl(out_p)[0]
            self.assertNotIn("raw_text", r)
            self.assertNotIn("微信私聊", r["text"])
            self.assertNotIn("当前状态", r["text"])
            self.assertEqual(r["text"], "我开始早起锻炼")

    def test_06_sanitize_fail_closed_blocks_residual_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_p = root / "labeled.jsonl"
            out_p = root / "public.jsonl"
            aud_p = root / "audit.json"
            mod.write_jsonl(
                in_p,
                [
                    {
                        "id": "HD-103",
                        "trace_id": "T-3",
                        "stratum": "hard_negative_control",
                        "text": "普通测试文本",
                        "gold_facts": [],
                        "notes": "",
                        "is_trap": True,
                        "label_status": "labeled",
                    }
                ],
            )

            def inject_leak(row: dict) -> dict:
                row["notes"] = "leaked 192.168.1.99"
                return row

            with self.assertRaises(ValueError):
                mod.sanitize_holdout_jsonl(in_p, out_p, aud_p, extra_names=[], post_transform=inject_leak)
            self.assertFalse(out_p.exists())

    def test_07_merge_ok_and_duplicate_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a.jsonl"
            b = root / "b.jsonl"
            dup = root / "dup.jsonl"
            merged = root / "merged.jsonl"

            mod.write_jsonl(
                a,
                [
                    {
                        "id": "HD-001",
                        "trace_id": "T-1",
                        "sampling_bucket": "stratified_blind",
                        "is_trap": False,
                        "gold_facts": [{"predicate": "p", "value": "v"}],
                    }
                ],
            )
            mod.write_jsonl(
                b,
                [
                    {
                        "id": "HD-101",
                        "trace_id": "T-2",
                        "sampling_bucket": "positive_enriched",
                        "is_trap": True,
                        "gold_facts": [],
                    }
                ],
            )
            stats = mod.merge_holdout_jsonls([a, b], merged)
            self.assertEqual(stats["total_rows"], 2)
            self.assertEqual(stats["positive_rows"], 1)
            self.assertEqual(stats["trap_rows"], 1)
            self.assertEqual(stats["by_sampling_bucket"]["stratified_blind"]["total"], 1)
            self.assertEqual(stats["by_sampling_bucket"]["positive_enriched"]["total"], 1)

            mod.write_jsonl(
                dup,
                [{"id": "HD-102", "trace_id": "T-1", "sampling_bucket": "positive_enriched", "is_trap": False, "gold_facts": []}],
            )
            with self.assertRaises(ValueError):
                mod.merge_holdout_jsonls([a, dup], root / "bad.jsonl")

    def test_08_sanitize_scrubs_member_and_media_hex_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_p = root / "hex_in.jsonl"
            out_p = root / "hex_out.jsonl"
            aud_p = root / "hex_audit.json"
            h64_member = "a" * 64
            h64_msg = "b" * 64
            h64_conv = "c" * 64
            h64_media = "d" * 64
            h64_binding = "e" * 64
            h64_ident = "f" * 64
            payload = (
                f"发言人（成员ID:{h64_member}）发送 "
                f'{{"messageId":"msg:{h64_msg}","conversationId":"conv:{h64_conv}",'
                f'"mediaId":"media:{h64_media}","bindingId":"binding:{h64_binding}",'
                f'"identityHash":"{h64_ident}"}}'
            )
            mod.write_jsonl(
                in_p,
                [
                    {
                        "id": "HD-108",
                        "trace_id": "T-HEX",
                        "stratum": "hard_negative_control",
                        "text": payload,
                        "gold_facts": [],
                        "notes": f"成员ID:{h64_member} msg:{h64_msg}",
                        "is_trap": False,
                        "label_status": "labeled",
                    }
                ],
            )
            audit = mod.sanitize_holdout_jsonl(in_p, out_p, aud_p, extra_names=[])
            r = mod.load_jsonl(out_p)[0]
            serialized = json.dumps(r, ensure_ascii=False)
            for raw_hash in (h64_member, h64_msg, h64_conv, h64_media, h64_binding, h64_ident):
                self.assertNotIn(raw_hash, serialized)
            self.assertIn("[成员ID脱敏]", r["text"])
            self.assertIn("msg:REDACTED", r["text"])
            self.assertIn("conv:REDACTED", r["text"])
            self.assertIn("media:REDACTED", r["text"])
            self.assertIn("binding:REDACTED", r["text"])
            self.assertIn('"identityHash":"REDACTED"', r["text"])
            self.assertEqual(audit["privacy_hits"], 0)

    def test_09_sanitize_fail_closed_catches_residual_hex_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_p = root / "in.jsonl"
            out_p = root / "out.jsonl"
            aud_p = root / "audit.json"
            mod.write_jsonl(
                in_p,
                [
                    {
                        "id": "HD-109",
                        "trace_id": "T-9",
                        "stratum": "hard_negative_control",
                        "text": "干净文本",
                        "gold_facts": [],
                        "notes": "",
                        "is_trap": True,
                        "label_status": "labeled",
                    }
                ],
            )

            def inject_member_hex(row: dict) -> dict:
                row["text"] = f"成员ID:{'1' * 64}"
                return row

            with self.assertRaises(ValueError):
                mod.sanitize_holdout_jsonl(in_p, out_p, aud_p, extra_names=[], post_transform=inject_member_hex)
            self.assertFalse(out_p.exists())

            def inject_msg_hex(row: dict) -> dict:
                row["notes"] = f"msg:{'2' * 64}"
                return row

            with self.assertRaises(ValueError):
                mod.sanitize_holdout_jsonl(in_p, out_p, aud_p, extra_names=[], post_transform=inject_msg_hex)
            self.assertFalse(out_p.exists())

    def test_10_sanitize_expands_long_nickname_short_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_p = root / "alias_in.jsonl"
            out_p = root / "alias_out.jsonl"
            aud_p = root / "alias_audit.json"
            full_nick = "清风明月照松林"
            short_nick = full_nick[:4]
            mod.write_jsonl(
                in_p,
                [
                    {
                        "id": "HD-110",
                        "trace_id": "T-10",
                        "stratum": "social_tie_and_pref_cue",
                        "text": f"昨天{full_nick}说以后直接叫{short_nick}就行",
                        "gold_facts": [{"subject": short_nick, "predicate": "nickname", "value": full_nick}],
                        "notes": f"简称{short_nick}",
                        "is_trap": False,
                        "label_status": "labeled",
                    }
                ],
            )
            audit = mod.sanitize_holdout_jsonl(
                in_p, out_p, aud_p, extra_names=[full_nick], expand_short_aliases=True, seed=7
            )
            r = mod.load_jsonl(out_p)[0]
            serialized = json.dumps(r, ensure_ascii=False)
            self.assertNotIn(full_nick, serialized)
            self.assertNotIn(short_nick, serialized)
            fake_full = r["gold_facts"][0]["value"]
            fake_short = r["gold_facts"][0]["subject"]
            self.assertEqual(len(fake_full), len(full_nick))
            self.assertEqual(len(fake_short), len(short_nick))
            self.assertTrue(fake_full.startswith(fake_short))
            self.assertIn(fake_full, r["text"])
            self.assertIn(fake_short, r["text"])
            self.assertIn(fake_short, r["notes"])
            self.assertEqual(audit["expanded_alias_count"], 1)
            self.assertEqual(audit["privacy_hits"], 0)


if __name__ == "__main__":
    unittest.main()
