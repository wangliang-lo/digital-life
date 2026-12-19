"""SQLite 记忆图书馆、检索结果与原子去重。"""
from __future__ import annotations

import functools
import json
import logging
import math
import os
import random
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Sequence

from config import (
    CONTROL_DECAY_MAX, CONTROL_DECAY_MIN, DECAY_AMOUNT, DECAY_IDLE_DAYS,
    DREAM_SAMPLE_LIMIT, EMOTIONAL_RECALL_THRESHOLD, GHOST_MV_THRESHOLD,
    GHOST_TTL_DAYS, MAX_HITS, MEMORY_CUE_PATTERN, MIN_RELEVANCE_SCORE, MV_CAP, MV_PER_HIT,
    NEGATIVE_EMOTIONS, PERSONA_MEMORY_WINDOW, RECENCY_HALF_WINDOW_DAYS, RECENCY_WEIGHT, REINFORCE_MV_BOOST,
    RETRIEVAL_PROB_DIVISOR,
    RETRIEVAL_PROB_MIN, SUMMARY_MV_THRESHOLD,
)
from utils import clamp, dt_to_str, relative_time_label, str_to_dt

log = logging.getLogger("memory")

# 问句脚手架：这些词只说明"对方在问一件事"，本身不是要检索的内容。
# 不剔掉的话，问「你还记得下雨天的事吗」会命中一堆「你还记得我昨天说加班吗」这种
# 旧问句记忆——它们含的"你还记得"字样拿满关键词分，真正发生的事反而被挤掉。
QUESTION_SCAFFOLD = re.compile(
    r"(你还记得|还记得吗|还记得|记不记得|记得吗|我上次|上次说|上次|跟你说过|跟你说|"
    r"和你说过|和你说|我们之前说过|我们之前说|我们之前|之前说过|之前说|"
    r"那件事|那件事吗|那事儿|你说过|我说过|叫什么|叫啥|什么来着|来着)"
)


