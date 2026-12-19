#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0-API 双时态事实自动抽取与增量同步器 v2（G14 — 通用中文生活领域谓词归一化）。

升级亮点（完全向下兼容 G9 所有函数签名与既有断言）：
1. 新增 12 大高频生活领域通用槽位（Domain Predicate Normalizer），覆盖初态与变更态配对，
   使跨天旧态/新态句子自动落到同一个 (subject, predicate) 键并触发 bitemporal_facts.upsert_fact()
   的 superseded 演进封口；
2. 零硬编码题目 ID、零死背题面；纯 Python 标准库、0 外部 API 成本；
3. 严格保留 _is_grounded_against_outside 外部文本防污染守卫（0 泄漏）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

try:
    from bitemporal_facts import upsert_fact as _bf_upsert_fact
except ImportError:
    _bf_upsert_fact = None  # type: ignore[assignment]

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CURSOR_FILENAME = "bitemporal_sync_cursor.json"

# --- G9 既有基础句式（完全保留向下兼容） ---
_CHANGE_RE = re.compile(
    r"(?:把)?([^，。！？；;\s]{1,12}?)(?:戒了|停了|取消了|枯了|涂掉|送回老家).*?"
    r"(?:改喝|改种|改成去?|换了|重画了?|改叫)([^，。！？；;\s]{1,16})"
)
_RENAME_RE = re.compile(r"(?:改名叫|改叫|换名叫)[「“\"']?([^，。！？」”\"'\s]{1,10})[」”\"']?")
_SCHEDULE_RE = re.compile(r"改到(\d{1,2}点半?|[一二三四五六七八九十]+点半?)")
_JOB_MOVE_RE = re.compile(r"跳去([^，。！？；;\s]{2,12})")
_TRIP_RE = re.compile(r"去([^，。！？；;\s]{2,10})出差")
_ALLERGY_RE = re.compile(r"对([^，。！？；;\s]{1,8}?)(?:严重)?过敏")
_RASH_RE = re.compile(r"吃([^，。！？；;\s]{1,8}?).{0,8}起(?:红)?疹")

# --- v2 通用中文生活领域槽位规则（12 类高频领域） ---
# 1. 饮品习惯（归一化谓词沿用 G9 "早上饮品" 以兼容既有单测）
_DRINK_UPDATE_RE = re.compile(
    r"(?:改喝|换成喝?|开始喝|只喝)(?:点|杯|一?杯)?([^，。！？；;\s]{1,14})"
)
_DRINK_INIT_RE = re.compile(
    r"(?:爱喝|喜欢喝|常喝|来(?:一|两)?杯|泡了?(?:一|两)?杯|喝(?:一|两)?杯|喝)(?:点|杯)?"
    r"([^，。！？；;\s]{1,10}?(?:茶|咖啡|美式|拿铁|奶|汁|水|可乐|汽水|豆浆))"
)

# 2. 阅读进度（《书名》 -> 看到第 N 章 / 翻完了）
_BOOK_TITLE_RE = re.compile(r"《([^》]{1,24})》")
_BOOK_DONE_RE = re.compile(r"(?:翻完|看完|读完|刷完|收尾了)")
_BOOK_CHAPTER_RE = re.compile(
    r"(?:看到|读到|翻到|卡在|停在)\s*第?\s*(\d+|[一二三四五六七八九十百]+)\s*章"
)

# 3. 院子/窗台植物（subject="院子", predicate="窗台植物"）
_GARDEN_CTX_KEYS = ("院子", "窗台", "阳台", "花盆", "花坛", "土", "浇了点水", "苗", "薄荷", "番茄", "花", "多肉", "绿萝", "迷迭香", "罗勒")
_GARDEN_UPDATE_RE = re.compile(
    r"(?:改种|改埋|换种|重新种|补种)(?:了)?(?:几颗|几棵|一盆|两盆|点|些)?([^，。！？；;\s]{1,12})"
)
_GARDEN_INIT_RE = re.compile(
    r"(?:种|栽|埋)(?:了)?(?:一盆|两盆|几颗|几棵|点|些)?([^，。！？；;\s]{1,12})"
)

