# -*- coding: utf-8 -*-
"""Track B2 回归测试：真实 grounding_guard 10/10、离线海马体融合、系统状态降权、连接警告。

全部使用 tmp 目录里的临时 SQLite；不触碰冻结库/生产库。
"""
from __future__ import annotations

import gc
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import memory as memory_mod  # noqa: E402
from memory import (  # noqa: E402
    LibraryMemory,
    hippocampus_retention_multiplier,
    is_grounded,
    system_state_memory_factor,
)

USER = "conv:track-b2-test"
OTHER = "conv:track-b2-other"
T0 = datetime(2026, 12, 1, 10, 0, 0)


def _remove_tree(path: Path) -> None:
    for _ in range(40):
        try:
            shutil.rmtree(path)
            return
        except OSError:
            time.sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


def _load_eval_runner():
    runner_path = ROOT / "chat_bridge" / "tools" / "eval_runner.py"
    spec = importlib.util.spec_from_file_location("eval_runner_track_b2", str(runner_path))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="track_b2_"))
        self.addCleanup(_remove_tree, self.tmp)

    def _lib(self, user_id: str = USER, db_name: str = "memory.db") -> LibraryMemory:
        lib = LibraryMemory(self.tmp / db_name, user_id=user_id, embed_on_write=False)
        self.addCleanup(lib.close)
        return lib

    @staticmethod
    def _add(
        lib: LibraryMemory,
        summary: str,
        content: str,
        *,
        event: str = "日常",
        folder_user: str = "甲",
        date: str = "2026-12-01",
        mv: float = 50.0,
        now: datetime = T0,
    ) -> dict:
        return lib.add_book(
            content=content,
            summary=summary,
            emotion_tag="平静",
            folder_date=date,
            folder_user=folder_user,
            folder_event=event,
            mv=mv,
            status="detail",
            now=now,
        )


class TestGroundingGuardEval(unittest.TestCase):
    def test_real_eval_dataset_10_of_10(self) -> None:
        cases_path = ROOT / "tests" / "eval_biomimetic_50.json"
        cases = json.loads(cases_path.read_text(encoding="utf-8"))
        runner = _load_eval_runner()
        result = runner.run_grounding_eval(cases, guard_fn=memory_mod.is_grounded)
        self.assertEqual(result["total"], 10)
        self.assertEqual((result["tp"], result["tn"]), (5, 5))
        self.assertEqual((result["fp"], result["fn"]), (0, 0))
        self.assertEqual(result["precision"], 1.0)
        self.assertEqual(result["recall"], 1.0)
        self.assertEqual(result["accuracy"], 1.0)
        self.assertEqual(
            [d["id"] for d in result["details"] if not d["correct"]],
            [],
        )

    def test_forward_context_needs_personal_confirmation(self) -> None:
        outside = "养薄荷必须每天暴晒八小时，少一分钟都必死无疑。"
        # 转发语境 + 未确认 → 外部观点不能记成本人的
        self.assertFalse(
            is_grounded(
                "每天要晒八小时",
                "转你一条养薄荷的帖子，你看看靠不靠谱。",
                outside,
            )
        )
        # 本人明确确认/体验 → 放行
        self.assertTrue(
            is_grounded(
                "每天要晒八小时",
                "我觉着每天要晒八小时，我试了确实管用。",
                outside,
            )
        )

    def test_no_outside_always_passes(self) -> None:
        self.assertTrue(is_grounded("今天有点累", "今天有点累", ""))
        self.assertTrue(is_grounded("任何候选", "无关原话", ""))


