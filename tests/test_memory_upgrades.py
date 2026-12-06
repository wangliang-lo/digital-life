# -*- coding: utf-8 -*-
"""公开版 memory.py 升级回归：read_only、exclude_probe、TF 饱和与两阶段粗筛。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import GHOST_TTL_DAYS  # noqa: E402
from memory import LibraryMemory  # noqa: E402

USER = "conv:publish-upgrade-test"


def test_publish_read_only_and_exclude_probe(tmp_path, monkeypatch):
    monkeypatch.delenv("XIAOYU_EXCLUDE_PROBE", raising=False)
    db_path = tmp_path / "pub.db"
    t0 = datetime(2026, 11, 1, 10, 0, 0)
    t1 = datetime(2026, 12, 6, 18, 0, 0)
    lib = LibraryMemory(db_path=str(db_path), user_id=USER)
    try:
        lib.add_book(
            content="我们在银杏树下捡了两片叶子",
            summary="银杏树下捡叶子",
            emotion_tag="开心",
            folder_date="2026-11-01",
            folder_user="小满",
            folder_event="散步",
            mv=50.0,
            status="detail",
            now=t0,
        )
        ghost = lib.add_book(
            content="过期幽灵记忆",
            summary="过期幽灵",
            emotion_tag="平静",
            folder_date="2026-10-01",
            folder_user="小满",
            folder_event="日常",
            mv=5.0,
            status="detail",
            now=t0 - timedelta(days=GHOST_TTL_DAYS + 5),
        )
        lib.conn.execute(
            "UPDATE books SET status='ghost', last_accessed=? WHERE id=?",
            ((t0 - timedelta(days=GHOST_TTL_DAYS + 5)).isoformat(timespec="seconds"), ghost["id"]),
        )
        lib.add_book(
            content="probe 测试银杏树下捡叶子",
            summary="probe 银杏树下捡叶子",
            emotion_tag="好奇",
            folder_date="2026-12-01",
            folder_user=" Probe ",
            folder_event="日常",
            mv=95.0,
            status="detail",
            now=t0,
        )
        lib.conn.commit()
        before = db_path.read_bytes()

        res_ro = lib.retrieve("银杏树下", impulse=0.0, now=t1, roll=0.0, read_only=True)
        assert any("银杏树下" in h.summary for h in res_ro.hits)
        assert all(h.folder_user.strip().lower() != "probe" for h in res_ro.hits)
        assert db_path.read_bytes() == before

        res_probe = lib.retrieve("银杏树下", impulse=0.0, now=t1, roll=0.0, read_only=True, exclude_probe=False)
        assert any(h.folder_user.strip().lower() == "probe" for h in res_probe.hits)

        lib.retrieve("银杏树下", impulse=0.0, now=t1, roll=0.0, read_only=False)
        remaining = lib.conn.execute("SELECT COUNT(*) FROM books WHERE status='ghost'").fetchone()[0]
        assert remaining == 0
    finally:
        lib.close()


def test_publish_tf_saturation_and_two_stage_coarse(tmp_path, monkeypatch):
    monkeypatch.delenv("XIAOYU_NO_COARSE", raising=False)
    monkeypatch.delenv("XIAOYU_COARSE_NO_LIKE", raising=False)
    db_path = tmp_path / "coarse.db"
    t0 = datetime(2026, 12, 2, 12, 0, 0)
    lib = LibraryMemory(db_path=str(db_path), user_id=USER)
    try:
        spam = " ".join(["小满: 小鱼 oi"] * 10)
        spam_book = lib.add_book(
            content=f"小满说：{spam}",
            summary=f"小满说：{spam[:36]}",
            emotion_tag="平静",
            folder_date="2026-11-07",
            folder_user="小满",
            folder_event="日常",
            mv=100.0,
            status="detail",
            now=t0,
        )
        target_book = lib.add_book(
            content="小满说：中午好，昨晚《我与地坛》读到第63章",
            summary="小满说：昨晚《我与地坛》读到第63章",
            emotion_tag="平静",
            folder_date="2026-11-20",
            folder_user="小满",
            folder_event="日常",
            mv=35.0,
            status="detail",
            now=t0,
        )
        needle = lib.add_book(
            content="那天把一片银杏叶标本夹在笔记本第三页",
            summary="那天发生了一件普通的小事",
            emotion_tag="平静",
            folder_date="2026-11-21",
            folder_user="林汐",
            folder_event="日常",
            mv=40.0,
            status="detail",
            now=t0,
        )
        # Seed >= 1200 rows to cross coarse threshold (max(400*3, 1200))
        fillers = [
            (
                USER,
                f"普通填充内容编号{i}",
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
                t0.isoformat(timespec="seconds"),
                t0.isoformat(timespec="seconds"),
            )
            for i in range(1250)
        ]
        with lib.conn:
            lib.conn.executemany(
                "INSERT INTO books(user_id, content, summary, emotion_tag, folder_date, "
                "folder_user, folder_event, mv, decay_rate, ghost_hits, embedding, status, "
                "unresolved, last_mentioned, origin, source_id, version, created_at, last_accessed) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                fillers,
            )

        r_tf = lib.retrieve("小满昨晚我与地坛第63章", impulse=0.0, now=t0, deep=True, roll=0.0, read_only=True)
        assert r_tf.hits and r_tf.hits[0].book_id == target_book["id"]
        assert r_tf.hits[0].book_id != spam_book["id"]

        r_like = lib.retrieve("银杏叶标本", impulse=0.0, now=t0, deep=True, roll=0.0, read_only=True)
        assert any(h.book_id == needle["id"] for h in r_like.hits)
    finally:
        lib.close()


def test_publish_coarse_excludes_probe_and_escapes_like_and_restores_state(tmp_path, monkeypatch):
    monkeypatch.delenv("XIAOYU_EXCLUDE_PROBE", raising=False)
    monkeypatch.delenv("XIAOYU_NO_COARSE", raising=False)
    monkeypatch.delenv("XIAOYU_COARSE_NO_LIKE", raising=False)
    monkeypatch.setenv("XIAOYU_COARSE_TOP", "50")
    db_path = tmp_path / "coarse_p1.db"
    t0 = datetime(2026, 12, 2, 12, 0, 0)
    lib = LibraryMemory(db_path=str(db_path), user_id=USER)
    try:
        target = lib.add_book(
            content="蓝色玻璃珠藏在铁盒子里",
            summary="蓝色玻璃珠铁盒子",
            emotion_tag="平静",
            folder_date="2026-12-01",
            folder_user="小满",
            folder_event="日常",
            mv=45.0,
            status="detail",
            now=t0,
        )
        pct = lib.add_book(
            content="充电刚好到100%电量",
            summary="普通记录甲",
            emotion_tag="平静",
            folder_date="2026-12-01",
            folder_user="小满",
            folder_event="日常",
            mv=40.0,
            status="detail",
            now=t0,
        )
        pct_false = lib.add_book(
            content="充电刚好到100X电量",
            summary="普通记录乙",
            emotion_tag="平静",
            folder_date="2026-12-01",
            folder_user="小满",
            folder_event="日常",
            mv=95.0,
            status="detail",
            now=t0,
        )
        rows = [
            (
                USER,
                f"probe 蓝色玻璃珠 噪声{i}",
                f"probe 蓝色玻璃珠铁盒子 {i}",
                "平静",
                "2026-12-01",
                "probe",
                "日常",
                99.0,
                1.0,
                0,
                "[]",
                "detail",
                0,
                "",
                "test",
                "",
                1,
                t0.isoformat(timespec="seconds"),
                t0.isoformat(timespec="seconds"),
            )
            for i in range(120)
        ] + [
            (
                USER,
                f"普通填充内容编号{i}",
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
                t0.isoformat(timespec="seconds"),
                t0.isoformat(timespec="seconds"),
            )
            for i in range(1250)
        ]
        with lib.conn:
            lib.conn.executemany(
                "INSERT INTO books(user_id, content, summary, emotion_tag, folder_date, "
                "folder_user, folder_event, mv, decay_rate, ghost_hits, embedding, status, "
                "unresolved, last_mentioned, origin, source_id, version, created_at, last_accessed) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )

        res_probe = lib.retrieve("蓝色玻璃珠铁盒子", impulse=0.0, now=t0, deep=True, roll=0.0, read_only=True)
        assert any(h.book_id == target["id"] for h in res_probe.hits)
        assert all(h.folder_user.strip().lower() != "probe" for h in res_probe.hits)

        lib._token_df = {"保存": 3}
        lib._token_total = 19
        res_pct = lib.retrieve("100%", impulse=0.0, now=t0, deep=True, roll=0.0, read_only=True)
        hit_ids = {h.book_id for h in res_pct.hits}
        assert pct["id"] in hit_ids
        assert pct_false["id"] not in hit_ids
        assert lib._token_df == {"保存": 3}
        assert lib._token_total == 19
    finally:
        lib.close()