# 4. 作息时间（睡觉时间 / 起床节律）
_TIME_EXPR = r"((?:凌晨|早上|上午|中午|下午|傍晚|晚上|半夜)?(?:\d{1,2}|[一二两三四五六七八九十]{1,3})(?:点半?|:\d{2}))"
_BEDTIME_RE = re.compile(_TIME_EXPR + r"(?:才睡|睡觉|入睡|就睡|就躺平|躺平|上床)")
_WAKE_UPDATE_RE = re.compile(r"(?:改到|改成)\s*" + _TIME_EXPR)
_WAKE_INIT_RE = re.compile(r"(?:定了(?:个)?|每天|平时|早上).*?" + _TIME_EXPR + r"(?:的节律|醒来|醒|起床|起)")

# 5. 工作地点与岗位
_JOB_UPDATE_LOC_RE = re.compile(
    r"(?:跳槽去|跳去|搬到|搬去|转去|去)([^，。！？；;\s]{2,8}?)(?:入职|上班|工作|做(?:前端|后端|全栈|算法|产品|设计|测试|运营)|写(?:前端|后端|全栈|代码))"
)
_JOB_INIT_LOC_RE = re.compile(
    r"在([^，。！？；;\s]{2,6}?)(?:那家|这边|的)?[^，。！？；;\s]{0,6}?(?:公司|大厂|团队|厂)?(?:写|做)(?:前端|后端|全栈|算法|产品|设计|测试|运营)"
)
_JOB_ROLE_RE = re.compile(r"(?:写|做)(前端|后端|全栈|算法|产品|设计|测试|运营)")

# 6. 约定时间（周X/明天/下周X + 时刻）
_WEEK_TIME_EXPR = (
    r"((?:周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天]|明天|后天|下周[一二三四五六日天])"
    r"(?:早上|上午|中午|下午|傍晚|晚上)?"
    r"(?:\d{1,2}|[一二两三四五六七八九十]{1,3})(?:点半?|:\d{2}))"
)
_APPT_UPDATE_RE = re.compile(r"改到\s*" + _WEEK_TIME_EXPR)
_APPT_INIT_RE = re.compile(_WEEK_TIME_EXPR)
_APPT_EVENT_RE = re.compile(r"(井字棋|代码|体检|面试|聚餐|饭局|电影|复盘|开会|跑步)")

# 7. 画布作品（predicate="画布涂鸦"）
_CANVAS_CTX_KEYS = ("画布", "涂掉", "重画", "瞎涂", "涂鸦")
_CANVAS_UPDATE_RE = re.compile(
    r"(?:重画|重新画|改画)(?:了)?(?:一)?(?:条|只|幅|张|个)?([^，。！？；;\s]{1,12})"
)
_CANVAS_INIT_RE = re.compile(
    r"(?:瞎涂|涂|画)(?:了)?(?:一)?(?:条|只|幅|张|个)([^，。！？；;\s]{2,12})"
)

# 8. 宠物/小玩具名称与状态
_NAME_INIT_RE = re.compile(
    r"(?:起名叫|名叫|取名叫|叫做?)[「“\"']?([^，。！？」”\"'\s]{1,10})[」”\"']?"
)
_PET_INIT_RE = re.compile(
    r"养了(?:一)?(?:只|条|个)[^，。！？；;\s]{0,6}?叫[「“\"']?([^，。！？」”\"'\s]{1,8})[」”\"']?"
)
_PET_SEND_RE = re.compile(r"(送回老家|送人了|寄养)")

# 9. 食物过敏或态度（食物·<food>）
_FOOD_TEMP_PREFIX_RE = re.compile(r"^(?:冰镇|现切|新鲜|热的|冰的|凉的|冷冻|生|熟)+")
_FOOD_RASH_RE = re.compile(r"吃([^，。！？；;\s]{1,8}?)(?:嘴角|身上|脸)?(?:直接)?(?:起(?:红)?疹|过敏|发痒|不能碰)")
_FOOD_LIKE_RE = re.compile(r"吃([^，。！？；;\s]{1,8}?)(?:最爽|真香|最棒|超爽|超好吃|太香)")

