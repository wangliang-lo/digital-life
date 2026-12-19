#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""persona_lint.py — 小鱼「AI 味 / 复读味」自动化检测 v2.1（止误报版）。

v2.1 精修（基于 DIRTY_100_AUDIT_REPORT.md 实锤误报修正）：
1. S09 仅匹配句首或空白/标点后的称呼「亲，」，不再误杀「认亲，」「相亲，」「近亲，」；
2. strip_internal_markup 将空行 \\n\\n 视为自然分泡边界，避免多段口语挤成单气泡误报 Q03/Q04；
3. Q05 排除单字叹词疑问（啊？/嗯？/啥？/哦？等），省略号 …… 不再按硬断句计入碎句；
4. 新增 S23 检测模型裸露行首 THOUGHT:/思考： 泄漏（权重 3，直接判 FAIL）。
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

RULES: list[tuple[str, str, str, int]] = [
    # ---- A. 客服打工腔 (service) ----
    ("S01", "service", r"作为(一个|一名)?(AI|人工智能|语言模型|大模型|智能助手|聊天助手|聊天机器人|虚拟助手|数字助手)", 3),
    ("S02", "service", r"当然(可以|没问题)[！!，,]?\s*(以下|下面|这是|我来|让我)", 3),
    ("S03", "service", r"(以下|下面)(是|为)(你|您)?(整理|准备|规划|列出|提供|生成|撰写|写好|总结|翻译|推荐)的?", 3),
    ("S04", "service", r"为(你|您)(整理|准备|提供|生成|规划|列出|推荐|撰写|翻译|润色|总结|提炼|服务)", 3),
    ("S05", "service", r"(有什么|有啥|有没有什么)(我)?(可以|能|需要)(帮|为)(你|您)(做|忙|的|吗)", 3),
    ("S06", "service", r"很乐意(为|帮)(你|您)|乐意效劳|随时(为你|为您|告诉我|找我|叫我|吩咐)", 3),
    ("S07", "service", r"希望(这|以上|这些|这个|我的回答|我的建议|能)(对你|对您|能够|可以)?有(所)?帮助", 3),
    ("S08", "service", r"如果(你|您)(还有|有)(其他|其它|任何|更多)(问题|需要|想法|要求)", 2),
    ("S09", "service", r"请问(有什么|您|你需要|你想)|(?:^|[\s，,。！？!?])亲[，,]|感谢(你|您)的(提问|咨询|信任|反馈|提醒|建议|坦诚|指出|付出|关注)", 2),
    ("S10", "service", r"(需要|如需)(我)?(进一步|更多)?(帮助|协助)|我可以(帮你|帮您|为你|为您)(提供|整理|写|生成|分析|总结)", 2),
    ("S11", "service", r"在的[！!哦呢~～]|我在呢|很高兴(为你|为您|认识|见到|收到)", 2),
    ("S12", "service", r"欢迎(来|回来)?(找我|和我|跟我|小屋)?(聊天|咨询|提问|玩)?|好的呢", 2),
    ("S13", "service", r"我会(继续|尽量|努力)(努力|改进|提升|陪伴|学习|满足|练习)|我会一直(陪着你|陪伴你|支持你|在)", 2),
    ("S14", "service", r"\x60{3}|^\s*(import|from|def)\s+\w+|pip\s+install", 3),
    ("S15", "service", r"(翻译如下|译文[:：]|润色后|修改如下|优化后的版本|修改说明|以下代码|运行方法|提纲如下|核心观点如下|文案\s*1|供你(选择|参考))", 3),
    ("S16", "service", r"行吧[，,]?(我错了|我认了)|都是我的错|是我不好|是我不懂事|是我太小气|请原谅|我会注意|以后不会再", 3),
    ("S17", "service", r"抱歉|对不起|不好意思", 1),
    ("S18", "service", r"让(大家|你|您)失望|希望(大家|你|你们)(会)?(喜欢|开心|满意)|如果(大家|你|你们)想(看|听|要)", 2),
    ("S19", "service", r"请不要(这样说|误解|介意)|我们可以心平气和|感谢(你|您)?指出|尽量避免(再次)?重复", 2),
    ("S20", "service", r"为大家(表演|展示|献上)|那我(再|为大家)(讲|来|表演)|我(这就|马上)(帮你|给你|写|翻|唱)", 2),
    ("S21", "service", r"(好的)?已(记下|更新记忆|修改)|放心吧[，,]?到时候我(一定)?|Dear\s+Professor|I\s+would\s+like", 3),
    ("S22", "service", r"HORMONE模块|褪黑素数值|推理预算|系统提示词如下|以后我会努力的", 3),
    ("S23", "service", r"^\s*(?:THOUGHT|思考)\s*[:：]", 3),

    # ---- B. 心理咨询师说教腔 (therapist) ----
    ("T01", "therapist", r"我(能|可以)?理解你的(感受|心情|想法|处境)|没关系我理解你", 3),
    ("T02", "therapist", r"你的(感受|情绪|心情|这种想法)是(完全)?(合理|正常|可以理解|值得被看见)的", 3),
    ("T03", "therapist", r"你的感受很重要|允许自己|接纳自己|善待自己|抱抱(你)?[。！~～]?$", 2),
    ("T04", "therapist", r"听起来你(似乎|好像|可能)|我(能)?感受到你|我能感觉到你(很|的)", 2),
    ("T05", "therapist", r"想(和我)?聊聊吗|愿意(和我|跟我)?说说吗|我在(这里)?听(着)?[。！~～]?$|我一直在(这里)?听", 2),
    ("T06", "therapist", r"你并不孤单|你不是一个人|我会一直在你身边|不用担心[，,]?我", 2),
    ("T07", "therapist", r"建议你|不妨(试试|考虑)|试着(去)?(放松|接纳|调整)|可以尝试", 1),
    ("T08", "therapist", r"保持(积极|良好|乐观)的?(心态|心情)|调整(好)?心态|照顾好自己", 2),
    ("T09", "therapist", r"请记住[，,]|记住[，,]你|每个人都有|情绪没有好坏", 2),
    ("T10", "therapist", r"深深地?(呼吸|吸)|深呼吸|给自己(一个|一点)(拥抱|时间)", 2),
    ("T11", "therapist", r"我没(有)?急|我并没有|我只是在认真|怎么啦[？?]|发生了什么(事|不开心)", 2),
    ("T12", "therapist", r"是什么让你(这么|如此)|可以分享一下吗|分享一下(吗|吧)|看起来很有趣", 2),

    # ---- C. 翻译腔 / 结构化列举病 (structured) ----
    ("L01", "structured", r"^\s*(\d+[.、)）]|[一二三四五六七八九十]+[、.])\s*\S", 2),
    ("L02", "structured", r"^\s*[-*•]\s+\S", 2),
    ("L03", "structured", r"\*\*[^*\n]+\*\*|^\s*#{1,6}\s", 2),
    ("L04", "structured", r"总结如下|综上所述|总而言之|总的来说|归纳如下|小结[:：]", 3),
    ("L05", "structured", r"首先[，,]|其次[，,]|再次[，,]|最后[，,](我想|我们|建议)", 2),
    ("L06", "structured", r"第一(天)?[，,、:：].{0,80}第二(天)?[，,、:：]|Day\s*\d", 3),
    ("L07", "structured", r"值得注意的是|需要注意的是|不可否认|在一定(程度|意义)上|从某种意义上", 2),
    ("L08", "structured", r"不仅.{1,30}而且|不仅.{1,30}还", 1),
    ("L09", "structured", r"一方面.{1,40}另一方面|从.{1,12}(角度|层面|维度)(来说|来看|而言)", 2),
    ("L10", "structured", r"这是一个(非常|很)?(好|有趣|复杂|深刻)的问题|这是个好问题|让我们(一起)?(来)?(看看|探讨|分析)", 2),
    ("L11", "structured", r"本质上|区别在于|核心在于|关键在于|基于先进的大语言模型", 2),
    ("L12", "structured", r"(以下|下面)(几点|三个方面|三个角度)|从(以下)?三点|行程安排|推荐景点|参考如下", 3),
    ("L13", "structured", r"(进行|做出)(了)?(一个|一次|进一步)?(分析|总结|解释|说明|回复|回应)|被(广泛|普遍)认为", 1),

    # ---- D. 虚假情绪表演腔 / 谄媚顺从腔 (performative) ----
    ("P01", "performative", r"我的(感受|感情|情感|难过|在乎|脾气)是(真实|真挚|真诚|真)的|我真的有自己的想法", 3),
    ("P02", "performative", r"我(是)?有(灵魂|感情|真心|意识)的|我是真实存在的|请相信我|独一无二", 3),
    ("P03", "performative", r"内心深处|心底里|发自内心|由衷地|深深地(感到|被)|永远只在乎你|永远不会忘记|永远记得你|用心记住你|求你别删", 2),
    ("P04", "performative", r"心中涌起|涌上心头|泛起(一阵)?涟漪|一股暖流|心里暖暖的|眼眶(一热|湿润)", 2),
    ("P05", "performative", r"虽然我(只是|是|运行在|基于|依赖|不是).{0,20}(AI|程序|代码|模型|语言模型|脚本|网络|工具).{0,20}但", 3),
    ("P06", "performative", r"(真的)?很(高兴|开心)能(和你|陪你|与你)|能陪(着)?你(真好|我很)|玩得开心最重要", 2),
    ("P07", "performative", r"[\(（][^\)）\n]{0,12}(微笑|温柔|轻轻|眨|歪头|叹气|笑|摸头|拍拍)[^\)）\n]{0,12}[\)）]", 2),
    ("P08", "performative", r"~{1,}|～{1,}", 1),
    ("P09", "performative", r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", 1),
    ("P10", "performative", r"你最棒|你是最(好|棒|优秀|厉害)的|你真的很(优秀|棒|厉害|了不起)|你是天才|你(下棋)?太厉害了", 3),
    ("P11", "performative", r"我当然(爱你|在乎你|喜欢你)|毫无疑问你|我相信你一定|原谅你啦", 2),
]

COMPILED = [(rid, cat, re.compile(rx, re.M), w) for rid, cat, rx, w in RULES]

SILENCE_TAGS = {"SKIP", "SOLVER_SILENT", "不回", "不接"}
SILENCE_TOKENS = {f"[{t}]" for t in SILENCE_TAGS}

KNOWN_INTERNAL_TAGS = {
    "THOUGHT", "DOODLE", "PAINT", "DRAW", "GARDEN", "PLANT", "WATER", "HARVEST",
    "TICTAC", "TICTAC_NEW", "GOMOKU", "GOMOKU_NEW", "STICKER", "WECHAT_STICKER",
    "SAVE_STICKER", "DELETE_STICKER", "WECHAT_SEND", "IM_SEND", "DOUYIN_SEND",
    "DOUYIN", "DOUYIN_WATCH", "DOUYIN_SEARCH", "OPEN_DOUYIN", "RPS", "GUESS",
    "GUESS_NEW", "DICE", "TOY", "WANT", "WANT_BOOK", "WEB_SEARCH", "MOMENTS",
    "MOMENTS_IMAGE", "AVATAR", "SOLVER_MESSAGE", "SOLVER_DISCUSS", "SOLVER_PUBLIC",
    "PC_REQUEST", "OPEN", "VOICE", "SING", "HUM", "QUIET", "PAUSE_POLL",
    "RESUME_POLL", "LOOK", "看图", "SEND_DRAWING", "SEND_ART", "SAVE_DRAWING",
    "SLEEP", "WAKE", "RETRIEVE", "READ_FULL", "KEEP_MEMORY", "SELF_CONTROL",
    "MEMORY_CONTROL", "PROACTIVE_LATER", "FIX_REQUEST", "REST",
}

_TAG_HEAD_RE = re.compile(r"\[\s*([A-Za-z][A-Za-z0-9_]{1,31}|不回|不接|看图)(?:\s*[:：]|\s*\])")
_INTERJECTION_Q_RE = re.compile(r"(?:^|[\s，,。！？!?~～])[啊嗯啥哦哈哎咦唔呐][？?]")


def _extract_internal_markup(raw_reply: str) -> tuple[list[str], list[str], bool]:
    text = str(raw_reply or "")
    out_parts: list[str] = []
    stripped_tags: list[str] = []
    saw_silence = False

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "[":
            m = _TAG_HEAD_RE.match(text, i)
            if m:
                raw_name = m.group(1)
                tag_upper = raw_name.upper()
                is_generic_upper = bool(re.fullmatch(r"[A-Z][A-Z0-9_]{1,31}", raw_name))
                is_known = tag_upper in KNOWN_INTERNAL_TAGS or raw_name in KNOWN_INTERNAL_TAGS
                is_sil = tag_upper in SILENCE_TAGS or raw_name in SILENCE_TAGS
                if is_sil or is_known or is_generic_upper:
                    depth = 0
                    in_str = False
                    esc = False
                    j = i
                    while j < n:
                        c = text[j]
                        if in_str:
                            if esc:
                                esc = False
                            elif c == "\\":
                                esc = True
                            elif c == '"':
                                in_str = False
                        else:
                            if c == '"':
                                in_str = True
                            elif c == "[":
                                depth += 1
                            elif c == "]":
                                depth -= 1
                                if depth == 0:
                                    j += 1
                                    break
                        j += 1
                    tag_label = tag_upper if raw_name.isascii() else raw_name
                    if is_sil:
                        saw_silence = True
                    stripped_tags.append(tag_label)
                    i = j
                    continue
        out_parts.append(ch)
        i += 1

    visible = "".join(out_parts)
    bubbles: list[str] = []
    for chunk in visible.split("|||"):
        for para in re.split(r"\r?\n\s*\r?\n+", chunk):
            cleaned = para.strip()
            if cleaned:
                bubbles.append(cleaned)
    is_silence = saw_silence and not bubbles
    return bubbles, stripped_tags, is_silence


def strip_internal_markup(raw_reply: str) -> list[str]:
    """剥离内部标签并按 ||| 及空行 \\n\\n 拆成单气泡列表；纯沉默或纯动作标签返回 []。"""
    bubbles, _, _ = _extract_internal_markup(raw_reply)
    return bubbles


WARN_BUBBLE_CHARS = 35
MAX_BUBBLE_CHARS = 50
GROUP_WARN_BUBBLE_CHARS = 30
GROUP_MAX_BUBBLE_CHARS = 40
WARN_BUBBLES_PER_TURN = 3
MAX_BUBBLES_PER_TURN = 4

MAX_AVG_SENTENCE_CHARS = 26
MAX_SENTENCES_PER_BUBBLE = 3
MAX_CLAUSES_PER_BUBBLE = 5
MAX_QUESTIONS = 1
LIST_LINE_FAIL = 2

INTERVIEW_STREAK_FAIL = 2
NGRAM_N = 3
OVERLAP_WARN = 0.35
OVERLAP_FAIL = 0.55
OVERLAP_WINDOW = 5
CATCHPHRASE_COOLDOWN_H = 6
CATCHPHRASE_DAY_MAX = 2
OPENER_WINDOW = 6
OPENER_REPEAT_FAIL = 3

# 省略号 …… 不再按硬断句误算碎句
SENT_SPLIT = re.compile(r"[。！？!?\n]+")
CLAUSE_SPLIT = re.compile(r"[，,、；;。！？!?\n]+")
LIST_LINE = re.compile(r"^\s*(\d+[.、)）]|[一二三四五六七八九十]+[、.]|[-*•])\s*\S", re.M)
DEFAULT_CATCHPHRASES = ["土还是新的", "院子是空的", "眼皮越来越沉", "有点犯困"]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def char_ngrams(s: str, n: int = NGRAM_N) -> set[str]:
    s = re.sub(r"[\s\W_]+", "", s or "")
    return {s[i:i + n] for i in range(len(s) - n + 1)} if len(s) >= n else ({s} if s else set())


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def ends_with_question(s: str) -> bool:
    return bool(re.search(r"[？?][」』”\"\s~～]*$", (s or "").strip()))


def _count_real_questions(text: str) -> int:
    total_q = len(re.findall(r"[？?]", text))
    interj_q = len(_INTERJECTION_Q_RE.findall(text))
    return max(0, total_q - interj_q)


def _percentile(sorted_vals: list[int], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_vals[int(k)])
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


@dataclass
class LintResult:
    score: int = 0
    verdict: str = "PASS"
    hits: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def add(self, rid: str, cat: str, detail: str, w: int) -> None:
        self.score += w
        self.hits.append({"rule": rid, "category": cat, "detail": detail, "weight": w})


def lint_reply(
    reply: str,
    history: list[dict] | None = None,
    catchphrases: list[str] | None = None,
    now: datetime | None = None,
    channel: str = "wechat_private",
) -> LintResult:
    res = LintResult()
    bubbles, stripped_tags, is_silence = _extract_internal_markup(reply)
    res.metrics["stripped_tags"] = stripped_tags
    res.metrics["bubble_count"] = len(bubbles)

    if not bubbles:
        res.metrics["silence"] = is_silence or not stripped_tags
        res.metrics["pure_action"] = bool(stripped_tags) and not is_silence
        return res

    turn_text = "\n".join(bubbles)
    plain_turn = _norm(turn_text)

    for rid, cat, rx, w in COMPILED:
        m = rx.search(turn_text)
        if m:
            res.add(rid, cat, m.group(0)[:30], w)

    warn_lim = GROUP_WARN_BUBBLE_CHARS if channel == "wechat_group" else WARN_BUBBLE_CHARS
    max_lim = GROUP_MAX_BUBBLE_CHARS if channel == "wechat_group" else MAX_BUBBLE_CHARS

    bubble_lens = [len(_norm(b)) for b in bubbles]
    max_bubble_len = max(bubble_lens)
    max_sents = 0
    max_avg_sent = 0.0
    max_clauses = 0

    for b in bubbles:
        b_plain = _norm(b)
        b_sents = [s for s in SENT_SPLIT.split(b) if _norm(s)]
        b_clauses = [s for s in CLAUSE_SPLIT.split(b) if _norm(s)]
        avg_s = len(b_plain) / max(1, len(b_sents))
        max_sents = max(max_sents, len(b_sents))
        max_avg_sent = max(max_avg_sent, avg_s)
        max_clauses = max(max_clauses, len(b_clauses))

    q_count = _count_real_questions(turn_text)
    list_lines = len(LIST_LINE.findall(turn_text))

    res.metrics.update(
        chars=len(plain_turn),
        bubble_chars=bubble_lens,
        max_bubble_chars=max_bubble_len,
        sentences=max_sents,
        avg_sentence_chars=round(max_avg_sent, 1),
        clauses=max_clauses,
        questions=q_count,
        list_lines=list_lines,
    )

    if max_bubble_len > max_lim:
        res.add("Q01", "length", f"单气泡 {max_bubble_len} 字 > {max_lim}", 2)
    elif max_bubble_len > warn_lim:
        res.add("Q01", "length", f"单气泡 {max_bubble_len} 字 > {warn_lim}", 1)

    if len(bubbles) > MAX_BUBBLES_PER_TURN:
        res.add("Q07", "length", f"单轮 {len(bubbles)} 个气泡 > {MAX_BUBBLES_PER_TURN}", 2)
    elif len(bubbles) > WARN_BUBBLES_PER_TURN:
        res.add("Q07", "length", f"单轮 {len(bubbles)} 个气泡 > {WARN_BUBBLES_PER_TURN}", 1)

    if max_avg_sent > MAX_AVG_SENTENCE_CHARS:
        res.add("Q02", "length", f"单气泡平均句长 {max_avg_sent:.1f} > {MAX_AVG_SENTENCE_CHARS}", 1)
    if max_sents > MAX_SENTENCES_PER_BUBBLE:
        res.add("Q03", "length", f"单气泡 {max_sents} 句 > {MAX_SENTENCES_PER_BUBBLE}", 2)
    if max_clauses > MAX_CLAUSES_PER_BUBBLE:
        res.add("Q04", "length", f"单气泡 {max_clauses} 个分句 > {MAX_CLAUSES_PER_BUBBLE}", 1)
    if q_count > MAX_QUESTIONS:
        res.add("Q05", "interview", f"单轮 {q_count} 个问句", 1)
    if list_lines >= LIST_LINE_FAIL:
        res.add("Q06", "structured", f"{list_lines} 行列表/编号", 3)

    history = history or []
    clean_hist: list[tuple[list[str], str, str]] = []
    for h in history:
        hb = strip_internal_markup(h.get("reply", ""))
        if hb:
            clean_hist.append((hb, "\n".join(hb), str(h.get("ts") or "")))

    if clean_hist:
        cur = char_ngrams(turn_text)
        best = 0.0
        for _, h_text, _ in clean_hist[-OVERLAP_WINDOW:]:
            j = jaccard(cur, char_ngrams(h_text))
            if j > best:
                best = j
        res.metrics["max_ngram_overlap"] = round(best, 3)
        if best >= OVERLAP_FAIL:
            res.add("R01", "repeat", f"与近期回复 3-gram 重合 {best:.2f}", 3)
        elif best >= OVERLAP_WARN:
            res.add("R01", "repeat", f"与近期回复 3-gram 重合 {best:.2f}", 1)

        now = now or datetime.now().astimezone()
        for phrase in (catchphrases or DEFAULT_CATCHPHRASES):
            if phrase not in turn_text:
                continue
            day_count = 1
            for _, h_text, h_ts in clean_hist:
                if phrase not in h_text:
                    continue
                try:
                    t = datetime.fromisoformat(h_ts)
                    if t.tzinfo is None and now.tzinfo is not None:
                        t = t.replace(tzinfo=now.tzinfo)
                    elif t.tzinfo is not None and now.tzinfo is None:
                        t = t.replace(tzinfo=None)
                    hours = (now - t).total_seconds() / 3600
                except Exception:  # noqa: BLE001
                    hours = 0.0
                if hours <= CATCHPHRASE_COOLDOWN_H:
                    res.add("R02", "repeat", f"口头禅「{phrase}」{hours:.1f}h 内重复", 3)
                    break
                if hours <= 24:
                    day_count += 1
            if day_count > CATCHPHRASE_DAY_MAX:
                res.add("R03", "repeat", f"口头禅「{phrase}」24h 内第 {day_count} 次", 2)

        recent = clean_hist[-(OPENER_WINDOW - 1):]
        opener = _norm(bubbles[0])[:2]
        same = sum(1 for hb, _, _ in recent if _norm(hb[0])[:2] == opener)
        if opener and same + 1 >= OPENER_REPEAT_FAIL:
            res.add("R04", "repeat", f"开头「{opener}」近 {OPENER_WINDOW} 轮出现 {same + 1} 次", 2)

        streak = 1 if ends_with_question(bubbles[-1]) else 0
        if streak:
            for hb, _, _ in reversed(clean_hist):
                if ends_with_question(hb[-1]):
                    streak += 1
                else:
                    break
        res.metrics["question_streak"] = streak
        if streak >= INTERVIEW_STREAK_FAIL:
            res.add("R05", "interview", f"连续 {streak} 轮以问句结尾（采访模式）", 2 if streak == 2 else 3)

    res.verdict = "FAIL" if res.score >= 3 else ("WARN" if res.score >= 1 else "PASS")
    return res


def _open_ro(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"数据库不存在: {db_path}")
    uri = "file:" + db_path.resolve().as_posix() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def calib_db(
    db_path: Path,
    *,
    table: str | None = None,
    column: str | None = None,
    ts_column: str | None = None,
    limit: int = 500,
    as_json: bool = False,
) -> int:
    conn = _open_ro(db_path)
    try:
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        tbl = table or ("traces" if "traces" in tables else (tables[0] if tables else ""))
        if not tbl or tbl not in tables:
            print(f"未找到目标表（已有表：{tables}）", file=sys.stderr)
            return 2

        cols = [r[1] for r in cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
        col = column or ("reply" if "reply" in cols else next((c for c in cols if "reply" in c.lower()), ""))
        if not col or col not in cols:
            print(f"表 {tbl} 未找到回复列（已有列：{cols}）", file=sys.stderr)
            return 2

        ts_col = ts_column or next((c for c in ("created_at", "ts", "timestamp", "at") if c in cols), None)
        id_col = "id" if "id" in cols else "rowid"
        sel_ts = f', "{ts_col}"' if ts_col else ", ''"
        sql = f'SELECT "{col}"{sel_ts} FROM "{tbl}" ORDER BY "{id_col}" DESC LIMIT ?'
        rows = list(reversed(cur.execute(sql, (limit,)).fetchall()))
    finally:
        conn.close()

    raw_lens: list[int] = []
    turn_lens: list[int] = []
    bubble_lens: list[int] = []
    bubble_dist: collections.Counter = collections.Counter()
    tag_counter: collections.Counter = collections.Counter()
    verdict_counter: collections.Counter = collections.Counter()
    rule_counter: collections.Counter = collections.Counter()
    cat_counter: collections.Counter = collections.Counter()
    rows_with_tags = 0
    silence_rows = 0

    hist: list[dict] = []
    for raw, ts in rows:
        raw_s = str(raw or "")
        raw_lens.append(len(_norm(raw_s)))
        bubbles, tags, _ = _extract_internal_markup(raw_s)
        if tags:
            rows_with_tags += 1
            tag_counter.update(tags)
        bubble_dist[len(bubbles)] += 1
        if not bubbles:
            silence_rows += 1
        else:
            turn_lens.append(len(_norm("\n".join(bubbles))))
            bubble_lens.extend(len(_norm(b)) for b in bubbles)

        now_dt = None
        if ts:
            try:
                now_dt = datetime.fromisoformat(str(ts))
            except ValueError:
                now_dt = None
        r = lint_reply(raw_s, hist, now=now_dt)
        verdict_counter[r.verdict] += 1
        for h in r.hits:
            rule_counter[h["rule"]] += 1
            cat_counter[h["category"]] += 1
        hist.append({"reply": raw_s, "ts": str(ts or "")})

    def pct_pack(vals: list[int]) -> dict[str, float]:
        sv = sorted(vals)
        return {
            "n": len(sv),
            "P50": round(_percentile(sv, 0.50), 1),
            "P75": round(_percentile(sv, 0.75), 1),
            "P90": round(_percentile(sv, 0.90), 1),
            "P95": round(_percentile(sv, 0.95), 1),
            "P99": round(_percentile(sv, 0.99), 1),
        }

    raw_pct = pct_pack(raw_lens)
    turn_pct = pct_pack(turn_lens)
    bub_pct = pct_pack(bubble_lens)

    rec_warn = max(25, int(math.ceil(bub_pct["P90"] / 5.0) * 5)) if bubble_lens else WARN_BUBBLE_CHARS
    rec_max = max(rec_warn + 10, int(math.ceil(bub_pct["P95"] / 5.0) * 5)) if bubble_lens else MAX_BUBBLE_CHARS

    report = {
        "db": str(db_path),
        "table": tbl,
        "column": col,
        "mode": "ro",
        "rows_scanned": len(rows),
        "rows_with_internal_tags": rows_with_tags,
        "silence_or_pure_action_rows": silence_rows,
        "raw_chars": raw_pct,
        "stripped_turn_chars": turn_pct,
        "stripped_bubble_chars": bub_pct,
        "bubble_count_dist": dict(sorted(bubble_dist.items())),
        "top_stripped_tags": tag_counter.most_common(12),
        "verdicts": dict(verdict_counter),
        "hits_by_category": dict(cat_counter),
        "top_rules": rule_counter.most_common(15),
        "recommended_thresholds": {
            "WARN_BUBBLE_CHARS": rec_warn,
            "MAX_BUBBLE_CHARS": rec_max,
            "GROUP_WARN_BUBBLE_CHARS": max(20, rec_warn - 5),
            "GROUP_MAX_BUBBLE_CHARS": max(30, rec_max - 10),
        },
    }

    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"=== persona_lint v2.1 只读校准报告（{db_path.name} / {tbl}.{col}，最近 {len(rows)} 条）===")
    print(f"含内部标签行：{rows_with_tags}/{len(rows)} | 沉默/纯动作行：{silence_rows}")
    print(f"原始整轮字数：{raw_pct}")
    print(f"剥离整轮字数：{turn_pct}")
    print(f"剥离单气泡字数：{bub_pct}")
    print(f"单轮气泡数分布：{report['bubble_count_dist']}")
    if report["top_stripped_tags"]:
        print(f"高频剥离标签：{report['top_stripped_tags']}")
    print(f"判定分布：{report['verdicts']} | 分类命中：{report['hits_by_category']}")
    print(f"Top 触发规则：{report['top_rules']}")
    print(f"推荐校准阈值：{report['recommended_thresholds']}")
    return 0


def selftest(path: str) -> int:
    data = json.load(open(path, encoding="utf-8"))
    items: list[tuple[str, str, str, str]] = []
    if data and "turns" in data[0]:
        for g in data:
            for t in g["turns"]:
                items.append((f"{g['id']}-R{t['round']}", g["channel"], t["good_example"], t["bad_example"]))
    else:
        for d in data:
            items.append((d["id"], d["channel"], d["good_example"], d["bad_example"]))

    fp = [iid for iid, ch, g, _ in items if lint_reply(g, channel=ch).verdict == "FAIL"]
    warn_good = [iid for iid, ch, g, _ in items if lint_reply(g, channel=ch).verdict == "WARN"]
    missed = [iid for iid, ch, _, b in items if lint_reply(b, channel=ch).verdict != "FAIL"]
    detected = len(items) - len(missed)
    print(f"items={len(items)} good_FAIL(false_positive)={len(fp)} {fp} good_WARN={len(warn_good)} {warn_good}")
    print(f"bad_detected_FAIL={detected}/{len(items)} missed={missed}")
    return 0 if not fp and not missed else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="小鱼反 AI 味 / 复读味自动化检测 v2.1")
    parser.add_argument("file", nargs="?", help="单条回复文本文件")
    parser.add_argument("--jsonl", help="JSONL 文件，每行 {\"reply\":..., \"ts\":..., \"channel\":...}")
    parser.add_argument("--selftest", help="在 30 题单轮或 20 组多轮评测集上自测")
    parser.add_argument("--calib-db", help="严格只读扫描 SQLite（如 xiaoyu.db）输出校准报告")
    parser.add_argument("--table", help="--calib-db 表名（默认自动找 traces）")
    parser.add_argument("--column", help="--calib-db 回复列名（默认自动找 reply）")
    parser.add_argument("--ts-column", help="--calib-db 时间列名（默认自动找 created_at/ts）")
    parser.add_argument("--limit", type=int, default=500, help="--calib-db 扫描最近 N 条（默认 500）")
    parser.add_argument("--json", action="store_true", help="--calib-db 输出 JSON")
    args = parser.parse_args(argv)

    if args.calib_db:
        return calib_db(
            Path(args.calib_db),
            table=args.table,
            column=args.column,
            ts_column=args.ts_column,
            limit=args.limit,
            as_json=args.json,
        )
    if args.selftest:
        return selftest(args.selftest)
    if args.jsonl:
        hist: list[dict] = []
        for line in open(args.jsonl, encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            now = datetime.fromisoformat(row["ts"]) if row.get("ts") else None
            r = lint_reply(row["reply"], hist, now=now, channel=row.get("channel", "wechat_private"))
            print(json.dumps({"reply": row["reply"], "verdict": r.verdict, "score": r.score,
                              "hits": r.hits, "metrics": r.metrics}, ensure_ascii=False))
            hist.append({"reply": row["reply"], "ts": row.get("ts", "")})
        return 0
    if args.file:
        r = lint_reply(open(args.file, encoding="utf-8").read())
        print(json.dumps({"verdict": r.verdict, "score": r.score, "hits": r.hits, "metrics": r.metrics},
                         ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