def strip_question_scaffold(text: str) -> str:
    """把问句里的"脚手架"去掉，只留下真正要检索的内容。"""
    cleaned = QUESTION_SCAFFOLD.sub(" ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


# 关键词打分时不算数的字：只出现在词尾/词首的语气和代词，或者本身就是空词。
_FUNCTION_CHARS = "的了是吗呢吧啊呀嘛哦我你他她它说个这那还就都也"
KEYWORD_STOPWORDS = frozenset(
    {"什么", "怎么", "为什么", "时候", "这个", "那个", "我们", "你们", "他们",
     "一下", "一点", "事情", "东西", "什么样", "告诉我"}
)


_JIEBA = None
_JIEBA_TRIED = False


def _jieba():
    global _JIEBA, _JIEBA_TRIED
    if not _JIEBA_TRIED:
        _JIEBA_TRIED = True
        try:
            import logging as _logging  # noqa: PLC0415
            import jieba as _jb  # noqa: PLC0415

            _jb.setLogLevel(_logging.WARNING)
            _JIEBA = _jb
        except Exception:  # noqa: BLE001
            _JIEBA = None
    return _JIEBA



_QUOTED_QUESTION = re.compile(r'“([^”\n]{2,100})”|「([^」\n]{2,100})」|"([^"\n]{2,100})"')


def _attribution_bonus(query: str, content: str) -> float:
    """Prefer a labeled turn supporting the attribution asked about in a quoted question."""
    quotes = list(_QUOTED_QUESTION.finditer(query))
    if len(quotes) != 1:
        return 0.0
    quote = quotes[0]
    words = next(value for value in quote.groups() if value is not None)
    question = query[:quote.start()] + query[quote.end():]
    if any(word in question for word in ("不是", "并非", "没有", "还是", "并未")):
        return 0.0
    reporting = "转述" in question
    for line in content.splitlines():
        label, sep, body = line.partition("：")
        if not sep:
            continue
        label, body = label.strip(), body.strip()
        actor = label.removesuffix("说")
        if label in ("她", "我回答"):
            actor = "你"
        elif label in ("对方", "用户说"):
            actor = "对方"
        elif not label.endswith("说") or not re.fullmatch(r"[一-龥]{1,8}", actor):
            continue
        if reporting:
            # Attribute the report to the outer speaker, never to the quoted source.
            nested = re.fullmatch(r"([一-龥]{1,8}?)(?:说|讲)[：:]?[“「](.+)[”」][。！？]?", body)
            if nested and not nested[1].endswith(("没", "没有", "未", "不")) and nested[2] == words and any(
                subject + verb in question for subject in (actor, "谁")
                for verb in ("转述", "向你转述", "跟你转述")
            ):
                return 40.0
        elif body.strip("“”「」") == words and any(
            actor + verb in question for verb in ("亲口说", "当时说", "回答", "回复")
        ):
            return 40.0
    return 0.0


_DATE_IN_RECALL = re.compile(
    r"(?<![0-9〇零一二三四五六七八九十])(?:([0-9〇零一二三四五六七八九]{4})年)?"
    r"([0-9一二三四五六七八九十]{1,3})月([0-9一二三四五六七八九十]{1,3})[日号]"
)


def _quoted_turn_date_matches(query: str, folder_date: str) -> bool:
    """Disambiguate verbatim turns only when the question names a single calendar date."""
    dates = list(_DATE_IN_RECALL.finditer(query))
    if len(dates) != 1:
        return False
    year, month, day = dates[0].groups()
    digits = str.maketrans("〇零一二三四五六七八九", "00123456789")

    def number(part: str) -> int:
        part = part.translate(digits)
        if "十" in part:
            tens, units = part.split("十")
            return int(tens or "1") * 10 + int(units or "0")
        return int(part)

    try:
        recorded = datetime.fromisoformat(folder_date[:10])
        return ((not year or number(year) == recorded.year)
                and number(month) == recorded.month and number(day) == recorded.day)
    except ValueError:
        return False


def content_tokens(text: str) -> list[str]:
    """从一句话里取真正有信息量的词。

    2026-11-16 改：以前是"2~4 字滑窗"，一句"看书呢"会拆出 看书/书呢，
    满库都是这些碎片，稀有度拉不开、检索被噪声淹。现在优先用 jieba 分词，
    只留实词；没有 jieba 时退回滑窗（老行为）。
    """
    raw = str(text or "")
    tokens: list[str] = []

    jb = _jieba()
    if jb is not None:
        for word in jb.lcut(raw):
            word = word.strip()
            if len(word) < 2:
                continue
            if word.isdigit():   # 2026-11-16：纯数字（日期/楼层/编号）不当关键词
                continue
            if re.fullmatch(r"[\u4e00-\u9fff]+", word) and word in KEYWORD_STOPWORDS:
                continue
            if word not in tokens:
                tokens.append(word)
        # 只保留 jieba 分出来的词；不要再补滑窗片段（那会重新把噪声带回来）
    else:
        for run in re.findall(r"[\u4e00-\u9fff]+", raw):
            for size in (4, 3, 2):
                for start in range(len(run) - size + 1):
                    token = run[start : start + size].strip(_FUNCTION_CHARS)
                    if len(token) < 2 or token in KEYWORD_STOPWORDS:
                        continue
                    if token not in tokens:
                        tokens.append(token)

    for latin in re.findall(r"[A-Za-z0-9]{2,}", raw):
        if latin.lower() not in tokens:
            tokens.append(latin.lower())
    return tokens[:24]

PRIVATE_HOURS = (23, 0, 1, 2, 3, 4, 5)
PRIVATE_KEYWORDS = (
    "睡不着", "失眠", "想你", "梦到", "难过", "哭", "崩溃", "眼泪", "孤独", "害怕",
    "委屈", "心口", "抱", "亲", "我爱你", "喜欢我", "秘密", "对不起",
    "深夜", "凌晨", "半夜", "关了灯", "别走", "别离开", "舍不得",
)
PRIVATE_EMOTIONS = ("难过", "委屈", "害怕", "孤独", "愤怒", "亲密", "爱", "想", "依赖")


def is_private_memory(summary: str = "", content: str = "", emotion_tag: str = "",
                      created_at: str = "") -> bool:
    """这条记忆算不算"私事"（对非主人要藏起来的那种）。

    判据（任一命中就算私事）：
      * 发生在深夜 23:00-06:00
      * 摘要/正文里有情绪化、贴身的关键词
      * 情绪标签是重情绪
    """
    from datetime import datetime as _dt

    blob = str(summary or "") + str(content or "")
    try:
        if created_at:
            stamp = str(created_at).replace("Z", "+00:00")
            when = _dt.fromisoformat(stamp)
            if when.tzinfo is None:
                when = when.astimezone()
            if when.hour in PRIVATE_HOURS:
                return True
    except Exception:  # noqa: BLE001
        pass
    if any(word in blob for word in PRIVATE_KEYWORDS):
        return True
    tag = str(emotion_tag or "")
    return any(word in tag for word in PRIVATE_EMOTIONS)


@dataclass
class RetrievalHit:
    book_id: int
    summary: str
    content: str
    emotion_tag: str
    status: str
    mv: float
    score: float
    folder_date: str
    folder_user: str
    folder_event: str
    created_at: str = ""
    decay_rate: float = 1.0
    ghost_hits: int = 0
    deep: bool = False
    score_breakdown: dict[str, float] | None = None
    # 不是"被问到的那件事"，只是时间上最近发生的事（兜底补位），必须让她看得出来
    fallback: bool = False
    # Track B2：离线海马体 1-hop 联想（渲染压缩 + 来源元信息）
    assoc: bool = False
    assoc_from: dict[str, Any] | None = None

    content_truncated: bool = False

    def complete_turn(self, topic: str, pronoun: str, speaker: str) -> str:
        if (not speaker or self.folder_user != speaker or self.status != "detail" or not self.deep
                or self.fallback or self.content_truncated or getattr(self, "assoc", False)):
            return ""
        lines = self.content.strip().splitlines()
        if len(lines) != 1:
            return ""
        label, sep, words = lines[0].partition("：")
        allowed = ("她", "我回答") if pronoun == "你" else ("用户说", "对方", speaker + "说")
        if not sep or label not in allowed or topic not in words:
            return ""
        # Limit automatic quoting to plain, visibly complete direct speech.
        if (not words.endswith(("。", "！", "？")) or
                re.search(r"说|转述|提过|听闻|据称|告诉|表示|[：:“”「」【】<>\[\]…]|\.{3}", words)):
            return ""
        return words

    def quote_evidence(self) -> str:
        """Describe a single labeled transcript turn without inferring a person's identity."""
        if self.status != "detail" or self.fallback or not self.deep:
            return ""
        lines = self.content.strip().splitlines()
        if len(lines) != 1:
            return ""
        speaker, sep, words = lines[0].partition("：")
        if not sep or not words.strip() or speaker not in ("对方", "用户说", "我回答", "她", "爸爸说"):
            return ""
        incomplete = self.content_truncated or words.rstrip().endswith(("…", "..."))
        label = "发言残片，仅可引用可见部分" if incomplete else "对话记录，可逐字引用此发言"
        return f"[{label}；发言标签={speaker}] {words}"

    def prompt_line(self, mood_congruent: bool = False, now: datetime | None = None) -> str:
        """给大模型的单行记忆。幽灵只给情绪，不给细节。"""
        prefix = "(翻旧账) " if mood_congruent else ""
        stamp = relative_time_label(self.created_at, now)
        stamp_prefix = f"[{stamp}] " if stamp else ""
        # Summary-only evidence can establish the gist, but cannot support a verbatim quote.
        gist = "（只记得大意，原话已忘）" if self.status == "summary" else ""
        if self.fallback and self.status != "ghost":
            # 兜底补位的"最近的事"：标清楚，免得她把它当成对方问的那段回忆。
            label = "[最近的事·未必相关]"
            if self.deep and self.status == "detail" and self.content:
                return f"{prefix}- {stamp_prefix}{label} {self.content}"
            return f"{prefix}- {stamp_prefix}{label} {gist}{self.summary or '（只有一点模糊的印象）'}"
        if self.status == "ghost":
            if self.ghost_hits > 3:
                return (
                    f"{prefix}- {stamp_prefix}[幽灵·麻木] 一种连你自己都觉得有些陌生的、遥远的"
                    f"{self.emotion_tag}，仿佛那是上辈子的事。"
                )
            return (
                f"{prefix}- {stamp_prefix}[幽灵] 你不记得具体细节了，"
                f"但心里有一种淡淡的{self.emotion_tag}感。"
            )
        if self.deep and self.status == "detail" and self.content:
            return f"{prefix}- {stamp_prefix}[细节] {self.content}"
        if self.assoc and self.summary:
            _short = self.summary[:34]
            return f"{prefix}- {stamp_prefix}[相关] {gist}{_short}"
        if self.summary:
            return f"{prefix}- {stamp_prefix}[书皮] {gist}{self.summary}"
        return f"{prefix}- {stamp_prefix}[余温] 只记得当时有一点{self.emotion_tag}。"

    def to_dict(self) -> dict[str, Any]:
        return {
            "book_id": self.book_id,
            "summary": self.summary,
            "content": self.content,
            "emotion_tag": self.emotion_tag,
            "status": self.status,
            "mv": round(float(self.mv or 0.0), 2),
            "score": round(float(self.score or 0.0), 2),
            "folder_date": self.folder_date,
            "folder_user": self.folder_user,
            "folder_event": self.folder_event,
            "created_at": self.created_at,
            "decay_rate": round(self.decay_rate, 3),
            "ghost_hits": self.ghost_hits,
            "deep": self.deep,
            "fallback": self.fallback,
            "assoc": self.assoc,
            "assoc_from": self.assoc_from,
            "score_breakdown": self.score_breakdown or {},
        }

_RECALL_TOPIC = r"(?:上次|上回|那天|那次)(?:说到|提到)?([一-龥A-Za-z0-9]{2,16}?)(?:的事)?[，,]\s*"
MEANING_REQUEST = re.compile(_RECALL_TOPIC + r"我当时(?:是什么意思|为什么(?:要)?这么做)[？?]?")
_QUOTE_REQUEST = re.compile(
    _RECALL_TOPIC + r"([我你])(?:当时的原话是什么|(?:当时|上回|上次)?(?:具体|是)?怎么说的(?:来着)?)[？?]?"
)


def quote_request(text: str):
    return _QUOTE_REQUEST.fullmatch(text.strip())


@dataclass
class RetrievalResult:
    hits: list[RetrievalHit]
    deep: bool
    impulse: float
    retrieve_prob: float
    roll: float
    note: str
    mood_congruent: bool = False
    suppressed_skipped: int = 0
    hurt_feedback: float = 0.0

    def quote_choices(self, question: str, speaker: str) -> list[tuple[int, str]]:
        """Resolve explicit quote questions only when all primary hits support them."""
        match = quote_request(question)
        primary = [hit for hit in self.hits if not hit.fallback and not getattr(hit, "assoc", False)]
        if not match or not 1 <= len(primary) <= 2:
            return []
        choices = [(hit.book_id, hit.complete_turn(match[1], match[2], speaker)) for hit in primary]
        if not all(words for _, words in choices):
            return []
        if len(choices) == 2 and choices[0][1] == choices[1][1]:
            return []
        return choices

    def direct_quote(self, question: str, speaker: str) -> str:
        choices = self.quote_choices(question, speaker)
        return choices[0][1] if len(choices) == 1 else ""

    def meaning_reply(self, question: str, speaker: str) -> str:
        request = MEANING_REQUEST.fullmatch(question.strip())
        if not request or self.refused or len(self.hits) != 1:
            return ""
        words = self.hits[0].complete_turn(request[1], "我", speaker)
        if not words:
            return ""
        # Preserve the entire statement, including negation and uncertainty.
        # Do not infer an unstated purpose from the action it describes.
        if re.search(r"因为|为了|以免|免得|目的是|是想", words):
            return f"你当时是这样解释的：「{words}」"
        return f"你当时说的是：「{words}」再往下猜你的用意，我就没把握了。"

    def missing_recall_reply(self, question: str, conversation: list[dict], speaker: str = "") -> str:
        request = quote_request(question)
        if request and not conversation and not self.refused and len(self.hits) == 1:
            other = "我" if request[2] == "你" else "你"
            if self.hits[0].complete_turn(request[1], other, speaker):
                who = "我" if request[2] == "你" else "你"
                return f"这条记录里没有{who}当时的原话。"
        if self.refused or any(hit.status not in ("ghost", "summary") for hit in self.hits):
            return ""
        request = request or re.fullmatch(_RECALL_TOPIC + r"我们当时聊了什么[？?]?", question.strip())
        if not request:
            return ""
        if conversation:
            # Only cite an explicit restatement from the immediately preceding user
            # turn. Describe where it is visible without assigning a speaker identity.
            if (not (request.lastindex == 2 and request[2] == "你")
                    and len(conversation) >= 2 and conversation[-2].get("role") == "user"):
                prior = conversation[-2].get("content")
                restated = re.fullmatch(r"我刚才说的是[：:]([^\n「」【】<>\[\]]{2,160}[。！？])", prior) if isinstance(prior, str) else None
                if restated and request[1] in restated[1]:
                    return f"刚才这段对话里写的是：「{restated[1]}」"
            # Other recent conversation may contain the answer. Prefer the normal
            # answer path to asserting that an original has been forgotten.
            return ""
        summaries = [hit for hit in self.hits if hit.status == "summary"]
        if summaries:
            if len(summaries) != 1:
                return ""
            hit = summaries[0]
            gist = hit.summary.strip()
            if (not speaker or hit.folder_user != speaker or hit.fallback or getattr(hit, "assoc", False)
                    or request[1] not in gist or len(gist) > 160
                    or re.search(r"[\r\n<>\[\]【】]|\|\|\|", gist)):
                return ""
            ending = "" if gist.endswith(("。", "！", "？", "…")) else "。"
            return f"原话记不清了，只记得大意：{gist}{ending}"
        return "当时具体说了什么，我想不起来了。"

    @property
    def has_ghost(self) -> bool:
        return any(hit.status == "ghost" for hit in self.hits)

    @property
    def refused(self) -> bool:
        return self.note.startswith("[冲动脑")

    @property
    def is_empty(self) -> bool:
        return not self.hits

    def to_dict(self) -> dict[str, Any]:
        return {
            "hits": [hit.to_dict() for hit in self.hits],
            "deep": self.deep,
            "impulse": round(self.impulse, 2),
            "retrieve_prob": round(self.retrieve_prob, 4),
            "roll": round(self.roll, 4),
            "note": self.note,
            "mood_congruent": self.mood_congruent,
            "suppressed_skipped": self.suppressed_skipped,
            "hurt_feedback": round(self.hurt_feedback, 2),
        }

    def to_prompt_text(self, now: datetime | None = None) -> str:
        if self.note.startswith("[冲动脑"):
            return self.note
        mode = "深聊（加载细节）" if self.deep else "日常（只读书皮/幽灵）"
        lines = [
            f"检索模式={mode}；冲动={self.impulse:.0f}；"
            f"概率={self.retrieve_prob:.2f}；{self.note}"
        ]
        if any(hit.fallback for hit in self.hits):
            lines.append(
                "（标了[最近的事·未必相关]的只是最近发生的事，不一定是对方问的那件；"
                "对不上就说不知道，别把最近的事当成答案。）"
            )
        for hit in self.hits:
            lines.append(hit.prompt_line(self.mood_congruent, now))
        if not self.hits:
            lines.append("- （没有可用的记忆，只剩当下的感觉）")
        return "\n".join(lines)


# ---------- Track B / B4：外部文本防污染守卫 ----------
_GROUNDING_NOISE = re.compile(r"[\s\W_]+", re.UNICODE)


def _grounding_normalize(text: str) -> str:
    """去掉空白与常见标点，只留下可比较的字/词字符。"""
    return _GROUNDING_NOISE.sub("", str(text or "").lower())


def _grounding_ngrams(text: str, size: int) -> set[str]:
    if not text:
        return set()
    if len(text) < size:
        return {text}
    return {text[index : index + size] for index in range(len(text) - size + 1)}


_GROUNDING_FORWARD = re.compile(
    r"(转发|转你|转给|转帖|转来|转了|转篇|丢你|丢一篇|发你|分享你|复制一段|复制给|给你看|"
    r"你看看|靠不靠谱|靠谱吗|链接|帖子|书摘|摘录|摘要|热评|书评|评测|攻略|教程|科普|"
    r"公众号|网页|资料|文章|博客)"
)
_GROUNDING_CONFIRM = re.compile(
    r"(我觉得|我觉着|我认为|我本人|我亲口|我亲自|我试了|我试过|我上周末|我就按|"
    r"我确实|我自己|我买了|我换了|我去了|我用了|我吃了|我喝了|我家|我这儿|"
    r"深有体会|确实胃|确实舒服|亲身|过敏)"
)
_GROUNDING_CJK = re.compile(r"[\u4e00-\u9fff]")
_GROUNDING_ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_+#-]*")
_GROUNDING_EN_STOPWORDS = frozenset(
    {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "to", "of", "in", "on", "for", "with", "by", "at", "from", "as",
        "that", "this", "these", "those", "it", "its", "they", "their", "them",
        "we", "our", "you", "your", "i", "my", "he", "his", "she", "her",
        "and", "or", "but", "not", "no", "via", "into", "about", "than",
        "then", "so", "if", "do", "does", "did", "has", "have", "had",
        "can", "could", "will", "would", "should", "may", "might",
        "just", "only", "now", "very", "more", "most",
    }
)


def _ascii_content_words(text: str) -> set[str]:
    return {
        w
        for w in _GROUNDING_ASCII_WORD.findall(str(text or "").lower())
        if len(w) >= 2 and w not in _GROUNDING_EN_STOPWORDS
    }


def _ascii_word_present(word: str, vocab: set[str]) -> bool:
    if word in vocab:
        return True
    if word + "s" in vocab or word + "es" in vocab:
        return True
    if len(word) > 3 and word.endswith("s") and word[:-1] in vocab:
        return True
    return False


def is_grounded(
    candidate: str,
    own_text: str,
    outside_text: str = "",
    *,
    max_outside_only_run: int = 4,
) -> bool:
    """判断候选事实是否扎根于本人原话，而不是外部网页/工具文本的影子。

    - ``outside_text`` 为空（没有外部上下文）时直接放行，零误杀普通对话。
    - 保留英数字（``24G显存`` 规范化为 ``24g显存``）后，检查候选里是否存在
      长度 >= ``max_outside_only_run`` 的 outside-only 连续子串。
    - 同时比较候选 2-gram 在 own / outside 的覆盖率：
        * 本人覆盖率低（<0.25）时，>=3 字符的外部独有实体片段足以判定污染；
        * 转发/转帖/书评语境且没有本人确认/体验时，外部覆盖率占优即拦截；
        * 其余情况要求 outside 覆盖率 >=0.5 且明显高于 own 才拦截；
        * 本人覆盖率 >=0.85（原话明确复述/提及）或片段也出现在 own 时放行。
    - 对纯英文/ASCII 候选补充词级实词覆盖判定，防止停用词字符 2-gram 稀释导致
      ``Go``/``K8s``/``CLI`` 等短实体从外部文本泄漏。
    """
    if not str(outside_text or "").strip():
        return True
    candidate_norm = _grounding_normalize(candidate)
    if not candidate_norm:
        return True
    outside_norm = _grounding_normalize(outside_text)
    if not outside_norm:
        return True
    own_norm = _grounding_normalize(own_text)
    if (
        1 <= len(candidate_norm) <= 2
        and candidate_norm in outside_norm
        and candidate_norm not in own_norm
    ):
        return False
    if not _GROUNDING_CJK.search(str(candidate or "")):
        cand_words = _ascii_content_words(candidate)
        if cand_words:
            own_words = _ascii_content_words(own_text)
            outside_words = _ascii_content_words(outside_text)
            own_hits = {w for w in cand_words if _ascii_word_present(w, own_words)}
            outside_hits = {w for w in cand_words if _ascii_word_present(w, outside_words)}
            if outside_hits - own_hits:
                own_word_cov = len(own_hits) / len(cand_words)
                outside_word_cov = len(outside_hits) / len(cand_words)
                if own_word_cov < 0.5 and outside_word_cov > own_word_cov:
                    return False
    run = max(1, int(max_outside_only_run))
    short_run = max(1, run - 1)

    def _outside_only(size: int) -> bool:
        if len(candidate_norm) < size:
            return False
        return any(
            candidate_norm[index : index + size] in outside_norm
            and candidate_norm[index : index + size] not in own_norm
            for index in range(len(candidate_norm) - size + 1)
        )

    has_outside_only_run = _outside_only(run)
    has_short_outside_only_run = _outside_only(short_run)
    forwarding_context = bool(_GROUNDING_FORWARD.search(own_norm))
    confirmed_context = bool(_GROUNDING_CONFIRM.search(own_norm))
    candidate_bigrams = _grounding_ngrams(candidate_norm, 2)
    own_cov = (
        len(candidate_bigrams & _grounding_ngrams(own_norm, 2)) / len(candidate_bigrams)
        if candidate_bigrams
        else 1.0
    )
    outside_cov = (
        len(candidate_bigrams & _grounding_ngrams(outside_norm, 2)) / len(candidate_bigrams)
        if candidate_bigrams
        else 0.0
    )
    # 转发/转帖未确认语境（含中英混杂转发提及标题词如 Rust/K8s/SQLite WAL）：
    # 本人仅转发文章/博客而无亲口确认时，即使标题实体同时出现在 own 与 outside，
    # 只要候选内容与本人原话低重合（<0.50）且与外部文本共享实体/片段，一律拦截。
    if forwarding_context and not confirmed_context and own_cov < 0.50:
        shared_ascii = _ascii_content_words(candidate) & _ascii_content_words(outside_text)
        if shared_ascii or outside_cov >= 0.20:
            return False
    if not has_outside_only_run and not has_short_outside_only_run:
        return True
    if not candidate_bigrams:
        return True
    if own_cov >= 0.85:
        return True

    # 本人覆盖度低 + 外部独有短实体（>=3 字符，如"泥人张" / "24G显存"）：
    # 候选核心事实长在外部文本上，即使外部 bigram 覆盖率未过半也要拦。
    if own_cov < 0.25 and has_short_outside_only_run and outside_cov > own_cov + 0.05:
        return False

    # 转发/转帖语境保护：本人只是"转给你看看"、没有确认或亲身体验时，
    # 不把外部说法记成自己的事实（防止转发正文里的词被当成本人原话）。
    if (
        forwarding_context
        and not confirmed_context
        and has_outside_only_run
        and outside_cov > own_cov + 0.05
    ):
        return False

    if outside_cov < 0.5:
        return True
    return not (outside_cov > own_cov + 0.05)


# ---------- Track B / B3：FTS5 中文 2-gram 预分词 ----------
_FTS_RUN = re.compile(r"[^\W_]+", re.UNICODE)


def fts_ngrams(text: str) -> list[str]:
    """把文本预切成 unicode61 能直接索引的 2-gram token（单字符片段保留单字）。"""
    tokens: list[str] = []
    seen: set[str] = set()
    for run_text in _FTS_RUN.findall(str(text or "").lower()):
        if len(run_text) == 1:
            parts = [run_text]
        else:
            parts = [run_text[index : index + 2] for index in range(len(run_text) - 1)]
        for token in parts:
            if token not in seen:
                seen.add(token)
                tokens.append(token)
    return tokens


def fts_ngram_text(text: str) -> str:
    return " ".join(fts_ngrams(text))


# ---------- Track B2：离线海马体（艾宾浩斯保留率 + A-MEM 1-hop 联想） ----------

def hippocampus_retention_multiplier(tier: str, retention: float | None = None) -> float:
    """把睡眠期海马体的保留率分层映射成检索微调因子（温和降权）。

    vivid=1.0；fading 在 0.80~0.95 之间随 retention 线性移动；dormant=0.60。
    """
    t = str(tier or "").strip().lower()
    r = float(retention) if isinstance(retention, (int, float)) else None
    if not t:
        if r is None:
            return 1.0
        t = "vivid" if r >= 0.55 else ("fading" if r >= 0.20 else "dormant")
    if t == "vivid":
        return 1.0
    if t == "fading":
        if r is None:
            return 0.85
        frac = max(0.0, min(1.0, (r - 0.20) / 0.35))
        return round(0.80 + 0.15 * frac, 4)
    if t == "dormant":
        return 0.60
    return 1.0


_SYSTEM_STATE_MARKERS = frozenset(
    {"system_state", "system-state", "systemstate", "系统状态", "system_event", "system_events", "system", "系统"}
)
_SYSTEM_STATE_TEMPLATE = re.compile(
    r"(^\s*【(?:自由时间|房间里此刻|系统状态|系统消息|系统提示|系统通知)】|^\s*\[系统[：:])"
)


def system_state_memory_factor(row: Any) -> float:
    """系统状态回流/重复模板记忆的轻度降权因子（×0.55）；普通记忆 1.0。"""
    if not isinstance(row, dict):
        try:
            row = dict(row)
        except Exception:  # noqa: BLE001
            return 1.0
    for key in ("book_type", "memory_type", "type"):
        if str(row.get(key) or "").strip().lower() in _SYSTEM_STATE_MARKERS:
            return 0.55
    for key in ("origin", "folder_event", "emotion_tag", "weight_source", "category", "kind", "source_type"):
        if str(row.get(key) or "").strip().lower() in _SYSTEM_STATE_MARKERS:
            return 0.55
    if str(row.get("folder_user") or "").strip().lower() in _SYSTEM_STATE_MARKERS:
        return 0.55
    for key in ("is_system_state", "system_state"):
        if key in row and str(row.get(key)).strip().lower() in ("1", "true", "yes", "系统状态"):
            return 0.55
    meta = row.get("metadata")
    if meta is None:
        meta = row.get("meta")
    if isinstance(meta, str) and meta.strip():
        try:
            meta = json.loads(meta)
        except Exception:  # noqa: BLE001
            meta = None
    if isinstance(meta, dict):
        if bool(meta.get("system_state")) or bool(meta.get("is_system_state")):
            return 0.55
        if str(meta.get("book_type") or meta.get("type") or meta.get("kind") or "").strip().lower() in _SYSTEM_STATE_MARKERS:
            return 0.55
    text = str(row.get("summary") or "") + "\n" + str(row.get("content") or "")
    if _SYSTEM_STATE_TEMPLATE.search(text):
        return 0.55
    return 1.0


class LibraryMemory:
    """
    SQLite 关系型图书馆，替代 V1 的 NetworkX MemoryGraph。

    books 的每一行是一本书，且强制带 user_id：
        同一 SQLite 文件里，不同用户的数据在查询层物理隔离。

        content        书页细节（detail 才保留）
        summary        书皮摘要（summary/ghost 阶段的唯一文本）
        emotion_tag    情绪极性（幽灵节点只保留它）
        folder_date    日期软链接
        folder_user    人物软链接
        folder_event   事件类型软链接
        mv             记忆值
        decay_rate     衰老速率：普通 1.0，情绪刻录 0.1
        status         detail / summary / ghost / suppressed
        created_at / last_accessed

    三阶遗忘：
        mv < 30 -> summary，抹掉 content；
        mv < 10 -> ghost，抹掉 summary，只留下 emotion_tag；
        ghost 超过 14 天未被命中 -> DELETE。

    创伤隔离：
        status='suppressed' 的书在白天检索和夜间梦境中都不可见。
    """

    def __init__(
        self,
        db_path: str | Path,
        user_id: str = "default",
        rng: random.Random | None = None,
        embedding_fn: Callable[[str], Sequence[float]] | None = None,
        embed_on_write: bool = True,
    ) -> None:
        self.path = Path(db_path)
        self.user_id = str(user_id).strip() or "default"
        # 2026-11-12：非主人来聊天时，这些人的记忆不参与检索（说漏嘴就不好了）
        self.hide_owner_names: set[str] | None = None
        self.prefer_user: str | None = None
        self.embedding_fn = embedding_fn
        # 2026-11-08：写入时算向量很慢（ollama 单次请求约 2 秒）。
        # 线上把写入交给后台批量补（embed_on_write=False），
        # 查询时才算一次，别让每轮聊天多等两秒。
        self.embed_on_write = embed_on_write
        if self.path.parent and not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rng = rng or random.Random()
        # 后台梦境线程也会写库；连接跨线程复用，所有 DB 操作由 RLock 串行化。
        self._db_lock = threading.RLock()
        # Track B / B2：签名 = (count_active, max_id, count_with_emb, sum_len_emb,
        # max_emb_id, probe_excluded, user_id)；entries 实际是 2 元组 (id, unit_emb)。
        self._vec_cache: tuple[
            int, int, int, int, int, bool, str, list[tuple[int, list[float]]]
        ] | None = None
        self._vec_np: tuple | None = None
        self._vec_epoch_seen: int | None = None
        # Track B2：离线海马体副产物（retention/links）的 mtime 缓存，首次用到才读
        self._hippo_cache: dict[str, Any] = {}
        self._active_retention_factors: dict[int, tuple[float, str]] | None = None
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        try:
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA synchronous=NORMAL;")
            self.conn.execute("PRAGMA busy_timeout=5000;")
            self._init_schema()
        except Exception:
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass
            raise

    def now(self) -> datetime:
        """当前时间（测试里可以打补丁）。

        2026-11-02：_score_book 一直在调 self.now()，但 LibraryMemory 根本没有这个方法，
        异常被吞掉 → recency_score 永远是 0，"越近的事越先想起来"其实从来没生效过。
        """
        return datetime.now()

    def _init_schema(self) -> None:
        # 先建表（CREATE IF NOT EXISTS 不会改动旧表），再迁移旧列，最后建索引。
        # 这样旧版 V2 数据库即使没有 user_id / decay_rate 也能平滑升级。
        with self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS books (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id       TEXT NOT NULL DEFAULT 'default',
                    content       TEXT NOT NULL DEFAULT '',
                    summary       TEXT NOT NULL DEFAULT '',
                    emotion_tag   TEXT NOT NULL DEFAULT '平静',
                    folder_date   TEXT NOT NULL,
                    folder_user   TEXT NOT NULL,
                    folder_event  TEXT NOT NULL,
                    mv            REAL NOT NULL DEFAULT 0,
                    decay_rate    REAL NOT NULL DEFAULT 1.0,
                    ghost_hits    INTEGER NOT NULL DEFAULT 0,
                    embedding     TEXT NOT NULL DEFAULT '[]',
                    status        TEXT NOT NULL DEFAULT 'detail',
                    unresolved    INTEGER NOT NULL DEFAULT 0,
                    last_mentioned TEXT NOT NULL DEFAULT '',
                    origin        TEXT NOT NULL DEFAULT 'chat',
                    source_id     TEXT NOT NULL DEFAULT '',
                    version       INTEGER NOT NULL DEFAULT 1,
                    created_at    TEXT NOT NULL,
                    last_accessed TEXT NOT NULL,
                    weight_source TEXT NOT NULL DEFAULT '',
                    superseded_by INTEGER DEFAULT NULL
                );

                CREATE TABLE IF NOT EXISTS facts (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id        TEXT NOT NULL DEFAULT 'default',
                    subject        TEXT NOT NULL DEFAULT 'owner',
                    fact_key       TEXT NOT NULL,
                    fact_value     TEXT NOT NULL,
                    category       TEXT NOT NULL DEFAULT 'fact',
                    confidence     REAL NOT NULL DEFAULT 0.85,
                    status         TEXT NOT NULL DEFAULT 'active',
                    superseded_by  INTEGER DEFAULT NULL,
                    source_book_id INTEGER DEFAULT NULL,
                    created_at     TEXT NOT NULL,
                    updated_at     TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS dreams (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id      TEXT NOT NULL DEFAULT 'default',
                    content      TEXT NOT NULL,
                    source       TEXT NOT NULL DEFAULT 'ollama',
                    affect       TEXT NOT NULL DEFAULT '{}',
                    created_at   TEXT NOT NULL,
                    expire_at    TEXT NOT NULL,
                    is_discussed INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS diaries (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id      TEXT NOT NULL DEFAULT 'default',
                    content      TEXT NOT NULL,
                    source       TEXT NOT NULL DEFAULT 'ollama',
                    created_at   TEXT NOT NULL,
                    is_discussed INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS meta (
                    user_id TEXT NOT NULL DEFAULT 'default',
                    key     TEXT NOT NULL,
                    value   TEXT NOT NULL,
                    PRIMARY KEY(user_id, key)
                );

                CREATE TABLE IF NOT EXISTS snapshots (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id          TEXT NOT NULL DEFAULT 'default',
                    created_at       TEXT NOT NULL,
                    emotion          TEXT NOT NULL DEFAULT '{}',
                    joy_baseline     REAL NOT NULL DEFAULT 55,
                    hurt_baseline    REAL NOT NULL DEFAULT 20,
                    intimacy         INTEGER NOT NULL DEFAULT 50,
                    book_count       INTEGER NOT NULL DEFAULT 0,
                    ghost_count      INTEGER NOT NULL DEFAULT 0,
                    suppressed_count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS traces (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id        TEXT NOT NULL DEFAULT 'default',
                    created_at     TEXT NOT NULL,
                    user_text      TEXT NOT NULL,
                    reply          TEXT NOT NULL,
                    self_control   TEXT NOT NULL DEFAULT '{}',
                    memory_control TEXT NOT NULL DEFAULT '{}',
                    memory_action  TEXT NOT NULL DEFAULT 'fallback',
                    emotion        TEXT NOT NULL DEFAULT '{}',
                    retrieval      TEXT NOT NULL DEFAULT '{}',
                    external_info  TEXT NOT NULL DEFAULT '',
                    safety_blocked INTEGER NOT NULL DEFAULT 0,
                    trauma         TEXT NOT NULL DEFAULT '{}',
                    source         TEXT NOT NULL DEFAULT 'local',
                    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens     INTEGER NOT NULL DEFAULT 0
                );
                """
            )

        self._migrate_legacy_schema()
        self._migrate_trace_tokens()
        self._migrate_book_weight()
        self._migrate_book_superseded()

        self._dedupe_books_for_unique_index()
        self._dedupe_active_facts()

        _books_idx_sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_books_dedup'"
        ).fetchone()
        if _books_idx_sql is not None and "superseded" not in str(_books_idx_sql["sql"] or "").lower():
            with self.conn:
                self.conn.execute("DROP INDEX IF EXISTS idx_books_dedup")

        _facts_idx_sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_facts_user_active'"
        ).fetchone()
        if _facts_idx_sql is not None and "unique" not in str(_facts_idx_sql["sql"] or "").lower():
            with self.conn:
                self.conn.execute("DROP INDEX IF EXISTS idx_facts_user_active")

        with self.conn:
            self.conn.executescript(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_books_dedup
                    ON books(user_id, folder_date, folder_event, summary)
                    WHERE status NOT IN ('ghost', 'superseded');
                CREATE INDEX IF NOT EXISTS idx_books_user_status ON books(user_id, status);
                CREATE INDEX IF NOT EXISTS idx_books_user_date ON books(user_id, folder_date);
                CREATE INDEX IF NOT EXISTS idx_books_user_event ON books(user_id, folder_event);
                CREATE INDEX IF NOT EXISTS idx_books_user_mv ON books(user_id, mv);
                CREATE INDEX IF NOT EXISTS idx_books_user_access ON books(user_id, last_accessed);
                CREATE INDEX IF NOT EXISTS idx_books_user_obsession ON books(user_id, unresolved, last_mentioned);
                CREATE INDEX IF NOT EXISTS idx_books_source ON books(user_id, source_id) WHERE source_id != '';
                CREATE UNIQUE INDEX IF NOT EXISTS idx_facts_user_active
                    ON facts(user_id, subject, fact_key)
                    WHERE status = 'active';
                CREATE INDEX IF NOT EXISTS idx_dreams_user ON dreams(user_id, is_discussed, expire_at);
                CREATE INDEX IF NOT EXISTS idx_dreams_expire ON dreams(expire_at);
                CREATE INDEX IF NOT EXISTS idx_diaries_user ON diaries(user_id, is_discussed, created_at);
                CREATE INDEX IF NOT EXISTS idx_snapshots_user ON snapshots(user_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_traces_user ON traces(user_id, created_at);
                """
            )
        # Track B / B3：可选 FTS5 索引（只读库 / 无 FTS5 编译时静默跳过，查询自动回退）
        self._init_fts_schema()
        # Track B / B2：向量索引的廉价变更纪元（热点路径 O(1)，不必每次扫 embedding）
        self._init_vec_epoch()

    def _init_vec_epoch(self) -> None:
        """维护 books_vec_state.epoch：任何影响向量索引的写入都自增。"""
        try:
            with self.conn:
                self.conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS books_vec_state (
                        id    INTEGER PRIMARY KEY CHECK (id = 1),
                        epoch INTEGER NOT NULL DEFAULT 0
                    );
                    INSERT OR IGNORE INTO books_vec_state(id, epoch) VALUES (1, 0);
                    CREATE TRIGGER IF NOT EXISTS books_vec_ai AFTER INSERT ON books BEGIN
                        UPDATE books_vec_state SET epoch = epoch + 1 WHERE id = 1;
                    END;
                    CREATE TRIGGER IF NOT EXISTS books_vec_ad AFTER DELETE ON books BEGIN
                        UPDATE books_vec_state SET epoch = epoch + 1 WHERE id = 1;
                    END;
                    CREATE TRIGGER IF NOT EXISTS books_vec_au
                    AFTER UPDATE OF embedding, status, user_id, folder_user, superseded_by ON books BEGIN
                        UPDATE books_vec_state SET epoch = epoch + 1 WHERE id = 1;
                    END;
                    """
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("向量纪元表初始化失败（将回退完整签名）: %s", exc)

    def _vec_epoch(self) -> int | None:
        try:
            row = self.conn.execute(
                "SELECT epoch FROM books_vec_state WHERE id = 1"
            ).fetchone()
            return int(row[0]) if row is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _init_fts_schema(self) -> bool:
        """尝试创建 FTS5 中文 2-gram 虚表及同步触发器；只读库/无 FTS5 时返回 False。"""
        try:
            with self.conn:
                self.conn.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5(
                        ngrams,
                        tokenize = 'unicode61 remove_diacritics 0'
                    );
                    CREATE TABLE IF NOT EXISTS books_fts_state (
                        id    INTEGER PRIMARY KEY CHECK (id = 1),
                        epoch INTEGER NOT NULL DEFAULT 0
                    );
                    INSERT OR IGNORE INTO books_fts_state(id, epoch) VALUES (1, 0);
                    CREATE TRIGGER IF NOT EXISTS books_fts_ad AFTER DELETE ON books BEGIN
                        DELETE FROM books_fts WHERE rowid = old.id;
                        UPDATE books_fts_state SET epoch = epoch + 1 WHERE id = 1;
                    END;
                    CREATE TRIGGER IF NOT EXISTS books_fts_au
                    AFTER UPDATE OF summary, content ON books BEGIN
                        DELETE FROM books_fts WHERE rowid = old.id;
                        UPDATE books_fts_state SET epoch = epoch + 1 WHERE id = 1;
                    END;
                    CREATE TRIGGER IF NOT EXISTS books_fts_bi AFTER INSERT ON books BEGIN
                        UPDATE books_fts_state SET epoch = epoch + 1 WHERE id = 1;
                    END;
                    """
                )
            return True
        except Exception as exc:  # noqa: BLE001
            log.debug("FTS5 初始化失败，将回退 Python 粗筛: %s", exc)
            return False

    def _fts_enabled(self) -> bool:
        return os.environ.get("XIAOYU_FTS", "1") != "0"

    def _fts_upsert(self, book_id: int, summary: str, content: str) -> None:
        """写/更新一本书的 2-gram 索引；失败时静默忽略（查询会自动回退或补齐）。"""
        try:
            ngrams = fts_ngram_text(f"{summary or ''} {content or ''}")
            with self.conn:
                self.conn.execute("DELETE FROM books_fts WHERE rowid = ?", (int(book_id),))
                self.conn.execute(
                    "INSERT INTO books_fts(rowid, ngrams) VALUES (?, ?)",
                    (int(book_id), ngrams),
                )
            # 新行已补齐，但可能还有别的脏写入：下次查询重新校验一次
            self._fts_verified_epoch = None
        except Exception as exc:  # noqa: BLE001
            log.debug("FTS5 索引更新失败（忽略）: %s", exc)

    def _fts_state_epoch(self) -> int | None:
        try:
            row = self.conn.execute(
                "SELECT epoch FROM books_fts_state WHERE id = 1"
            ).fetchone()
            return int(row[0]) if row is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _fts_sync(self) -> bool:
        """让 books_fts 与 books 行集保持一致；返回 False 表示 FTS 不可用。"""
        state_epoch = self._fts_state_epoch()
        if state_epoch is not None and getattr(self, "_fts_verified_epoch", None) == state_epoch:
            return True
        try:
            fts_count = int(self.conn.execute("SELECT COUNT(*) FROM books_fts").fetchone()[0])
            book_count, book_max = self.conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM books"
            ).fetchone()
            fts_max = int(
                self.conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM books_fts").fetchone()[0]
            )
        except sqlite3.OperationalError as exc:
            log.debug("FTS5 表不可用，回退 Python 粗筛: %s", exc)
            return False
        except Exception as exc:  # noqa: BLE001
            log.debug("FTS5 状态检查失败: %s", exc)
            return False
        if fts_count == int(book_count) and fts_max == int(book_max):
            self._fts_verified_epoch = state_epoch
            return True
        try:
            book_ids = {int(row[0]) for row in self.conn.execute("SELECT id FROM books")}
            fts_ids = {int(row[0]) for row in self.conn.execute("SELECT rowid FROM books_fts")}
            missing = book_ids - fts_ids
            stale = fts_ids - book_ids
            payload: list[tuple[int, str]] = []
            if missing:
                for row in self.conn.execute("SELECT id, summary, content FROM books"):
                    book_id = int(row["id"])
                    if book_id in missing:
                        payload.append((
                            book_id,
                            fts_ngram_text(f"{row['summary'] or ''} {row['content'] or ''}"),
                        ))
            with self.conn:
                if stale:
                    self.conn.executemany(
                        "DELETE FROM books_fts WHERE rowid = ?",
                        [(row_id,) for row_id in sorted(stale)],
                    )
                if payload:
                    self.conn.executemany(
                        "INSERT INTO books_fts(rowid, ngrams) VALUES (?, ?)", payload
                    )
            self._fts_verified_epoch = state_epoch
            return True
        except sqlite3.OperationalError as exc:
            log.debug("FTS5 同步失败，回退 Python 粗筛: %s", exc)
            return False
        except Exception as exc:  # noqa: BLE001
            log.debug("FTS5 同步失败: %s", exc)
            return False

    def _fts_candidates(
        self, query: str, limit: int = 2000, phrase_limit: int = 200
    ) -> tuple[list[int], list[int]] | None:
        """返回 (bm25 排序的 OR 候选, 整句连续 2-gram 短语命中)。

        None 表示 FTS 不可用/已关闭，调用方回退旧 Python 粗筛 + LIKE。
        """
        if not self._fts_enabled():
            return None
        tokens = fts_ngrams(query)
        if not tokens:
            return None
        if not self._fts_sync():
            return None
        match_expr = " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)
        try:
            rows = self.conn.execute(
                "SELECT rowid FROM books_fts WHERE books_fts MATCH ? "
                "ORDER BY bm25(books_fts) LIMIT ?",
                (match_expr, max(1, int(limit))),
            ).fetchall()
            phrase_ids: list[int] = []
            if len(tokens) > 1 and int(phrase_limit) > 0:
                # 单字符 run 不作为短语 token（会漏掉嵌在长 run 里的同字），
                # 用多字符 bigram 序列匹配后再做完整字面确认，召回与 LIKE 对齐。
                phrase_tokens = [token for token in tokens if len(token) >= 2]
                if phrase_tokens:
                    phrase_expr = '"' + " ".join(phrase_tokens) + '"'
                    phrase_rows = self.conn.execute(
                        "SELECT rowid FROM books_fts WHERE books_fts MATCH ? LIMIT ?",
                        (phrase_expr, max(1, int(phrase_limit))),
                    ).fetchall()
                    phrase_ids = [int(row[0]) for row in phrase_rows]
        except sqlite3.OperationalError as exc:
            log.debug("FTS5 查询失败，回退 Python 粗筛: %s", exc)
            return None
        return [int(row[0]) for row in rows], phrase_ids

    def _fts_candidate_ids(self, query: str, limit: int = 2000) -> list[int] | None:
        """兼容入口：只返回 bm25 排序的 OR 候选 id。"""
        result = self._fts_candidates(query, limit=limit)
        return None if result is None else result[0]

    def _table_columns(self, table: str) -> set[str]:
        rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(row["name"]) for row in rows}

    def _migrate_book_weight(self) -> None:
        """老库补 weight_source 列（2026-11-05 依恋权重）。"""
        try:
            cols = {row[1] for row in self.conn.execute("PRAGMA table_info(books)")}
        except Exception:  # noqa: BLE001
            return
        if "weight_source" in cols:
            return
        try:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN weight_source TEXT NOT NULL DEFAULT ''")
        except Exception:  # noqa: BLE001
            pass

    def _migrate_book_superseded(self) -> None:
        """老库补 superseded_by 列，用于记忆显式覆写。"""
        try:
            cols = {row[1] for row in self.conn.execute("PRAGMA table_info(books)")}
        except Exception:  # noqa: BLE001
            return
        if "superseded_by" in cols:
            return
        try:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN superseded_by INTEGER DEFAULT NULL"
                )
        except Exception:  # noqa: BLE001
            pass

    def _migrate_trace_tokens(self) -> None:
        """给老库的 traces 表补上 token 三列（2026-11-05 加的计量）。"""
        try:
            cols = {row[1] for row in self.conn.execute("PRAGMA table_info(traces)")}
        except Exception:  # noqa: BLE001
            return
        for name in ("prompt_tokens", "completion_tokens", "cached_tokens"):
            if name in cols:
                continue
            try:
                with self.conn:
                    self.conn.execute(
                        f"ALTER TABLE traces ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001
                pass

    def _migrate_legacy_schema(self) -> None:
        """
        自动迁移旧版 V2 数据库：

            books 缺 user_id / decay_rate  -> ALTER TABLE 补列，旧数据归 'default'
            dreams / diaries 缺 user_id     -> ALTER TABLE 补列
            meta 还是 (key PRIMARY KEY)     -> 重建为 (user_id, key) 复合主键并搬运旧数据

        旧数据不会被删除，只会被归入 default 用户，保证升级不崩。
        """
        book_cols = self._table_columns("books")
        if "user_id" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN user_id TEXT NOT NULL DEFAULT 'default'"
                )
        if "decay_rate" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN decay_rate REAL NOT NULL DEFAULT 1.0"
                )
        if "ghost_hits" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN ghost_hits INTEGER NOT NULL DEFAULT 0"
                )
        if "embedding" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN embedding TEXT NOT NULL DEFAULT '[]'"
                )
        if "unresolved" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN unresolved INTEGER NOT NULL DEFAULT 0"
                )
        if "last_mentioned" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN last_mentioned TEXT NOT NULL DEFAULT ''"
                )
        # 记忆溯源：origin 说明这条记忆从哪来（自己聊的 / 阅读 / 抖音同步 / IM），
        # source_id 是外部系统里的原始 id，version 用来判断同一条外部记录的新旧。
        if "origin" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN origin TEXT NOT NULL DEFAULT 'chat'"
                )
        if "source_id" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN source_id TEXT NOT NULL DEFAULT ''"
                )
        if "version" not in book_cols:
            with self.conn:
                self.conn.execute(
                    "ALTER TABLE books ADD COLUMN version INTEGER NOT NULL DEFAULT 1"
                )

        for table in ("dreams", "diaries"):
            cols = self._table_columns(table)
            if "user_id" not in cols:
                with self.conn:
                    self.conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN user_id TEXT NOT NULL DEFAULT 'default'"
                    )

        meta_cols = self._table_columns("meta")
        if "user_id" not in meta_cols:
            with self.conn:
                self.conn.execute("DROP TABLE IF EXISTS meta_legacy_v2")
                self.conn.execute("ALTER TABLE meta RENAME TO meta_legacy_v2")
                self.conn.execute(
                    """
                    CREATE TABLE meta (
                        user_id TEXT NOT NULL DEFAULT 'default',
                        key     TEXT NOT NULL,
                        value   TEXT NOT NULL,
                        PRIMARY KEY(user_id, key)
                    )
                    """
                )
                self.conn.execute(
                    "INSERT INTO meta(user_id, key, value) "
                    "SELECT 'default', key, value FROM meta_legacy_v2"
                )
                self.conn.execute("DROP TABLE meta_legacy_v2")

    def _dedupe_books_for_unique_index(self) -> None:
        """旧库可能已有重复书页；先合并再建唯一索引，避免迁移直接失败（永不删 superseded 历史）。"""
        groups = self.conn.execute(
            "SELECT user_id, folder_date, folder_event, summary, COUNT(*) AS n "
            "FROM books WHERE status NOT IN ('ghost', 'superseded') "
            "GROUP BY user_id, folder_date, folder_event, summary HAVING n > 1"
        ).fetchall()
        for group in groups:
            rows = self.conn.execute(
                "SELECT id, mv, last_accessed, unresolved FROM books "
                "WHERE user_id = ? AND folder_date = ? AND folder_event = ? AND summary = ? "
                "AND status NOT IN ('ghost', 'superseded') ORDER BY mv DESC, last_accessed DESC, id DESC",
                (
                    group["user_id"],
                    group["folder_date"],
                    group["folder_event"],
                    group["summary"],
                ),
            ).fetchall()
            if len(rows) <= 1:
                continue
            keep = rows[0]
            duplicate_ids = [int(row["id"]) for row in rows[1:]]
            with self.conn:
                self.conn.execute(
                    "UPDATE books SET mv = ?, last_accessed = ?, "
                    "unresolved = MAX(unresolved, ?) "
                    "WHERE id = ? AND user_id = ?",
                    (
                        max(float(row["mv"]) for row in rows),
                        max(str(row["last_accessed"]) for row in rows),
                        max(int(row["unresolved"] or 0) for row in rows),  # Row 没有 .get()
                        int(keep["id"]),
                        str(group["user_id"]),
                    ),
                )
                self.conn.executemany(
                    "DELETE FROM books WHERE id = ? AND user_id = ?",
                    [(book_id, str(group["user_id"])) for book_id in duplicate_ids],
                )

    def _dedupe_active_facts(self) -> None:
        """清理老库重复 active 事实行，保证同一键最多一条 active。"""
        groups = self.conn.execute(
            "SELECT user_id, subject, fact_key, COUNT(*) AS n "
            "FROM facts WHERE status = 'active' "
            "GROUP BY user_id, subject, fact_key HAVING n > 1"
        ).fetchall()
        for group in groups:
            rows = self.conn.execute(
                "SELECT id FROM facts WHERE user_id = ? AND subject = ? AND fact_key = ? "
                "AND status = 'active' ORDER BY id DESC",
                (group["user_id"], group["subject"], group["fact_key"]),
            ).fetchall()
            if len(rows) <= 1:
                continue
            keep_id = int(rows[0]["id"])
            old_ids = [int(r["id"]) for r in rows[1:]]
            with self.conn:
                self.conn.executemany(
                    "UPDATE facts SET status = 'superseded', superseded_by = ? WHERE id = ?",
                    [(keep_id, oid) for oid in old_ids],
                )

    # ---------- 通用 ----------

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def _make_embedding(self, text: str) -> list[float]:
        if self.embedding_fn is None:
            return []
        try:
            # 2026-11-08：原来截到 128 维。bge-m3 出来是 1024 维，砍到 128 会丢掉大部分语义，
            # 而且余弦要求两边长度一致——截断后新旧记忆永远对不上。上限放到 1536。
            vector = [float(value) for value in self.embedding_fn(text)][:1536]
        except Exception:  # noqa: BLE001
            return []
        return vector if all(math.isfinite(value) for value in vector) else []

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "LibraryMemory":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        # 兜底：调用方忘记 close() 时也释放 sqlite3.Connection，避免 ResourceWarning。
        conn = getattr(self, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 写入与查询 ----------

    def add_book(
        self,
        content: str,
        summary: str,
        emotion_tag: str,
        folder_date: str,
        folder_user: str,
        folder_event: str,
        mv: float,
        status: str = "detail",
        now: datetime | None = None,
        decay_rate: float = 1.0,
        unresolved: bool = False,
        last_mentioned: datetime | None = None,
        origin: str = "chat",
        source_id: str = "",
        version: int = 1,
        weight_source: str = "",
    ) -> dict[str, Any]:
        """写一条记忆。

        origin / source_id / version 是记忆溯源：
        - origin 说明这段记忆从哪来（chat / reading / douyin_dm / douyin_sync / chat ...）
        - source_id 是外部系统的原始 id，用来认出“同一条记录又同步了一次”
        - version 只增不减；外部记录被改写时传更大的版本号，旧正文才会被新正文替换
        """
        now = now or datetime.now()
        # 2026-12-01 修：INSERT 分支原来直接把调用方给的 mv 写库（kept=180/reading=120/short=105），
        # 只有 ON CONFLICT 更新分支才被 MV_CAP 截断，导致生产库里 49 条 mv>100。
        # 写入前统一夹到 [0, MV_CAP]，与打分时的 min(mv, MV_CAP) 口径一致。
        mv = max(0.0, min(float(mv), MV_CAP))
        embedding = self._make_embedding(f"{summary} {content}") if self.embed_on_write else []
        now_text = dt_to_str(now)
        decay_value = max(CONTROL_DECAY_MIN, min(CONTROL_DECAY_MAX, float(decay_rate)))
        origin_value = str(origin or "chat").strip()[:40] or "chat"
        source_value = str(source_id or "").strip()[:120]
        version_value = max(1, int(version or 1))
        with self.conn:
            self.conn.execute(
                "INSERT INTO books(user_id, content, summary, emotion_tag, folder_date, "
                "folder_user, folder_event, mv, decay_rate, ghost_hits, embedding, status, "
                "unresolved, last_mentioned, origin, source_id, version, created_at, last_accessed, "
                "weight_source) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(user_id, folder_date, folder_event, summary) "
                "WHERE status NOT IN ('ghost', 'superseded') DO UPDATE SET "
                "mv = MIN(?, mv + 5), "
                "last_accessed = excluded.last_accessed, "
                "unresolved = MAX(unresolved, excluded.unresolved), "
                # 同一条外部记录的新版本才允许覆盖旧正文；普通聊天重复提及不覆盖，保住最早的细节。
                "content = CASE WHEN excluded.version > books.version THEN excluded.content "
                "ELSE books.content END, "
                "source_id = CASE WHEN excluded.source_id != '' THEN excluded.source_id "
                "ELSE books.source_id END, "
                "version = MAX(books.version, excluded.version)",
                (
                    self.user_id,
                    str(content),
                    str(summary),
                    str(emotion_tag),
                    str(folder_date),
                    str(folder_user),
                    str(folder_event),
                    float(mv),
                    decay_value,
                    0,
                    json.dumps(embedding, ensure_ascii=False),
                    str(status),
                    1 if unresolved else 0,
                    dt_to_str(last_mentioned) if last_mentioned else "",
                    origin_value,
                    source_value,
                    version_value,
                    now_text,
                    now_text,
                    str(weight_source or ""),
                    MV_CAP,
                ),
            )
            row = self.conn.execute(
                "SELECT * FROM books WHERE user_id = ? AND folder_date = ? "
                "AND folder_event = ? AND summary = ? AND status NOT IN ('ghost', 'superseded') "
                "ORDER BY id DESC LIMIT 1",
                (self.user_id, str(folder_date), str(folder_event), str(summary)),
            ).fetchone()
        book = self._row(row)
        if book is None:
            raise RuntimeError("写入书籍失败")
        # created_at 是原写入时间；只有本次新插入才会等于 now_text。
        book["deduped"] = str(book.get("created_at") or "") != now_text
        # Track B / B2：写入后让两处缓存都失效（签名校验会兜住外部写入）
        self._vec_cache = None
        self._vec_np = None
        # Track B / B3：同步 FTS5 中文 2-gram 索引（失败自动忽略，查询时回退/补齐）
        self._fts_upsert(
            int(book["id"]),
            str(book.get("summary") or ""),
            str(book.get("content") or ""),
        )
        return book

    def get_book(self, book_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM books WHERE id = ? AND user_id = ?",
            (int(book_id), self.user_id),
        ).fetchone()
        return self._row(row)

    def latest_book(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM books WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (self.user_id,),
        ).fetchone()
        return self._row(row)

    def list_books(
        self,
        status: str | None = None,
        include_suppressed: bool = True,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM books WHERE user_id = ?"
        params: list[Any] = [self.user_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        if not include_suppressed:
            sql += " AND status != 'suppressed'"
        sql += " ORDER BY id DESC"
        return [dict(row) for row in self.conn.execute(sql, params).fetchall()]

    def status_counts(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM books WHERE user_id = ? GROUP BY status",
            (self.user_id,),
        ).fetchall()
        return {str(row["status"]): int(row["n"]) for row in rows}

    def count_unresolved(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM books WHERE user_id = ? AND unresolved = 1",
            (self.user_id,),
        ).fetchone()
        return int(row["n"]) if row else 0

    def list_unresolved(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM books WHERE user_id = ? AND unresolved = 1 ORDER BY id DESC",
            (self.user_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def auto_resolve_stale_obsessions(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """超过 10 天还没被回应的执念，夜间自动放下（unresolved -> 0）。"""
        now = now or datetime.now()
        resolved: list[dict[str, Any]] = []
        for book in self.list_unresolved():
            try:
                created = str_to_dt(str(book.get("created_at") or ""))
            except (ValueError, TypeError):
                continue
            if now - created > timedelta(days=10):
                updated = self.clear_obsession(int(book["id"]))
                if updated is not None:
                    resolved.append(updated)
        return resolved

    def mark_unresolved(self, book_id: int) -> dict[str, Any] | None:
        with self.conn:
            self.conn.execute(
                "UPDATE books SET unresolved = 1 WHERE id = ? AND user_id = ?",
                (int(book_id), self.user_id),
            )
        return self.get_book(book_id)

    def mark_obsession_mentioned(self, book_id: int, now: datetime) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE books SET last_mentioned = ? WHERE id = ? AND user_id = ?",
                (dt_to_str(now), int(book_id), self.user_id),
            )

    def clear_obsession(self, book_id: int) -> dict[str, Any] | None:
        with self.conn:
            self.conn.execute(
                "UPDATE books SET unresolved = 0 WHERE id = ? AND user_id = ?",
                (int(book_id), self.user_id),
            )
        return self.get_book(book_id)

    def persona_rows(self, limit: int = PERSONA_MEMORY_WINDOW) -> list[dict[str, Any]]:
        """最近 N 条记忆的统计原料；只取字段，不读正文，省内存。"""
        rows = self.conn.execute(
            "SELECT folder_event, emotion_tag, status, unresolved "
            "FROM books WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (self.user_id, max(1, int(limit))),
        ).fetchall()
        return [dict(row) for row in rows]

    def recent_hurt_average(self, limit: int = 30) -> float | None:
        """从 traces 的情绪快照里算长期 Hurt 均值；没有 trace 时返回 None。"""
        rows = self.conn.execute(
            "SELECT emotion FROM traces WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (self.user_id, max(1, int(limit))),
        ).fetchall()
        values: list[float] = []
        for row in rows:
            try:
                emotion = json.loads(str(row["emotion"] or "{}"))
                values.append(float(emotion.get("hurt")))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        return sum(values) / len(values) if values else None

    def set_mv(self, book_id: int, mv: float, now: datetime | None = None) -> dict[str, Any] | None:
        now = now or datetime.now()
        with self.conn:
            self.conn.execute(
                "UPDATE books SET mv = ?, last_accessed = ? WHERE id = ? AND user_id = ?",
                (clamp(mv, 0, MV_CAP), dt_to_str(now), int(book_id), self.user_id),
            )
        return self.get_book(book_id)

    # ---------- 三阶遗忘 ----------

    def _degrade_row(self, row: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        """按 MV 执行 detail -> summary -> ghost 的单向降级。"""
        status = str(row["status"])
        if status in ("ghost", "suppressed"):
            return None

        mv = float(row["mv"])
        if mv < GHOST_MV_THRESHOLD:
            with self.conn:
                self.conn.execute(
                    "UPDATE books SET content = '', summary = '', status = 'ghost' "
                    "WHERE id = ? AND user_id = ?",
                    (int(row["id"]), self.user_id),
                )
            return {
                "book_id": int(row["id"]),
                "from": status,
                "to": "ghost",
                "emotion_tag": row["emotion_tag"],
            }

        if mv < SUMMARY_MV_THRESHOLD and status == "detail":
            with self.conn:
                self.conn.execute(
                    "UPDATE books SET content = '', status = 'summary' "
                    "WHERE id = ? AND user_id = ?",
                    (int(row["id"]), self.user_id),
                )
            return {
                "book_id": int(row["id"]),
                "from": "detail",
                "to": "summary",
                "emotion_tag": row["emotion_tag"],
            }
        return None

    def degrade_all(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """扫描所有可降级的书，执行三阶遗忘。"""
        now = now or datetime.now()
        rows = self.conn.execute(
            "SELECT * FROM books WHERE user_id = ? AND status IN ('detail', 'summary')",
            (self.user_id,),
        ).fetchall()
        changes: list[dict[str, Any]] = []
        for row in rows:
            change = self._degrade_row(dict(row), now)
            if change:
                changes.append(change)
        return changes

    def purge_ghosts(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """删除超过 14 天没有被检索命中的幽灵节点。"""
        now = now or datetime.now()
        cutoff = now - timedelta(days=GHOST_TTL_DAYS)
        rows = self.conn.execute(
            "SELECT * FROM books WHERE user_id = ? AND status = 'ghost' "
            "AND last_accessed <= ?",
            (self.user_id, dt_to_str(cutoff)),
        ).fetchall()
        deleted = [dict(row) for row in rows]
        if deleted:
            with self.conn:
                self.conn.executemany(
                    "DELETE FROM books WHERE id = ? AND user_id = ?",
                    [(int(row["id"]), self.user_id) for row in deleted],
                )
        return deleted

    def apply_night_hygiene(self, now: datetime | None = None) -> dict[str, Any]:
        """
        夜间图书馆维护：
            1. 超过 7 天未访问的非幽灵/非压抑书籍 MV -2；
            2. 执行三阶降级；
            3. 清理过期幽灵。
        """
        now = now or datetime.now()
        cutoff = now - timedelta(days=DECAY_IDLE_DAYS)
        rows = self.conn.execute(
            "SELECT id, mv, decay_rate FROM books WHERE user_id = ? "
            "AND status IN ('detail', 'summary') AND last_accessed <= ?",
            (self.user_id, dt_to_str(cutoff)),
        ).fetchall()
        decayed_ids: list[int] = []
        with self.conn:
            for row in rows:
                # 情绪刻录：decay_rate=0.1 的记忆，衰老速度只有普通记忆的十分之一
                amount = DECAY_AMOUNT * float(row["decay_rate"])
                self.conn.execute(
                    "UPDATE books SET mv = ? WHERE id = ? AND user_id = ?",
                    (max(0.0, float(row["mv"]) - amount), int(row["id"]), self.user_id),
                )
                decayed_ids.append(int(row["id"]))
        degraded = self.degrade_all(now)
        ghosts_deleted = self.purge_ghosts(now)
        with self.conn:
            transient_deleted = self.conn.execute(
                "DELETE FROM books WHERE user_id = ? AND folder_event = '瞬态'",
                (self.user_id,),
            ).rowcount
        return {
            "decayed": decayed_ids,
            "degraded": degraded,
            "ghosts_deleted": ghosts_deleted,
            "transient_deleted": max(0, int(transient_deleted or 0)),
        }

    # ---------- 检索 ----------

    @staticmethod
    def _char_ngrams(text: str, size: int = 2) -> set[str]:
        clean = re.sub(r"[\s\W_]+", "", str(text).lower())
        if len(clean) < size:
            return {clean} if clean else set()
        return {clean[index : index + size] for index in range(len(clean) - size + 1)}

    @classmethod
    def _ngram_similarity(cls, left: str, right: str) -> float:
        a = cls._char_ngrams(left)
        b = cls._char_ngrams(right)
        if not a or not b:
            return 0.0
        return len(a & b) / math.sqrt(len(a) * len(b))

    @staticmethod
    def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
        if not left or not right or len(left) != len(right):
            return 0.0
        dot = sum(float(a) * float(b) for a, b in zip(left, right))
        norm_a = math.sqrt(sum(float(a) ** 2 for a in left))
        norm_b = math.sqrt(sum(float(b) ** 2 for b in right))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return max(0.0, dot / (norm_a * norm_b))

    # ---------- Track B2：离线海马体融合（mtime 缓存，文件缺失时零读取） ----------

    def _hippo_file_stamp(self, path: Path) -> tuple[int, int] | None:
        try:
            stat = path.stat()
            return (int(stat.st_mtime_ns), int(stat.st_size))
        except OSError:
            return None

    def _load_retention_factors(self) -> dict[int, tuple[float, str]]:
        """读取同目录 hippocampus_retention.json（按 mtime+size 缓存）。"""
        cache = getattr(self, "_hippo_cache", None)
        if not isinstance(cache, dict):
            cache = self._hippo_cache = {}
        path = self.path.parent / "hippocampus_retention.json"
        stamp = self._hippo_file_stamp(path)
        entry = cache.get("retention")
        if entry is not None and entry[0] == stamp:
            return entry[1]
        factors: dict[int, tuple[float, str]] = {}
        if stamp is not None:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                items = payload.get("items") if isinstance(payload, dict) else None
                if not isinstance(items, dict) and isinstance(payload, dict):
                    if payload and all(str(k).lstrip("-").isdigit() for k in payload):
                        items = payload
                if isinstance(items, dict):
                    for raw_id, info in items.items():
                        try:
                            mid = int(raw_id)
                        except (TypeError, ValueError):
                            continue
                        retention: float | None = None
                        tier = ""
                        if isinstance(info, dict):
                            tier = str(info.get("tier") or "").strip().lower()
                            raw_r = info.get("retention")
                            if raw_r is not None:
                                try:
                                    retention = float(raw_r)
                                except (TypeError, ValueError):
                                    retention = None
                        elif isinstance(info, str):
                            tier = info.strip().lower()
                        elif isinstance(info, (int, float)):
                            retention = float(info)
                        else:
                            continue
                        factor = hippocampus_retention_multiplier(tier, retention)
                        if not tier:
                            if retention is None:
                                continue
                            tier = "vivid" if retention >= 0.55 else (
                                "fading" if retention >= 0.20 else "dormant"
                            )
                        factors[mid] = (factor, tier)
            except Exception as exc:  # noqa: BLE001
                log.debug("读取 hippocampus_retention.json 失败（忽略）: %s", exc)
                factors = {}
        cache["retention"] = (stamp, factors)
        return factors

    def _retention_factor_for(self, memory_id: int) -> tuple[float, str] | None:
        try:
            active = getattr(self, "_active_retention_factors", None)
            factors = active if isinstance(active, dict) else self._load_retention_factors()
            return factors.get(int(memory_id))
        except Exception:  # noqa: BLE001
            return None

    def _load_link_adjacency(self) -> dict[int, list[tuple[int, float, tuple[str, ...]]]]:
        """读取同目录 memory_links.jsonl 并构建无向邻接表（按 mtime+size 缓存）。"""
        cache = getattr(self, "_hippo_cache", None)
        if not isinstance(cache, dict):
            cache = self._hippo_cache = {}
        path = self.path.parent / "memory_links.jsonl"
        stamp = self._hippo_file_stamp(path)
        entry = cache.get("links")
        if entry is not None and entry[0] == stamp:
            return entry[1]
        adj: dict[int, list[tuple[int, float, tuple[str, ...]]]] = {}
        if stamp is not None:
            try:
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        row = json.loads(text)
                        if not isinstance(row, dict):
                            continue
                        src = int(row["src_id"])
                        dst = int(row["dst_id"])
                        score = float(row.get("score") or 0.0)
                        anchors = tuple(
                            str(a) for a in (row.get("shared_anchors") or [])[:4]
                        )
                    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                        continue
                    adj.setdefault(src, []).append((dst, score, anchors))
                    adj.setdefault(dst, []).append((src, score, anchors))
            except Exception as exc:  # noqa: BLE001
                log.debug("读取 memory_links.jsonl 失败（忽略）: %s", exc)
                adj = {}
        cache["links"] = (stamp, adj)
        return adj

    def _hippocampus_assoc_ids(
        self,
        seed_ids: Sequence[int],
        limit: int = 2,
        min_score: float = 0.25,
    ) -> list[tuple[int, float, int, list[str]]]:
        """从种子 ID 出发找 1-hop 高分关联：[(目标id, link_score, 种子id, anchors)]。"""
        if not seed_ids or limit <= 0:
            return []
        try:
            adj = self._load_link_adjacency()
        except Exception:  # noqa: BLE001
            return []
        if not adj:
            return []
        seeds: list[int] = []
        for raw in list(seed_ids)[:3]:
            try:
                sid = int(raw)
            except (TypeError, ValueError):
                continue
            if sid not in seeds:
                seeds.append(sid)
        seed_set = set(seeds)
        best: dict[int, tuple[float, int, tuple[str, ...]]] = {}
        for sid in seeds:
            for dst, score, anchors in adj.get(sid, ()):
                if dst in seed_set or score < float(min_score):
                    continue
                prev = best.get(dst)
                if prev is None or score > prev[0]:
                    best[dst] = (score, sid, anchors)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
        return [
            (int(nid), float(val[0]), int(val[1]), [str(a) for a in val[2]])
            for nid, val in ranked[: int(limit)]
        ]

    def _score_book(
        self,
        row: dict[str, Any],
        query: str,
        deep: bool,
        mood_congruent: bool,
        query_embedding: Sequence[float] | None = None,
    ) -> tuple[float, dict[str, float]]:
        """按书皮/情绪/文件夹/记忆值/语义相似度打分；日常绝不读 content。

        MV 只保留很小的 importance 权重，主要用于决定记忆寿命，不再主导召回。
        """
        status = str(row["status"])
        if status == "ghost":
            summary_head = " ".join(
                [
                    str(row["emotion_tag"]),
                    str(row["folder_user"]),
                    str(row["folder_event"]),
                    str(row["folder_date"]),
                ]
            )
            content_body = ""
        else:
            summary_head = " ".join(
                [
                    str(row["summary"]),
                    str(row["emotion_tag"]),
                    str(row["folder_user"]),
                    str(row["folder_event"]),
                    str(row["folder_date"]),
                ]
            )
            content_body = str(row["content"]) if deep and status == "detail" else ""
        haystack = f"{summary_head} {content_body}".strip()
        summary_end = len(summary_head)

        q = query.strip()
        length_norm = 1.0
        if content_body and os.environ.get("XIAOYU_LEN_NORM") != "0":
            content_len = len(content_body)
            if content_len > 240:
                length_norm = 1.0 / (1.0 + 0.35 * math.log1p((content_len - 240) / 240.0))
            if str(row.get("origin") or "") == "diary" and not re.search(r"日记|成长|那篇|写过", q):
                length_norm *= 0.5

        keyword_score = 0.0
        if q and q in summary_head:
            keyword_score += 20.0
        elif q and content_body and q in content_body:
            keyword_score += 20.0 * length_norm
        elif deep and status == "detail" and q:
            # A recall question can quote an entire short turn inside a longer
            # sentence. Tokenization alone loses distinctions between numbered labels.
            for line in str(row["content"]).splitlines():
                speaker, sep, utterance = line.partition("：")
                utterance = utterance.strip()
                if not sep or speaker not in ("用户说", "对方", "我回答", "她", "爸爸说"):
                    continue
                if not 3 <= len(utterance) <= len(q) or utterance not in q:
                    continue
                # A quoted number must be complete (e.g. a label ending in 2 versus 20).
                pattern = re.escape(utterance)
                if utterance[0].isdigit():
                    pattern = r"(?<!\d)" + pattern
                if utterance[-1].isdigit():
                    pattern += r"(?!\d)"
                if re.search(pattern, q):
                    keyword_score += 20.0
                    if _quoted_turn_date_matches(q, str(row["folder_date"])):
                        # The exact event date is a second literal match.
                        keyword_score += 20.0
                    break
        if deep and status == "detail" and any(mark in q for mark in ('“', '「', '"')):
            keyword_score = max(keyword_score, _attribution_bonus(q, str(row["content"])))
        matched_spans: set[int] = set()
        df_map = getattr(self, "_token_df", None) or {}
        total_docs = getattr(self, "_token_total", 0) or 0
        for token in content_tokens(q):
            # IDF：只在一小部分书里出现的词更值钱；烂大街的词几乎不加分
            rarity = 1.0
            if df_map and total_docs:
                df = df_map.get(token, 1)
                rarity = 0.25 + 0.75 * (1.0 - df / total_docs)
            base = 5.0 if len(token) >= 3 else 3.0
            # 同一个字区间只算一次：否则"叫什么/叫什/什么"互相重叠，一句普通问句就能顶掉真事
            # 2026-12-06：TF 饱和封顶为 1，每个查询词只计首个不重叠命中；
            # 仅对长正文（content 区）应用 length_norm，不误伤 summary 精准命中。
            start = haystack.find(token)
            while start != -1:
                span = range(start, start + len(token))
                if not any(position in matched_spans for position in span):
                    matched_spans.update(span)
                    token_scale = 1.0 if start < summary_end else length_norm
                    keyword_score += base * rarity * token_scale
                    break
                start = haystack.find(token, start + 1)

        emotion_score = 0.0
        if str(row["emotion_tag"]) in q:
            emotion_score += 8.0
        if str(row["folder_event"]) in q:
            emotion_score += 4.0
        if mood_congruent and str(row["emotion_tag"]) in NEGATIVE_EMOTIONS:
            emotion_score += 6.0

        semantic_score = 0.0
        if q:
            # 语义召回：有 embedding 用余弦；没有就用字符 bigram 做轻量近似
            if query_embedding:
                try:
                    book_embedding = json.loads(str(row.get("embedding") or "[]"))
                except json.JSONDecodeError:
                    book_embedding = []
                semantic_score = 12.0 * self._cosine(query_embedding, book_embedding)
            else:
                semantic_score = 6.0 * self._ngram_similarity(q, haystack)

        # 强压低 MV：最多只贡献 0.5 分，让它只决定遗忘，不决定“相关”。
        importance_score = min(float(row["mv"]), MV_CAP) * 0.005

        # 时间衰减加权：同样的关键词，越近的事越先被想起来。
        # 不改"相不相关"（关键词/语义分不动），只在相关度接近时让新的压过旧的。
        recency_score = 0.0
        try:
            age_days = max(0.0, (self.now() - str_to_dt(str(row["last_accessed"]))).total_seconds() / 86400.0)
            recency_score = max(0.0, 1.0 - age_days / RECENCY_HALF_WINDOW_DAYS) * RECENCY_WEIGHT
        except Exception:  # noqa: BLE001
            recency_score = 0.0

        total = keyword_score + semantic_score + emotion_score + importance_score + recency_score
        breakdown = {
            "semantic_score": round(semantic_score, 4),
            "keyword_score": round(keyword_score, 4),
            "length_norm": round(length_norm, 4),
            "emotion_score": round(emotion_score, 4),
            "importance_score": round(importance_score, 4),
            "recency_score": round(recency_score, 4),
        }
        # Track B2：离线海马体艾宾浩斯保留率（温和降权；强词法命中保底 0.85）
        try:
            _retention_mid = int(row["id"]) if row.get("id") is not None else None
        except (TypeError, ValueError):
            _retention_mid = None
        retention_info = (
            self._retention_factor_for(_retention_mid) if _retention_mid is not None else None
        )
        if retention_info is not None:
            retention_factor, _retention_tier = retention_info
            if retention_factor < 1.0:
                strong_lexical = bool(
                    keyword_score >= 12.0 or (q and q in haystack)
                )
                if strong_lexical:
                    retention_factor = max(retention_factor, 0.85)
                total *= retention_factor
            breakdown["retention_factor"] = round(float(retention_factor), 4)
        # Track B2-3：系统状态回流/重复模板记忆轻度降权（×0.55）
        system_factor = system_state_memory_factor(row)
        if system_factor < 1.0:
            total *= system_factor
            breakdown["system_state_factor"] = round(float(system_factor), 4)
        return total, breakdown

    def search_by_keywords(
        self, query: str, limit: int = 5, exclude_probe: bool = False
    ) -> list[dict[str, Any]]:
        """翻旧账：不看分数，直接在书皮/正文里按词找。

        2026-11-16：她"想不起来"的时候，应该能主动翻库，而不是只回最近的事。
        """
        tokens = [tok for tok in content_tokens(strip_question_scaffold(query)) if len(tok) >= 2][:4]
        if not tokens:
            return []
        conds = " OR ".join("(summary LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')" for _ in tokens)
        params: list[Any] = []
        for tok in tokens:
            escaped = str(tok).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.extend([f"%{escaped}%", f"%{escaped}%"])
        probe_cond = " AND LOWER(TRIM(folder_user)) != 'probe'" if exclude_probe else ""
        sql = (
            f"SELECT * FROM books WHERE user_id = ? AND status NOT IN ('suppressed', 'superseded'){probe_cond} AND ("
            + conds + ") ORDER BY mv DESC LIMIT ?"
        )
        try:
            rows = self.conn.execute(sql, (self.user_id, *params, int(limit) * 3)).fetchall()
        except Exception:  # noqa: BLE001
            return []
        # 2026-11-16：翻库也要守访客边界——否则访客问一句"你还记得…"
        # 就能把主人的私事翻出来（Gemini 复核发现）。
        hide_users = getattr(self, "hide_owner_users", None) or set()
        hide_names = getattr(self, "hide_owner_names", None) or set()
        names = tuple(str(n) for n in (set(hide_users) | set(hide_names)) if str(n).strip())
        out = []
        for row in rows:
            data = dict(row)
            if str(data.get("folder_user") or "") in hide_users:
                continue
            blob = str(data.get("summary") or "") + str(data.get("content") or "")
            if names and any(name in blob for name in names):
                continue
            out.append(data)
            if len(out) >= limit:
                break
        return out

    def retrieve(
        self,
        query: str,
        impulse: float,
        now: datetime | None = None,
        deep: bool = False,
        roll: float | None = None,
        read_only: bool = False,
        exclude_probe: bool = True,
    ) -> RetrievalResult:
        """
        概率检索：

            retrieve_prob = max(0.1, 1 - Impulse / 110)

        冲动越高，越容易拒绝检索；但再愤怒也保留 10% 概率。
        日常只读 summary/emotion_tag；只有 deep=True 才加载 detail 的 content。
        """
        _saved_state = (
            getattr(self, "_token_df", None),
            getattr(self, "_token_total", 0),
        )
        _prev_active_retention = getattr(self, "_active_retention_factors", None)
        try:
            return self._retrieve_impl(
                query=query,
                impulse=impulse,
                now=now,
                deep=deep,
                roll=roll,
                read_only=read_only,
                exclude_probe=exclude_probe,
            )
        finally:
            self._active_retention_factors = _prev_active_retention
            if read_only:
                self._token_df, self._token_total = _saved_state

    def _vector_candidates(
        self,
        query_embedding: Sequence[float],
        limit: int = 100,
        probe_excluded: bool = True,
    ) -> list[int]:
        if os.environ.get("XIAOYU_COARSE_NO_VECTOR") == "1" or not query_embedding:
            return []
        q_norm = math.sqrt(sum(float(x) * float(x) for x in query_embedding))
        if q_norm == 0:
            return []
        q_unit = [float(x) / q_norm for x in query_embedding]
        q_dim = len(q_unit)
        probe_sql = " AND LOWER(TRIM(folder_user)) != 'probe'" if probe_excluded else ""
        # Track B / B2：完整失效签名——
        # (count_active, max_id, count_with_emb, sum_len_emb, max_emb_id,
        #  probe_excluded, user_id)。原地 backfill / 删旧插新 / 状态切换都会 miss。
        # epoch 触发器保证"没有任何影响向量的写入"时 O(1) 复用，不必每轮扫
        # embedding 全文；只读/缺表时 epoch 为 None，自然回退完整签名查询。
        cache = getattr(self, "_vec_cache", None)
        epoch = self._vec_epoch()
        cache_usable = (
            cache is not None
            and epoch is not None
            and getattr(self, "_vec_epoch_seen", None) == epoch
            and cache[5] == bool(probe_excluded)
        )
        if not cache_usable:
            try:
                stat = self.conn.execute(
                    "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS mx, "
                    "COALESCE(SUM(CASE WHEN embedding NOT IN ('', '[]') THEN 1 ELSE 0 END), 0) AS emb_n, "
                    "COALESCE(SUM(CASE WHEN embedding NOT IN ('', '[]') THEN LENGTH(embedding) ELSE 0 END), 0) AS emb_len, "
                    "COALESCE(MAX(CASE WHEN embedding NOT IN ('', '[]') THEN id ELSE 0 END), 0) AS emb_max "
                    "FROM books WHERE user_id = ? "
                    f"AND status NOT IN ('suppressed', 'superseded'){probe_sql}",
                    (self.user_id,),
                ).fetchone()
            except Exception:  # noqa: BLE001
                return []
            sig = (
                int(stat["n"]),
                int(stat["mx"]),
                int(stat["emb_n"]),
                int(stat["emb_len"]),
                int(stat["emb_max"]),
                bool(probe_excluded),
                str(self.user_id),
            )
            if cache is None or cache[:7] != sig:
                rows = self.conn.execute(
                    f"SELECT id, embedding FROM books WHERE user_id = ? "
                    f"AND status NOT IN ('suppressed', 'superseded'){probe_sql} "
                    "AND embedding NOT IN ('', '[]')",
                    (self.user_id,),
                ).fetchall()
                entries: list[tuple[int, list[float]]] = []
                for row in rows:
                    try:
                        emb = json.loads(str(row["embedding"] or "[]"))
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(emb, list) or not emb:
                        continue
                    norm = math.sqrt(sum(float(v) * float(v) for v in emb))
                    if norm == 0:
                        continue
                    entries.append((int(row["id"]), [float(v) / norm for v in emb]))
                cache = (*sig, entries)
                self._vec_cache = cache
                self._vec_np = None
            self._vec_epoch_seen = epoch
        sig = cache[:7]
        entries = cache[7]
        limit = max(1, int(limit))
        # Track B / B2：可选 numpy 归一化矩阵乘法；无 numpy 时回退纯 Python 循环。
        try:
            import numpy as np  # noqa: PLC0415
        except Exception:  # noqa: BLE001
            np = None
        if np is not None:
            try:
                np_cache = getattr(self, "_vec_np", None)
                if not (
                    isinstance(np_cache, tuple)
                    and len(np_cache) == 4
                    and np_cache[0] == sig
                    and np_cache[1] == q_dim
                ):
                    ids_arr = np.asarray(
                        [bid for bid, emb in entries if len(emb) == q_dim], dtype=np.int64
                    )
                    if ids_arr.size:
                        mat = np.asarray(
                            [emb for _, emb in entries if len(emb) == q_dim], dtype=np.float32
                        )
                        mat /= np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)
                    else:
                        mat = np.empty((0, q_dim), dtype=np.float32)
                    np_cache = (sig, q_dim, ids_arr, mat)
                    self._vec_np = np_cache
                _sig, _dim, ids_arr, mat = np_cache
                if mat.shape[0] == 0:
                    return []
                q = np.asarray(q_unit, dtype=np.float32)
                sims = mat @ q
                positive = np.nonzero(sims > 0.0)[0]
                if positive.size == 0:
                    return []
                # 与纯 Python 的 (sim desc, id desc) 排序严格对齐
                order = np.lexsort((-ids_arr[positive], -sims[positive]))
                return [int(ids_arr[positive[int(index)]]) for index in order[:limit]]
            except Exception:  # noqa: BLE001
                log.debug("numpy 向量召回失败，回退纯 Python 循环", exc_info=True)
        return self._vector_candidates_python(entries, q_unit, q_dim, limit)

    @staticmethod
    def _vector_candidates_python(
        entries: list[tuple[int, list[float]]],
        q_unit: Sequence[float],
        q_dim: int,
        limit: int,
    ) -> list[int]:
        """纯 Python 向量召回（无 numpy 时的回退，也是 numpy 路径的对照实现）。"""
        scored: list[tuple[float, int]] = []
        for bid, unit_emb in entries:
            if len(unit_emb) != q_dim:
                continue
            sim = sum(a * b for a, b in zip(q_unit, unit_emb))
            if sim > 0.0:
                scored.append((sim, bid))
        scored.sort(reverse=True)
        return [bid for _, bid in scored[: max(1, int(limit))]]

    def _coarse_candidates(
        self,
        scoring_query: str,
        active_sql: str,
        user_params: tuple[Any, ...],
        coarse_top: int,
        *,
        query_embedding: Sequence[float] | None = None,
        probe_excluded: bool = True,
    ) -> list[sqlite3.Row]:
        """Track B / B1+B3：大库两阶段粗筛第一阶段（cross_user 共用）。

        先用 FTS5 中文 2-gram 的 bm25 结果把候选从 N 行缩到几千行，再在候选上做
        与旧路径一致的摘要词法打分；FTS 不可用时无缝回退旧 Python 轻列扫描 +
        零命中 bigram 回退，并保留正文 LIKE 救回与向量候选合并。
        """
        query_tokens = content_tokens(scoring_query)

        def _coarse_score(row: Any) -> tuple[int, int]:
            summary_text = str(row["summary"] or "")
            return (
                sum(
                    5 if len(token) >= 3 else 3
                    for token in query_tokens
                    if token and token in summary_text
                ),
                int(row["id"]),
            )

        fts_result = None
        if scoring_query.strip():
            try:
                fts_result = self._fts_candidates(
                    scoring_query, limit=max(int(coarse_top) * 4, 1600), phrase_limit=1000
                )
            except Exception:  # noqa: BLE001
                log.debug("FTS5 粗筛异常，回退 Python 粗筛", exc_info=True)
                fts_result = None
        fts_ids: list[int] = []
        phrase_ids: list[int] = []
        if fts_result is not None:
            fts_ids, phrase_ids = fts_result
        fts_used = False
        if fts_result is not None and len(scoring_query.strip()) >= 2:
            # FTS 可用且查询至少 2 字符：无论有无命中都走 FTS 快路径；零匹配直接
            # bigram 回退/id 序，不再退回 30k 行轻列扫描与全表 LIKE。
            fts_used = True
            ids = []
            if fts_ids or phrase_ids:
                all_fts_ids = list(dict.fromkeys([*fts_ids, *phrase_ids]))
                candidate_rows: list[sqlite3.Row] = []
                for start in range(0, len(all_fts_ids), 500):
                    batch = all_fts_ids[start : start + 500]
                    placeholders = ",".join("?" for _ in batch)
                    candidate_rows.extend(self.conn.execute(
                        f"SELECT id, summary, mv FROM books WHERE {active_sql} AND id IN ({placeholders})",
                        (*user_params, *batch),
                    ).fetchall())
                scored_light = sorted(candidate_rows, key=_coarse_score, reverse=True)
                if scored_light and _coarse_score(scored_light[0])[0] > 0:
                    ids = [int(row["id"]) for row in scored_light[:coarse_top]]
            if not ids:
                if (
                    query_embedding is None
                    and len(scoring_query.strip()) >= 2
                    and not os.environ.get("XIAOYU_COARSE_NO_BIGRAM")
                ):
                    _bigram_pool = self.conn.execute(
                        f"SELECT id,summary,mv FROM books WHERE {active_sql} "
                        "ORDER BY mv DESC, id DESC LIMIT 2000",
                        user_params,
                    ).fetchall()
                    ids = [
                        int(row["id"])
                        for row in sorted(
                            _bigram_pool,
                            key=lambda r: (
                                self._ngram_similarity(scoring_query, str(r["summary"] or "")),
                                int(r["id"]),
                            ),
                            reverse=True,
                        )[:coarse_top]
                    ]
                else:
                    ids = [
                        int(row["id"])
                        for row in self.conn.execute(
                            f"SELECT id FROM books WHERE {active_sql} "
                            "ORDER BY id DESC LIMIT ?",
                            (*user_params, coarse_top),
                        ).fetchall()
                    ]
            seen_ids = set(ids)
            # 正文整句救回：FTS 连续 2-gram 短语 + 原 LIKE 语义字面确认，
            # 避免把 100X 当成 100%，也避免全表 LIKE 扫过 30k 行。
            q_like = scoring_query.strip()
            if (fts_ids or phrase_ids) and len(q_like) >= 2 and not os.environ.get("XIAOYU_COARSE_NO_LIKE"):
                q_fts_tokens = fts_ngrams(scoring_query)
                rescue_source = phrase_ids if len(q_fts_tokens) > 1 else fts_ids
                if not rescue_source and q_fts_tokens:
                    rescue_source = fts_ids
                for rid in self._like_rescue_ids(
                    active_sql, user_params, rescue_source[:1500], q_like, limit=200
                ):
                    if rid not in seen_ids:
                        seen_ids.add(rid)
                        ids.append(rid)
        else:
            light_rows = self.conn.execute(
                "SELECT id,summary,emotion_tag,folder_user,folder_event,folder_date,mv,status "
                f"FROM books WHERE {active_sql}",
                user_params,
            ).fetchall()
            scored_light = sorted(light_rows, key=_coarse_score, reverse=True)
            if (
                query_embedding is None
                and len(scoring_query.strip()) >= 2
                and not os.environ.get("XIAOYU_COARSE_NO_BIGRAM")
                and scored_light
                and _coarse_score(scored_light[0])[0] == 0
            ):
                _bigram_pool = sorted(
                    light_rows,
                    key=lambda r: (float(r["mv"] or 0.0), int(r["id"])),
                    reverse=True,
                )[:2000]
                ids = [
                    int(row["id"])
                    for row in sorted(
                        _bigram_pool,
                        key=lambda r: (
                            self._ngram_similarity(scoring_query, str(r["summary"] or "")),
                            int(r["id"]),
                        ),
                        reverse=True,
                    )[:coarse_top]
                ]
            else:
                ids = [int(row["id"]) for row in scored_light[:coarse_top]]
        seen = set(ids)
        if not fts_used:
            q_like = scoring_query.strip()
            if len(q_like) >= 2 and not os.environ.get("XIAOYU_COARSE_NO_LIKE"):
                escaped = str(q_like).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                like_rows = self.conn.execute(
                    f"SELECT id FROM books WHERE {active_sql} "
                    "AND content LIKE ? ESCAPE '\\' ORDER BY mv DESC LIMIT 200",
                    (*user_params, f"%{escaped}%"),
                ).fetchall()
                for row in like_rows:
                    rid = int(row["id"])
                    if rid not in seen:
                        seen.add(rid)
                        ids.append(rid)
        if query_embedding:
            for rid in self._vector_candidates(
                query_embedding, limit=100, probe_excluded=probe_excluded
            ):
                if rid not in seen:
                    seen.add(rid)
                    ids.append(rid)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        return self.conn.execute(
            f"SELECT * FROM books WHERE {active_sql} AND id IN ({placeholders})",
            (*user_params, *ids),
        ).fetchall()

    def _like_rescue_ids(
        self,
        active_sql: str,
        user_params: tuple[Any, ...],
        candidate_ids: Sequence[int],
        needle: str,
        limit: int = 200,
    ) -> list[int]:
        """在 FTS 短语候选里按原 LIKE 语义做字面子串确认。"""
        if not candidate_ids or len(needle) < 2:
            return []
        needle_lower = str(needle).lower()
        matched: list[int] = []
        for start in range(0, len(candidate_ids), 500):
            batch = list(candidate_ids[start : start + 500])
            placeholders = ",".join("?" for _ in batch)
            rows = self.conn.execute(
                f"SELECT id, content FROM books WHERE {active_sql} AND id IN ({placeholders})",
                (*user_params, *batch),
            ).fetchall()
            for row in rows:
                if needle_lower in str(row["content"] or "").lower():
                    matched.append(int(row["id"]))
                    if len(matched) >= limit:
                        return matched
        return matched

    def _retrieve_impl(
        self,
        query: str,
        impulse: float,
        now: datetime | None = None,
        deep: bool = False,
        roll: float | None = None,
        read_only: bool = False,
        exclude_probe: bool = True,
    ) -> RetrievalResult:
        now = now or datetime.now()
        impulse = clamp(impulse)
        # Track B2：一次检索只 stat/加载一次 retention 文件，_score_book 复用
        self._active_retention_factors = self._load_retention_factors()
        retrieve_prob = max(RETRIEVAL_PROB_MIN, 1.0 - impulse / RETRIEVAL_PROB_DIVISOR)
        # 明确在问回忆的时候，不许"冲动脑"把检索整个拒掉——那是失忆，不是情绪。
        memory_cue = bool(MEMORY_CUE_PATTERN.search(str(query or "")))
        if memory_cue:
            retrieve_prob = 1.0
        roll_value = 0.0 if memory_cue else (float(self.rng.random()) if roll is None else float(roll))
        mood_congruent = impulse > EMOTIONAL_RECALL_THRESHOLD

        if roll_value > retrieve_prob:
            return RetrievalResult(
                hits=[],
                deep=deep,
                impulse=impulse,
                retrieve_prob=retrieve_prob,
                roll=roll_value,
                note="[冲动脑：拒绝深度检索]",
            )

        if not read_only:
            self.purge_ghosts(now)
        probe_excluded = exclude_probe and os.environ.get("XIAOYU_EXCLUDE_PROBE") != "0"
        _probe_sql = " AND LOWER(TRIM(folder_user)) != 'probe'" if probe_excluded else ""
        scoring_query = strip_question_scaffold(query)
        query_embedding = self._make_embedding(scoring_query) if self.embedding_fn else None
        cross_user = bool(getattr(self, "cross_user", False))
        # Track B / B1：user_id 条件与两阶段粗筛解耦。cross_user=True 只去掉 user_id
        # 限制，仍然和普通检索共用同一套粗筛（词法 + 向量候选 + bigram 回退）与
        # _probe_sql 探针隔离，大库下不退化成全表 SELECT *。
        if cross_user:
            _user_sql = ""
            _user_params: tuple[Any, ...] = ()
        else:
            _user_sql = " AND user_id = ?"
            _user_params = (self.user_id,)
        _active_sql = "status NOT IN ('suppressed', 'superseded')" + _user_sql + _probe_sql
        _coarse_top = int(os.environ.get("XIAOYU_COARSE_TOP") or 400)
        _coarse_threshold = max(_coarse_top * 3, 1200)
        _many_active = False
        if not os.environ.get("XIAOYU_NO_COARSE"):
            # 等价于 count(*) >= threshold，但只扫到 threshold 行就提前停。
            _many_active = self.conn.execute(
                f"SELECT 1 FROM books WHERE {_active_sql} LIMIT 1 OFFSET ?",
                (*_user_params, max(0, _coarse_threshold - 1)),
            ).fetchone() is not None
        _rows_subset = False
        if not os.environ.get("XIAOYU_NO_COARSE") and _many_active:
            rows = self._coarse_candidates(
                scoring_query,
                _active_sql,
                _user_params,
                _coarse_top,
                query_embedding=query_embedding,
                probe_excluded=probe_excluded,
            )
            _rows_subset = True
        else:
            rows = self.conn.execute(
                f"SELECT * FROM books WHERE {_active_sql}", _user_params
            ).fetchall()
        if cross_user:
            suppressed_skipped = int(
                self.conn.execute(
                    "SELECT COUNT(*) AS n FROM books WHERE status = 'suppressed'"
                ).fetchone()["n"]
            )
        else:
            suppressed_skipped = int(
                self.conn.execute(
                    "SELECT COUNT(*) AS n FROM books WHERE user_id = ? AND status = 'suppressed'",
                    (self.user_id,),
                ).fetchone()["n"]
            )
        if probe_excluded:
            rows = [
                row for row in rows
                if str(row["folder_user"] or "").strip().casefold() != "probe"
            ]

        # 2026-11-15 修：访客会把主人的事当成自己的事（"你考试过了没"）。
        # 除了按名字藏私事，还要按 folder_user 整类藏掉主人相关的记忆。
        hide_users = getattr(self, "hide_owner_users", None)
        hide = getattr(self, "hide_owner_names", None)
        if hide_users:
            rows = [
                row for row in rows
                if str(dict(row).get("folder_user") or "") not in hide_users
            ]
        if hide or hide_users:
            names = tuple(str(name) for name in (set(hide or ()) | set(hide_users or ())) if str(name).strip())

            def _mentions_owner(data: dict) -> bool:
                blob = str(data.get("summary") or "") + str(data.get("content") or "")
                folder_user = str(data.get("folder_user") or "")
                if folder_user and folder_user in names:
                    return True
                return any(name in blob for name in names)

            def _is_private_row(data: dict) -> bool:
                """深夜聊的、情绪重的、贴身的，算私事。"""
                return is_private_memory(
                    summary=str(data.get("summary") or ""),
                    content=str(data.get("content") or ""),
                    emotion_tag=str(data.get("emotion_tag") or ""),
                    created_at=str(data.get("created_at") or ""),
                )

            # 2026-11-15 修：原来只有"提到主人 + 私事"才藏，导致访客会拿主人的事
            # 当成自己的事（"你考试过了没"）。对非主人访客，只要提到主人就整条藏掉。
            rows = [
                row for row in rows
                if not _mentions_owner(dict(row))
            ]

        # 打分用"去掉问句脚手架"的查询：问的是"下雨天"，不是"你还记得"。
        # 回忆判定（memory_cue）仍然看原句，两者别混。
        scored: list[tuple[float, dict[str, Any], dict[str, float]]] = []
        # 词的稀有度：满库都有的词（"叫什么""什么"）不能和"只猫"这种只在一本书里出现的词同分。
        # 不这样做，问"我那只猫叫什么"会命中一堆"你叫什么名字"的旧记忆。
        query_tokens = content_tokens(scoring_query)
        token_df: dict[str, int] = {}
        if query_tokens and rows:
            for token in query_tokens:
                # 2026-11-16 修：原来 summary+content 都算，正文很长、子串到处都是，
                # df 被撑大、稀有度拉不开。改成只看书皮（summary）。
                token_df[token] = sum(1 for row in rows if token in str(row["summary"]))
        self._token_df = token_df
        if _rows_subset:
            # 粗筛候选只是子集：旧路径 rows 至少补满 coarse_top 行（含 0 分填充），
            # IDF 分母沿用该下限，避免候选变少后 df/total 骤增压低稀有度。
            self._token_total = max(
                1, len(rows), int(os.environ.get("XIAOYU_COARSE_TOP") or 400)
            )
        else:
            self._token_total = max(1, len(rows))
        for row in rows:
            book = dict(row)
            score, breakdown = self._score_book(
                book,
                scoring_query,
                # 打分永远用完整内容：否则"下雨天"这种说法只有在 deep 检索时才命中，
                # 日常回忆就会莫名其妙想不起来（2026-11-02 修的漏检）。
                True,
                mood_congruent,
                query_embedding=query_embedding,
            )
            # 2026-11-15：她得认人。当前说话人自己的记忆加权，
            # 别人的记忆降权，这样不会把张三的事算到李四头上。
            prefer = getattr(self, "prefer_user", None)
            speaker = str(book.get("folder_user") or "")
            if prefer:
                if speaker == prefer:
                    score *= 1.12
                elif speaker and speaker not in ("", "你", "对方"):
                    score *= 0.94
            scored.append((score, book, breakdown))

        q = query.strip()
        fallback_ids: set[int] = set()
        if q:
            ranked_all = sorted(
                scored,
                key=lambda item: (
                    item[0],
                    float(item[1]["mv"]),
                    str(item[1]["last_accessed"]),
                ),
                reverse=True,
            )
            # 二次精排防呆：如果**整批**都没有语义/字面信号，情绪和 MV 再高也不要。
            # 2026-11-16 修：原来只看第一名——第一名是"情绪分高但内容无关"的书时，
            # 整批结果被清空，真正字面命中的书也跟着被丢（静默漏检）。
            any_signal = any(
                item[2].get("semantic_score", 0) > 0 or item[2].get("keyword_score", 0) > 0
                for item in ranked_all
            )
            # 2026-11-16：门槛和下游 _has_content_signal 统一成 >0；
            # 也去掉 not any_signal 的短路——低信号该交给下面 memory_cue 放宽，
            # 不然"她明明记得"的查询会被这一行直接清空。
            if not ranked_all:
                chosen = []
                note = "没有相关记忆（语义/字面都未命中）"
            else:
                # 只有"内容上真的沾边"的才算命中：关键词/语义有分（翻旧账模式下允许情绪相关）。
                # 光靠"最近"和"记忆值高"不够——那正是最近的事冒充答案的路子。
                def _has_content_signal(item: tuple[float, dict[str, Any], dict[str, float]]) -> bool:
                    detail = item[2]
                    # 语义分 1.0 以下基本是"的事吗/天下"这种巧合 bigram，不算真沾边。
                    if detail.get("keyword_score", 0) > 0 or detail.get("semantic_score", 0) > 1.0:
                        return True
                    return bool(mood_congruent and detail.get("emotion_score", 0) > 0)

                positive = [
                    item for item in ranked_all
                    if item[0] >= MIN_RELEVANCE_SCORE and _has_content_signal(item)
                ]
                if positive:
                    _limit = max(MAX_HITS, 6) if memory_cue else max(MAX_HITS, 3)
                    chosen = positive[:_limit]
                    note = f"命中 {len(chosen)} 本书"
                elif memory_cue:
                    # 明确在问回忆、但打分没过线：把字面命中的也给她，别让她"真的想不起来"。
                    kw_hits = [item for item in ranked_all if item[2].get("keyword_score", 0) > 0][:3]
                    chosen = kw_hits
                    note = "回忆问询：放宽到字面命中" if kw_hits else "没有相关记忆"
                    if not kw_hits:
                        # 2026-11-16：先真的翻旧账——按查询里的词在库里扫一遍，
                        # 扫到了就给她；扫不到才退回"最近发生的事"。
                        try:
                            found = self.search_by_keywords(
                                scoring_query, limit=5, exclude_probe=probe_excluded
                            )
                        except Exception:  # noqa: BLE001
                            found = []
                        if found:
                            chosen = [(float(row.get("mv") or 0), dict(row), {}) for row in found]
                            fallback_ids.update(int(row["id"]) for row in found)
                            note = "回忆问询：翻库按关键词找到的"
                        else:
                            recent = sorted(
                                scored,
                                key=lambda item: str(item[1]["last_accessed"]),
                                reverse=True,
                            )[:5]
                            chosen = recent
                            fallback_ids.update(int(item[1]["id"]) for item in recent)
                            note = "回忆问询：没找到直接相关，给她最近几天的经历"
                else:
                    # 有明确问题却没有相关记忆：不拿"最近的书"硬凑，避免串题和幻觉。
                    chosen = []
                    note = "没有相关记忆"
        else:
            # 只有查询为空时才允许泛泛地回忆最近的书
            recent = sorted(
                scored,
                key=lambda item: (str(item[1]["last_accessed"]), float(item[1]["mv"])),
                reverse=True,
            )[: min(3, MAX_HITS)]
            chosen = recent
            note = "空查询，回忆最近的书"

        # Track B2：离线海马体 A-MEM 1-hop 跨天联想（memory_links.jsonl，可选）
        _hippo_limit = int(os.environ.get("XIAOYU_MAX_HITS") or max(MAX_HITS, 3))
        if (
            chosen
            and _hippo_limit >= 3
            and os.environ.get("XIAOYU_HIPPOCAMPUS_LINKS", "1") != "0"
        ):
            try:
                _existing_ids = {int(item[1]["id"]) for item in chosen}
                _seed_ids = [int(item[1]["id"]) for item in chosen[:3]]
                # 多取一些候选再按可见性过滤：被探针/状态/隐私挡掉的高分边
                # 不能挤占合法联想记忆的 1~2 个名额。
                _links = self._hippocampus_assoc_ids(_seed_ids, limit=32, min_score=0.25)
                _added_links = 0
                _hide_users = getattr(self, "hide_owner_users", None) or set()
                _hide_names = getattr(self, "hide_owner_names", None) or set()
                for _nid, _link_score, _seed_id, _anchors in _links:
                    if _added_links >= 2 or _nid in _existing_ids:
                        continue
                    _row = self.conn.execute(
                        f"SELECT * FROM books WHERE {_active_sql} AND id = ?",
                        (*_user_params, int(_nid)),
                    ).fetchone()
                    if _row is None:
                        continue
                    _row_dict = dict(_row)
                    if str(_row_dict.get("folder_user") or "") in _hide_users:
                        continue
                    _blob = str(_row_dict.get("summary") or "") + str(_row_dict.get("content") or "")
                    if _hide_names and any(
                        str(_name) in _blob for _name in _hide_names if str(_name).strip()
                    ):
                        continue
                    _total, _breakdown = self._score_book(
                        _row_dict, scoring_query, True, mood_congruent,
                        query_embedding=query_embedding,
                    )
                    _book = dict(_row_dict)
                    _book["_assoc"] = True
                    _book["_assoc_from"] = {
                        "seed_id": int(_seed_id),
                        "link_score": round(float(_link_score), 4),
                        "anchors": list(_anchors)[:4],
                        "source": "memory_links",
                    }
                    chosen.append((_total, _book, _breakdown))
                    _existing_ids.add(int(_nid))
                    _added_links += 1
                if _added_links:
                    note = (
                        note + f"；海马体联想补了 {_added_links} 条"
                        if note else f"海马体联想补了 {_added_links} 条"
                    )
            except Exception:  # noqa: BLE001
                log.debug("海马体联想扩展失败", exc_info=True)

        hits: list[RetrievalHit] = []
        hurt_feedback = 0.0
        if memory_cue:
            # 问回忆时，额外补几条"最近真实发生的事"，避免只翻到重复的问句本身
            chosen_ids = {item[1]["id"] for item in chosen}
            extra = [
                item for item in sorted(scored, key=lambda item: str(item[1]["last_accessed"]), reverse=True)
                if item[1]["id"] not in chosen_ids
            ][:3]
            if extra:
                chosen = list(chosen) + extra
                fallback_ids.update(int(item[1]["id"]) for item in extra)
                note = (note + "；另附最近发生的事") if note else "另附最近发生的事"
        for score, book, breakdown in chosen:
            status = str(book["status"])
            content = str(book["content"]) if deep and status == "detail" else ""
            summary = str(book["summary"])
            ghost_hits = int(book.get("ghost_hits", 0))
            if status == "ghost":
                summary = ""
                ghost_hits += 1
                # 幽灵不再增加 MV；多次命中会触发情感麻木
                if not read_only:
                    with self.conn:
                        self.conn.execute(
                            "UPDATE books SET ghost_hits = ?, last_accessed = ? "
                            "WHERE id = ? AND user_id = ?",
                            (ghost_hits, dt_to_str(now), int(book["id"]), self.user_id),
                        )
                if ghost_hits <= 3:
                    hurt_feedback += 2.0
            else:
                # 普通书页命中：+5 MV，刷新 TTL
                if not read_only:
                    with self.conn:
                        self.conn.execute(
                            "UPDATE books SET mv = ?, last_accessed = ? "
                            "WHERE id = ? AND user_id = ?",
                            (
                                min(MV_CAP, float(book["mv"]) + MV_PER_HIT),
                                dt_to_str(now),
                                int(book["id"]),
                                self.user_id,
                            ),
                        )

            hits.append(
                RetrievalHit(
                    book_id=int(book["id"]),
                    summary=summary,
                    content=content,
                    emotion_tag=str(book["emotion_tag"]),
                    status=status,
                    mv=float(book["mv"]),
                    score=score,
                    folder_date=str(book["folder_date"]),
                    folder_user=str(book["folder_user"]),
                    folder_event=str(book["folder_event"]),
                    created_at=str(book.get("created_at") or ""),
                    decay_rate=float(book.get("decay_rate", 1.0)),
                    ghost_hits=ghost_hits,
                    deep=deep,
                    score_breakdown=breakdown,
                    fallback=int(book["id"]) in fallback_ids,
                    assoc=bool(book.get("_assoc")),
                    assoc_from=book.get("_assoc_from"),
                )
            )

        # 排序：把"对方问我记不记得…"这类问句回声压到最后，
        # 否则她每次回忆都只看到自己被告知"你记不记得"，看不到真正发生的事。
        def _is_echo(hit) -> bool:
            text = str(getattr(hit, "summary", "") or "")
            # 她自己对"我记不记得"的追问，也是一种回声：不能挤掉真正发生过的事。
            if re.search(r"(记忆空白|没有这段记忆|记不起来|想知道发生了什么|不知具体发生|不知道怎么回答)", text):
                return True
            return bool(re.search(r"[吗呢？?]\s*$", text)) and ("说：" in text or "问" in text)

        if len(hits) > 1:
            # 先放真答案，再放问句回声，最后放兜底的"最近的事"。
            hits = sorted(hits, key=lambda h: (1 if h.fallback else 0, 1 if _is_echo(h) else 0))

        if not read_only:
            self._reinforce(hits, now)

        return RetrievalResult(
            hits=hits,
            deep=deep,
            impulse=impulse,
            retrieve_prob=retrieve_prob,
            roll=roll_value,
            note=note,
            mood_congruent=mood_congruent,
            suppressed_skipped=suppressed_skipped,
            hurt_feedback=hurt_feedback,
        )

    def _reinforce(self, hits: Sequence[RetrievalHit], now: datetime) -> None:
        """回忆会加深印象：被想起来的那条，记忆值和"最后碰过的时间"一起往前挪。

        这是她"越常想起越清楚、越久不碰越淡"的物理实现——
        不是设定，是每次真的想起就真的延缓衰减。
        """
        if not hits:
            return
        try:
            stamp = now.isoformat() if hasattr(now, "isoformat") else str(now)
            for hit in hits[:8]:
                book_id = getattr(hit, "book_id", None) or getattr(hit, "id", None)
                if not book_id:
                    continue
                self.conn.execute(
                    "UPDATE books SET mv = MIN(100, mv + ?), last_accessed = ? WHERE id = ? AND user_id = ?",
                    (REINFORCE_MV_BOOST, stamp, book_id, self.user_id),
                )
            self.conn.commit()
        except Exception:  # noqa: BLE001
            try:
                self.conn.rollback()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 梦境素材 ----------

    def sample_dream_books(self, limit: int = DREAM_SAMPLE_LIMIT) -> list[dict[str, Any]]:
        """夜间只从低 MV 的 detail/summary/ghost 抽样，不复活软遗忘或已替代记忆。"""
        rows = self.conn.execute(
            "SELECT * FROM books "
            "WHERE user_id = ? AND status NOT IN ('suppressed', 'superseded') "
            "AND status IN ('ghost', 'summary', 'detail') AND mv < 40 "
            "ORDER BY mv ASC, RANDOM() LIMIT ?",
            (self.user_id, int(limit)),
        ).fetchall()
        return [dict(row) for row in rows]

    def suppressed_books(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM books WHERE user_id = ? AND status = 'suppressed' "
            "ORDER BY id DESC",
            (self.user_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # ---------- 梦境 ----------

    def add_dream(
        self,
        content: str,
        source: str,
        now: datetime | None = None,
        affect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        写入梦境。expire_at = 第二天中午 12:00。
        过期且 is_discussed=0 的梦会被物理删除。
        """
        now = now or datetime.now()
        expire = (now + timedelta(days=1)).replace(
            hour=12, minute=0, second=0, microsecond=0
        )
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO dreams(user_id, content, source, affect, created_at, "
                "expire_at, is_discussed) VALUES(?,?,?,?,?,?,0)",
                (
                    self.user_id,
                    str(content),
                    str(source),
                    json.dumps(affect or {}, ensure_ascii=False),
                    dt_to_str(now),
                    dt_to_str(expire),
                ),
            )
            dream_id = int(cursor.lastrowid)
        row = self.conn.execute(
            "SELECT * FROM dreams WHERE id = ? AND user_id = ?",
            (dream_id, self.user_id),
        ).fetchone()
        return dict(row) if row else {}

    def next_undiscussed_dream(self, now: datetime | None = None) -> dict[str, Any] | None:
        now = now or datetime.now()
        row = self.conn.execute(
            "SELECT * FROM dreams WHERE user_id = ? AND is_discussed = 0 "
            "AND expire_at > ? ORDER BY id DESC LIMIT 1",
            (self.user_id, dt_to_str(now)),
        ).fetchone()
        return self._row(row)

    def mark_dream_discussed(self, dream_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE dreams SET is_discussed = 1 WHERE id = ? AND user_id = ?",
                (int(dream_id), self.user_id),
            )

    def purge_expired_dreams(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """删除超过 expire_at 且尚未被讨论的梦。"""
        now = now or datetime.now()
        rows = self.conn.execute(
            "SELECT * FROM dreams WHERE user_id = ? AND is_discussed = 0 "
            "AND expire_at <= ?",
            (self.user_id, dt_to_str(now)),
        ).fetchall()
        deleted = [dict(row) for row in rows]
        if deleted:
            with self.conn:
                self.conn.executemany(
                    "DELETE FROM dreams WHERE id = ? AND user_id = ?",
                    [(int(row["id"]), self.user_id) for row in deleted],
                )
        return deleted

    def count_dreams(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM dreams WHERE user_id = ?", (self.user_id,)
        ).fetchone()
        return int(row["n"]) if row else 0

    # ---------- 日记 ----------

    def add_diary(
        self,
        content: str,
        source: str,
        now: datetime | None = None,
        is_discussed: bool = False,
    ) -> dict[str, Any]:
        now = now or datetime.now()
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO diaries(user_id, content, source, created_at, is_discussed) "
                "VALUES(?,?,?,?,?)",
                (
                    self.user_id,
                    str(content),
                    str(source),
                    dt_to_str(now),
                    1 if is_discussed else 0,
                ),
            )
            diary_id = int(cursor.lastrowid)
        row = self.conn.execute(
            "SELECT * FROM diaries WHERE id = ? AND user_id = ?",
            (diary_id, self.user_id),
        ).fetchone()
        return dict(row) if row else {}

    def has_diary_on(self, date_str: str) -> bool:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM diaries WHERE user_id = ? "
            "AND substr(created_at, 1, 10) = ?",
            (self.user_id, date_str),
        ).fetchone()
        return bool(row and int(row["n"]) > 0)

    def next_undiscussed_diary(self, now: datetime | None = None) -> dict[str, Any] | None:
        """优先找"昨天"的日记；没有就退而求其次找最近未讨论的一篇。"""
        now = now or datetime.now()
        today = now.date().isoformat()
        row = self.conn.execute(
            "SELECT * FROM diaries WHERE user_id = ? AND is_discussed = 0 "
            "AND substr(created_at, 1, 10) < ? ORDER BY id DESC LIMIT 1",
            (self.user_id, today),
        ).fetchone()
        if row is None:
            row = self.conn.execute(
                "SELECT * FROM diaries WHERE user_id = ? AND is_discussed = 0 "
                "ORDER BY id DESC LIMIT 1",
                (self.user_id,),
            ).fetchone()
        return self._row(row)

    def mark_diary_discussed(self, diary_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE diaries SET is_discussed = 1 WHERE id = ? AND user_id = ?",
                (int(diary_id), self.user_id),
            )

    def count_diaries(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM diaries WHERE user_id = ?", (self.user_id,)
        ).fetchone()
        return int(row["n"]) if row else 0

    # ---------- 人格快照 ----------

    def add_snapshot(
        self,
        now: datetime,
        emotion: dict[str, float],
        joy_baseline: float,
        hurt_baseline: float,
        intimacy: int,
        book_count: int,
        ghost_count: int,
        suppressed_count: int,
    ) -> dict[str, Any]:
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO snapshots(user_id, created_at, emotion, joy_baseline, "
                "hurt_baseline, intimacy, book_count, ghost_count, suppressed_count) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.user_id,
                    dt_to_str(now),
                    json.dumps(emotion, ensure_ascii=False),
                    float(joy_baseline),
                    float(hurt_baseline),
                    int(intimacy),
                    int(book_count),
                    int(ghost_count),
                    int(suppressed_count),
                ),
            )
            snapshot_id = int(cursor.lastrowid)
        row = self.conn.execute(
            "SELECT * FROM snapshots WHERE id = ? AND user_id = ?",
            (snapshot_id, self.user_id),
        ).fetchone()
        return self._snapshot_row(row) if row else {}

    @staticmethod
    def _snapshot_row(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        try:
            data["emotion"] = json.loads(data.get("emotion") or "{}")
        except json.JSONDecodeError:
            data["emotion"] = {}
        return data

    def get_snapshots(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM snapshots WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (self.user_id, int(limit)),
        ).fetchall()
        return [self._snapshot_row(row) for row in rows]

    def count_snapshots(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM snapshots WHERE user_id = ?", (self.user_id,)
        ).fetchone()
        return int(row["n"]) if row else 0

    # ---------- 可观测性 trace ----------

    def add_trace(
        self,
        now: datetime,
        user_text: str,
        reply: str,
        self_control: dict[str, Any] | None,
        memory_control: dict[str, Any] | None,
        memory_action: str,
        emotion: dict[str, float],
        retrieval: dict[str, Any],
        external_info: str,
        safety_blocked: bool,
        trauma: dict[str, Any],
        source: str,
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO traces(user_id, created_at, user_text, reply, self_control, "
                "memory_control, memory_action, emotion, retrieval, external_info, "
                "safety_blocked, trauma, source, prompt_tokens, completion_tokens, cached_tokens) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.user_id,
                    dt_to_str(now),
                    str(user_text),
                    str(reply),
                    json.dumps(self_control or {}, ensure_ascii=False),
                    json.dumps(memory_control or {}, ensure_ascii=False),
                    str(memory_action),
                    json.dumps(emotion, ensure_ascii=False),
                    json.dumps(retrieval, ensure_ascii=False),
                    str(external_info),
                    1 if safety_blocked else 0,
                    json.dumps(trauma, ensure_ascii=False),
                    str(source),
                    int((usage or {}).get("prompt_tokens") or 0),
                    int((usage or {}).get("completion_tokens") or 0),
                    int((usage or {}).get("cached_tokens")
                        or (usage or {}).get("prompt_cache_hit_tokens") or 0),
                ),
            )
            trace_id = int(cursor.lastrowid)
        row = self.conn.execute(
            "SELECT * FROM traces WHERE id = ? AND user_id = ?",
            (trace_id, self.user_id),
        ).fetchone()
        return self._trace_row(row) if row else {}

    @staticmethod
    def _trace_row(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for key in ("self_control", "memory_control", "emotion", "retrieval", "trauma"):
            try:
                data[key] = json.loads(data.get(key) or "{}")
            except json.JSONDecodeError:
                data[key] = {}
        data["safety_blocked"] = bool(data.get("safety_blocked"))
        return data

    def get_traces(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM traces WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (self.user_id, int(limit)),
        ).fetchall()
        return [self._trace_row(row) for row in rows]

    def count_traces(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM traces WHERE user_id = ?", (self.user_id,)
        ).fetchone()
        return int(row["n"]) if row else 0

    # ---------- 去重与冲突消解 ----------

    def find_similar_book(
        self,
        summary: str,
        folder_date: str,
        folder_user: str,
        folder_event: str,
        now: datetime,
        hours: int = 12,
    ) -> dict[str, Any] | None:
        """同一用户、同一天、同一事件、同一书皮 -> 视为重复记忆。"""
        cutoff = dt_to_str(now - timedelta(hours=hours))
        row = self.conn.execute(
            "SELECT * FROM books WHERE user_id = ? AND summary = ? AND folder_date = ? "
            "AND folder_user = ? AND folder_event = ? AND status != 'ghost' "
            "AND status != 'suppressed' AND last_accessed >= ? "
            "ORDER BY id DESC LIMIT 1",
            (
                self.user_id,
                str(summary),
                str(folder_date),
                str(folder_user),
                str(folder_event),
                cutoff,
            ),
        ).fetchone()
        return self._row(row)

    def reinforce_book(
        self,
        book_id: int,
        now: datetime,
        bonus: float = 3.0,
        decay_rate: float | None = None,
    ) -> dict[str, Any] | None:
        book = self.get_book(book_id)
        if book is None:
            return None
        new_mv = min(MV_CAP, float(book["mv"]) + float(bonus))
        new_decay = float(book.get("decay_rate", 1.0))
        if decay_rate is not None:
            new_decay = min(new_decay, float(decay_rate))
        with self.conn:
            self.conn.execute(
                "UPDATE books SET mv = ?, decay_rate = ?, last_accessed = ? "
                "WHERE id = ? AND user_id = ?",
                (new_mv, new_decay, dt_to_str(now), int(book_id), self.user_id),
            )
        return self.get_book(book_id)

    # ---------- Semantic Fact Ledger & Belief Superseding ----------

    def upsert_fact(
        self,
        subject: str,
        fact_key: str,
        fact_value: str,
        *,
        category: str = "fact",
        confidence: float = 0.85,
        source_book_id: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """写入或更新一条稳定语义事实；同 key 新值自动将旧记录标为 superseded。"""
        subj = str(subject or "").strip() or "owner"
        key = str(fact_key or "").strip()
        val = str(fact_value or "").strip()
        if not key or not val:
            raise ValueError("fact_key and fact_value must be non-empty")
        cat = str(category or "").strip() or "fact"
        conf = clamp(float(confidence), 0.0, 1.0)
        stamp = dt_to_str(now or self.now())

        existing = self.conn.execute(
            "SELECT * FROM facts WHERE user_id = ? AND subject = ? AND fact_key = ? "
            "AND status = 'active' ORDER BY id DESC LIMIT 1",
            (self.user_id, subj, key),
        ).fetchone()
        if existing is not None and str(existing["fact_value"]) == val:
            new_conf = max(float(existing["confidence"]), conf)
            with self.conn:
                self.conn.execute(
                    "UPDATE facts SET confidence = ?, category = ?, updated_at = ? WHERE id = ?",
                    (new_conf, cat, stamp, int(existing["id"])),
                )
            row = dict(self.conn.execute("SELECT * FROM facts WHERE id = ?", (int(existing["id"]),)).fetchone())
            row["replaced_id"] = None
            row["previous_value"] = None
            return row

        replaced_id = int(existing["id"]) if existing is not None else None
        previous_value = str(existing["fact_value"]) if existing is not None else None
        with self.conn:
            if replaced_id is not None:
                self.conn.execute(
                    "UPDATE facts SET status = 'superseded', updated_at = ? "
                    "WHERE user_id = ? AND subject = ? AND fact_key = ? AND status = 'active'",
                    (stamp, self.user_id, subj, key),
                )
            cur = self.conn.execute(
                "INSERT INTO facts(user_id, subject, fact_key, fact_value, category, confidence, "
                "status, superseded_by, source_book_id, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?, 'active', NULL, ?, ?, ?)",
                (self.user_id, subj, key, val, cat, conf, source_book_id, stamp, stamp),
            )
            new_id = int(cur.lastrowid)
            if replaced_id is not None:
                self.conn.execute(
                    "UPDATE facts SET superseded_by = ? "
                    "WHERE user_id = ? AND subject = ? AND fact_key = ? "
                    "AND status = 'superseded' AND superseded_by IS NULL",
                    (new_id, self.user_id, subj, key),
                )
        row = dict(self.conn.execute("SELECT * FROM facts WHERE id = ?", (new_id,)).fetchone())
        row["replaced_id"] = replaced_id
        row["previous_value"] = previous_value
        return row

    def retract_fact(self, subject: str, fact_key: str, *, now: datetime | None = None) -> int:
        """撤回一条当前生效的稳定事实，返回受影响行数。"""
        subj = str(subject or "").strip() or "owner"
        key = str(fact_key or "").strip()
        if not key:
            return 0
        stamp = dt_to_str(now or self.now())
        with self.conn:
            cur = self.conn.execute(
                "UPDATE facts SET status = 'retracted', updated_at = ? "
                "WHERE user_id = ? AND subject = ? AND fact_key = ? AND status = 'active'",
                (stamp, self.user_id, subj, key),
            )
        return int(cur.rowcount or 0)

    def _is_hidden_fact(self, row: dict[str, Any]) -> bool:
        hide_users = set(getattr(self, "hide_owner_users", None) or ())
        hide_names = set(getattr(self, "hide_owner_names", None) or ())
        hidden = {str(n).strip().casefold() for n in (hide_users | hide_names) if str(n).strip()}
        if not hidden:
            return False
        subj_cf = str(row.get("subject") or "").strip().casefold()
        blob_cf = (
            subj_cf + " " + str(row.get("fact_key") or "").casefold() + " " + str(row.get("fact_value") or "").casefold()
        )
        return subj_cf in hidden or any(name in blob_cf for name in hidden)

    def get_active_facts(
        self,
        subject: str | None = None,
        *,
        category: str | None = None,
        query: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """返回当前仍生效的稳定事实，遵守访客隔离并按查询词相关性排序。"""
        sql = "SELECT * FROM facts WHERE user_id = ? AND status = 'active'"
        params: list[Any] = [self.user_id]
        if subject is not None:
            sql += " AND subject = ?"
            params.append(str(subject).strip())
        if category is not None:
            sql += " AND category = ?"
            params.append(str(category).strip())
        sql += " ORDER BY updated_at DESC, id DESC"
        rows = [
            dict(r) for r in self.conn.execute(sql, params).fetchall()
            if not self._is_hidden_fact(dict(r))
        ]

        q_tokens = [t for t in content_tokens(strip_question_scaffold(query)) if t]
        if q_tokens:
            def _rank_key(row: dict[str, Any]) -> tuple[int, str, int]:
                text_blob = f"{row['subject']} {row['fact_key']} {row['fact_value']}"
                hits = sum(1 for tok in q_tokens if tok in text_blob)
                return (hits, str(row.get("updated_at") or ""), int(row["id"]))

            rows.sort(key=_rank_key, reverse=True)
        return rows[: max(1, int(limit))]

    def get_fact_history(self, subject: str, fact_key: str) -> list[dict[str, Any]]:
        """按时间演化顺序返回同一事实键的所有历史版本（active/superseded/retracted，含访客隔离）。"""
        subj = str(subject or "").strip() or "owner"
        key = str(fact_key or "").strip()
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE user_id = ? AND subject = ? AND fact_key = ? ORDER BY id ASC",
            (self.user_id, subj, key),
        ).fetchall()
        return [dict(r) for r in rows if not self._is_hidden_fact(dict(r))]

    def prompt_facts_block(self, query: str = "", *, limit: int = 6) -> str:
        """拼装可直接注入系统提示词的稳定事实区块。"""
        facts = self.get_active_facts(query=query, limit=limit)
        if not facts:
            return ""
        labels = {
            "preference": "偏好",
            "promise": "约定",
            "identity": "身份",
            "relation": "关系",
        }
        lines = ["【记得的稳定事实（以最新为准）】"]
        for item in facts:
            cat = labels.get(str(item.get("category") or ""), "事实")
            lines.append(f"- [{cat}] {item['subject']}：{item['fact_value']}")
        return "\n".join(lines)

    def supersede_book(self, old_book_id: int, new_book_id: int, now: datetime | None = None) -> bool:
        """显式标记一条旧情节书已被新记录覆写，退出常规检索与翻旧账。"""
        stamp = dt_to_str(now or self.now())
        with self.conn:
            cur = self.conn.execute(
                "UPDATE books SET status = 'superseded', superseded_by = ?, last_accessed = ? "
                "WHERE id = ? AND user_id = ?",
                (int(new_book_id), stamp, int(old_book_id), self.user_id),
            )
        return bool(cur.rowcount and cur.rowcount > 0)

    # ---------- meta ----------

    def load_meta(self) -> dict[str, Any]:
        rows = self.conn.execute(
            "SELECT key, value FROM meta WHERE user_id = ?", (self.user_id,)
        ).fetchall()
        return {str(row["key"]): json.loads(row["value"]) for row in rows}

    def save_meta(self, values: dict[str, Any]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT INTO meta(user_id, key, value) VALUES(?, ?, ?) "
                "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value",
                [
                    (self.user_id, str(key), json.dumps(value, ensure_ascii=False))
                    for key, value in values.items()
                ],
            )

# LibraryMemory 的所有触库入口统一走同一把可重入锁；RLock 允许 retrieve
# 内部继续调用 purge_ghosts / _degrade_row 等已加锁方法。
def _with_db_lock(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapped(self: "LibraryMemory", *args: Any, **kwargs: Any) -> Any:
        with self._db_lock:
            return method(self, *args, **kwargs)

    return wrapped


for _db_method_name in (
    "close", "add_book", "get_book", "latest_book", "list_books", "status_counts",
    "count_unresolved", "list_unresolved", "auto_resolve_stale_obsessions",
    "mark_unresolved", "mark_obsession_mentioned", "clear_obsession",
    "persona_rows", "recent_hurt_average", "set_mv", "_degrade_row",
    "degrade_all", "purge_ghosts", "apply_night_hygiene", "retrieve",
    "sample_dream_books", "suppressed_books", "add_dream", "next_undiscussed_dream",
    "mark_dream_discussed", "purge_expired_dreams", "count_dreams", "add_diary",
    "has_diary_on", "next_undiscussed_diary", "mark_diary_discussed", "count_diaries",
    "add_snapshot", "get_snapshots", "count_snapshots", "add_trace",
    "get_traces", "count_traces", "find_similar_book", "reinforce_book",
    "upsert_fact", "retract_fact", "get_active_facts", "get_fact_history",
    "prompt_facts_block", "supersede_book",
    "load_meta", "save_meta",
):
    setattr(LibraryMemory, _db_method_name, _with_db_lock(getattr(LibraryMemory, _db_method_name)))