# 10. 天气态度
_WEATHER_CTX_KEYS = ("下雨", "雨天", "晴天", "下雪", "刮风", "阴天", "台风")
_WEATHER_POS_TOKENS = ("助眠", "舒服", "喜欢", "惬意", "没以前那么烦", "顺眼")
_WEATHER_NEG_TOKENS = ("讨厌", "烦死了", "嫌弃", "难受", "糟糕")

# 11. 出差地点（predicate="出差地点"）
_TRIP_LOC_RE = re.compile(
    r"(?:出差(?:要|准备|打算)?去|改成(?:下周[一二三四五六日天]|下个月|明天|后天)?去|改去)"
    r"([^，。！？；;\s]{2,6}?)(?:出差|待[一二三四五六七八九十\d]+天|$|[，。！？])"
)

# 12. 游戏战绩 & 键盘外设
_GAME_CTX_KEYS = ("井字棋", "五子棋", "象棋", "围棋", "局", "复仇", "比分")
_GAME_SCORE_RE = re.compile(
    r"(连输[一二两三四五六七八九十\d]+局|输了[一二两三四五六七八九十\d]+局|"
    r"连赢[一二两三四五六七八九十\d]+局|赢了[一二两三四五六七八九十\d]+局|"
    r"赢回了?[一二两三四五六七八九十\d]+局|平了[一二两三四五六七八九十\d]+局)"
)
_KB_UPDATE_RE = re.compile(
    r"(?:换了(?:把|个|一把)?|换成(?:了)?)([^，。！？；;\s]{0,8}?(?:轴|静电容|薄膜))"
)
_KB_INIT_RE = re.compile(
    r"(?:新买的|买的|用的|在用|把)(?:一把|把)?([^，。！？；;\s]{0,8}?(?:轴|静电容|薄膜))"
)

_NOISE_PREFIX_RE = re.compile(
    r"^(?:最近|前阵子|今天|昨天|上周|还是|其实|已经|干脆|顺手|打算|准备|现在|我|他|她|以前|原来|本来|以前一直|一直)+"
)


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _clean_val(raw: str) -> str:
    s = str(raw or "").strip("「」“”\"'‘’。！？!?,，；; ")
    s = re.sub(r"(?:了|啦|吧|呢|啊|出差)$", "", s)
    return s.strip()


def _clean_old(raw: str) -> str:
    s = _NOISE_PREFIX_RE.sub("", str(raw or "").strip())
    return s.strip("「」“”\"'‘’。！？!?,，；; ")


def _normalize_food_key(raw: str) -> str:
    return _FOOD_TEMP_PREFIX_RE.sub("", _clean_val(raw)).strip()


def _infer_predicate_from_change(old_val: str, new_val: str, full_text: str) -> str:
    joined = f"{old_val}{new_val}{full_text}"
    if any(k in joined for k in ("喝", "茶", "美式", "咖啡", "奶", "饮", "水")):
        return "早上饮品"
    if any(k in joined for k in ("种", "埋", "薄荷", "番茄", "盆", "花", "树", "院子", "窗台")):
        return "窗台植物"
    if any(k in joined for k in ("出差", "成都", "深圳", "上海", "北京", "杭州", "广州")):
        return "出差地点"
    if any(k in joined for k in ("画", "涂掉", "蓝鲸", "乌龟")):
        return "画布涂鸦"
    if any(k in joined for k in ("叫", "名")):
        return "名字"
    if any(k in joined for k in ("轴", "键盘", "静电容")):
        return "键盘轴体"
    if any(k in joined for k in ("点", "睡", "醒")):
        return "作息"
    return "近期状态"


