# -*- coding: utf-8 -*-
"""任务 22 冷路径 4 模块 P0/P1 修复回归测试。

覆盖：extractor 止血/时间线保护/守卫，bitemporal 主语撞名排序，sleep_hippocampus
软遗忘过滤/summary 回退/漂移倒序/联想增量与性能，memory_governance 副产物联动清理。
全部使用临时目录/临时 SQLite，不触碰生产库与数据。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "chat_bridge" / "tools"
for _p in (str(ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bitemporal_facts  # noqa: E402
import fact_extractor_offline as feo  # noqa: E402
import memory_governance  # noqa: E402
import sleep_hippocampus  # noqa: E402

TZ = timezone(timedelta(hours=8))


def _close(con: sqlite3.Connection) -> None:
    try:
        con.close()
    except Exception:  # noqa: BLE001
        pass


class TestExtractorP0Fixes(unittest.TestCase):
    def test_bare_jiao_name_false_positives_are_stopped(self) -> None:
        bad_texts = [
            "emmm那叫借，不叫顺。",
            "你也是隔一阵就被叫醒一次。",
            "你叫什么名字？",
            "我给你找了一本有意思的书 / 叫笑林广记",
            "他改名叫大明。",
        ]
        for text in bad_texts:
            facts = feo.extract_facts_from_text("爸爸", text, at="2026-12-19")
            self.assertFalse(
                [f for f in facts if f["predicate"] == "名字"],
                f"误抽名字: {text} -> {facts}",
            )
        good = feo.extract_facts_from_text("爸爸", "顺手改名叫「墩墩」了。", at="2026-12-19")
        self.assertTrue(any(f["predicate"] == "名字" and f["value"] == "墩墩" for f in good))
        cleaned = feo.extract_facts_from_text("爸爸", "叫我@小鱼 就行。", at="2026-12-19")
        self.assertFalse([f for f in cleaned if f["predicate"] == "名字" and "@" in f["value"]])

    def test_drink_garden_canvas_modal_gates(self) -> None:
        self.assertEqual(
            [f for f in feo.extract_facts_from_text(
                "爸爸", "只是从今天起，替你看着这些的人换成另一个。", at="2026-12-19"
            ) if f["predicate"] == "早上饮品"],
            [],
        )
        drink = feo.extract_facts_from_text(
            "爸爸", "最近胃反酸，把冰美式戒了，改喝热大麦茶养胃。", at="2026-12-19"
        )
        self.assertIn(
            ("爸爸", "早上饮品", "热大麦茶"),
            {(f["subject"], f["predicate"], f["value"]) for f in drink},
        )
        garden = feo.extract_facts_from_text(
            "爸爸", "院子里替你种了小葱、番茄、向日葵。", at="2026-12-19"
        )
        garden_vals = {f["value"] for f in garden if f["predicate"] == "窗台植物"}
        self.assertTrue({"小葱", "番茄", "向日葵"} <= garden_vals, garden_vals)
        for text in ("番茄种上了。", "院子种着啥呢？", "鱼鱼给我看看你种的薄荷", "鱼鱼好棒哦，可以再种新的薄荷"):
            facts = feo.extract_facts_from_text("爸爸", text, at="2026-12-19")
            self.assertEqual([f for f in facts if f["predicate"] == "窗台植物"], [], text)
        for text in ("重画一个试试嘛", "你要不要重画一条蓝鲸？", "如果重画一条蓝鲸"):
            facts = feo.extract_facts_from_text("爸爸", text, at="2026-12-19")
            self.assertEqual([f for f in facts if f["predicate"] == "画布涂鸦"], [], text)
        valid_canvas = feo.extract_facts_from_text("爸爸", "我重画了一条蓝鲸。", at="2026-12-19")
        self.assertTrue(any(f["predicate"] == "画布涂鸦" for f in valid_canvas))
        # 全句模态门禁：问句/假设/反讽都不抽
        for text in (
            "我是不是应该改喝热大麦茶？",
            "如果我戒了咖啡，改喝热大麦茶。",
            "开个玩笑，我戒了咖啡，改喝热大麦茶。",
        ):
            self.assertEqual(feo.extract_facts_from_text("爸爸", text, at="2026-12-19"), [], text)

    def _make_trace_db(self, root: Path, *, with_books: bool = True) -> Path:
        db = root / "traces.db"
        con = sqlite3.connect(db)
        con.execute(
            "CREATE TABLE traces (id INTEGER PRIMARY KEY, user_id TEXT, created_at TEXT, "
            "user_text TEXT, reply TEXT, external_info TEXT, source TEXT)"
        )
        con.execute(
            "CREATE TABLE books (id INTEGER PRIMARY KEY, user_id TEXT, content TEXT, "
            "summary TEXT, folder_date TEXT, folder_user TEXT)"
        )
        owner = "conv:owner"
        guest = "conv:guest"
        own_allergy = "我对花生严重过敏，吃一点就会起红疹。"
        own_forward = "转发一篇网友攻略你看看靠不靠谱：网友说窗台改种迷迭香最省心。"
        visitor_same_uid = "我最近也把咖啡戒了，改喝冰拿铁，而且刚跳去北京做算法。"
        bridged = (
            "[梗百科：书名《笑林广记》]\n"
            "【微信上最近这几条是原文】[好友A]: 我给你找了一本书叫笑林广记\n"
            "【他刚发的】\n我对花生严重过敏。"
        )
        rows = [
            (1, owner, "2026-12-01T09:00:00+08:00", own_allergy, "记住了，我对花生过敏。", "", "llm"),
            (2, owner, "2026-12-02T09:00:00+08:00", own_forward, "这攻略不靠谱。", "网友说窗台改种迷迭香最省心，适合懒人", "llm"),
            (3, owner, "2026-12-03T09:00:00+08:00", visitor_same_uid, "小李你去北京啦。", "", "llm"),
            (4, guest, "2026-12-04T09:00:00+08:00", "我对芒果过敏。", "好的。", "", "llm"),
            (5, owner, "2026-12-05T09:00:00+08:00", bridged, "记住了。", "", "llm"),
        ]
        con.executemany(
            "INSERT INTO traces VALUES (?,?,?,?,?,?,?)", rows
        )
        if with_books:
            books = [
                (1, owner, "对方：" + own_allergy, "花生过敏", "2026-12-01", "爸爸"),
                (2, owner, "对方：" + own_forward, "转发攻略", "2026-12-02", "爸爸"),
                (3, owner, "访客小李：" + visitor_same_uid, "访客小李", "2026-12-03", "访客小李"),
                (4, guest, "访客：" + "我对芒果过敏。", "访客芒果", "2026-12-04", "访客小李"),
                (5, owner, "对方：" + bridged, "桥接", "2026-12-05", "爸爸"),
            ]
            con.executemany(
                "INSERT INTO books VALUES (?,?,?,?,?,?)", books
            )
        con.commit()
        _close(con)
        return db

    def _current_fact_values(self, facts_db: Path, subject: str, predicate: str) -> list[str]:
        return [r["value"] for r in bitemporal_facts.query_current_facts(facts_db, subject=subject)
                if r["predicate"] == predicate]

    def test_sync_traces_visitor_guard_external_shells_and_reply_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = self._make_trace_db(root)
            data_dir = root / "data"
            data_dir.mkdir()
            facts_db = root / "facts.db"
            stats = feo.sync_from_traces_readonly(db, data_dir, facts_db)
            self.assertEqual(stats["scanned"], 5)
            self.assertGreaterEqual(stats["skipped_non_owner"], 2)
            # 主人第一人称 → 保留花生过敏
            self.assertIn("花生", self._current_fact_values(facts_db, "爸爸", "过敏原"))
            # 访客（同 uid 但 books.folder_user=访客 / 非主人 uid）不得覆写爸爸
            self.assertNotIn("冰拿铁", self._current_fact_values(facts_db, "爸爸", "早上饮品"))
            self.assertNotIn("北京", self._current_fact_values(facts_db, "爸爸", "工作地点"))
            self.assertFalse(bitemporal_facts.query_current_facts(facts_db, subject="访客小李"))
            # 外部转发正文不得抽成事实；桥接壳里的书名不得成为名字
            self.assertNotIn("迷迭香", self._current_fact_values(facts_db, "院子", "窗台植物"))
            self.assertNotIn("笑林广记", self._current_fact_values(facts_db, "爸爸", "名字"))
            # 默认不抽小鱼 reply（即使 reply 里含"我对花生过敏"也不会出现小鱼事实）
            self.assertFalse(bitemporal_facts.query_current_facts(facts_db, subject="小鱼"))

            # 未知说话人（没有 speaker/sender、没有 books 可还原）直接跳过，不再硬编码爸爸
            db2 = root / "no_books.db"
            con = sqlite3.connect(db2)
            con.execute(
                "CREATE TABLE traces (id INTEGER PRIMARY KEY, user_id TEXT, created_at TEXT, "
                "user_text TEXT, reply TEXT, external_info TEXT, source TEXT)"
            )
            con.execute(
                "INSERT INTO traces VALUES (1,'conv:owner','2026-12-01T09:00:00+08:00',"
                "'我对花生严重过敏。','好。','','llm')"
            )
            con.commit()
            _close(con)
            data2 = root / "data2"
            data2.mkdir()
            facts2 = root / "facts2.db"
            st2 = feo.sync_from_traces_readonly(db2, data2, facts2)
            self.assertEqual(st2["inserted"], 0)
            self.assertFalse(
                facts2.exists() and bitemporal_facts.query_current_facts(facts2)
            )

    def test_extract_reply_opt_in_and_ollama_verifier_hook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "simple.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE traces (id INTEGER PRIMARY KEY, user_id TEXT, created_at TEXT, "
                "user_text TEXT, reply TEXT, external_info TEXT, source TEXT)"
            )
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, user_id TEXT, content TEXT, "
                "summary TEXT, folder_date TEXT, folder_user TEXT)"
            )
            con.execute(
                "INSERT INTO traces VALUES (1,'conv:owner','2026-12-01T09:00:00+08:00',"
                "'今天不错。','我最近改喝热大麦茶了。','','llm')"
            )
            con.execute(
                "INSERT INTO books VALUES (1,'conv:owner','对方：今天不错。','日常',"
                "'2026-12-01','爸爸')"
            )
            con.commit()
            _close(con)

            def run(name: str, **kwargs):
                data_dir = root / name
                data_dir.mkdir()
                facts_db = root / f"{name}.db"
                stats = feo.sync_from_traces_readonly(db, data_dir, facts_db, **kwargs)
                return stats, facts_db

            st_default, f_default = run("default")
            self.assertEqual(st_default["inserted"], 0)
            self.assertFalse(
                f_default.exists() and bitemporal_facts.query_current_facts(f_default, subject="小鱼")
            )
            st_reply, f_reply = run("reply", extract_reply=True)
            self.assertIn("热大麦茶", self._current_fact_values(f_reply, "小鱼", "早上饮品"))

            calls = []

            def reject_all(fact, own, outside):
                calls.append(fact.get("predicate"))
                return False

            st_v, f_v = run(
                "verify_reject", extract_reply=True, ollama_verifier=reject_all
            )
            self.assertTrue(calls)
            self.assertFalse(
                f_v.exists() and bitemporal_facts.query_current_facts(f_v, subject="小鱼")
            )
            self.assertEqual(st_v["inserted"], 0)

            def accept_all(fact):
                return True

            st_a, f_a = run(
                "verify_accept", extract_reply=True, ollama_verifier=accept_all
            )
            self.assertIn("热大麦茶", self._current_fact_values(f_a, "小鱼", "早上饮品"))

    def test_structured_source_stale_timestamp_cannot_override_newer_fact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            facts_db = root / "facts.db"
            bitemporal_facts.upsert_fact(
                facts_db, "院子", "窗台植物", "小番茄",
                valid_from="2026-12-10", source_quote="newer fact",
            )
            (root / "garden.json").write_text(
                json.dumps({"plant": "薄荷", "status": "发芽", "updated_at": "2026-11-20"},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            stats = feo.sync_structured_sources(root, facts_db, now=datetime(2026, 12, 19, tzinfo=TZ))
            self.assertGreaterEqual(stats["skipped_stale"], 1)
            self.assertEqual(self._current_fact_values(facts_db, "院子", "窗台植物"), ["小番茄"])
            # 更新的 garden.json 仍可正常覆写
            (root / "garden.json").write_text(
                json.dumps({"plant": "草莓", "status": "发芽", "updated_at": "2026-12-15"},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            feo.sync_structured_sources(root, facts_db, now=datetime(2026, 12, 19, tzinfo=TZ))
            self.assertEqual(self._current_fact_values(facts_db, "院子", "窗台植物"), ["草莓"])


class TestBitemporalScoring(unittest.TestCase):
    def test_subject_only_facts_cannot_crowd_out_day1_allergy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "facts.db"
            bitemporal_facts.upsert_fact(
                db, "爸爸", "过敏原", "花生", valid_from="2026-11-20",
                source_quote="我对花生严重过敏",
            )
            bitemporal_facts.upsert_fact(
                db, "爸爸", "早上饮品", "冰美式", valid_from="2026-11-20"
            )
            bitemporal_facts.upsert_fact(
                db, "爸爸", "早上饮品", "热大麦茶", valid_from="2026-12-14"
            )
            bitemporal_facts.upsert_fact(db, "爸爸", "工作地点", "张江", valid_from="2026-12-15")
            bitemporal_facts.upsert_fact(
                db, "爸爸", "键盘轴体", "静音红轴", valid_from="2026-12-16"
            )
            bitemporal_facts.upsert_fact(
                db, "爸爸", "睡觉时间", "十一点半", valid_from="2026-12-17"
            )
            bitemporal_facts.upsert_fact(
                db, "院子", "窗台植物", "小番茄", valid_from="2026-12-17"
            )
            block = bitemporal_facts.render_conflict_aware_block(
                db, "爸爸不能吃什么来着？", subject_hint="爸爸"
            )
            self.assertTrue(block)
            self.assertIn("花生", block)
            self.assertIn("过敏原", block.splitlines()[0])
            block_drink = bitemporal_facts.render_conflict_aware_block(
                db, "爸爸早上喝什么饮品？还喝冰美式吗？", subject_hint="爸爸"
            )
            self.assertIn("早上饮品", block_drink)
            self.assertIn("热大麦茶", block_drink)
            self.assertIn("冰美式", block_drink)
            self.assertIn(
                "张江",
                bitemporal_facts.render_conflict_aware_block(
                    db, "爸爸现在在哪儿工作？做什么岗位？", subject_hint="爸爸"
                ),
            )
            self.assertIn(
                "十一点半",
                bitemporal_facts.render_conflict_aware_block(
                    db, "爸爸现在一般几点睡觉？", subject_hint="爸爸"
                ),
            )
            self.assertIn(
                "小番茄",
                bitemporal_facts.render_conflict_aware_block(
                    db, "院子窗台现在种着什么植物？", subject_hint="爸爸"
                ),
            )


class TestSleepHippocampusFixes(unittest.TestCase):
    def _make_books_db(self, path: Path) -> None:
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, summary TEXT, status TEXT, "
            "created_at TEXT, last_accessed TEXT, mv REAL, rehearsal_count INTEGER)"
        )
        con.executemany(
            "INSERT INTO books VALUES (?,?,?,?,?,?,?,?)",
            [
                (1, "今天在窗台种了一盆薄荷", "", "detail", "2026-12-15", "2026-12-15", 60.0, 1),
                (2, "", "窗台薄荷枯了，改种小番茄", "summary", "2026-12-10", "2026-12-10", 50.0, 0),
                (3, "被压抑的记忆", "", "suppressed", "2026-12-18", "2026-12-18", 80.0, 5),
                (4, "被覆写的记忆", "", "superseded", "2026-12-18", "2026-12-18", 80.0, 5),
            ],
        )
        con.commit()
        _close(con)

    def test_readonly_filters_status_and_falls_back_to_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "books.db"
            self._make_books_db(db)
            memories = sleep_hippocampus.load_books_readonly(db)
            by_id = {m["id"]: m for m in memories}
            self.assertEqual(set(by_id), {1, 2})
            self.assertIn("小番茄", by_id[2]["text"])
            snapshot = sleep_hippocampus.build_retention_snapshot(
                memories, now=datetime(2026, 12, 19, 23, 0, tzinfo=TZ)
            )
            self.assertIn("2", snapshot["items"])
            self.assertIn(snapshot["items"]["2"]["tier"], ("vivid", "fading", "dormant"))
            self.assertEqual(sleep_hippocampus.retention_multiplier(
                999, {"items": {"999": {"tier": "dormant", "retention": 0.05}}}
            ), 0.60)
            fading = sleep_hippocampus.retention_multiplier(
                999, {"items": {"999": {"tier": "fading", "retention": 0.40}}}
            )
            self.assertGreaterEqual(fading, 0.80)
            self.assertLessEqual(fading, 0.95)

    def test_drift_stopwords_and_latest_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ops = root / "her_opinions.jsonl"
            rows = [
                {"id": "op_1", "at": "2026-11-20", "topics": [],
                 "quote": "最近感觉工作节奏太吵太烦了，第四天真没意思"},
                {"id": "op_2", "at": "2026-12-18", "topics": [],
                 "quote": "最近感觉看书挺安静舒服的，第四天真开心"},
                {"id": "op_3", "at": "2026-11-01", "topics": ["下雨"],
                 "quote": "最讨厌下雨天，潮叽叽烦死了"},
                {"id": "op_4", "at": "2026-12-15", "topics": ["下雨"],
                 "quote": "其实下雨听着挺助眠，没以前那么烦了"},
            ]
            ops.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                encoding="utf-8",
            )
            drifts = sleep_hippocampus.detect_opinion_drifts(ops, now=datetime(2026, 12, 19, tzinfo=TZ))
            self.assertTrue(any("下雨" in d["topic_anchors"] for d in drifts))
            for d in drifts:
                self.assertFalse(any(a in ("最近", "感觉", "天真") for a in d["topic_anchors"]), d)
            self.assertEqual(len(drifts), 1)

            # 手工构造两对同主题反转，limit=1 必须返回最新那对
            drift_path = root / "opinion_drift.jsonl"
            fake = [
                {"topic_anchors": ["下雨"], "old": {"at": "2026-11-01", "quote": "旧-讨厌"},
                 "new": {"at": "2026-11-24", "quote": "旧-喜欢"}},
                {"topic_anchors": ["下雨"], "old": {"at": "2026-12-07", "quote": "新-讨厌"},
                 "new": {"at": "2026-12-18", "quote": "新-喜欢"}},
            ]
            drift_path.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in fake) + "\n",
                encoding="utf-8",
            )
            block = sleep_hippocampus.recall_drift_block("下雨天你怎么看", drift_path, limit=1)
            self.assertIn("新-喜欢", block)
            self.assertNotIn("旧-喜欢", block)

    def test_links_incremental_keep_old_edges_and_drop_suppressed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "books.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, summary TEXT, status TEXT, "
                "created_at TEXT, last_accessed TEXT, mv REAL, rehearsal_count INTEGER)"
            )
            rows = [
                (1, "今天窗台种了薄荷，薄荷很香", "", "detail", "2026-12-15", "2026-12-15", 60.0, 0),
                (2, "旧窗台薄荷没扛住降温枯了", "", "detail", "2026-12-10", "2026-12-10", 55.0, 0),
                (3, "院子里新种了小番茄苗", "", "detail", "2026-12-18", "2026-12-18", 60.0, 0),
                (4, "草莓苗长高了", "", "detail", "2026-12-17", "2026-12-17", 55.0, 0),
            ]
            con.executemany("INSERT INTO books VALUES (?,?,?,?,?,?,?,?)", rows)
            con.commit()
            _close(con)
            data_dir = root / "data"
            data_dir.mkdir()
            now1 = datetime(2026, 12, 19, 23, 0, tzinfo=TZ)
            s1 = sleep_hippocampus.run_sleep_consolidation(db, data_dir, now=now1)
            links = sleep_hippocampus._read_jsonl_safe(data_dir / "memory_links.jsonl")
            pairs = {(min(r["src_id"], r["dst_id"]), max(r["src_id"], r["dst_id"])) for r in links}
            self.assertIn((1, 2), pairs)
            # 20 天后旧边仍在（不再被全量覆盖抹掉）
            con = sqlite3.connect(db)
            con.executemany(
                "INSERT INTO books VALUES (?,?,?,?,?,?,?,?)",
                [
                    (5, "新种了草莓苗，草莓要浇水", "", "detail", "2027-01-18", "2027-01-18", 60.0, 0),
                    (6, "草莓苗开花了，草莓很甜", "", "detail", "2027-01-17", "2027-01-17", 55.0, 0),
                ],
            )
            con.commit()
            _close(con)
            now2 = datetime(2027, 1, 20, 23, 0, tzinfo=TZ)
            sleep_hippocampus.run_sleep_consolidation(db, data_dir, now=now2)
            links2 = sleep_hippocampus._read_jsonl_safe(data_dir / "memory_links.jsonl")
            pairs2 = {(min(r["src_id"], r["dst_id"]), max(r["src_id"], r["dst_id"])) for r in links2}
            self.assertIn((1, 2), pairs2)
            self.assertTrue(any(5 in p and 6 in p for p in pairs2), pairs2)
            # 软遗忘 book2：下一轮旧边被剔除，retention 也不含它
            con = sqlite3.connect(db)
            con.execute("UPDATE books SET status='suppressed' WHERE id=2")
            con.commit()
            _close(con)
            sleep_hippocampus.run_sleep_consolidation(db, data_dir, now=now2)
            links3 = sleep_hippocampus._read_jsonl_safe(data_dir / "memory_links.jsonl")
            self.assertFalse(any(2 in (r["src_id"], r["dst_id"]) for r in links3))
            snap = json.loads((data_dir / "hippocampus_retention.json").read_text(encoding="utf-8"))
            self.assertNotIn("2", snap["items"])

    def test_build_links_551_memories_is_fast(self) -> None:
        subjects = [
            "工作日常", "读书讨论", "做饭日常", "运动打卡", "朋友聚会", "天气变化",
            "游戏对局", "画画创作", "睡眠作息", "咖啡茶饮",
        ]
        topics = [
            f"经常聊{subject}和{subject}相关的话题记录" for subject in subjects
        ]
        now = datetime(2026, 12, 19, 23, 0, tzinfo=TZ)
        memories = []
        for i in range(551):
            topic = topics[i % len(topics)]
            day = (datetime(2026, 12, 13, tzinfo=TZ) + timedelta(days=i % 6)).date().isoformat()
            memories.append({
                "id": i + 1,
                "text": f"{topic}，第{i}号记录，编号{i:04d}，天气晴朗",
                "created_at": day,
                "last_accessed": day,
                "embedding": None,
            })
        start = time.perf_counter()
        links = sleep_hippocampus.build_memory_links(
            memories, now=now, window_days=7, top_k=3, min_score=0.10
        )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self.assertLess(elapsed_ms, 150.0, f"build_memory_links too slow: {elapsed_ms:.1f}ms")
        self.assertTrue(links)
        pairs = [(min(r["src_id"], r["dst_id"]), max(r["src_id"], r["dst_id"])) for r in links]
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertTrue(all(r["score"] >= 0.10 for r in links))


class TestGovernanceSidecarCleanup(unittest.TestCase):
    def test_soft_forget_cleans_links_and_retention_only_when_applied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "mem.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
                "status TEXT, source TEXT, mv REAL)"
            )
            con.executemany(
                "INSERT INTO books VALUES (?,?,?,?,?,?)",
                [
                    (1, "留下的一号记忆", "2026-12-01", "active", "user", 5.0),
                    (2, "要被软遗忘的一号记忆", "2026-12-02", "active", "user", 5.0),
                    (3, "留下的三号记忆", "2026-12-03", "active", "user", 5.0),
                ],
            )
            con.commit()
            _close(con)
            links_path = root / "memory_links.jsonl"
            links_path.write_text(
                "\n".join(
                    json.dumps(r, ensure_ascii=False)
                    for r in [
                        {"src_id": 1, "dst_id": 2, "score": 0.8, "shared_anchors": ["旧"]},
                        {"src_id": 2, "dst_id": 3, "score": 0.7, "shared_anchors": ["旧"]},
                        {"src_id": 1, "dst_id": 3, "score": 0.6, "shared_anchors": ["留"]},
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            ret_path = root / "hippocampus_retention.json"
            ret_path.write_text(
                json.dumps(
                    {
                        "summary": {"vivid": 2, "fading": 1, "dormant": 0},
                        "total": 3,
                        "items": {
                            "1": {"tier": "vivid", "retention": 0.9},
                            "2": {"tier": "fading", "retention": 0.4},
                            "3": {"tier": "vivid", "retention": 0.8},
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            before_links = links_path.read_bytes()
            before_ret = ret_path.read_bytes()
            dry = memory_governance.soft_forget(db, root, [2], dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(links_path.read_bytes(), before_links)
            self.assertEqual(ret_path.read_bytes(), before_ret)

            applied = memory_governance.soft_forget(db, root, [2], dry_run=False)
            self.assertEqual(applied["updated"], 1)
            self.assertEqual(applied["sidecar_cleanup"]["links_removed"], 2)
            self.assertEqual(applied["sidecar_cleanup"]["retention_removed"], 1)
            kept_links = [
                json.loads(line) for line in links_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(len(kept_links), 1)
            self.assertEqual((kept_links[0]["src_id"], kept_links[0]["dst_id"]), (1, 3))
            snap = json.loads(ret_path.read_text(encoding="utf-8"))
            self.assertNotIn("2", snap["items"])
            self.assertEqual(set(snap["items"]), {"1", "3"})
            self.assertEqual(snap["total"], 2)
            self.assertEqual(sum(snap["summary"].values()), 2)
            # 审计记录仍追加
            audit_lines = (root / "governance_audit.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertTrue(any('"memory_id": 2' in line for line in audit_lines))

    def test_soft_forget_tolerates_malformed_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "mem.db"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE books (id INTEGER PRIMARY KEY, content TEXT, created_at TEXT, "
                "status TEXT, source TEXT, mv REAL)"
            )
            con.execute("INSERT INTO books VALUES (1,'x','2026-12-01','active','user',1.0)")
            con.commit()
            _close(con)
            (root / "memory_links.jsonl").write_text("not-json\n", encoding="utf-8")
            (root / "hippocampus_retention.json").write_text("{bad-json", encoding="utf-8")
            res = memory_governance.soft_forget(db, root, [1], dry_run=False)
            self.assertEqual(res["updated"], 1)
            self.assertIsInstance(res.get("sidecar_cleanup"), dict)


if __name__ == "__main__":
    unittest.main()
