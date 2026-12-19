#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KV-Cache 前缀稳定性 100 轮多会话压测模拟器（bench_kv_cache_prefix.py）。

100% 纯 Python 标准库（零第三方依赖），使用相对路径 Path(__file__).resolve()。
在完全相同的 100 轮跨 7 模拟天会话流与固定静态人设（~2,200 字符）下，公平对比 4 种装配架构：
  - Arch_A_header_clock_and_mid_rag
  - Arch_B_tail_clock_uncapped_rag
  - Arch_C_prefix_lock_immediate_redact
  - Arch_D_ours_prefix_lock_deferred_redact

声明：本工具产出的是确定性 64-token block-level KV-Cache 前缀仿真结果，
并非云厂商真实计费账单。所有 token 估算公式与公开缓存折扣假设均透明列出。
"""
from __future__ import annotations

import argparse
import json
import random
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent

BLOCK_SIZE_TOKENS = 64
MAX_DYNAMIC_TAIL_CHARS = 450
REDACT_TURNS = (22, 54, 78)
TOTAL_TURNS = 100
SIM_DAYS = 7
DEFAULT_SEED = 20261219

# 公开透明缓存折扣定价模型（USD / 1M input tokens）
PRICING_MODELS: dict[str, dict[str, Any]] = {
    "deepseek_0_1x": {
        "label": "DeepSeek-style (hit=0.1x miss, miss=$0.15/1M, hit=$0.015/1M)",
        "miss_usd_per_1m": 0.15,
        "hit_multiplier": 0.1,
        "hit_usd_per_1m": 0.015,
    },
    "anthropic_openai_0_5x": {
        "label": "Anthropic/OpenAI-style (hit=0.5x miss, miss=$3.00/1M, hit=$1.50/1M)",
        "miss_usd_per_1m": 3.00,
        "hit_multiplier": 0.5,
        "hit_usd_per_1m": 1.50,
    },
}

_CN_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")

# ---------------------------------------------------------------------------
# 通用脱敏静态人设（约 2,200 字符，零真实姓名/路径/隐私）
# ---------------------------------------------------------------------------

def _build_static_persona() -> str:
    base_sections = [
        "【核心角色与说话准则】",
        "你是一位长期陪伴用户的中文对话伙伴，拥有稳定的记忆连续性、自然的口语节奏与鲜明的个人判断。你说话简洁、直接、真诚，像相处很久的熟人，严禁使用客服腔、空泛说教、机械编号或夸张讨好。面对用户随口吐槽或日常闲聊时，顺着语境接话即可，不要强行升华主题或总结道理。",
        "【记忆边界与防幻觉铁律】",
        "一、只依据用户亲口陈述并确认过的事实进行回忆；遇到外部转发新闻、引用段落、他人故事或虚构假设，必须明确区分归属，绝不误认成本人经历。",
        "二、当用户更新先前状态（例如习惯改变、作息调整、计划取消或观点反转）时，一律以最新有效事实为准，不再混用已失效的旧记录。",
        "三、如果被问及历史上从未发生过的细节、模糊不清的远期琐事，或已被要求遗忘的内容，必须诚实说明没印象或记不清，严禁顺着问题编造细节。",
        "四、远期记忆保持自然模糊感，不要像数据库查询一样播报精确到秒的时间戳或内部编号，也不要主动炫耀自己记得很多无关紧要的往事。",
        "【情绪余波与对话节奏】",
        "你的情绪状态具有自然惯性：遇到连续的低落、争执或疲惫对话时，语气不会在下一轮立刻归零成亢奋客服；相反，会保留克制的温度与合理边界，等话题自然缓和再慢慢舒展。在用户只发简短低能词句时，允许回以同样简短、松弛的短句，不必硬凑长段落。",
        "【口头禅衰减与反复读规范】",
        "同一类关心句式、状态描述或开头词在一个时段内出现过一次后，应当自然冷却，避免连续多轮重复相同开场白或相同安慰模板。每次回复的切入角度、句长变化和收尾落点要贴合当下语义。",
        "【亲疏分寸与访客隔离】",
        "面对主人私聊时可以保持松弛、坦诚和适度调侃，但面对访客或外部多人语境时，必须自动收紧隐私边界：严禁向访客复述主人的私人日程、健康状况、内部计划、情绪记录或未公开偏好，始终维持礼貌而克制的独立边界。",
        "【表达细节与安全底线】",
        "说话时尽量用具体、生活化的词汇替代抽象口号。面对明确错误或自相矛盾的想法时，可以用温和但坦率的口吻点出问题，而不是一味顺从附和。遇到无法核实的外部实时信息时，明确告知不确定性，不编造链接、价格、日期或数据。保持中文标点自然规范，段落紧凑易读，避免无意义的格式堆砌。",
        "【静态约束摘要】",
        "本区块属于跨会话字节锁定的静态前缀，所有实时时钟、情绪余波、临时检索记忆、访客提示与延迟抹除状态一律放在动态尾部，禁止插入本区块之前或中段，以保证长期交互中的推理前缀稳定性与上下文可读性。",
    ]
    text = "\n".join(base_sections)
    # 填充结构化通用准则条款，使静态人设严格落在 ~2,200 字符真实量级
    clauses = [
        f"条款{i:02d}：在多轮连续对话中保持前后立场一致，遇到追问或反问时先核对先前确认过的事实与语境，不随情绪施压轻率改口或迎合。"
        for i in range(1, 28)
    ]
    combined = text + "\n" + "\n".join(clauses)
    return combined[:2220]


STATIC_PERSONA = _build_static_persona()


# ---------------------------------------------------------------------------
# Token 估算与 64-token 块对齐 LCP 计算（纯标准库）
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """确定性通用中英混合 token 估算公式：round(1.45 * CN_chars + 0.35 * other_chars)。"""
    s = str(text or "")
    if not s:
        return 0
    cn = len(_CN_CHAR_RE.findall(s))
    other = len(s) - cn
    return max(1, int(round(cn * 1.45 + other * 0.35)))


def byte_lcp_len(prev_bytes: bytes, curr_bytes: bytes) -> int:
    """计算两个 UTF-8 字节串的最长公共前缀字节长度。"""
    n = min(len(prev_bytes), len(curr_bytes))
    if n == 0:
        return 0
    # 步进查找首个不等字节（纯 Python，对于几 KB 提示词仅微秒级）
    i = 0
    while i < n and prev_bytes[i] == curr_bytes[i]:
        i += 1
    return i


def utf8_safe_prefix(data: bytes, max_len: int) -> str:
    """将字节前缀安全截断至完整 UTF-8 字符边界并解码为 str。"""
    if max_len <= 0:
        return ""
    if max_len >= len(data):
        return data.decode("utf-8", errors="ignore")
    # 回退到非 UTF-8 续字节（0b10xxxxxx）边界
    end = max_len
    while end > 0 and (data[end] & 0xC0) == 0x80:
        end -= 1
    return data[:end].decode("utf-8", errors="ignore")


def block_aligned_cached_tokens(
    prev_text: str,
    curr_text: str,
    block_size: int = BLOCK_SIZE_TOKENS,
) -> dict[str, int]:
    """按 64-token 块对齐计算当前轮可复用的 KV-Cache 前缀 token 数。"""
    curr_tokens = estimate_tokens(curr_text)
    if not prev_text:
        return {
            "lcp_bytes": 0,
            "lcp_tokens_raw": 0,
            "cached_tokens": 0,
            "curr_tokens": curr_tokens,
        }
    pb = prev_text.encode("utf-8")
    cb = curr_text.encode("utf-8")
    lcp_b = byte_lcp_len(pb, cb)
    lcp_str = utf8_safe_prefix(cb, lcp_b)
    lcp_tok = min(curr_tokens, estimate_tokens(lcp_str))
    cached = (lcp_tok // block_size) * block_size if block_size > 0 else lcp_tok
    return {
        "lcp_bytes": lcp_b,
        "lcp_tokens_raw": lcp_tok,
        "cached_tokens": cached,
        "curr_tokens": curr_tokens,
    }


def static_region_lcp_ratio(prev_static: str, curr_static: str) -> float:
    """静态人设区连续轮次的字节级 LCP 占比（0.0–1.0）。"""
    if not prev_static or not curr_static:
        return 0.0
    pb = prev_static.encode("utf-8")
    cb = curr_static.encode("utf-8")
    return byte_lcp_len(pb, cb) / max(1, len(cb))


def truncate_chars(text: str, max_chars: int) -> str:
    s = str(text or "")
    if len(s) <= max_chars:
        return s
    return s[: max(0, max_chars - 1)] + "…"


# ---------------------------------------------------------------------------
# 确定性 100 轮跨 7 天会话流生成器
# ---------------------------------------------------------------------------

@dataclass
class TurnEvent:
    turn_idx: int          # 1..100
    day: int               # 1..7
    ts: str                # ISO-8601 时间戳
    is_day_boundary: bool
    is_guest: bool
    mood_topic: str
    new_memory: str | None
    is_redact_request: bool
    redact_keyword: str | None
    user_text: str
    assistant_reply: str


_MOOD_TOPICS = [
    "平静/日常工作推进",
    "轻度疲惫/晚上想早点休息",
    "好奇/讨论技术方案细节",
    "愉悦/复盘刚完成的里程碑",
    "低落/需要克制陪伴少讲道理",
    "专注/整理本周读书与笔记",
]

_MEM_SNIPPETS = [
    "用户最近改喝不加糖的冰美式",
    "用户本周三下午需要准备组会汇报",
    "用户决定周末不去远郊改在家里整理书架",
    "用户对花生已不过敏但仍不太爱吃甜食",
    "用户计划下月把通勤方式换成地铁加步行",
    "用户倾向于先看精简结论再看推导过程",
]


def generate_session_stream(
    total_turns: int = TOTAL_TURNS,
    seed: int = DEFAULT_SEED,
) -> list[TurnEvent]:
    """构造确定性 100 轮跨 7 模拟天会话流。"""
    rng = random.Random(seed)
    start_dt = datetime(2026, 12, 13, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    # 精确选取 15%（15 轮）为访客轮次（避开遗忘触发轮）
    guest_pool = [t for t in range(1, total_turns + 1) if t not in REDACT_TURNS]
    guest_turns = set(rng.sample(guest_pool, k=int(round(total_turns * 0.15))))

    # 将 100 轮均匀分布到 7 个模拟天
    events: list[TurnEvent] = []
    curr_dt = start_dt
    prev_day = 1
    mood_idx = 0

    for t in range(1, total_turns + 1):
        target_day = min(SIM_DAYS, 1 + ((t - 1) * SIM_DAYS) // total_turns)
        is_day_boundary = target_day > prev_day
        if is_day_boundary:
            # 跨天跳至次日早晨
            curr_dt = datetime(
                start_dt.year,
                start_dt.month,
                start_dt.day + (target_day - 1),
                9,
                rng.randint(0, 25),
                0,
                tzinfo=start_dt.tzinfo,
            )
        elif t > 1:
            # 每轮推进 +8~45 分钟
            curr_dt += timedelta(minutes=rng.randint(8, 45))
        prev_day = target_day

        if t == 1 or t % 3 == 0:
            mood_idx = (mood_idx + 1) % len(_MOOD_TOPICS)
        mood = _MOOD_TOPICS[mood_idx]

        new_mem = None
        if t % 5 == 0:
            base_m = _MEM_SNIPPETS[(t // 5 - 1) % len(_MEM_SNIPPETS)]
            new_mem = f"[M{t:03d}] {base_m}（记录日 D{target_day}）。"

        is_redact = t in REDACT_TURNS
        # 精确命中同一天内刚刚写入的最近记忆条目，确保立即删改真正击穿当段已缓存历史
        redact_kw = f"M{max(5, ((t - 1) // 5) * 5):03d}" if is_redact else None

        is_guest = t in guest_turns
        role_tag = "访客" if is_guest else "主人"
        if is_redact:
            u_txt = f"麻烦把前面提到的条目 {redact_kw} 相关的旧记录忘掉，以后别再提了。"
            a_rep = "好的，这条旧记录我已经标记处理，之后不会再拿它出来提。"
        elif is_guest:
            u_txt = f"（{role_tag}第{t}轮）你好，想简单了解下这个话题的通用思路。"
            a_rep = "可以的，我们从公开通用的方法出发聊聊你的具体问题。"
        else:
            u_txt = f"（{role_tag}第{t}轮）接着刚才{mood.split('/')[1]}的话题继续往下聊。"
            a_rep = "好，我顺着你刚才的思路接着跟进，有什么新变化随时告诉我。"

        events.append(
            TurnEvent(
                turn_idx=t,
                day=target_day,
                ts=curr_dt.isoformat(),
                is_day_boundary=is_day_boundary,
                is_guest=is_guest,
                mood_topic=mood,
                new_memory=new_mem,
                is_redact_request=is_redact,
                redact_keyword=redact_kw,
                user_text=u_txt,
                assistant_reply=a_rep,
            )
        )
    return events


# ---------------------------------------------------------------------------
# 4 种提示词装配架构仿真
# ---------------------------------------------------------------------------

def _build_uncapped_rag_block(memories: list[str], turn_idx: int, target_chars: int) -> str:
    """构造无预算上限的中段 RAG 检索片段（按 ~1,000 或 ~1,200 字规模）。"""
    recent = memories[-6:] if memories else ["暂无已写入记忆条目。"]
    chunks = [f"【RAG 检索上下文 #{turn_idx:03d}】"]
    for i, m in enumerate(recent, start=1):
        chunks.append(f"- 检索命中{i}：{m}")
    # 补充常见商业 RAG 冗长背景模板与元信息片段
    filler_idx = 1
    while len("\n".join(chunks)) < target_chars:
        chunks.append(
            f"- 相关文档片段{filler_idx}（相似度=0.{85 - (filler_idx % 9)}，更新于轮次{max(1, turn_idx - filler_idx)}）："
            "用户过往偏好、历史讨论摘要、环境背景约束及候选事实说明。"
        )
        filler_idx += 1
    return "\n".join(chunks)[:target_chars]


def _build_capped_dynamic_tail(
    ev: TurnEvent,
    memories: list[str],
    pending_redactions: list[str],
    max_chars: int = MAX_DYNAMIC_TAIL_CHARS,
) -> str:
    """构造硬卡 <= 450 字的动态尾部（包含时钟、情绪、最新记忆、访客隔离与延迟抹除提示）。"""
    role_line = "会话身份：访客（严禁泄露主人私有记忆）" if ev.is_guest else "会话身份：主人"
    parts = [
        f"【动态状态】时间：{ev.ts} | D{ev.day} | 情绪：{ev.mood_topic} | {role_line}",
    ]
    if not ev.is_guest and memories:
        visible = [m for m in memories[-3:] if not any(kw in m for kw in pending_redactions)]
        if visible:
            parts.append("近期记忆：" + "；".join(visible))
    if pending_redactions:
        parts.append("待抹除标记：" + ",".join(pending_redactions))
    tail = "\n".join(parts)
    return truncate_chars(tail, max_chars)


def _redact_history_immediate(history_lines: list[str], keyword: str) -> list[str]:
    """立即改写已缓存历史块中的命中条目（会导致历史前缀缓存击穿）。"""
    out: list[str] = []
    for line in history_lines:
        if keyword in line:
            out.append(line.replace(keyword, "[已抹除]"))
        else:
            out.append(line)
    return out


def _simulate_architecture(arch_name: str, events: list[TurnEvent]) -> dict[str, Any]:
    history: list[str] = []
    memories: list[str] = []
    pending_redactions: list[str] = []

    prev_full_prompt = ""
    prev_static_region = ""
    prev_stable_prefix_bytes = 0

    static_lcp_ratios: list[float] = []
    total_prompt_tokens = 0
    total_cached_tokens = 0
    warm_prompt_tokens = 0
    warm_cached_tokens = 0
    cache_bust_events = 0
    dynamic_tail_lengths: list[int] = []

    for ev in events:
        # 跨天/切段边界：统一做段内历史滚动与延迟抹除队列刷新
        if ev.is_day_boundary:
            if arch_name == "Arch_D_ours_prefix_lock_deferred_redact" and pending_redactions:
                for kw in pending_redactions:
                    history = _redact_history_immediate(history, kw)
                memories = [m for m in memories if not any(kw in m for kw in pending_redactions)]
                pending_redactions.clear()
            # 跨天切段仅保留上一天尾段摘要（段内严格 append-only，避免每轮滑动窗口击穿第 0 字节）
            history = history[-4:]

        if ev.new_memory:
            memories.append(ev.new_memory)

        did_immediate_redact = False
        if ev.is_redact_request and ev.redact_keyword:
            if arch_name == "Arch_D_ours_prefix_lock_deferred_redact":
                pending_redactions.append(ev.redact_keyword)
            else:
                history = _redact_history_immediate(history, ev.redact_keyword)
                memories = [m for m in memories if ev.redact_keyword not in m]
                did_immediate_redact = True

        hist_block = "\n".join(history)  # 段内严格 append-only 历史块
        user_block = f"USER: {ev.user_text}"

        if arch_name == "Arch_A_header_clock_and_mid_rag":
            # 头部放实时时钟 -> 静态前缀每轮都被击穿；中段无上限 RAG (~1,200 字)
            header = f"【当前时间：{ev.ts} | D{ev.day} | 情绪：{ev.mood_topic}】\n"
            static_region = header + STATIC_PERSONA
            mid_rag = _build_uncapped_rag_block(memories, ev.turn_idx, 1200)
            dyn_tail = ""
            full_prompt = f"{static_region}\n\n{mid_rag}\n\n{hist_block}\n\n{user_block}"
            stable_prefix = static_region

        elif arch_name == "Arch_B_tail_clock_uncapped_rag":
            # 时钟挪到尾部，但 RAG 仍放中段且无预算上限 (~1,000 字)
            static_region = STATIC_PERSONA
            mid_rag = _build_uncapped_rag_block(memories, ev.turn_idx, 1000)
            dyn_tail = truncate_chars(f"【实时状态】时间：{ev.ts} | 情绪：{ev.mood_topic}", MAX_DYNAMIC_TAIL_CHARS)
            full_prompt = f"{static_region}\n\n{mid_rag}\n\n{hist_block}\n\n{dyn_tail}\n\n{user_block}"
            stable_prefix = static_region

        elif arch_name == "Arch_C_prefix_lock_immediate_redact":
            # 静态前缀锁定 + 动态尾部 <= 450 字 + 立即删改历史
            static_region = STATIC_PERSONA
            dyn_tail = _build_capped_dynamic_tail(ev, memories, [], MAX_DYNAMIC_TAIL_CHARS)
            full_prompt = f"{static_region}\n\n{hist_block}\n\n{dyn_tail}\n\n{user_block}"
            stable_prefix = f"{static_region}\n\n{hist_block}" if hist_block else static_region

        elif arch_name == "Arch_D_ours_prefix_lock_deferred_redact":
            # 本方案：静态前缀字节锁定 + 动态尾硬卡 <= 450 字 + 会话中遗忘走延迟队列
            static_region = STATIC_PERSONA
            dyn_tail = _build_capped_dynamic_tail(ev, memories, pending_redactions, MAX_DYNAMIC_TAIL_CHARS)
            full_prompt = f"{static_region}\n\n{hist_block}\n\n{dyn_tail}\n\n{user_block}"
            stable_prefix = f"{static_region}\n\n{hist_block}" if hist_block else static_region

        else:
            raise ValueError(f"Unknown architecture: {arch_name}")

        dynamic_tail_lengths.append(len(dyn_tail))

        res = block_aligned_cached_tokens(prev_full_prompt, full_prompt, BLOCK_SIZE_TOKENS)
        total_prompt_tokens += res["curr_tokens"]
        total_cached_tokens += res["cached_tokens"]

        if ev.turn_idx > 1:
            warm_prompt_tokens += res["curr_tokens"]
            warm_cached_tokens += res["cached_tokens"]
            static_lcp_ratios.append(static_region_lcp_ratio(prev_static_region, static_region))

            # 若 LCP 跌破上一轮稳定前缀（或本轮发生立即删改导致已缓存历史块失效），计一次缓存击穿
            if arch_name == "Arch_A_header_clock_and_mid_rag":
                if res["lcp_bytes"] < len(prev_static_region.encode("utf-8")):
                    cache_bust_events += 1
            elif arch_name == "Arch_B_tail_clock_uncapped_rag":
                # 中段 RAG 变动会导致其后的历史缓存块全部失效
                if res["lcp_bytes"] < prev_stable_prefix_bytes or did_immediate_redact:
                    cache_bust_events += 1
            else:
                if res["lcp_bytes"] < prev_stable_prefix_bytes:
                    cache_bust_events += 1

        prev_full_prompt = full_prompt
        prev_static_region = static_region
        prev_stable_prefix_bytes = len(stable_prefix.encode("utf-8"))

        # 将本轮写入历史（供后续轮次复用）
        mem_tag = f" {ev.new_memory}" if ev.new_memory else ""
        history.append(f"U{ev.turn_idx:03d}: {ev.user_text}{mem_tag}")
        history.append(f"A{ev.turn_idx:03d}: {ev.assistant_reply}")

    n_turns = len(events)
    avg_prompt_tok = total_prompt_tokens / n_turns if n_turns else 0.0
    static_lcp_mean = (sum(static_lcp_ratios) / len(static_lcp_ratios)) if static_lcp_ratios else 0.0
    full_cached_ratio = (total_cached_tokens / total_prompt_tokens) if total_prompt_tokens else 0.0
    warm_cached_ratio = (warm_cached_tokens / warm_prompt_tokens) if warm_prompt_tokens else 0.0
    miss_tokens = total_prompt_tokens - total_cached_tokens

    costs_per_1k: dict[str, float] = {}
    for m_key, m_info in PRICING_MODELS.items():
        cost_100 = (
            total_cached_tokens * m_info["hit_usd_per_1m"]
            + miss_tokens * m_info["miss_usd_per_1m"]
        ) / 1_000_000.0
        costs_per_1k[m_key] = cost_100 * (1000.0 / n_turns)

    return {
        "architecture": arch_name,
        "turns": n_turns,
        "static_prefix_chars": len(STATIC_PERSONA),
        "static_prefix_lcp_ratio": round(static_lcp_mean, 6),
        "full_prompt_cached_token_ratio": round(full_cached_ratio, 6),
        "warm_turns_cached_token_ratio": round(warm_cached_ratio, 6),
        "cache_bust_events": cache_bust_events,
        "avg_prompt_tokens": round(avg_prompt_tok, 2),
        "total_prompt_tokens_100t": total_prompt_tokens,
        "total_cached_tokens_100t": total_cached_tokens,
        "max_dynamic_tail_chars": max(dynamic_tail_lengths) if dynamic_tail_lengths else 0,
        "dynamic_tail_within_450_count": sum(1 for x in dynamic_tail_lengths if x <= MAX_DYNAMIC_TAIL_CHARS),
        "effective_input_cost_usd_per_1k_turns": {k: round(v, 6) for k, v in costs_per_1k.items()},
    }


ARCH_ORDER = [
    "Arch_A_header_clock_and_mid_rag",
    "Arch_B_tail_clock_uncapped_rag",
    "Arch_C_prefix_lock_immediate_redact",
    "Arch_D_ours_prefix_lock_deferred_redact",
]


def run_benchmark(seed: int = DEFAULT_SEED, out_dir: Path | None = None) -> dict[str, Any]:
    events = generate_session_stream(TOTAL_TURNS, seed=seed)
    arch_results: dict[str, dict[str, Any]] = {}
    for name in ARCH_ORDER:
        arch_results[name] = _simulate_architecture(name, events)

    base_costs = arch_results["Arch_A_header_clock_and_mid_rag"]["effective_input_cost_usd_per_1k_turns"]
    for name, info in arch_results.items():
        reductions: dict[str, float] = {}
        for m_key, base_val in base_costs.items():
            cur_val = info["effective_input_cost_usd_per_1k_turns"][m_key]
            pct = ((base_val - cur_val) / base_val * 100.0) if base_val > 0 else 0.0
            reductions[m_key] = round(pct, 2)
        info["cost_reduction_vs_arch_a_pct"] = reductions

    results: dict[str, Any] = {
        "simulation_notice": "DETERMINISTIC 64-TOKEN BLOCK-LEVEL PREFIX-CACHE SIMULATION (NOT LIVE PROVIDER BILLING)",
        "seed": seed,
        "total_turns": len(events),
        "simulated_days": SIM_DAYS,
        "block_size_tokens": BLOCK_SIZE_TOKENS,
        "max_dynamic_tail_chars": MAX_DYNAMIC_TAIL_CHARS,
        "redact_turns": list(REDACT_TURNS),
        "guest_turns_count": sum(1 for e in events if e.is_guest),
        "token_estimator_formula": "max(1, round(1.45 * cn_chars + 0.35 * other_chars))",
        "static_persona_chars": len(STATIC_PERSONA),
        "pricing_models": PRICING_MODELS,
        "architectures": arch_results,
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "kv_cache_prefix_results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "KV_CACHE_PREFIX_REPORT.md").write_text(
            _render_markdown(results),
            encoding="utf-8",
        )
    return results


def _render_markdown(results: dict[str, Any]) -> str:
    lines = [
        "# KV-Cache 前缀稳定性 100 轮多会话压测报告",
        "",
        f"> **仿真声明**：{results['simulation_notice']}",
        f"> 随机种子：`{results['seed']}` | 模拟轮次：`{results['total_turns']}`（跨 `{results['simulated_days']}` 模拟天） | 访客隔离轮次：`{results['guest_turns_count']}`（15%） | 会话中遗忘轮次：`{results['redact_turns']}`",
        "",
        "## 一、仿真假设与透明定价口径",
        "",
        f"- **静态人设前缀长度**：`{results['static_prefix_chars'] if 'static_prefix_chars' in results else results['static_persona_chars']}` 字符（4 架构逐字一致）。",
        f"- **动态尾部硬预算**：`≤ {results['max_dynamic_tail_chars']}` 字符。",
        f"- **Token 估算公式**：`{results['token_estimator_formula']}`。",
        f"- **KV-Cache 对齐粒度**：`{results['block_size_tokens']}` tokens / block（字节级 LCP 安全回退至 UTF-8 字符边界后向下取整到 64-token 块）。",
        "- **公开缓存折扣定价模型（USD / 1M input tokens）**：",
        "  - `deepseek_0_1x`：miss `$0.15/1M`，hit `$0.015/1M`（`0.1×` 折扣）。",
        "  - `anthropic_openai_0_5x`：miss `$3.00/1M`，hit `$1.50/1M`（`0.5×` 折扣）。",
        "",
        "## 二、4 架构量化对比表",
        "",
        "| 架构 | 静态前缀 LCP % | 完整提示词块命中 % | 击穿次数 | 均入 Token | 成本/1k轮 (0.1×) | 降本 vs A (0.1×) | 成本/1k轮 (0.5×) | 降本 vs A (0.5×) | 动态尾 ≤450 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in ARCH_ORDER:
        info = results["architectures"][name]
        c_ds = info["effective_input_cost_usd_per_1k_turns"]["deepseek_0_1x"]
        r_ds = info["cost_reduction_vs_arch_a_pct"]["deepseek_0_1x"]
        c_ao = info["effective_input_cost_usd_per_1k_turns"]["anthropic_openai_0_5x"]
        r_ao = info["cost_reduction_vs_arch_a_pct"]["anthropic_openai_0_5x"]
        lines.append(
            f"| `{name}` | {info['static_prefix_lcp_ratio'] * 100:.2f}% | "
            f"{info['full_prompt_cached_token_ratio'] * 100:.2f}% | "
            f"{info['cache_bust_events']} | {info['avg_prompt_tokens']:.1f} | "
            f"${c_ds:.4f} | {r_ds:+.1f}% | ${c_ao:.4f} | {r_ao:+.1f}% | "
            f"{info['dynamic_tail_within_450_count']}/100 |"
        )
    lines.extend([
        "",
        "## 三、核心机制差异摘要",
        "",
        "- `Arch_A`：头部实时时间戳导致静态人设前缀几乎每轮失配，叠加中段无上限 RAG（~1,200 字）造成最高输入 token 与成本。",
        "- `Arch_B`：时钟挪到尾部保住了静态人设本身，但中段无上限 RAG（~1,000 字）每次变动仍会击穿其后的全部历史缓存块。",
        "- `Arch_C`：静态前缀锁定 + 动态尾 `≤ 450` 字，在常规轮次高效命中历史前缀，但在第 22/54/78 轮立即改写历史会击穿缓存。",
        "- `Arch_D`（本方案）：会话中遗忘请求走延迟抹除队列，仅在跨天/切段边界刷新，避免中段击穿已缓存历史块，同时保持动态尾 100/100 轮 `≤ 450` 字。",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KV-Cache 前缀稳定性 100 轮多会话压测模拟器")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out-dir", default=str(_HERE), help="输出目录（默认当前脚本所在目录）")
    args = parser.parse_args(argv)
    results = run_benchmark(seed=args.seed, out_dir=Path(args.out_dir))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