class TestHippocampusRetention(_TmpCase):
    def test_retention_factor_ranges(self) -> None:
        self.assertEqual(hippocampus_retention_multiplier("vivid", 0.9), 1.0)
        self.assertEqual(hippocampus_retention_multiplier("dormant", 0.05), 0.60)
        fading_lo = hippocampus_retention_multiplier("fading", 0.20)
        fading_hi = hippocampus_retention_multiplier("fading", 0.55)
        self.assertGreaterEqual(fading_lo, 0.80)
        self.assertLessEqual(fading_hi, 0.95)
        self.assertLessEqual(fading_lo, fading_hi)

    def test_vivid_ranks_before_equal_score_dormant_and_missing_file_is_noop(self) -> None:
        lib = self._lib()
        a = self._add(lib, "窗台薄荷记录甲", "窗台薄荷今天长高了一点")
        b = self._add(lib, "窗台薄荷记录乙", "窗台薄荷今天也长高了一点", event="乙事")
        with mock.patch.dict(os.environ, {"XIAOYU_ASSOC": "0"}, clear=False):
            baseline = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            base_by_id = {hit.book_id: hit for hit in baseline.hits}
            self.assertIn(a["id"], base_by_id)
            self.assertIn(b["id"], base_by_id)
            base_pair = [base_by_id[a["id"]], base_by_id[b["id"]]]
            self.assertNotIn("retention_factor", base_pair[0].score_breakdown)
            self.assertNotIn("retention_factor", base_pair[1].score_breakdown)
            baseline_snapshot = [(hit.book_id, hit.score) for hit in baseline.hits]

            # 同分对照：写入 retention 后 vivid 必须排在 dormant 前
            retention_path = self.tmp / "hippocampus_retention.json"
            retention_path.write_text(
                json.dumps(
                    {
                        "items": {
                            str(a["id"]): {"tier": "vivid", "retention": 0.9},
                            str(b["id"]): {"tier": "dormant", "retention": 0.05},
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            by_id = {hit.book_id: hit for hit in res.hits}
            self.assertIn(a["id"], by_id)
            self.assertIn(b["id"], by_id)
            self.assertGreater(by_id[a["id"]].score, by_id[b["id"]].score)
            order = [hit.book_id for hit in res.hits]
            self.assertLess(order.index(a["id"]), order.index(b["id"]))
            self.assertEqual(by_id[a["id"]].score_breakdown["retention_factor"], 1.0)
            # 强词法/精确关键词命中：dormant 保底系数不低于 0.85
            self.assertGreaterEqual(by_id[b["id"]].score_breakdown["retention_factor"], 0.85)
            self.assertLessEqual(by_id[b["id"]].score_breakdown["retention_factor"], 1.0)
            # 非强命中（空查询）dormant 应为 0.60
            weak_score, weak_bd = lib._score_book(
                lib.get_book(b["id"]), "", True, False, query_embedding=None
            )
            self.assertAlmostEqual(weak_bd["retention_factor"], 0.60, places=4)
            self.assertGreater(weak_score, 0.0)

            # fading 在 0.80~0.95
            retention_path.write_text(
                json.dumps(
                    {"items": {str(b["id"]): {"tier": "fading", "retention": 0.30}}},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            factors = lib._load_retention_factors()
            self.assertIn(b["id"], factors)
            self.assertGreaterEqual(factors[b["id"]][0], 0.80)
            self.assertLessEqual(factors[b["id"]][0], 0.95)

            # 删除文件后行为与原版完全一致（分数/顺序/breakdown 恢复）
            retention_path.unlink()
            restored = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            restored_snapshot = [(hit.book_id, hit.score) for hit in restored.hits]
            self.assertEqual(
                [bid for bid, _ in restored_snapshot],
                [bid for bid, _ in baseline_snapshot],
            )
            for (_, old_score), (_, new_score) in zip(baseline_snapshot, restored_snapshot):
                self.assertAlmostEqual(old_score, new_score, places=5)
            for hit in restored.hits:
                self.assertNotIn("retention_factor", hit.score_breakdown)

    def test_malformed_retention_file_is_ignored(self) -> None:
        lib = self._lib()
        self._add(lib, "窗台薄荷记录甲", "窗台薄荷长高了")
        (self.tmp / "hippocampus_retention.json").write_text("{not-json", encoding="utf-8")
        res = lib.retrieve(
            "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
        )
        self.assertTrue(res.hits)


class TestHippocampusLinks(_TmpCase):
    def _build_graph(self) -> tuple[LibraryMemory, dict]:
        lib = self._lib(USER)
        ids: dict[str, int] = {}
        ids["seed1"] = self._add(lib, "窗台薄荷记录一", "窗台薄荷今天长高了")["id"]
        ids["seed2"] = self._add(lib, "窗台薄荷记录二", "窗台薄荷要浇水了", event="乙")["id"]
        ids["seed3"] = self._add(lib, "窗台薄荷记录三", "窗台薄荷叶很绿", event="丙")["id"]
        # 同一用户、非探针、未压抑的合法 1-hop 目标（不直接匹配查询）
        ids["target1"] = self._add(
            lib, "上个月阳台换盆那天", "阳台花盆换了新土，没有写那两个查询词",
            event="种花", folder_user="乙", date="2026-11-01",
        )["id"]
        ids["target2"] = self._add(
            lib, "更早那盆绿植换土", "绿植换土记，纯正文记录",
            event="种花二", folder_user="乙", date="2026-11-02",
        )["id"]
        ids["lowscore"] = self._add(
            lib, "低分关联标记", "不该因为低分边被拉回来的记录",
            event="低分", folder_user="乙", date="2026-11-03",
        )["id"]
        ids["suppressed"] = self._add(
            lib, "被压抑的关联记录", "被压抑记录不应出现",
            event="压抑", folder_user="乙", date="2026-11-04",
        )["id"]
        ids["superseded"] = self._add(
            lib, "被覆写的关联记录", "被覆写记录不应出现",
            event="覆写", folder_user="乙", date="2026-11-05",
        )["id"]
        ids["probe"] = self._add(
            lib, "探针关联记录", "探针记录不应出现",
            event="探针关联", folder_user=" Probe ", date="2026-11-06",
        )["id"]
        with lib.conn:
            lib.conn.execute(
                "UPDATE books SET status='suppressed' WHERE id=?", (ids["suppressed"],)
            )
            lib.conn.execute(
                "UPDATE books SET status='superseded' WHERE id=?", (ids["superseded"],)
            )
        # 另一个 user_id 的同名记录
        other_lib = LibraryMemory(self.tmp / "memory.db", user_id=OTHER, embed_on_write=False)
        try:
            ids["other_user"] = self._add(
                other_lib, "另一个用户的关联记录", "另一个用户不该被普通检索看到",
                event="他人", folder_user="乙", date="2026-11-07",
            )["id"]
        finally:
            other_lib.close()
        return lib, ids

    def _write_links(self, ids: dict) -> None:
        seed = ids["seed1"]
        rows = [
            (seed, ids["suppressed"], 0.99),
            (seed, ids["superseded"], 0.98),
            (seed, ids["probe"], 0.95),
            (seed, ids["other_user"], 0.90),
            (seed, ids["target1"], 0.80),
            (seed, ids["target2"], 0.60),
            (seed, ids["lowscore"], 0.10),
        ]
        with (self.tmp / "memory_links.jsonl").open("w", encoding="utf-8") as handle:
            for src, dst, score in rows:
                handle.write(
                    json.dumps(
                        {
                            "src_id": src,
                            "dst_id": dst,
                            "score": score,
                            "shared_anchors": ["薄荷", "换盆"],
                            "link_type": "thematic_bridge",
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )

    def test_one_hop_links_respect_user_and_probe_isolation(self) -> None:
        lib, ids = self._build_graph()
        with mock.patch.dict(os.environ, {"XIAOYU_ASSOC": "0"}, clear=False):
            # 没有 links 文件：行为与原版一致，不出现 assoc_from
            before = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            before_ids = {hit.book_id for hit in before.hits}
            self.assertTrue({ids["seed1"], ids["seed2"], ids["seed3"]} <= before_ids)
            self.assertTrue(all(hit.assoc_from is None for hit in before.hits))
            baseline_snapshot = [(hit.book_id, hit.score) for hit in before.hits]

            self._write_links(ids)
            after = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            by_id = {hit.book_id: hit for hit in after.hits}
            # 合法 1-hop：1~2 条，带轻量来源标记
            self.assertIn(ids["target1"], by_id)
            self.assertIn(ids["target2"], by_id)
            for tid in (ids["target1"], ids["target2"]):
                hit = by_id[tid]
                self.assertTrue(hit.assoc)
                self.assertIsInstance(hit.assoc_from, dict)
                self.assertEqual(hit.assoc_from["seed_id"], ids["seed1"])
                self.assertIn("link_score", hit.assoc_from)
                self.assertIn("anchors", hit.assoc_from)
                self.assertEqual(hit.to_dict()["assoc_from"], hit.assoc_from)
            link_hits = [hit for hit in after.hits if hit.assoc_from is not None]
            self.assertLessEqual(len(link_hits), 2)
            # 隐私/状态隔离：别的 user_id、探针、suppressed/superseded、低分边都不出现
            for forbidden in (
                "other_user", "probe", "suppressed", "superseded", "lowscore"
            ):
                self.assertNotIn(ids[forbidden], by_id, forbidden)
            # 热路径缓存后 1-hop 查找应远小于 2ms
            start = time.perf_counter()
            for _ in range(50):
                linked = lib._hippocampus_assoc_ids(
                    [ids["seed1"], ids["seed2"], ids["seed3"]], limit=2, min_score=0.25
                )
            elapsed_ms = (time.perf_counter() - start) * 1000.0 / 50
            self.assertTrue(linked)
            self.assertLess(elapsed_ms, 2.0)

            # cross_user=True：去掉 user_id 限制，但仍然不能越过探针/状态隔离
            lib.cross_user = True
            cross = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            cross_by_id = {hit.book_id: hit for hit in cross.hits}
            self.assertIn(ids["other_user"], cross_by_id)
            for forbidden in ("probe", "suppressed", "superseded", "lowscore"):
                self.assertNotIn(ids[forbidden], cross_by_id, forbidden)
            lib.cross_user = False

            # 移除 links 文件后缓存刷新、恢复原始行为
            (self.tmp / "memory_links.jsonl").unlink()
            restored = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
            self.assertTrue(all(hit.assoc_from is None for hit in restored.hits))
            self.assertNotIn(ids["target1"], {hit.book_id for hit in restored.hits})
            restored_snapshot = [(hit.book_id, hit.score) for hit in restored.hits]
            self.assertEqual(
                [bid for bid, _ in restored_snapshot],
                [bid for bid, _ in baseline_snapshot],
            )
            for (_, old_score), (_, new_score) in zip(baseline_snapshot, restored_snapshot):
                self.assertAlmostEqual(old_score, new_score, places=5)

    def test_link_threshold_and_limit_helper(self) -> None:
        lib, ids = self._build_graph()
        self._write_links(ids)
        linked = lib._hippocampus_assoc_ids([ids["seed1"]], limit=2, min_score=0.25)
        self.assertEqual(len(linked), 2)
        self.assertNotIn(ids["lowscore"], [item[0] for item in linked])
        self.assertTrue(all(item[1] >= 0.25 for item in linked))
        # 1-hop 只从种子直接邻居取；种子不足/limit 不足返回空
        self.assertEqual(lib._hippocampus_assoc_ids([ids["seed1"]], limit=0), [])
        self.assertEqual(lib._hippocampus_assoc_ids([], limit=2), [])
        # 反向边同样可走（无向邻接）
        reverse = lib._hippocampus_assoc_ids([ids["target1"]], limit=5, min_score=0.25)
        self.assertIn(ids["seed1"], [item[0] for item in reverse])


class TestSystemStateDeweight(_TmpCase):
    def test_system_state_markers_and_score_ratio(self) -> None:
        lib = self._lib()
        normal = self._add(lib, "窗台薄荷普通记录", "窗台薄荷今天长高了一点")
        sys_row = self._add(
            lib, "窗台薄荷系统记录", "窗台薄荷今天长高了一点", event="系统回流"
        )
        with lib.conn:
            lib.conn.execute("ALTER TABLE books ADD COLUMN book_type TEXT NOT NULL DEFAULT ''")
            lib.conn.execute(
                "UPDATE books SET book_type='system_state' WHERE id=?", (sys_row["id"],)
            )
        normal_book = lib.get_book(normal["id"])
        system_book = lib.get_book(sys_row["id"])
        normal_row = dict(normal_book)
        system_row = dict(normal_book)
        system_row["id"] = sys_row["id"]
        system_row["book_type"] = "system_state"
        normal_score, normal_bd = lib._score_book(
            normal_row, "窗台薄荷", True, False, query_embedding=None
        )
        system_score, system_bd = lib._score_book(
            system_row, "窗台薄荷", True, False, query_embedding=None
        )
        self.assertNotIn("system_state_factor", normal_bd)
        self.assertAlmostEqual(system_bd["system_state_factor"], 0.55, places=4)
        self.assertAlmostEqual(system_score, normal_score * 0.55, delta=1e-5)
        # 其他元数据标记形式
        self.assertEqual(system_state_memory_factor({**normal_book, "origin": "system_state"}), 0.55)
        self.assertEqual(
            system_state_memory_factor({**normal_book, "folder_event": "系统状态"}), 0.55
        )
        self.assertEqual(
            system_state_memory_factor({**normal_book, "metadata": '{"system_state": true}'}),
            0.55,
        )
        self.assertEqual(
            system_state_memory_factor({**normal_book, "summary": "【自由时间】这段是你的"}), 0.55
        )
        self.assertEqual(system_state_memory_factor(normal_book), 1.0)
        # 检索排序也应把同分的系统状态记忆排到普通记忆后面
        with mock.patch.dict(os.environ, {"XIAOYU_ASSOC": "0"}, clear=False):
            res = lib.retrieve(
                "窗台薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
            )
        by_id = {hit.book_id: hit for hit in res.hits}
        self.assertIn(normal["id"], by_id)
        self.assertIn(sys_row["id"], by_id)
        self.assertGreater(by_id[normal["id"]].score, by_id[sys_row["id"]].score)
        order = [hit.book_id for hit in res.hits]
        self.assertLess(order.index(normal["id"]), order.index(sys_row["id"]))


class TestConnectionWarning(_TmpCase):
    def test_dropped_memory_without_close_emits_no_unclosed_warning(self) -> None:
        db_path = self.tmp / "warn.db"
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            lib = LibraryMemory(db_path, user_id=USER, embed_on_write=False)
            self._add(lib, "窗台薄荷记录", "窗台薄荷长高了")
            del lib
            gc.collect()
        bad = [
            w for w in caught
            if issubclass(w.category, ResourceWarning)
            and "unclosed database" in str(w.message)
            and "memory.py" in str(w.filename)
        ]
        self.assertEqual(bad, [])

    def test_red_lines_with_warnings_has_no_memory_unclosed_warning(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-W",
                "default",
                "-m",
                "unittest",
                "tests.test_red_lines",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        combined = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, combined[-3000:])
        self.assertNotIn("unclosed database", combined)
        self.assertNotIn("memory.py", combined)


if __name__ == "__main__":
    unittest.main()