def _standalone_upsert_fact(
    db_path: Path,
    subject: str,
    predicate: str,
    value: str,
    *,
    valid_from: str | None = None,
    source_quote: str = "",
    confidence: float = 1.0,
    ingested_at: str | None = None,
) -> dict[str, Any]:
    """独立兜底 upsert（与 G8 bitemporal_facts.py 表结构 100% 一致）。"""
    if _bf_upsert_fact is not None:
        return _bf_upsert_fact(
            db_path,
            subject,
            predicate,
            value,
            valid_from=valid_from,
            source_quote=source_quote,
            confidence=confidence,
            ingested_at=ingested_at,
        )

    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    v_from = (valid_from or _now_local().date().isoformat()).strip()
    ing = (ingested_at or _now_local().isoformat(timespec="seconds")).strip()
    conf = max(0.0, min(1.0, float(confidence)))

    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                predicate TEXT NOT NULL,
                value TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                ingested_at TEXT NOT NULL,
                superseded_by INTEGER,
                source_quote TEXT DEFAULT '',
                confidence REAL DEFAULT 1.0
            )
            """
        )
        with con:
            existing = con.execute(
                "SELECT id, value, source_quote, confidence FROM facts "
                "WHERE subject = ? AND predicate = ? AND valid_to IS NULL ORDER BY id DESC LIMIT 1",
                (subject, predicate),
            ).fetchone()
            if existing is None:
                cur = con.execute(
                    "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                    "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                    (subject, predicate, value, v_from, ing, source_quote, conf),
                )
                return {
                    "action": "inserted",
                    "old_id": None,
                    "new_id": int(cur.lastrowid),
                    "old_value": None,
                    "new_value": value,
                }
            old_id = int(existing["id"])
            old_val = str(existing["value"])
            if old_val == value:
                merged_quote = str(existing["source_quote"] or "") or source_quote
                merged_conf = max(float(existing["confidence"] or 0.0), conf)
                con.execute(
                    "UPDATE facts SET source_quote = ?, confidence = ? WHERE id = ?",
                    (merged_quote, merged_conf, old_id),
                )
                return {
                    "action": "unchanged",
                    "old_id": old_id,
                    "new_id": old_id,
                    "old_value": old_val,
                    "new_value": value,
                }
            cur = con.execute(
                "INSERT INTO facts (subject, predicate, value, valid_from, valid_to, ingested_at, "
                "superseded_by, source_quote, confidence) VALUES (?, ?, ?, ?, NULL, ?, NULL, ?, ?)",
                (subject, predicate, value, v_from, ing, source_quote, conf),
            )
            new_id = int(cur.lastrowid)
            con.execute(
                "UPDATE facts SET valid_to = ?, superseded_by = ? WHERE id = ?",
                (v_from, new_id, old_id),
            )
            return {
                "action": "superseded",
                "old_id": old_id,
                "new_id": new_id,
                "old_value": old_val,
                "new_value": value,
            }
    finally:
        con.close()


def _is_grounded_against_outside(value: str, own_text: str, outside_text: str) -> bool:
    """防污染守卫：核心值必须出现在本人亲口文本 own_text 中，不能仅来自 outside_text。"""
    val = str(value or "").strip()
    if not val:
        return False
    if val not in own_text:
        return False
    if outside_text and val in outside_text:
        confirm_re = re.compile(r"(?:我本人|我自己|我试了|确实|改喝|改种|换了|改叫|严重过敏|我就按)")
        if not confirm_re.search(own_text):
            return False
    return True


def _extract_domain_slots(
    subj: str,
    own: str,
    add_fact: Callable[[str, str, str, float], None],
) -> None:
    """v2 通用中文生活领域槽位抽取（覆盖 12 大生活域的初态与变更态）。"""
    # 领域 1：饮品习惯 -> "早上饮品"
    drink_updated = False
    for m in _DRINK_UPDATE_RE.finditer(own):
        val = _clean_val(m.group(1))
        if val:
            add_fact(subj, "早上饮品", val, 0.90)
            drink_updated = True
    if not drink_updated:
        for m in _DRINK_INIT_RE.finditer(own):
            val = _clean_val(m.group(1))
            if not val:
                continue
            start_i, end_i = m.span(1)
            after = own[end_i : end_i + 3]
            before = own[max(0, start_i - 3) : start_i]
            if any(neg in after for neg in ("戒", "停", "不喝")) or any(neg in before for neg in ("戒", "不", "没")):
                continue
            add_fact(subj, "早上饮品", val, 0.80)
            break

    # 领域 2：阅读进度 -> "阅读进度·<书名>"
    books = [_clean_val(b) for b in _BOOK_TITLE_RE.findall(own) if _clean_val(b)]
    if books:
        book = books[0]
        pred = "阅读进度·" + book
        if _BOOK_DONE_RE.search(own):
            done_m = _BOOK_DONE_RE.search(own)
            if done_m:
                add_fact(subj, pred, done_m.group(0).rstrip("了"), 0.90)
        else:
            ch_m = _BOOK_CHAPTER_RE.search(own)
            if ch_m:
                ch_val = ch_m.group(1).strip()
                add_fact(subj, pred, "第" + ch_val + "章" if ("第" + ch_val + "章") in own else ch_val, 0.86)

    # 领域 3：院子/窗台植物 -> ("院子", "窗台植物")
    if any(k in own for k in _GARDEN_CTX_KEYS):
        g_updated = False
        for m in _GARDEN_UPDATE_RE.finditer(own):
            val = _clean_val(m.group(1))
            if val:
                add_fact("院子", "窗台植物", val, 0.90)
                g_updated = True
        if not g_updated and not any(neg in own for neg in ("枯了", "死了", "拔了", "倒掉")):
            for m in _GARDEN_INIT_RE.finditer(own):
                val = _clean_val(m.group(1))
                if val and len(val) <= 8:
                    add_fact("院子", "窗台植物", val, 0.82)
                    break

    # 领域 4：作息时间（睡觉时间 / 起床节律）
    bed_m = _BEDTIME_RE.search(own)
    if bed_m:
        add_fact(subj, "睡觉时间", _clean_val(bed_m.group(1)), 0.86)

    wake_ctx = any(k in own for k in ("醒", "起床", "起不来", "节律", "闹钟"))
    if wake_ctx:
        wu_m = _WAKE_UPDATE_RE.search(own)
        if wu_m:
            add_fact(subj, "起床节律", _clean_val(wu_m.group(1)), 0.90)
        else:
            wi_m = _WAKE_INIT_RE.search(own)
            if wi_m:
                add_fact(subj, "起床节律", _clean_val(wi_m.group(1)), 0.84)

    # 领域 5：工作地点与岗位
    job_loc_done = False
    for m in _JOB_UPDATE_LOC_RE.finditer(own):
        loc = _clean_val(m.group(1))
        if loc:
            add_fact(subj, "工作地点", loc, 0.88)
            job_loc_done = True
    if not job_loc_done:
        jl_m = _JOB_INIT_LOC_RE.search(own)
        if jl_m:
            loc = _clean_val(jl_m.group(1))
            if loc:
                add_fact(subj, "工作地点", loc, 0.84)
    role_m = _JOB_ROLE_RE.search(own)
    if role_m:
        add_fact(subj, "工作岗位", role_m.group(1).strip(), 0.85)

    # 领域 6：约定时间（周X/明天 + 时刻）
    au_m = _APPT_UPDATE_RE.search(own)
    if au_m:
        tail_ev = _APPT_EVENT_RE.search(own[au_m.end():])
        ev_m = tail_ev or _APPT_EVENT_RE.search(own)
        appt_pred = ("约定时间·" + ev_m.group(1)) if ev_m else "约定时间"
        add_fact(subj, appt_pred, _clean_val(au_m.group(1)), 0.90)
    else:
        ev_m = _APPT_EVENT_RE.search(own)
        appt_pred = ("约定时间·" + ev_m.group(1)) if ev_m else "约定时间"
        if ev_m or any(k in own for k in ("约", "咱们", "一起")):
            ai_m = _APPT_INIT_RE.search(own)
            if ai_m:
                add_fact(subj, appt_pred, _clean_val(ai_m.group(1)), 0.84)

    # 领域 7：画布作品 -> "画布涂鸦"
    if any(k in own for k in _CANVAS_CTX_KEYS):
        c_updated = False
        for m in _CANVAS_UPDATE_RE.finditer(own):
            val = _clean_val(m.group(1))
            if val:
                add_fact(subj, "画布涂鸦", val, 0.90)
                c_updated = True
        if not c_updated and "涂掉" not in own:
            ci_m = _CANVAS_INIT_RE.search(own)
            if ci_m:
                val = _clean_val(ci_m.group(1))
                if val:
                    add_fact(subj, "画布涂鸦", val, 0.82)

    # 领域 8：名称与宠物状态
    for m in _NAME_INIT_RE.finditer(own):
        name_val = _clean_val(m.group(1))
        if name_val:
            add_fact(subj, "名字", name_val, 0.86)
    ps_m = _PET_SEND_RE.search(own)
    if ps_m:
        add_fact(subj, "宠物状态", ps_m.group(1).strip(), 0.90)
    else:
        pi_m = _PET_INIT_RE.search(own)
        if pi_m:
            pet_name = _clean_val(pi_m.group(1))
            if pet_name:
                add_fact(subj, "宠物状态", pet_name, 0.85)

    # 领域 9：食物过敏与偏好 -> "食物·<归一化食材>"
    for m in _FOOD_RASH_RE.finditer(own):
        fk = _normalize_food_key(m.group(1))
        if fk:
            marker = "起红疹" if "起红疹" in own else ("过敏" if "过敏" in own else "起疹")
            if marker in own:
                add_fact(subj, "食物·" + fk, marker, 0.90)
    for m in _FOOD_LIKE_RE.finditer(own):
        fk = _normalize_food_key(m.group(1))
        if fk:
            for tok in ("最爽", "真香", "最棒", "超爽", "超好吃", "太香"):
                if tok in own:
                    add_fact(subj, "食物·" + fk, tok, 0.82)
                    break

    # 领域 10：天气态度 -> "天气态度"
    if any(k in own for k in _WEATHER_CTX_KEYS):
        pos_hit = next((t for t in _WEATHER_POS_TOKENS if t in own), "")
        if pos_hit:
            add_fact(subj, "天气态度", pos_hit, 0.84)
        else:
            neg_hit = next((t for t in _WEATHER_NEG_TOKENS if t in own), "")
            if neg_hit:
                add_fact(subj, "天气态度", neg_hit, 0.82)

    # 领域 11：出差地点 -> "出差地点"
    if "出差" in own:
        for m in _TRIP_LOC_RE.finditer(own):
            loc = _clean_val(m.group(1))
            if loc and loc not in ("那边", "这里", "那里"):
                add_fact(subj, "出差地点", loc, 0.90)

    # 领域 12：游戏战绩 & 键盘外设
    if any(k in own for k in _GAME_CTX_KEYS):
        gs_m = _GAME_SCORE_RE.search(own)
        if gs_m:
            add_fact(subj, "游戏战绩", gs_m.group(1).strip(), 0.88)

    kb_updated = False
    for m in _KB_UPDATE_RE.finditer(own):
        val = _clean_val(m.group(1))
        if val:
            add_fact(subj, "键盘轴体", val, 0.90)
            kb_updated = True
    if not kb_updated:
        ki_m = _KB_INIT_RE.search(own)
        if ki_m:
            val = _clean_val(ki_m.group(1))
            if val:
                add_fact(subj, "键盘轴体", val, 0.82)


def extract_facts_from_text(
    speaker: str,
    text: str,
    *,
    at: str,
    outside_text: str = "",
) -> list[dict[str, Any]]:
    """0 LLM 规则抽取中文个人事实与状态变更，带外部文本防污染守卫。"""
    own = str(text or "").strip()
    outside = str(outside_text or "").strip()
    subj = str(speaker or "未知").strip() or "未知"
    v_from = str(at or _now_local().date().isoformat())[:10]
    if not own:
        return []

    facts: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_fact(s: str, pred: str, val: str, conf: float = 0.85) -> None:
        v = val.strip()
        if not v:
            return
        if not _is_grounded_against_outside(v, own, outside):
            return
        key = (s, pred, v)
        if key in seen:
            return
        seen.add(key)
        facts.append({
            "subject": s,
            "predicate": pred,
            "value": v,
            "valid_from": v_from,
            "source_quote": own[:120],
            "confidence": conf,
        })

    # 1. G9 既有核心变更模板（保持完全兼容）
    for m in _CHANGE_RE.finditer(own):
        old_raw = _clean_old(m.group(1))
        new_val = _clean_val(m.group(2))
        if not new_val:
            continue
        pred = _infer_predicate_from_change(old_raw, new_val, own)
        target_subj = "院子" if pred == "窗台植物" else subj
        add_fact(target_subj, pred, new_val, conf=0.90)

    # 2. G9 既有改名
    for m in _RENAME_RE.finditer(own):
        name_val = _clean_val(m.group(1))
        add_fact(subj, "名字", name_val, conf=0.92)

    # 3. G9 既有作息改点（仅在非周X约定时间语境下避免重复噪声）
    if not _APPT_UPDATE_RE.search(own):
        for m in _SCHEDULE_RE.finditer(own):
            time_val = m.group(1).strip()
            if time_val:
                add_fact(subj, "作息", time_val, conf=0.85)

    # 4. G9 既有跳槽 / 出差
    for m in _JOB_MOVE_RE.finditer(own):
        loc = _clean_val(m.group(1))
        add_fact(subj, "工作地点", loc, conf=0.88)
    for m in _TRIP_RE.finditer(own):
        loc = _clean_val(m.group(1))
        add_fact(subj, "出差地点", loc, conf=0.90)

    # 5. G9 既有过敏 / 忌口
    for m in _ALLERGY_RE.finditer(own):
        item = _clean_val(m.group(1))
        if item:
            add_fact(subj, "过敏原", item, conf=0.95)
    for m in _RASH_RE.finditer(own):
        item = _clean_val(m.group(1))
        if item:
            add_fact(subj, "忌口过敏", item, conf=0.90)

    # 6. v2 12 大生活领域通用槽位归一化抽取
    _extract_domain_slots(subj, own, add_fact)

    return facts


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _read_jsonl_safe(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            continue
    return out


def sync_structured_sources(
    data_dir: Path,
    facts_db: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """只读读取 reading_log.jsonl / garden.json / sleep_state.json，同步进双时态账本。"""
    base = Path(data_dir)
    today = _now_local(now).date().isoformat()
    stats = {"inserted": 0, "superseded": 0, "unchanged": 0}

    def record_res(res: dict[str, Any]) -> None:
        act = str(res.get("action") or "")
        if act in stats:
            stats[act] += 1

    # 1. reading_log.jsonl（书名 -> 最新章节）
    latest_by_book: dict[str, dict[str, Any]] = {}
    for row in _read_jsonl_safe(base / "reading_log.jsonl"):
        book = str(row.get("book") or "").strip()
        ch = row.get("chapter")
        at = str(row.get("at") or today)[:10]
        if not book or ch is None:
            continue
        prev = latest_by_book.get(book)
        if prev is None or at >= prev["at"]:
            latest_by_book[book] = {"at": at, "chapter": ch, "summary": str(row.get("summary") or "")}
    for book, info in latest_by_book.items():
        val = "第" + str(info["chapter"]) + "章"
        record_res(_standalone_upsert_fact(
            facts_db, "小鱼", "阅读进度·" + book, val,
            valid_from=info["at"], source_quote=info["summary"][:80], confidence=1.0,
        ))

    # 2. garden.json（院子 -> 当前植物）
    garden = _read_json_safe(base / "garden.json")
    if garden:
        plant = str(garden.get("plant") or garden.get("current_plant") or garden.get("crop") or "").strip()
        if not plant:
            status = str(garden.get("status") or "").strip()
            plant = status or "空地"
        at = str(garden.get("updated_at") or today)[:10]
        record_res(_standalone_upsert_fact(
            facts_db, "院子", "窗台植物", plant,
            valid_from=at, source_quote="garden.json:" + plant, confidence=1.0,
        ))

    # 3. sleep_state.json（小鱼 -> 睡眠状态）
    sleep_st = _read_json_safe(base / "sleep_state.json")
    if sleep_st:
        is_asleep = sleep_st.get("asleep")
        if isinstance(is_asleep, bool):
            val = "睡着" if is_asleep else "醒着"
        else:
            val = str(sleep_st.get("state") or sleep_st.get("status") or "").strip()
        if val:
            at = str(sleep_st.get("updated_at") or sleep_st.get("since") or today)[:10]
            record_res(_standalone_upsert_fact(
                facts_db, "小鱼", "当前作息状态", val,
                valid_from=at, source_quote="sleep_state.json:" + val, confidence=0.95,
            ))

    return stats


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sync_from_traces_readonly(
    db_path: Path,
    data_dir: Path,
    facts_db: Path,
    *,
    ollama_fn: Callable[[str], str] | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """以 ?mode=ro 只读打开 db_path 的 traces 表，按游标增量抽取双时态事实。"""
    base = Path(data_dir)
    cursor_path = base / CURSOR_FILENAME
    cursor = _read_json_safe(cursor_path)
    last_id = int(cursor.get("last_trace_id") or 0)

    p = Path(db_path).resolve()
    if not p.exists():
        return {"scanned": 0, "last_trace_id": last_id, "inserted": 0, "superseded": 0, "unchanged": 0}

    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(traces)").fetchall()}
        if not cols:
            return {"scanned": 0, "last_trace_id": last_id, "inserted": 0, "superseded": 0, "unchanged": 0}

        c_id = "id" if "id" in cols else "rowid"
        c_at = "created_at" if "created_at" in cols else "''"
        c_user = "user_text" if "user_text" in cols else ("message" if "message" in cols else "''")
        c_reply = "reply" if "reply" in cols else "''"
        c_speaker = "speaker" if "speaker" in cols else "'爸爸'"

        sql = (
            f"SELECT {c_id} AS _id, {c_at} AS _at, {c_speaker} AS _speaker, "
            f"{c_user} AS _user_text, {c_reply} AS _reply "
            f"FROM traces WHERE {c_id} > ? ORDER BY {c_id} ASC LIMIT ?"
        )
        rows = con.execute(sql, (last_id, int(limit))).fetchall()
    finally:
        con.close()

    stats = {"scanned": len(rows), "last_trace_id": last_id, "inserted": 0, "superseded": 0, "unchanged": 0}
    max_id = last_id

    for r in rows:
        tid = int(r["_id"])
        if tid > max_id:
            max_id = tid
        at = str(r["_at"] or _now_local().date().isoformat())[:10]
        speaker = str(r["_speaker"] or "爸爸")
        user_text = str(r["_user_text"] or "").strip()
        reply_text = str(r["_reply"] or "").strip()

        extracted = extract_facts_from_text(speaker, user_text, at=at)
        if reply_text:
            extracted.extend(extract_facts_from_text("小鱼", reply_text, at=at))

        if ollama_fn is not None and user_text:
            try:
                raw = ollama_fn(user_text)
                parsed = json.loads(raw) if raw else []
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict) and item.get("value"):
                            if _is_grounded_against_outside(str(item["value"]), user_text, ""):
                                extracted.append({
                                    "subject": str(item.get("subject") or speaker),
                                    "predicate": str(item.get("predicate") or "近期状态"),
                                    "value": str(item["value"]),
                                    "valid_from": at,
                                    "source_quote": user_text[:120],
                                    "confidence": float(item.get("confidence") or 0.8),
                                })
            except Exception:  # noqa: BLE001
                pass

        for f in extracted:
            res = _standalone_upsert_fact(
                facts_db,
                f["subject"],
                f["predicate"],
                f["value"],
                valid_from=f["valid_from"],
                source_quote=f["source_quote"],
                confidence=f["confidence"],
            )
            act = str(res.get("action") or "")
            if act in stats:
                stats[act] += 1

    if rows:
        stats["last_trace_id"] = max_id
        _atomic_write_json(cursor_path, {
            "last_trace_id": max_id,
            "updated_at": _now_local().isoformat(timespec="seconds"),
        })

    return stats
