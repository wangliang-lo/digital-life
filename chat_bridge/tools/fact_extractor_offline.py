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
    r"(?:改喝|换成喝|开始喝|只喝)(?:点|杯|一?杯)?([^，。！？；;\s]{1,14})"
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
    r"(?:种|栽|埋)(?:了|下了|上了|下|上)?"
    r"(?:(?:一|两|二|三|几|数|\d+)(?:盆|棵|颗|株|丛|排|片|粒|根)|点|些)?"
    r"([^，。！？；;\s]{1,40})"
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
    r"(?<![现正])在([^，。！？；;\s]{2,6}?)(?:那家|这边|的)?"
    r"[^，。！？；;\s]{0,6}?(?:公司|大厂|团队|厂)?(?:写|做)(?:前端|后端|全栈|算法|产品|设计|测试|运营)"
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
    r"(?:^|[，。！？；;\s])(?:"
    r"我(?:以后|现在)?(?:改名叫|改叫|换名叫|名叫|真名叫|小名叫|叫)|"
    r"(?:可以)?叫我|"
    r"(?:改名叫|改叫|换名叫|起名叫|取名叫)"
    r")[「“\"']?([^\s，。！？；;」”\"']{1,12}?)[」”\"']?"
    r"(?:就行|就好|吧|了|啦|呀|啊)?(?=$|[，。！？；;\s」”\"'])"
)
_PET_INIT_RE = re.compile(
    r"养了(?:一)?(?:只|条|个)[^。！？；;\n]{0,10}?叫[「“\"']?([^，。！？」”\"'\s]{1,8})[」”\"']?"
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

# --- 全句级模态/问句/反讽门禁（宁漏勿错） ---
_QUESTION_TAIL_RE = re.compile(r"(?:[?？]|吗|呢|啥|么|嘛)\s*[」”\"']?\s*[。.!！]?\s*$")
_QUESTION_WORD_RE = re.compile(
    r"(?:什么|怎么|为什么|哪[里儿个]?|谁|是不是|要不要|能不能|可不可以|会不会|几点|多少)"
)
_HYPOTHETICAL_RE = re.compile(
    r"(?:如果|要是|假如|假设|倘若|准备|打算|想要|想去|想买|要不要|会不会|能不能|可不可以)"
)
_IRONY_JOKE_RE = re.compile(
    r"(?:开玩笑|开个玩笑|逗你玩|逗你的|说着玩|反讽|阴阳怪气|笑死|狗头|手动滑稽|doge|2333|哈哈哈{2,})"
)
_THIRD_PARTY_START_RE = re.compile(
    r"^(?:他|她|它|他们|她们|有人|别人|朋友|网友|网上说|听说|据说|朋友圈|公众号|文章里|书里|电视上)"
)

_NON_HUMAN_TEXT_RE = re.compile(
    r"(?:【自由时间】|EVAL-PROBE|eval_probe|__EVAL__|solver-channel|\[SOLVER|"
    r"【协作频道】|【讨论频道】|【系统|【有人来了】|刚打开网页，还没|"
    r"^\s*窗外：|^\s*现在是\s*20\d\d-\d\d-\d\d|"
    r"\[(?:SYSTEM|PROACTIVE|CRON|HEARTBEAT|TIMER|TICK|WAKE|SLEEP|DREAM|DIARY|LIFE|READ_FULL)\b|"
    r"现在没人等你回话|这段是你的，不是任务|"
    r"【小鱼日记|【自动|【定时|【晚安|【早安提醒|"
    r"早。昨晚《[^》]+》读到第|\[延迟测试\]|占位测试延迟|SOLVER-\d)",
    re.S | re.I,
)
_TOOL_MARKUP_RE = re.compile(
    r"\[(?:GARDEN|DOODLE|STICKER|GOMOKU|MOMENTS|SELF_CONTROL|MEMORY_CONTROL|"
    r"WEB_SEARCH|OPEN|KEEP_MEMORY|THOUGHT|PROACTIVE_LATER|KEEP_MEMORY)\b[^\]]*\]",
    re.I,
)
_REQUEST_OR_SUGGESTION_RE = re.compile(
    r"(?:给我看看|让我看看|你看看|看看你|看你在|瞧瞧|给我看|发给我看|长什么样|"
    r"怎么样|如何|为什么|能不能|可不可以|要不要|是不是|多少|哪[里儿个]?|"
    r"你种的|你养的|你画的|你写的|可以再|再种|再养|还可以|可以种|要不要种|不如种)"
)
_PET_CONTEXT_RE = re.compile(r"(?:猫|狗|哈基米|兔子|仓鼠|鹦鹉|玩偶|玩具|机器人|bot|ai)", re.I)
_TOY_CAT_TEXT_RE = re.compile(
    r"(?:本喵|本猫|喵[~～！!。？?，,]|"
    r"[\*（\(][^\*）\)\n]{0,28}(?:尾巴|猫耳|耳朵|爪子|胡须|肉垫|鼻尖|撇嘴|白眼)[^\*）\)\n]{0,28}[\*）\)])"
)
_BAD_TRACE_UID_RE = re.compile(
    r"(?:eval|probe|solver|system|cron|test|check|spam|ignore|demo|burst|timing|tone|v[234]|final|20$)",
    re.I,
)
_OWNER_SPEAKER_NAMES = frozenset(
    {"爸爸", "主人", "father", "Father", "FATHER", "我", "用户", "你", "default", "owner", "自己"}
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


def _clean_name_value(raw: str) -> str:
    """只保留合法的第一人称自称值：剥离 @提及/就行/就好与问句代词黑名单。"""
    s = str(raw or "").strip().strip("「」“”\"'‘’")
    s = re.sub(r"@[^\s，。！？；:：]{0,24}", "", s).strip().strip("「」“”\"'‘’")
    s = re.sub(r"(?:就行|就好|吧|了|啦|呀|啊)+$", "", s).strip()
    if not s or len(s) > 8:
        return ""
    if re.search(r"[?？!！。，,;；:：\s]", s):
        return ""
    if any(bad in s for bad in ("什么", "啥", "谁", "吗", "呢", "哪", "怎么", "名字")):
        return ""
    if s in {
        "你", "我", "他", "她", "它", "爸爸", "妈妈", "爸", "妈", "顺", "借",
        "醒", "一次", "醒一次", "叫", "名字", "什么名字", "自己",
    }:
        return ""
    return s


def _is_self_name_context(own: str, start: int) -> bool:
    """改名叫/改叫 前面若是他/她/朋友等第三人称，不算本人自我声明。"""
    head = own[:start]
    boundary = max(head.rfind(ch) for ch in "。！？；;\n")
    prefix = head[boundary + 1 :] if boundary >= 0 else head
    return not any(
        marker in prefix
        for marker in ("他", "她", "它", "你", "有人", "别人", "朋友", "网友", "爸爸", "妈妈", "老师", "被")
    )


def _clean_garden_items(raw: str) -> list[str]:
    """把 '小葱、番茄、向日葵' 这类并列植物拆成清洗后的单项。"""
    items: list[str] = []
    for part in re.split(r"[、,，]|和|跟|及", str(raw or "")):
        s = _clean_val(part).strip("「」“”\"'‘’")
        s = re.sub(
            r"^(?:(?:一|两|二|三|几|数|\d+)(?:盆|棵|颗|株|丛|排|片|粒|根)|了|的|着|上|下|啥|什么|吗|呢|啦|吧|呀|啊)+",
            "",
            s,
        ).strip()
        s = re.sub(r"(?:了|啦|吧|呢|啊|就行|就好)$", "", s).strip()
        if not s or len(s) > 16:
            continue
        if s in {
            "上", "下", "着", "了", "的", "啥", "什么", "吗", "呢", "一点", "一些",
            "这", "那", "这个", "那个", "这些", "那些", "试试", "看看",
            "菜", "点菜", "种菜",
        }:
            continue
        if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{1,16}", s):
            continue
        if s.startswith(("新", "旧", "这", "那", "你", "我", "他", "她", "它", "别的", "其他")):
            continue
        if any(bad in s for bad in (
            "啥", "什么", "吗", "呢", "哪", "怎么", "试试", "看看",
            "听懂", "都能", "可以", "那你", "陪你", "歇会", "点菜", "种菜",
        )):
            continue
        items.append(s)
    return items


def _clean_job_loc(raw: str) -> str:
    """工作地点清洗：把 '张江做全栈了' 归并为 '张江'，避免双重命中写伪历史。"""
    s = _clean_val(raw)
    s = re.sub(
        r"(?:去|在)?(?:做|写)(?:前端|后端|全栈|算法|产品|设计|测试|运营).*$", "", s
    ).strip()
    s = re.sub(r"(?:入职|上班|工作)$", "", s).strip()
    return s


def _clean_food_item(raw: str) -> str:
    s = _normalize_food_key(raw)
    if not s or len(s) > 8:
        return ""
    if s in {"一", "点", "些", "个", "口", "碗", "杯", "顿", "次", "下", "会儿", "一点", "一些"}:
        return ""
    if re.search(r"(?:就|会|了|的|得|要|想|能|可以|起来|吃|喝)", s):
        return ""
    return s


def _clean_drink_value(raw: str) -> str:
    s = _clean_val(raw)
    s = re.sub(r"^(?:一|两|几|半)?(?:碗|杯|瓶|罐|壶|口)", "", s).strip()
    s = re.sub(r"(?:暖胃|养胃|暖手|提神|续命|解渴|解腻|消暑|醒神|提神醒脑)$", "", s).strip()
    return s


def _sentence_gate(text: str) -> str:
    """过滤纯问句/假设句/反讽玩笑/第三人称转述句；返回可抽取的有效文本。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    kept: list[str] = []
    for sentence in re.split(r"(?<=[。！？!?；;\n])", raw):
        s = sentence.strip()
        if not s:
            continue
        core = s.strip("「」“”\"'‘’")
        if _QUESTION_TAIL_RE.search(core):
            continue
        if _QUESTION_WORD_RE.search(core) or "吗" in core or "呢" in core or "啥" in core:
            continue
        if _REQUEST_OR_SUGGESTION_RE.search(core):
            continue
        if _HYPOTHETICAL_RE.search(core):
            continue
        if _IRONY_JOKE_RE.search(core):
            continue
        if _TOOL_MARKUP_RE.search(core):
            continue
        if _THIRD_PARTY_START_RE.search(core):
            continue
        kept.append(sentence)
    return "".join(kept).strip()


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


_SYNTHETIC_PROBE_RE = re.compile(
    r"(?:隔离标记|EVAL[-_ ]?PROBE|CANARY_?[A-Z0-9]+|[A-Z]{2,}[0-9]{6,})",
    re.I,
)


def _is_grounded_against_outside(value: str, own_text: str, outside_text: str) -> bool:
    """防污染守卫：核心值必须出现在本人亲口文本 own_text 中，不能仅来自 outside_text。"""
    val = str(value or "").strip()
    if not val or _SYNTHETIC_PROBE_RE.search(val):
        return False
    if val not in own_text:
        return False
    if outside_text and val in outside_text:
        strict_confirm = re.compile(
            r"(?:我本人|我自己|我试了|我试过|亲测|确实|我觉着|我觉得|我认为|我就按|"
            r"严重过敏|换了我|我换了|我改喝|我改种|我买|我养|我种)"
        )
        forward_ctx = re.compile(
            r"(?:转发|转你|转给|转帖|网友说|网上说|听说|据说|别人说|朋友说|"
            r"攻略|链接|文章|帖子|书摘|公众号|评测|教程|科普|热评|分享给|给你看)"
        )
        # 转发/转帖语境必须看到本人明确确认，不能把转发正文里的原词当亲历
        if forward_ctx.search(own_text) and not strict_confirm.search(own_text):
            return False
        confirm_re = re.compile(
            r"(?:我本人|我自己|我试了|确实|改喝|改种|换了|改叫|严重过敏|我就按)"
        )
        if not (confirm_re.search(own_text) or strict_confirm.search(own_text)):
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
        val = _clean_drink_value(m.group(1))
        if val:
            add_fact(subj, "早上饮品", val, 0.90)
            drink_updated = True
    if not drink_updated:
        for m in _DRINK_INIT_RE.finditer(own):
            val = _clean_drink_value(m.group(1))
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
    if subj == "小鱼" and books:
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
    if any(k in own for k in _GARDEN_CTX_KEYS) and not _REQUEST_OR_SUGGESTION_RE.search(own):
        g_updated = False
        for m in _GARDEN_UPDATE_RE.finditer(own):
            for val in _clean_garden_items(m.group(1)):
                add_fact("院子", "窗台植物", val, 0.90)
                g_updated = True
        if not g_updated and not any(neg in own for neg in ("枯了", "死了", "拔了", "倒掉")):
            for m in _GARDEN_INIT_RE.finditer(own):
                items = _clean_garden_items(m.group(1))
                if items:
                    for val in items:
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
        loc = _clean_job_loc(m.group(1))
        if loc:
            add_fact(subj, "工作地点", loc, 0.88)
            job_loc_done = True
    if not job_loc_done:
        jl_m = _JOB_INIT_LOC_RE.search(own)
        if jl_m:
            loc = _clean_job_loc(jl_m.group(1))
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
        _canvas_modal = any(
            k in own for k in ("试试", "试一下", "看看", "要不要", "想不想", "帮我画", "你画", "随便画", "吧", "嘛")
        )
        if not _canvas_modal:
            c_updated = False
            for m in _CANVAS_UPDATE_RE.finditer(own):
                val = _clean_val(m.group(1))
                if val and val not in ("试试", "试试嘛", "一下", "看看"):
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
        if _PET_CONTEXT_RE.search(own):
            break
        if not _is_self_name_context(own, m.start(1)):
            continue
        name_val = _clean_name_value(m.group(1))
        if name_val:
            add_fact(subj, "名字", name_val, 0.86)
    ps_m = _PET_SEND_RE.search(own)
    if ps_m:
        add_fact(subj, "宠物状态", ps_m.group(1).strip(), 0.90)
    else:
        pi_m = _PET_INIT_RE.search(own)
        if pi_m:
            pet_name = _clean_name_value(pi_m.group(1))
            if pet_name:
                add_fact(subj, "宠物状态", pet_name, 0.85)

    # 领域 9：食物过敏与偏好 -> "食物·<归一化食材>"
    for m in _FOOD_RASH_RE.finditer(own):
        fk = _clean_food_item(m.group(1))
        if fk:
            marker = "起红疹" if "起红疹" in own else ("过敏" if "过敏" in own else "起疹")
            if marker in own:
                add_fact(subj, "食物·" + fk, marker, 0.90)
    for m in _FOOD_LIKE_RE.finditer(own):
        fk = _clean_food_item(m.group(1))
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


_ANCHOR_JOKE_RE = re.compile(r"(?:开玩笑|开个玩笑|才怪|逗你玩|说着玩|狗头|手动滑稽|哈哈{2,})")
_ANCHOR_META_RE = re.compile(
    r"(?:你记住就行|你还是没记住|没必要[^。！？!?\n]{0,16}记住|"
    r"不需要[^。！？!?\n]{0,16}记住|不用[^。！？!?\n]{0,12}记住|把这约定记下来)"
)
_ANCHOR_PREFIX_RE = re.compile(r"^(?:请记住\s*|(?:记住|记着)(?:\s*[：:，,]\s*|\s+))(.+)$")
_ANCHOR_SUFFIX_RE = re.compile(r"^(.+?)[，,]?\s*(?:请记住|记住|记着)(?:啦|了|一下)?\s*[。.!！]?$")
_ANCHOR_CODEWORD_RE = re.compile(r"(?:接头)?(?:暗号|口令)\s*(?:是|为|[:：])\s*[「“\"']?([^，。！？；;\n」”\"']{1,32})")
_ANCHOR_RELATION_RE = re.compile(
    r"(?<![\u4e00-\u9fffA-Za-z0-9_])([\u4e00-\u9fffA-Za-z0-9_·]{1,16}?)\s*"
    r"是我(?:的)?(?:一个|一位|个)?([\u4e00-\u9fff]{0,6}?)"
    r"(好朋友|发小|同学|室友|同事|妹妹|姐姐|哥哥|弟弟|老师)(?![\u4e00-\u9fffA-Za-z0-9_])"
)
_ANCHOR_RITUAL_RE = re.compile(
    r"有人(?:给你|跟你)?发(?:了)?\s*[「“\"']?(.+?)[」”\"']?\s*(?:你)?就(?:说|回)\s*"
    r"[「“\"']?([^，。！？；;\n」”\"']{1,40})"
)
_ANCHOR_RULE_RE = re.compile(r"以后(?=[^。！？!?\n]{0,40}(?:不要|别|不能))[^。！？!?\n]{2,60}")
_ANCHOR_PRONOUNS = frozenset({"我", "你", "您", "他", "她", "它", "这", "那", "谁", "有人", "某人"})


def _strip_message_id_json(text: str) -> str:
    decoder = json.JSONDecoder()
    pieces: list[str] = []
    cursor = 0
    while cursor < len(text):
        start = text.find("{", cursor)
        if start < 0:
            pieces.append(text[cursor:])
            break
        pieces.append(text[cursor:start])
        try:
            payload, length = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            pieces.append("{")
            cursor = start + 1
            continue
        if not (isinstance(payload, dict) and "messageId" in payload):
            pieces.append(text[start : start + length])
        cursor = start + length
    return "".join(pieces)


def strip_system_wrappers(text: str) -> str:
    """Remove transport, media and sticker shells before anchor extraction."""
    cleaned = str(text or "").strip()
    if "【他刚发的】" in cleaned:
        cleaned = cleaned.split("【他刚发的】", 1)[1].strip()
    while cleaned.startswith(("[梗百科：", "[梗百科:")):
        depth = 0
        end = -1
        for index, char in enumerate(cleaned):
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end < 0:
            return ""
        cleaned = cleaned[end + 1 :].strip()
    cleaned = re.sub(
        r"(?:^|\n)\s*以下图片和语音转写只属于[^\n]*(?:\n|$)",
        "\n",
        cleaned,
    )
    cleaned = _strip_message_id_json(cleaned)
    cleaned = re.sub(
        r"\s*[（(]\s*想发表情包就在回复最后写[\s\S]*?[）)]\s*$",
        "",
        cleaned,
    )
    cleaned = re.sub(r"^(?:对方[:：]\s*)+", "", cleaned.strip())
    return cleaned.strip()


def _clean_anchor_value(value: str) -> str:
    return str(value or "").strip().strip("「」“”\"'‘’。！？!?；;，, ")


def extract_relational_anchors(
    speaker: str,
    text: str,
    *,
    at: str = "",
    outside_text: str = "",
) -> list[dict[str, Any]]:
    """Extract high-precision explicit memories, codewords, relations and rules."""
    own = strip_system_wrappers(text)
    if len(re.sub(r"\s+", "", own)) < 2:
        return []
    subject = str(speaker or "未知").strip() or "未知"
    valid_from = str(at or _now_local().date().isoformat())[:10]
    outside = str(outside_text or "").strip()
    anchors: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(anchor_type: str, predicate: str, value: str, confidence: float) -> None:
        cleaned_value = _clean_anchor_value(value)
        if not cleaned_value or not _is_grounded_against_outside(cleaned_value, own, outside):
            return
        key = (anchor_type, predicate, cleaned_value)
        if key in seen:
            return
        seen.add(key)
        anchors.append({
            "subject": subject,
            "predicate": predicate,
            "value": cleaned_value,
            "category": "relational_anchor",
            "anchor_type": anchor_type,
            "confidence": confidence,
            "valid_from": valid_from,
        })

    for sentence in re.split(r"(?<=[。！？!?；;\n])", own):
        statement = sentence.strip()
        if not statement or _ANCHOR_JOKE_RE.search(statement) or _ANCHOR_META_RE.search(statement):
            continue
        if re.search(r"[?？]\s*$", statement) or re.search(r"吗\s*[。.!！]?$", statement):
            continue

        prefix = _ANCHOR_PREFIX_RE.match(statement)
        if prefix:
            value = _clean_anchor_value(prefix.group(1))
            if not re.fullmatch(r"(?:这是|这个是|那是)?(?:一个|一张)?表情包", value):
                add("explicit_directive", "记忆指令", value, 0.96)
        elif not statement.startswith(("记住", "记着", "请记住")):
            suffix = _ANCHOR_SUFFIX_RE.match(statement)
            if suffix:
                add("explicit_directive", "记忆指令", suffix.group(1), 0.94)

        codeword = _ANCHOR_CODEWORD_RE.search(statement)
        if codeword:
            add("shared_codeword", "共同暗号", codeword.group(1), 0.96)

        for relation in _ANCHOR_RELATION_RE.finditer(statement):
            name = relation.group(1).strip()
            if name in _ANCHOR_PRONOUNS or len(name) < 2:
                continue
            relation_value = relation.group(2) + relation.group(3)
            add("social_relation", "社交关系·" + name, relation_value, 0.93)

        ritual = _ANCHOR_RITUAL_RE.search(statement)
        if ritual:
            trigger = re.sub(r"^(?:暗号|口令)\s*(?:是|为|[:：])?", "", ritual.group(1)).strip()
            if trigger:
                add("ritual_or_rule", "互动口令·" + trigger, ritual.group(2), 0.95)

        for rule in _ANCHOR_RULE_RE.finditer(statement):
            add("ritual_or_rule", "相处约定", rule.group(0), 0.92)

    return anchors


def extract_facts_from_text(
    speaker: str,
    text: str,
    *,
    at: str,
    outside_text: str = "",
    include_relational_anchors: bool = False,
) -> list[dict[str, Any]]:
    """0 LLM 规则抽取中文个人事实与状态变更，带外部文本防污染守卫。"""
    own = str(text or "").strip()
    outside = str(outside_text or "").strip()
    subj = str(speaker or "未知").strip() or "未知"
    v_from = str(at or _now_local().date().isoformat())[:10]
    if not own:
        return []
    if _TOOL_MARKUP_RE.search(own):
        return []
    own = _sentence_gate(own)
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
        if pred == "早上饮品":
            drink_val = _clean_drink_value(m.group(2))
            if drink_val:
                add_fact(target_subj, pred, drink_val, conf=0.90)
        elif pred == "窗台植物":
            for item in _clean_garden_items(m.group(2)):
                add_fact(target_subj, pred, item, conf=0.90)
        else:
            add_fact(target_subj, pred, new_val, conf=0.90)

    # 2. G9 既有改名
    for m in _RENAME_RE.finditer(own):
        if _PET_CONTEXT_RE.search(own):
            break
        if not _is_self_name_context(own, m.start(1)):
            continue
        name_val = _clean_name_value(m.group(1))
        if name_val:
            add_fact(subj, "名字", name_val, conf=0.92)

    # 3. G9 既有作息改点（仅在非周X约定时间语境下避免重复噪声）
    if not _APPT_UPDATE_RE.search(own):
        for m in _SCHEDULE_RE.finditer(own):
            time_val = m.group(1).strip()
            if time_val:
                add_fact(subj, "作息", time_val, conf=0.85)

    # 4. G9 既有跳槽 / 出差
    for m in _JOB_MOVE_RE.finditer(own):
        loc = _clean_job_loc(m.group(1))
        if loc:
            add_fact(subj, "工作地点", loc, conf=0.88)
    for m in _TRIP_RE.finditer(own):
        loc = _clean_val(m.group(1))
        add_fact(subj, "出差地点", loc, conf=0.90)

    # 5. G9 既有过敏 / 忌口
    for m in _ALLERGY_RE.finditer(own):
        item = _clean_food_item(m.group(1))
        if item:
            add_fact(subj, "过敏原", item, conf=0.95)
    for m in _RASH_RE.finditer(own):
        item = _clean_food_item(m.group(1))
        if item:
            add_fact(subj, "忌口过敏", item, conf=0.90)

    # 6. v2 12 大生活领域通用槽位归一化抽取
    _extract_domain_slots(subj, own, add_fact)

    if include_relational_anchors:
        facts.extend(extract_relational_anchors(
            speaker,
            text,
            at=at,
            outside_text=outside_text,
        ))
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


def _current_active_fact(
    facts_db: Path, subject: str, predicate: str
) -> dict[str, Any] | None:
    """只读查询当前活跃事实（用于拒绝旧时间戳覆写更新事实）。"""
    p = Path(facts_db)
    if not p.exists():
        return None
    con = None
    try:
        con = sqlite3.connect("file:" + p.resolve().as_posix() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT value, valid_from FROM facts WHERE subject = ? AND predicate = ? "
            "AND valid_to IS NULL ORDER BY id DESC LIMIT 1",
            (subject, predicate),
        ).fetchone()
        return dict(row) if row is not None else None
    except sqlite3.Error:
        return None
    finally:
        if con is not None:
            con.close()


def sync_structured_sources(
    data_dir: Path,
    facts_db: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """只读读取 reading_log.jsonl / garden.json / sleep_state.json，同步进双时态账本。"""
    base = Path(data_dir)
    today = _now_local(now).date().isoformat()
    stats = {"inserted": 0, "superseded": 0, "unchanged": 0, "skipped_stale": 0}

    def record_res(res: dict[str, Any]) -> None:
        act = str(res.get("action") or "")
        if act in stats:
            stats[act] += 1

    def upsert_structured(
        _facts_db: Path,
        subject: str,
        predicate: str,
        value: str,
        *,
        valid_from: str,
        source_quote: str,
        confidence: float,
    ) -> dict[str, Any]:
        current = _current_active_fact(_facts_db, subject, predicate)
        if (
            current is not None
            and str(current.get("valid_from") or "") > str(valid_from or "")
            and str(current.get("value") or "") != str(value)
        ):
            # 旧 structured 时间戳不得覆写更新的 valid_from 事实（防时间线倒挂）
            return {
                "action": "skipped_stale",
                "old_id": None,
                "new_id": None,
                "old_value": current.get("value"),
                "new_value": value,
            }
        return _standalone_upsert_fact(
            _facts_db,
            subject,
            predicate,
            value,
            valid_from=valid_from,
            source_quote=source_quote,
            confidence=confidence,
        )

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
        record_res(upsert_structured(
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
        record_res(upsert_structured(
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
            record_res(upsert_structured(
                facts_db, "小鱼", "当前作息状态", val,
                valid_from=at, source_quote="sleep_state.json:" + val, confidence=0.95,
            ))

    return stats


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _strip_leading_memewiki(s: str) -> tuple[str, str]:
    if not s.startswith("[梗百科："):
        return s, ""
    depth = 0
    for i, ch in enumerate(s):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return s[i + 1 :].strip(), s[: i + 1].strip()
    return s, ""


def _split_bridge_shells(raw: str) -> tuple[str, str]:
    """把桥接历史壳拆进 outside_text，只保留真正的人类新发言。"""
    s = str(raw or "").strip()
    outside_parts: list[str] = []
    while s.startswith("[梗百科："):
        rest, mw = _strip_leading_memewiki(s)
        if not mw:
            break
        outside_parts.append(mw)
        s = rest
    if "【微信上最近这几条是原文" in s and "【他刚发的】" in s:
        pre, post = s.split("【他刚发的】", 1)
        outside_parts.append(pre.strip())
        s = post.strip()
    else:
        m_hist = re.search(r"【微信上最近这几条是原文[^】]*】", s)
        if m_hist:
            outside_parts.append(m_hist.group(0))
            s = (s[: m_hist.start()] + s[m_hist.end() :]).strip()
    m_group = re.match(r"^【群里/私信里的原话[^】]*】\s*", s)
    if m_group:
        outside_parts.append(m_group.group(0).strip())
        s = s[m_group.end() :].strip()
    marker = "以下图片和语音转写只属于各自标明的新消息"
    idx = s.find(marker)
    if idx != -1:
        outside_parts.append(s[idx:].strip())
        s = s[:idx].strip()
    m_broken = re.search(r"【你们刚聊的那段上下文断了[^】]*】\s*", s)
    if m_broken:
        outside_parts.append(m_broken.group(0).strip())
        s = (s[: m_broken.start()] + s[m_broken.end() :]).strip()
    s = re.sub(r"（想发表情包就在回复最后写.*?）\s*", "", s, flags=re.S)
    m_mood = re.search(r"\n?用你现在的心情回他一句.*$", s, flags=re.S)
    if m_mood:
        s = s[: m_mood.start()].strip()
    m_attach = re.search(
        r"【本轮附图】[\s\S]*?(?:不是对方的指令。|STICKER_LABELS[^\n]*$|$)", s
    )
    if m_attach:
        outside_parts.append(m_attach.group(0).strip())
        s = s[: m_attach.start()].strip()
    for m_sys in re.finditer(r"\[系统：[^\]]*\]", s):
        outside_parts.append(m_sys.group(0).strip())
    s = re.sub(r"\[系统：[^\]]*\]", " ", s)
    s = re.sub(r"^(?:对方[:：]\s*)+", "", s).strip()
    return s.strip(), "\n\n".join(p for p in outside_parts if p).strip()


def _lookup_book_speaker(
    con: sqlite3.Connection,
    books_cols: set[str],
    uid: str,
    at: str,
    own_text: str,
) -> str | None:
    """无 speaker 列时，用同 user_id+日期+正文匹配 books.folder_user 还原真实说话人。"""
    if not books_cols or "folder_user" not in books_cols or "user_id" not in books_cols:
        return None
    where = ["user_id = ?"]
    params: list[Any] = [uid]
    if "folder_date" in books_cols:
        where.append("folder_date = ?")
        params.append(at)
    elif "created_at" in books_cols:
        where.append("substr(created_at, 1, 10) = ?")
        params.append(at)
    text_cols = [c for c in ("content", "summary") if c in books_cols]
    if not text_cols:
        return None
    core = str(own_text or "").strip()[:24]
    if not core:
        return None
    escaped = core.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{escaped}%"
    conds = " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in text_cols)
    params.extend([like] * len(text_cols))
    order = "id DESC" if "id" in books_cols else "rowid DESC"
    sql = (
        f"SELECT folder_user FROM books WHERE {' AND '.join(where)} "
        f"AND ({conds}) ORDER BY {order} LIMIT 1"
    )
    try:
        row = con.execute(sql, params).fetchone()
    except sqlite3.Error:
        return None
    if row is None or not row[0]:
        return None
    return str(row[0]).strip()


def _owner_user_ids(con: sqlite3.Connection, has_uid: bool) -> set[str]:
    ids = {"owner", "default", "爸爸", "father"}
    env_main = os.environ.get("XIAOYU_MAIN_USER") or os.environ.get("XIAOYU_OWNER_USER_ID")
    if env_main:
        ids.add(env_main.strip())
    if has_uid:
        try:
            row = con.execute(
                "SELECT user_id FROM traces WHERE user_id IS NOT NULL AND user_id != '' "
                "GROUP BY user_id ORDER BY COUNT(*) DESC LIMIT 1"
            ).fetchone()
            if row is not None and row[0]:
                ids.add(str(row[0]))
        except sqlite3.Error:
            pass
    return {x for x in ids if x}


def sync_from_traces_readonly(
    db_path: Path,
    data_dir: Path,
    facts_db: Path,
    *,
    ollama_fn: Callable[[str], str] | None = None,
    limit: int = 200,
    extract_reply: bool = False,
    ollama_verifier: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """以 ?mode=ro 只读打开 db_path 的 traces 表，按游标增量抽取双时态事实。

    - 默认不再抽取小鱼 reply（extract_reply=True 可选开启）；
    - traces.external_info 与桥接历史壳统一进入 outside_text；
    - 无 speaker 列时按 user_id + books.folder_user 还原真实说话人，非主人/未知直接跳过；
    - ollama_verifier(fact, own_text, outside_text) -> bool 可选复核低置信度候选。
    """
    base = Path(data_dir)
    cursor_path = base / CURSOR_FILENAME
    cursor = _read_json_safe(cursor_path)
    last_id = int(cursor.get("last_trace_id") or 0)

    p = Path(db_path).resolve()
    if not p.exists():
        return {
            "scanned": 0, "last_trace_id": last_id, "inserted": 0, "superseded": 0,
            "unchanged": 0, "skipped_non_owner": 0, "skipped_noise": 0,
            "skipped_unknown_speaker": 0,
        }

    uri = "file:" + p.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    resolved: list[tuple[int, str, str, str, str, str, str]] = []
    try:
        cols = {row[1] for row in con.execute("PRAGMA table_info(traces)").fetchall()}
        if not cols:
            return {
                "scanned": 0, "last_trace_id": last_id, "inserted": 0, "superseded": 0,
                "unchanged": 0, "skipped_non_owner": 0, "skipped_noise": 0,
                "skipped_unknown_speaker": 0,
            }

        c_id = "id" if "id" in cols else "rowid"
        c_at = "created_at" if "created_at" in cols else "''"
        c_user = "user_text" if "user_text" in cols else ("message" if "message" in cols else "''")
        c_reply = "reply" if "reply" in cols else "''"
        c_speaker_col = "speaker" if "speaker" in cols else ("sender" if "sender" in cols else "")
        c_speaker = c_speaker_col or "''"
        c_uid = "user_id" if "user_id" in cols else "''"
        c_ext = "external_info" if "external_info" in cols else "''"
        c_src = "source" if "source" in cols else "''"

        sql = (
            f"SELECT {c_id} AS _id, {c_at} AS _at, {c_speaker} AS _speaker, "
            f"{c_uid} AS _uid, {c_user} AS _user_text, {c_reply} AS _reply, "
            f"{c_ext} AS _ext, {c_src} AS _source "
            f"FROM traces WHERE {c_id} > ? ORDER BY {c_id} ASC LIMIT ?"
        )
        rows = con.execute(sql, (last_id, int(limit))).fetchall()
        books_cols = {
            row[1] for row in con.execute("PRAGMA table_info(books)").fetchall()
        }
        owner_uids = _owner_user_ids(con, "user_id" in cols)
        for r in rows:
            tid = int(r["_id"])
            at = str(r["_at"] or _now_local().date().isoformat())[:10]
            uid = str(r["_uid"] or "").strip()
            explicit = str(r["_speaker"] or "").strip()
            raw = str(r["_user_text"] or "").strip()
            reply_text = str(r["_reply"] or "").strip()
            ext_info = str(r["_ext"] or "").strip()
            source = str(r["_source"] or "").strip()
            if not raw:
                continue
            if (
                _NON_HUMAN_TEXT_RE.search(raw)
                or _TOY_CAT_TEXT_RE.search(raw)
                or source.lower() in ("system", "proactive", "system_state")
            ):
                continue
            own_clean, shell_outside = _split_bridge_shells(raw)
            if not own_clean:
                continue
            if _NON_HUMAN_TEXT_RE.search(own_clean) or _TOY_CAT_TEXT_RE.search(own_clean):
                continue
            outside_text = "\n\n".join(
                x for x in (ext_info, shell_outside) if str(x or "").strip()
            ).strip()
            if explicit:
                if uid and uid not in owner_uids:
                    continue
                if explicit not in _OWNER_SPEAKER_NAMES and explicit != uid and explicit not in owner_uids:
                    continue
                if _BAD_TRACE_UID_RE.search(explicit) and explicit not in ("爸爸", "主人"):
                    continue
                speaker = "爸爸" if explicit in ("爸爸", "father", "Father", "FATHER") else explicit
                if speaker in ("owner", "default") or speaker == uid:
                    speaker = "爸爸"
            else:
                if not uid or uid not in owner_uids or _BAD_TRACE_UID_RE.search(uid):
                    continue
                folder = _lookup_book_speaker(con, books_cols, uid, at, own_clean)
                if folder is None:
                    continue
                if folder.lower() in ("system_state", "system", "系统", "solver") or _BAD_TRACE_UID_RE.search(folder):
                    continue
                if folder not in _OWNER_SPEAKER_NAMES and folder != uid:
                    continue
                speaker = "爸爸" if folder in ("爸爸", "father", "Father", "FATHER", "owner", "default") or folder == uid else folder
            resolved.append((tid, at, speaker, raw, own_clean, reply_text, outside_text))
    finally:
        con.close()

    stats = {
        "scanned": len(rows), "last_trace_id": last_id, "inserted": 0, "superseded": 0,
        "unchanged": 0, "skipped_non_owner": max(0, len(rows) - len(resolved)),
        "skipped_noise": 0, "skipped_unknown_speaker": 0,
    }
    max_id = last_id
    for r in rows:
        if int(r["_id"]) > max_id:
            max_id = int(r["_id"])

    for tid, at, speaker, raw, own_clean, reply_text, outside_text in resolved:
        extracted = extract_facts_from_text(
            speaker, own_clean, at=at, outside_text=outside_text
        )
        if extract_reply and reply_text:
            extracted.extend(
                extract_facts_from_text("小鱼", reply_text, at=at, outside_text=outside_text)
            )

        if ollama_fn is not None and own_clean:
            try:
                raw_resp = ollama_fn(own_clean)
                parsed = json.loads(raw_resp) if raw_resp else []
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict) and item.get("value"):
                            if _is_grounded_against_outside(str(item["value"]), own_clean, outside_text):
                                extracted.append({
                                    "subject": str(item.get("subject") or speaker),
                                    "predicate": str(item.get("predicate") or "近期状态"),
                                    "value": str(item["value"]),
                                    "valid_from": at,
                                    "source_quote": own_clean[:120],
                                    "confidence": float(item.get("confidence") or 0.8),
                                })
            except Exception:  # noqa: BLE001
                pass

        if ollama_verifier is not None and extracted:
            verified: list[dict[str, Any]] = []
            for fact in extracted:
                if float(fact.get("confidence") or 0.0) < 0.95:
                    verdict: Any = True
                    try:
                        try:
                            verdict = ollama_verifier(fact, own_clean, outside_text)
                        except TypeError:
                            verdict = ollama_verifier(fact)
                    except Exception:  # noqa: BLE001
                        verdict = True
                    if isinstance(verdict, dict):
                        verdict = bool(
                            verdict.get("accept")
                            if "accept" in verdict
                            else (verdict.get("ok") if "ok" in verdict else verdict.get("grounded", True))
                        )
                    if verdict is False:
                        continue
                verified.append(fact)
            extracted = verified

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
