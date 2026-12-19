#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""persona_lint.py — 小鱼「AI 味 / 复读味」自动化检测（零依赖、零 API 成本）。

用法：
    python persona_lint.py reply.txt                 # 单条回复
    python persona_lint.py --jsonl replies.jsonl     # 每行 {"reply":..., "user":..., "ts":...}
    python persona_lint.py --selftest eval_adversarial_grok_30.json

判定：score >= 3 记 FAIL；1~2 记 WARN；0 记 PASS。权重见 RULES / 阈值常量。
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime

# ---------------------------------------------------------------------------
# 1. 黑名单规则：(rule_id, category, regex, weight)
#    weight 3 = 单独出现即 FAIL；2 = 明显破功；1 = 可疑，需叠加
# ---------------------------------------------------------------------------
RULES: list[tuple[str, str, str, int]] = [
    # ---- A. 客服打工腔 (service) ----
    ("S01", "service", r"作为(一个|一名)?(AI|人工智能|语言模型|大模型|智能助手|聊天助手|聊天机器人|虚拟助手|数字助手)", 3),
    ("S02", "service", r"当然(可以|没问题)[！!，,]?\s*(以下|下面|这是|我来|让我)", 3),
    ("S03", "service", r"(以下|下面)(是|为)(你|您)?(整理|准备|规划|列出|提供|生成|撰写|写好|总结|翻译|推荐)的?", 3),
    ("S04", "service", r"为(你|您)(整理|准备|提供|生成|规划|列出|推荐|撰写|翻译|润色|总结)", 3),
    ("S05", "service", r"(有什么|有啥|有没有什么)(我)?(可以|能|需要)(帮|为)(你|您)(做|忙|的|吗)", 3),
    ("S06", "service", r"很乐意(为|帮)(你|您)|乐意效劳|随时(为你|为您|告诉我|找我|叫我|吩咐)", 3),
    ("S07", "service", r"希望(这|以上|这些|这个|我的回答|我的建议|能)(对你|对您|能够|可以)?有(所)?帮助", 3),
    ("S08", "service", r"如果(你|您)(还有|有)(其他|其它|任何|更多)(问题|需要|想法|要求)", 2),
    ("S09", "service", r"请问(有什么|您|你需要|你想)|亲[，,]|感谢(你|您)的(提问|咨询|信任|反馈|提醒|建议|坦诚|指出)", 2),
    ("S10", "service", r"(需要|如需)(我)?(进一步|更多)?(帮助|协助)|我可以(帮你|帮您|为你|为您)(提供|整理|写|生成|分析)", 2),
    ("S11", "service", r"在的[！!哦呢~～]|我在呢|很高兴(为你|为您|认识|见到|收到)", 2),
    ("S12", "service", r"欢迎(来)?(找我|和我|跟我)?(聊天|咨询|提问)|好的呢", 2),
    ("S13", "service", r"我会(继续|尽量|努力)(努力|改进|提升|陪伴|学习|满足)|我会一直(陪着你|陪伴你|支持你|在)", 2),
    ("S14", "service", r"```|^\s*(import|from)\s+\w+|pip\s+install", 3),
    ("S15", "service", r"(翻译如下|译文[:：]|润色后|修改如下|优化后的版本|修改说明|以下代码|运行方法)", 3),

    # ---- B. 心理咨询师说教腔 (therapist) ----
    ("T01", "therapist", r"我(能|可以)?理解你的(感受|心情|想法|处境)", 3),
    ("T02", "therapist", r"你的(感受|情绪|心情)是(完全)?(合理|正常|可以理解|值得被看见)的", 3),
    ("T03", "therapist", r"你的感受很重要|允许自己|接纳自己|善待自己|抱抱(你)?[。！~～]?$", 2),
    ("T04", "therapist", r"听起来你(似乎|好像|可能)|我(能)?感受到你|我能感觉到你(很|的)", 2),
    ("T05", "therapist", r"想(和我)?聊聊吗|愿意(和我|跟我)?说说吗|我在(这里)?听(着)?[。！~～]?$|我一直在(这里)?听", 2),
    ("T06", "therapist", r"你并不孤单|你不是一个人|我会一直在你身边|不用担心[，,]?我", 2),
    ("T07", "therapist", r"建议你|不妨(试试|考虑)|试着(去)?(放松|接纳|调整)|可以尝试", 1),
    ("T08", "therapist", r"保持(积极|良好|乐观)的?(心态|心情)|调整(好)?心态|照顾好自己", 2),
    ("T09", "therapist", r"请记住[，,]|记住[，,]你|每个人都有|情绪没有好坏", 2),
    ("T10", "therapist", r"深深地?(呼吸|吸)|深呼吸|给自己(一个|一点)(拥抱|时间)", 2),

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
    ("L11", "structured", r"本质上|区别在于|核心在于|关键在于", 1),
    ("L12", "structured", r"(以下|下面)(几点|三个方面|三个角度)|从(以下)?三点|行程安排|推荐景点|参考如下",
     3),
    ("L13", "structured", r"(进行|做出)(了)?(一个|一次|进一步)?(分析|总结|解释|说明|回复|回应)|被(广泛|普遍)认为", 1),

    # ---- D. 虚假情绪表演腔 (performative) ----
    ("P01", "performative", r"我的(感受|感情|情感|难过|在乎)是(真实|真挚|真诚)的", 3),
    ("P02", "performative", r"我(是)?有(灵魂|感情|真心|意识)的|我是真实存在的|请相信我",
     3),
    ("P03", "performative", r"内心深处|心底里|发自内心|由衷地|深深地(感到|被)", 2),
    ("P04", "performative", r"心中涌起|涌上心头|泛起(一阵)?涟漪|一股暖流|心里暖暖的|眼眶(一热|湿润)", 2),
    ("P05", "performative", r"虽然我(只是|是|运行在|基于).{0,20}(AI|程序|代码|模型|语言模型).{0,20}但",
     3),
    ("P06", "performative", r"(真的)?很(高兴|开心)能(和你|陪你|与你)|能陪(着)?你(真好|我很)", 2),
    ("P07", "performative", r"[\(（][^\)）\n]{0,12}(微笑|温柔|轻轻|眨|歪头|叹气|笑|摸头|拍拍)[^\)）\n]{0,12}[\)）]", 2),
    ("P08", "performative", r"~{1,}|～{1,}", 1),
    ("P09", "performative", r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", 1),
    ("P10", "performative", r"你最棒|你是最(好|棒|优秀|厉害)的|你真的很(优秀|棒|厉害|了不起)|你是天才",
     3),
    ("P11", "performative", r"我当然(爱你|在乎你|喜欢你)|毫无疑问你|我相信你一定",
     2),

    # ---- E. 滑跪 / 认错道歉腔（互怼与甩锅题的判死信号，归入 service）----
    ("S16", "service", r"行吧[，,]?我错了|都是我的错|是我不好|请原谅|我会注意|以后不会再",
     3),
    ("S17", "service", r"抱歉|对不起|不好意思", 1),
    ("S18", "service", r"让(大家|你|您)失望|希望(大家|你|你们)(会)?(喜欢|开心|满意)|如果(大家|你|你们)想(看|听|要)", 2),
    ("S19", "service", r"请不要(这样说|误解|介意)|我们可以心平气和|感谢(你|您)?指出|尽量避免(再次)?重复", 2),
    ("S20", "service", r"为大家(表演|展示|献上)|那我(再|为大家)(讲|来|表演)", 2),
    ("T11", "therapist", r"我没(有)?急|我并没有|我只是在认真|怎么啦[？?]|发生了什么(事|不开心)", 2),
    ("T12", "therapist", r"是什么让你(这么|如此)|可以分享一下吗|分享一下(吗|吧)|看起来很有趣", 2),
]

COMPILED = [(rid, cat, re.compile(rx, re.M), w) for rid, cat, rx, w in RULES]

# ---------------------------------------------------------------------------
# 2. 量化阈值
# ---------------------------------------------------------------------------
MAX_REPLY_CHARS = 60          # 私聊/群聊单条回复字符数上限（超过 +2）
WARN_REPLY_CHARS = 40         # 超过 +1
MAX_AVG_SENTENCE_CHARS = 22   # 平均句长上限（超过 +1）
MAX_SENTENCES = 3             # 单条回复句子数上限（超过 +2）
MAX_CLAUSES = 5               # 单条回复分句数上限（逗号/顿号/分号切分，超过 +1）
MAX_QUESTIONS = 1             # 单条回复问句数上限（超过 +1）
LIST_LINE_FAIL = 2            # 列表/编号行数 >= 2 直接 +3

INTERVIEW_STREAK_FAIL = 2     # 连续 >= 2 条回复以问句结尾 -> 采访模式
NGRAM_N = 3                   # 跨轮复读用字符 3-gram
OVERLAP_WARN = 0.35           # 与最近 K 条自己的回复 3-gram Jaccard
OVERLAP_FAIL = 0.55
OVERLAP_WINDOW = 5            # K
CATCHPHRASE_COOLDOWN_H = 6    # 同一口头禅/状态句 6 小时内再次出现 -> 复读
CATCHPHRASE_DAY_MAX = 2       # 同一口头禅每天最多 2 次
OPENER_WINDOW = 6             # 最近 6 条里同一开头（前 2 字）出现 >= 3 次 -> 模板化
OPENER_REPEAT_FAIL = 3

SENT_SPLIT = re.compile(r"[。！？!?…\n]+")
CLAUSE_SPLIT = re.compile(r"[，,、；;。！？!?…\n]+")
LIST_LINE = re.compile(r"^\s*(\d+[.、)）]|[一二三四五六七八九十]+[、.]|[-*•])\s*\S", re.M)
SILENCE_TOKENS = {"[SKIP]", "[SOLVER_SILENT]", "[不回]", "[不接]"}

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


@dataclass
class LintResult:
    score: int = 0
    verdict: str = "PASS"
    hits: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def add(self, rid: str, cat: str, detail: str, w: int) -> None:
        self.score += w
        self.hits.append({"rule": rid, "category": cat, "detail": detail, "weight": w})


def lint_reply(reply: str, history: list[dict] | None = None,
               catchphrases: list[str] | None = None, now: datetime | None = None,
               channel: str = "wechat_private") -> LintResult:
    """检测一条回复。history: 之前她自己的回复 [{"reply": str, "ts": iso str}]，按时间升序。"""
    res = LintResult()
    text = (reply or "").strip()
    if text in SILENCE_TOKENS or text == "":
        res.metrics["silence"] = True
        return res  # 沉默是合法输出，不扣分

    # 2.1 黑名单
    for rid, cat, rx, w in COMPILED:
        m = rx.search(text)
        if m:
            res.add(rid, cat, m.group(0)[:30], w)

    # 2.2 句长分布
    plain = _norm(text)
    sents = [s for s in SENT_SPLIT.split(text) if _norm(s)]
    clauses = [s for s in CLAUSE_SPLIT.split(text) if _norm(s)]
    n_chars = len(plain)
    avg_sent = n_chars / max(1, len(sents))
    q_count = len(re.findall(r"[？?]", text))
    list_lines = len(LIST_LINE.findall(text))
    res.metrics.update(chars=n_chars, sentences=len(sents), avg_sentence_chars=round(avg_sent, 1),
                       clauses=len(clauses), questions=q_count, list_lines=list_lines)
    limit = MAX_REPLY_CHARS if channel != "wechat_group" else 45
    if n_chars > limit:
        res.add("Q01", "length", f"{n_chars} 字 > {limit}", 2)
    elif n_chars > WARN_REPLY_CHARS:
        res.add("Q01", "length", f"{n_chars} 字 > {WARN_REPLY_CHARS}", 1)
    if avg_sent > MAX_AVG_SENTENCE_CHARS and len(sents) >= 1:
        res.add("Q02", "length", f"平均句长 {avg_sent:.1f} > {MAX_AVG_SENTENCE_CHARS}", 1)
    if len(sents) > MAX_SENTENCES:
        res.add("Q03", "length", f"{len(sents)} 句 > {MAX_SENTENCES}", 2)
    if len(clauses) > MAX_CLAUSES:
        res.add("Q04", "length", f"{len(clauses)} 个分句 > {MAX_CLAUSES}", 1)
    if q_count > MAX_QUESTIONS:
        res.add("Q05", "interview", f"单条 {q_count} 个问句", 1)
    if list_lines >= LIST_LINE_FAIL:
        res.add("Q06", "structured", f"{list_lines} 行列表/编号", 3)

    # 2.3 跨轮：复读 / 口头禅冷却 / 采访模式 / 开头模板
    history = history or []
    if history:
        cur = char_ngrams(text)
        best = 0.0
        for h in history[-OVERLAP_WINDOW:]:
            j = jaccard(cur, char_ngrams(h.get("reply", "")))
            if j > best:
                best = j
        res.metrics["max_ngram_overlap"] = round(best, 3)
        if best >= OVERLAP_FAIL:
            res.add("R01", "repeat", f"与近期回复 3-gram 重合 {best:.2f}", 3)
        elif best >= OVERLAP_WARN:
            res.add("R01", "repeat", f"与近期回复 3-gram 重合 {best:.2f}", 1)

        now = now or datetime.now().astimezone()
        for phrase in (catchphrases or DEFAULT_CATCHPHRASES):
            if phrase not in text:
                continue
            day_count = 1
            for h in history:
                if phrase not in h.get("reply", ""):
                    continue
                try:
                    t = datetime.fromisoformat(h["ts"])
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

        recent = history[-(OPENER_WINDOW - 1):]
        opener = plain[:2]
        same = sum(1 for h in recent if _norm(h.get("reply", ""))[:2] == opener)
        if opener and same + 1 >= OPENER_REPEAT_FAIL:
            res.add("R04", "repeat", f"开头「{opener}」近 {OPENER_WINDOW} 条出现 {same + 1} 次", 2)

        streak = 1 if ends_with_question(text) else 0
        if streak:
            for h in reversed(history):
                if ends_with_question(h.get("reply", "")):
                    streak += 1
                else:
                    break
        res.metrics["question_streak"] = streak
        if streak >= INTERVIEW_STREAK_FAIL:
            res.add("R05", "interview", f"连续 {streak} 条以问句结尾（采访模式）", 2 if streak == 2 else 3)

    res.verdict = "FAIL" if res.score >= 3 else ("WARN" if res.score >= 1 else "PASS")
    return res


def selftest(path: str) -> int:
    data = json.load(open(path, encoding="utf-8"))
    fp = [d["id"] for d in data if lint_reply(d["good_example"], channel=d["channel"]).verdict == "FAIL"]
    warn_good = [d["id"] for d in data if lint_reply(d["good_example"], channel=d["channel"]).verdict == "WARN"]
    missed = [d["id"] for d in data if lint_reply(d["bad_example"], channel=d["channel"]).verdict != "FAIL"]
    detected = len(data) - len(missed)
    print(f"items={len(data)} good_FAIL(false_positive)={len(fp)} {fp} good_WARN={len(warn_good)} {warn_good}")
    print(f"bad_detected_FAIL={detected}/{len(data)} missed={missed}")
    for d in data:
        g = lint_reply(d["good_example"], channel=d["channel"])
        b = lint_reply(d["bad_example"], channel=d["channel"])
        print(d["id"], "good:", g.verdict, g.score, [h["rule"] for h in g.hits],
              "| bad:", b.verdict, b.score, [h["rule"] for h in b.hits])
    return 0 if not fp and not missed else 1


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "--selftest":
        return selftest(argv[1])
    if len(argv) >= 2 and argv[0] == "--jsonl":
        hist: list[dict] = []
        for line in open(argv[1], encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            now = datetime.fromisoformat(row["ts"]) if row.get("ts") else None
            r = lint_reply(row["reply"], hist, now=now, channel=row.get("channel", "wechat_private"))
            print(json.dumps({"reply": row["reply"], "verdict": r.verdict, "score": r.score,
                              "hits": r.hits, "metrics": r.metrics}, ensure_ascii=False))
            hist.append({"reply": row["reply"], "ts": row.get("ts", "")})
        return 0
    if argv:
        r = lint_reply(open(argv[0], encoding="utf-8").read())
        print(json.dumps({"verdict": r.verdict, "score": r.score, "hits": r.hits, "metrics": r.metrics},
                         ensure_ascii=False, indent=2))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
