# -*- coding: utf-8 -*-
"""Track B 回归测试（公开脱敏版）：cross_user 粗筛、向量缓存失效、numpy 加速、
FTS5 中文 2-gram、外部文本防污染守卫。全部使用临时 SQLite。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory import (  # noqa: E402
    LibraryMemory,
    fts_ngram_text,
    fts_ngrams,
    is_grounded,
)

USER = "conv:track-b-test"
OTHER = "conv:track-b-other"
T0 = datetime(2026, 12, 1, 12, 0, 0)

FILLER_SQL = (
    "INSERT INTO books(user_id, content, summary, emotion_tag, folder_date, "
    "folder_user, folder_event, mv, decay_rate, ghost_hits, embedding, status, "
    "unresolved, last_mentioned, origin, source_id, version, created_at, last_accessed) "
    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


def _remove_tree(path: Path) -> None:
    """后台书架扫描线程可能短暂占用临时库文件（Windows），重试几次再删。"""
    for _ in range(40):
        try:
            shutil.rmtree(path)
            return
        except OSError:
            time.sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


def _seed_fillers(lib: LibraryMemory, user: str, count: int) -> None:
    stamp = T0.isoformat(timespec="seconds")
    rows = [
        (
            user,
            f"普通填充正文编号{i}",
            f"普通日常记录{i}",
            "平静",
            "2026-11-10",
            "路人",
            "日常",
            20.0,
            1.0,
            0,
            "[]",
            "detail",
            0,
            "",
            "test",
            "",
            1,
            stamp,
            stamp,
        )
        for i in range(count)
    ]
    with lib.conn:
        lib.conn.executemany(FILLER_SQL, rows)


class _TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="track_b_"))
        # rmtree 必须最后执行：unittest 的 cleanup 是 LIFO，lib.close() 会先于它。
        self.addCleanup(_remove_tree, self.tmp)


class TestFtsHelpers(unittest.TestCase):
    def test_chinese_2gram_pretokenize(self) -> None:
        self.assertEqual(fts_ngrams("薄荷"), ["薄荷"])
        self.assertEqual(fts_ngrams("橘猫"), ["橘猫"])
        self.assertEqual(fts_ngrams("俗世奇人"), ["俗世", "世奇", "奇人"])
        self.assertEqual(fts_ngrams("a 猫"), ["a", "猫"])
        self.assertEqual(fts_ngram_text("橘猫"), "橘猫")


class TestCrossUserCoarse(_TmpCase):
    def _make_library(self) -> LibraryMemory:
        lib = LibraryMemory(self.tmp / "cross.db", user_id=USER, embed_on_write=False)
        self.addCleanup(lib.close)
        other = LibraryMemory(self.tmp / "cross.db", user_id=OTHER, embed_on_write=False)
        try:
            self.other_target = other.add_book(
                content="她在窗台种了一盆薄荷，每天都记得浇水",
                summary="窗台薄荷每天浇水",
                emotion_tag="开心",
                folder_date="2026-12-01",
                folder_user="乙",
                folder_event="种花",
                mv=55.0,
                status="detail",
                now=T0,
            )
        finally:
            other.close()
        self.probe = lib.add_book(
            content="probe 窗台薄荷每天浇水",
            summary="窗台薄荷每天浇水",
            emotion_tag="好奇",
            folder_date="2026-12-01",
            folder_user=" Probe ",
            folder_event="探针",
            mv=99.0,
            status="detail",
            now=T0,
        )
        self.own_target = lib.add_book(
            content="我桌上也放了一小盆薄荷",
            summary="桌上薄荷",
            emotion_tag="开心",
            folder_date="2026-12-01",
            folder_user="甲",
            folder_event="日常",
            mv=45.0,
            status="detail",
            now=T0,
        )
        _seed_fillers(lib, USER, 1250)
        return lib

    def test_cross_user_shares_coarse_and_keeps_probe_isolation(self) -> None:
        lib = self._make_library()
        lib.cross_user = True
        with mock.patch.dict(
            os.environ,
            {
                "XIAOYU_EXCLUDE_PROBE": "1",
                "XIAOYU_COARSE_TOP": "50",
                "XIAOYU_NO_COARSE": "",
                "XIAOYU_COARSE_NO_LIKE": "",
                "XIAOYU_FTS": "1",
            },
            clear=False,
        ):
            statements: list[str] = []
            lib.conn.set_trace_callback(statements.append)
            try:
                res = lib.retrieve(
                    "薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
                )
            finally:
                lib.conn.set_trace_callback(None)
        hit_ids = {hit.book_id for hit in res.hits}
        self.assertIn(self.other_target["id"], hit_ids)
        self.assertIn(self.own_target["id"], hit_ids)
        self.assertNotIn(self.probe["id"], hit_ids)
        self.assertTrue(all(h.folder_user.strip().lower() != "probe" for h in res.hits))
        self.assertTrue(any("books_fts MATCH" in sql for sql in statements), statements[:5])
        full_scans = [
            sql for sql in statements
            if sql.lstrip().upper().startswith("SELECT * FROM BOOKS WHERE")
            and "ID IN (" not in sql.upper()
            and " LIMIT " not in sql.upper()
        ]
        self.assertEqual(full_scans, [])
        fts_count = lib.conn.execute("SELECT COUNT(*) FROM books_fts").fetchone()[0]
        book_count = lib.conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        self.assertEqual(fts_count, book_count)

    def test_cross_user_coarse_fallback_without_fts(self) -> None:
        lib = self._make_library()
        lib.cross_user = True
        with mock.patch.dict(
            os.environ,
            {
                "XIAOYU_EXCLUDE_PROBE": "1",
                "XIAOYU_COARSE_TOP": "50",
                "XIAOYU_NO_COARSE": "",
                "XIAOYU_COARSE_NO_LIKE": "",
                "XIAOYU_FTS": "0",
            },
            clear=False,
        ):
            statements: list[str] = []
            lib.conn.set_trace_callback(statements.append)
            try:
                res = lib.retrieve(
                    "薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
                )
            finally:
                lib.conn.set_trace_callback(None)
        hit_ids = {hit.book_id for hit in res.hits}
        self.assertIn(self.other_target["id"], hit_ids)
        self.assertNotIn(self.probe["id"], hit_ids)
        self.assertTrue(
            any("id,summary" in sql.replace(" ", "").lower() for sql in statements)
            or any("id, summary" in sql for sql in statements)
        )
        full_scans = [
            sql for sql in statements
            if sql.lstrip().upper().startswith("SELECT * FROM BOOKS WHERE")
            and "ID IN (" not in sql.upper()
            and " LIMIT " not in sql.upper()
        ]
        self.assertEqual(full_scans, [])


class TestVectorCache(_TmpCase):
    @staticmethod
    def _embedding(text: str) -> list[float]:
        if "北极星" in text or "伽马" in text or "阿尔法" in text:
            return [1.0, 0.0]
        if "橘猫" in text or "贝塔" in text:
            return [0.0, 1.0]
        return [0.6, 0.8]

    def _lib(self, name: str) -> LibraryMemory:
        lib = LibraryMemory(
            self.tmp / name,
            user_id=USER,
            embedding_fn=self._embedding,
            embed_on_write=True,
        )
        self.addCleanup(lib.close)
        return lib

    def _book(self, lib: LibraryMemory, name: str, summary: str, event: str) -> dict:
        return lib.add_book(
            content=f"{summary}，这是{name}的正文",
            summary=summary,
            emotion_tag="平静",
            folder_date="2026-12-01",
            folder_user="甲",
            folder_event=event,
            mv=50.0,
            status="detail",
            now=T0,
        )

    def test_inplace_embedding_backfill_invalidates_cache(self) -> None:
        lib = self._lib("backfill.db")
        old = self._book(lib, "甲", "橘猫在晒太阳", "甲事")
        lib.embed_on_write = False
        fresh = self._book(lib, "乙", "北极星挂在夜空", "乙事")
        lib.embed_on_write = True
        self.assertEqual(lib.get_book(fresh["id"])["embedding"], "[]")
        before = lib._vector_candidates([0.0, 1.0], limit=1, probe_excluded=True)
        self.assertEqual(before, [old["id"]])
        cache = lib._vec_cache
        self.assertIsNotNone(cache)
        # 缓存里的向量条目必须是 2 元组 (id, unit_emb)
        self.assertTrue(all(len(entry) == 2 for entry in cache[7]))
        with lib.conn:
            lib.conn.execute(
                "UPDATE books SET embedding = ? WHERE id = ?",
                (json.dumps([1.0, 0.0]), fresh["id"]),
            )
        after = lib._vector_candidates([1.0, 0.0], limit=1, probe_excluded=True)
        self.assertEqual(after, [fresh["id"]])
        self.assertIsNot(lib._vec_cache, cache)
        self.assertNotEqual(lib._vec_cache[:7], cache[:7])
        self.assertEqual(lib._vec_cache[2], 2)  # count_with_emb

    def test_delete_then_insert_same_count_invalidates_cache(self) -> None:
        lib = self._lib("replace.db")
        old = self._book(lib, "甲", "阿尔法星最亮", "甲事")
        self._book(lib, "乙", "贝塔星在旁边", "乙事")
        self.assertEqual(
            lib._vector_candidates([1.0, 0.0], limit=1, probe_excluded=True), [old["id"]]
        )
        cache = lib._vec_cache
        with lib.conn:
            lib.conn.execute("DELETE FROM books WHERE id = ?", (old["id"],))
        fresh = self._book(lib, "丙", "伽马星接替出现", "丙事")
        active = lib.conn.execute(
            "SELECT COUNT(*) FROM books WHERE user_id = ? AND status NOT IN ('suppressed', 'superseded')",
            (USER,),
        ).fetchone()[0]
        self.assertEqual(active, 2)
        after = lib._vector_candidates([1.0, 0.0], limit=1, probe_excluded=True)
        self.assertEqual(after[0], fresh["id"])
        self.assertNotIn(old["id"], after)
        self.assertIsNot(lib._vec_cache, cache)
        self.assertNotEqual(lib._vec_cache[:7], cache[:7])

    def test_status_suppressed_invalidates_cache(self) -> None:
        lib = self._lib("suppressed.db")
        book = self._book(lib, "甲", "北极星最亮", "甲事")
        self.assertEqual(
            lib._vector_candidates([1.0, 0.0], limit=5, probe_excluded=True), [book["id"]]
        )
        with lib.conn:
            lib.conn.execute("UPDATE books SET status = 'suppressed' WHERE id = ?", (book["id"],))
        self.assertEqual(lib._vector_candidates([1.0, 0.0], limit=5, probe_excluded=True), [])

    def test_numpy_matrix_matches_python_and_falls_back_without_numpy(self) -> None:
        lib = self._lib("numpy.db")
        self._book(lib, "甲", "橘猫晒太阳", "甲事")
        self._book(lib, "乙", "贝塔星在旁边", "乙事")
        self._book(lib, "丙", "阿尔法星最亮", "丙事")
        q = [0.6, 0.8]
        np_ids = lib._vector_candidates(q, limit=2, probe_excluded=True)
        cache = lib._vec_cache
        entries = cache[7]
        self.assertTrue(all(len(entry) == 2 for entry in entries))
        q_norm = sum(float(x) * float(x) for x in q) ** 0.5
        q_unit = [float(x) / q_norm for x in q]
        py_ids = LibraryMemory._vector_candidates_python(entries, q_unit, 2, 2)
        self.assertEqual(np_ids, py_ids)
        # 分数误差 < 1e-5（numpy 为可选依赖；CI 未安装时验证纯 Python 路径与显式无 numpy 回退）
        try:
            import numpy as np
        except ImportError:
            np = None

        if np is not None:
            self.assertIsNotNone(lib._vec_np)
            sig, q_dim, ids_arr, mat = lib._vec_np
            q_np = np.asarray(q_unit, dtype=np.float32)
            sims = mat @ q_np
            for i, bid in enumerate(int(x) for x in ids_arr.tolist()):
                unit = dict(entries)[bid]
                py_sim = sum(float(a) * float(b) for a, b in zip(q_unit, unit))
                self.assertLess(abs(float(sims[i]) - py_sim), 1e-5)
        else:
            self.assertIsNone(lib._vec_np)
        # 模拟没有 numpy：平滑回退纯 Python 循环，Top-K 一致
        with mock.patch.dict(sys.modules, {"numpy": None}):
            fallback_ids = lib._vector_candidates(q, limit=2, probe_excluded=True)
        self.assertEqual(fallback_ids, np_ids)


class TestFtsRetrieval(_TmpCase):
    ENV = {
        "XIAOYU_EXCLUDE_PROBE": "1",
        "XIAOYU_COARSE_TOP": "50",
        "XIAOYU_NO_COARSE": "",
        "XIAOYU_COARSE_NO_LIKE": "",
        "XIAOYU_COARSE_NO_BIGRAM": "",
        "XIAOYU_COARSE_NO_VECTOR": "1",
        "XIAOYU_FTS": "1",
    }

    def test_two_char_chinese_terms_hit_with_fts(self) -> None:
        lib = LibraryMemory(self.tmp / "fts.db", user_id=USER, embed_on_write=False)
        self.addCleanup(lib.close)
        targets = {}
        for summary, content, event in (
            ("窗台薄荷长高了", "窗台上那盆薄荷又长高了，叶子很绿", "薄荷"),
            ("暖气片上的橘猫", "橘猫蹲在暖气片上打盹，尾巴垂着", "橘猫"),
            ("读俗世奇人刷子李", "今天读完俗世奇人里的刷子李，真神了", "读书"),
        ):
            targets[summary] = lib.add_book(
                content=content,
                summary=summary,
                emotion_tag="开心",
                folder_date="2026-12-01",
                folder_user="甲",
                folder_event=event,
                mv=60.0,
                status="detail",
                now=T0,
            )
        _seed_fillers(lib, USER, 1250)
        with mock.patch.dict(os.environ, self.ENV, clear=False):
            for query, summary in (
                ("薄荷", "窗台薄荷长高了"),
                ("橘猫", "暖气片上的橘猫"),
                ("俗世奇人", "读俗世奇人刷子李"),
            ):
                ids = lib._fts_candidate_ids(query)
                self.assertIsNotNone(ids, query)
                self.assertIn(targets[summary]["id"], ids, query)
                res = lib.retrieve(
                    query, impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
                )
                hit_ids = {hit.book_id for hit in res.hits}
                self.assertIn(targets[summary]["id"], hit_ids, query)
        fts_count = lib.conn.execute("SELECT COUNT(*) FROM books_fts").fetchone()[0]
        book_count = lib.conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        self.assertEqual(fts_count, book_count)

    def test_readonly_missing_fts_falls_back_to_python_coarse(self) -> None:
        db_path = self.tmp / "nofts.db"
        lib = LibraryMemory(db_path, user_id=USER, embed_on_write=False)
        target = lib.add_book(
            content="窗台上那盆薄荷又长高了",
            summary="窗台薄荷长高了",
            emotion_tag="开心",
            folder_date="2026-12-01",
            folder_user="甲",
            folder_event="薄荷",
            mv=60.0,
            status="detail",
            now=T0,
        )
        _seed_fillers(lib, USER, 1250)
        with mock.patch.dict(os.environ, self.ENV, clear=False):
            self.assertIn(target["id"], lib._fts_candidate_ids("薄荷"))
            with lib.conn:
                lib.conn.execute("DROP TRIGGER IF EXISTS books_fts_ad")
                lib.conn.execute("DROP TRIGGER IF EXISTS books_fts_au")
                lib.conn.execute("DROP TABLE IF EXISTS books_fts")
            lib.conn.commit()
            lib.conn.close()
            ro = sqlite3.connect(
                f"file:{db_path.as_posix()}?mode=ro", uri=True, check_same_thread=False
            )
            ro.row_factory = sqlite3.Row
            lib.conn = ro
            try:
                self.assertIsNone(lib._fts_candidate_ids("薄荷"))
                res = lib.retrieve(
                    "薄荷", impulse=0.0, now=T0, deep=True, roll=0.0, read_only=True
                )
                self.assertIn(target["id"], {hit.book_id for hit in res.hits})
            finally:
                lib.close()
                lib.conn = sqlite3.connect(":memory:")
                lib.conn.row_factory = sqlite3.Row


class TestGrounding(unittest.TestCase):
    OUTSIDE = "西湖音乐喷泉将于今晚八点起暂停开放，请游客提前安排行程。"

    def test_normal_conversation_without_outside_passes(self) -> None:
        self.assertTrue(is_grounded("今天有点累", "今天有点累", ""))
        self.assertTrue(is_grounded("今天有点累", "今天有点累", "西湖音乐喷泉今晚八点暂停开放"))

    def test_external_webpage_fragment_rejected(self) -> None:
        self.assertFalse(
            is_grounded(
                "西湖音乐喷泉今晚八点起暂停开放",
                "今天天气怎么样",
                self.OUTSIDE,
            )
        )

    def test_user_own_repetition_passes(self) -> None:
        own = "网上说西湖音乐喷泉今晚八点起暂停开放，是真的吗"
        self.assertTrue(is_grounded("西湖音乐喷泉今晚八点起暂停开放", own, self.OUTSIDE))
        self.assertTrue(is_grounded("西湖音乐喷泉今晚八点起暂停开放", self.OUTSIDE, self.OUTSIDE))

    def test_blank_or_punctuation_outside_passes(self) -> None:
        self.assertTrue(is_grounded("西湖音乐喷泉今晚八点起暂停开放", "今天天气怎么样", " 。！ \n"))
        self.assertTrue(is_grounded("", "今天天气怎么样", self.OUTSIDE))


class TestDigitalLifeGuard(_TmpCase):
    def _make_life(self, fake_llm):
        from digital_life import DigitalLifeV2

        life = DigitalLifeV2(
            self.tmp / "life.db",
            auto_load=False,
            offline_llm=False,
            llm_fn=fake_llm,
            clock=lambda: T0,
            user_id="conv:guard-test",
            embed_on_write=False,
            rng_seed=7,
        )
        self.addCleanup(life.close)
        return life

    def test_external_page_summary_is_refused_and_reply_unaffected(self) -> None:
        outside = "西湖音乐喷泉将于今晚八点起暂停开放，请游客提前安排行程。"
        reply = (
            "好的。\n"
            '[MEMORY_CONTROL: {"action": "retain", "importance": 5, "decay_rate": 1.0, '
            '"summary": "西湖音乐喷泉今晚八点起暂停开放"}]'
        )
        life = self._make_life(lambda messages: reply)
        life.external.context_for_query = lambda query: outside
        with self.assertLogs("digital_life", level="DEBUG") as captured:
            result = life.chat("这个网页说了什么", retrieval_roll=0.0)
        self.assertEqual(result["reply"], "好的。")
        self.assertIsNone(result["book"])
        self.assertIn("memory_grounding_blocked", result.get("control_errors", []))
        self.assertTrue(any("记忆守卫拒写" in line for line in captured.output))
        self.assertEqual(
            life.library.conn.execute(
                "SELECT COUNT(*) FROM books WHERE summary LIKE '%西湖音乐喷泉%'"
            ).fetchone()[0],
            0,
        )

    def test_normal_memory_and_user_repetition_still_written(self) -> None:
        outside = "西湖音乐喷泉将于今晚八点起暂停开放，请游客提前安排行程。"
        replies = iter([
            '嗯。\n[MEMORY_CONTROL: {"action": "retain", "importance": 5, "decay_rate": 1.0, '
            '"summary": "用户今天心情很好，笑了很久"}]',
            '是的。\n[MEMORY_CONTROL: {"action": "retain", "importance": 5, "decay_rate": 1.0, '
            '"summary": "西湖音乐喷泉今晚八点起暂停开放"}]',
        ])
        life = self._make_life(lambda messages: next(replies))
        life.external.context_for_query = lambda query: ""
        first = life.chat("我今天心情很好，笑了很久", retrieval_roll=0.0)
        self.assertIsNotNone(first["book"])
        self.assertEqual(first["book"]["summary"], "用户今天心情很好，笑了很久")
        life.external.context_for_query = lambda query: outside
        second = life.chat("网上说西湖音乐喷泉今晚八点起暂停开放，是真的吗", retrieval_roll=0.0)
        self.assertIsNotNone(second["book"])
        self.assertEqual(second["book"]["summary"], "西湖音乐喷泉今晚八点起暂停开放")


if __name__ == "__main__":
    unittest.main()
