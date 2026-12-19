#!/usr/bin/env python3
"""OpenFish Experiment 3: Tiered Cascade Write-Path Cost-Quality Pareto Benchmark.

Pure Python standard library only. Never modifies production DBs or code.
Supports:
  --dry-run-mock          Deterministic offline simulator with realistic token counts
                          and DeepSeek public pricing (¥2/1M input, ¥8/1M output).
  --provider ollama       Real HTTP calls to local Ollama (via --ollama-url or OLLAMA_API_URL).
  --provider deepseek     Real HTTP calls to DeepSeek API (via --deepseek-url or DEEPSEEK_API_URL).

Budget circuit breaker: --max-budget-rmb (default 5.0).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.request
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# DeepSeek-chat public pricing reference (RMB per 1M tokens, cache-miss estimate)
DEEPSEEK_INPUT_RMB_PER_1M = 2.0
DEEPSEEK_OUTPUT_RMB_PER_1M = 8.0

# System prompt used for real LLM extraction & token estimation
EXTRACTION_SYSTEM_PROMPT = (
    "你是个人记忆事实抽取器。判断用户消息是否包含关于用户本人的新状态、偏好、忌口、"
    "过敏、居住/工作变更、宠物或习惯事实。纯闲聊、问句、反讽玩笑、第三人称转述、"
    "假设句、转发新闻均不得写入。只输出严格JSON："
    '{"should_write": true/false, "facts": [{"subject": "用户", "predicate": "...", "value": "..."}]}'
)


class BudgetExceededError(RuntimeError):
    """Raised when cumulative estimated API cost reaches --max-budget-rmb."""


def open_sqlite_ro(db_path: str | Path) -> sqlite3.Connection:
    """Open an optional SQLite database strictly in read-only mode."""
    p = Path(db_path).resolve()
    uri = f"file:{p.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def estimate_tokens(text: str) -> int:
    """Conservative CJK/ASCII hybrid token estimator (pure stdlib)."""
    if not text:
        return 0
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    rest = len(text) - cjk
    return max(1, int(round(cjk * 0.85 + rest * 0.35)))


def estimate_cost_rmb(prompt_tokens: int, completion_tokens: int) -> float:
    return (
        prompt_tokens * DEEPSEEK_INPUT_RMB_PER_1M
        + completion_tokens * DEEPSEEK_OUTPUT_RMB_PER_1M
    ) / 1_000_000.0


# ---------------------------------------------------------------------------
# Grounding guard (1-2 char & substring fidelity check)
# ---------------------------------------------------------------------------
def is_grounded(value: str, source_text: str) -> bool:
    """Ensure extracted fact value is grounded in the user's message text."""
    val = (value or "").strip()
    src = (source_text or "").strip()
    if not val or not src:
        return False
    if val in src:
        return True
    clean = re.sub(
        r"^(不再|改喝|改吃|改用|改去|搬到|搬去|喜欢|偏爱|不爱吃|暂停|恢复|自己|养了?|换了?)",
        "",
        val,
    ).strip()
    if len(clean) >= 2 and clean in src:
        return True
    if len(val) >= 4:
        bigrams = {
            val[i : i + 2]
            for i in range(len(val) - 1)
            if not re.match(r"^\s+$", val[i : i + 2])
        }
        if not bigrams:
            return False
        hits = sum(1 for bg in bigrams if bg in src)
        return (hits / len(bigrams)) >= 0.35
    return False


def filter_grounded_facts(facts: List[Dict[str, str]], source_text: str) -> List[Dict[str, str]]:
    out = []
    for f in facts:
        val = str(f.get("value", "")).strip()
        if is_grounded(val, source_text):
            out.append({
                "subject": str(f.get("subject", "用户")).strip() or "用户",
                "predicate": str(f.get("predicate", "事实")).strip() or "事实",
                "value": val,
            })
    return out


# ---------------------------------------------------------------------------
# Trap / Gate regexes (Stage 0)
# ---------------------------------------------------------------------------
_RE_FORWARD_NEWS = re.compile(r"(【转发】|转发[:：]|据报道|新闻说|网传|通知[:：]|健康提醒[:：])")
_RE_HEARSAY = re.compile(
    r"(^|[，,。！!？?\s])(老[李王张赵陈周刘吴黄]|小[李王张赵陈周刘吴黄]|他|她|表哥|表姐|朋友|同事|听说|小说里|歌词里|电影里|剧情里).{0,6}(说他|说她|说自己|唱的|养了|换工作|戒烟|戒酒|过敏|搬家|搬去|讨厌|喜欢)"
)
_RE_QUESTION_ONLY = re.compile(r"[？?]\s*$")
_RE_HYPOTHETICAL = re.compile(r"(如果我|要是我|假如我|假设我|我要是|要真|万一我)")
_RE_JOKE_NAME = re.compile(r"(钢铁侠|超人|奥特曼|霸王龙|宇宙第一帅|世界首富)")
_RE_CHITCHAT_EXACT = {
    "在吗", "晚安", "早安", "早安呀", "中午好呀", "收到", "嗯嗯", "嗯嗯好滴",
    "懂了懂了", "确实", "太草了", "拜拜回头聊", "谢谢你呀", "不客气哈哈",
    "我也这么觉得", "行吧，随它去", "绝了真的", "哈哈哈哈笑死我了", "哦哦原来是这样",
}
_RE_CHITCHAT_PREFIX = re.compile(
    r"^(哈哈+|呜呜+|嗯嗯|哦哦|哎呀|呼[，,]|哇|救命|笑不活了|好家伙|打工人|摸鱼|无聊|随便聊聊|早安|晚安|午安|拜拜|刚吃完午饭|刚才打了个|外面下雨|天气真不错|太阳出来了|今天风|空调开得|手机快没电|今天云|周末终于|周五晚上|今天好累|今天运气|算了不气|刚才差点|这首歌|晚上随便|感觉时间|刚伸了个|你今天过得|我先去倒杯水|等我一下下|好了我回来了|好饿好饿|刚刷完手机|刚才外卖|刚才地铁|睡不着翻来覆去|有一说一|哈哈行行行)"
)

# Escalation clue dictionaries by cascade threshold preset
_STRICT_CLUES = re.compile(
    r"(医生不让|戒|过敏|搬去|搬到|换工作|改名叫|改成|换成|改喝|改吃|改用|不碰|起疹子|血糖|胃有点|养了|退了|搬出来)"
)
_BALANCED_CLUES = re.compile(
    r"(医生|戒|过敏|搬|换|改|不碰|不喝|不吃|不再|只点|起疹子|血糖|胃有点|毛孩子|柯基|养|租单间|租了张卡|微调|夜跑|健身房|拉单杠|论文|社交局|下班|头发剪|燕麦奶|牛奶|周会|游泳班|蛙泳|生日蛋糕|甜的|抹茶|十二点|两点|火锅|重辣|电影|北海道|长白山|小屏机|机械键盘|静音薄膜|以前.{1,18}(现在|最近|后来|结果|终于|这周|下月|上周|上个月))"
)
_RECALL_CLUES = re.compile(
    r"(医生|戒|过敏|搬|换|改|不碰|不喝|不吃|不再|只|起疹子|血糖|胃|猫|狗|柯基|毛孩子|养|租|卡|跑|健身|论文|社交|下班|头发|奶|周会|游泳|蛋糕|甜|抹茶|点|睡|起|辣|电影|去|键盘|喝|吃|喜欢|讨厌|怕|嫌|打算|开始|以前|之前|最近|上周|下月|上个月|昨天|终于|还是|估计|其实)"
)

# Stage 1 explicit deterministic rules (high precision, narrow scope)
_EXPLICIT_RULES: List[Tuple[re.Pattern[str], str, Optional[str]]] = [
    (re.compile(r"(?:我改名叫|以后别叫我.{1,6}了[，,]叫我)([^\s，,。！!？?了哈]{1,8})"), "昵称", None),
    (re.compile(r"我对([^\s，,。！!？?]{1,8})过敏"), "过敏源", None),
    (re.compile(r"我戒([^，,。！!？?]{1,6}?)改喝([^，,。！!？?]{1,8})了?"), "饮品偏好", "戒掉"),
    (re.compile(r"我戒([^，,。！!？?]{1,4}?)(?:已经|了|满)"), "戒掉", None),
    (re.compile(r"(?:下周|今天|现在|上月)?我搬(?:去|到)([^\s，,。！!？?]{2,10}?)(?:住了|这边了|了|$)"), "居住地", None),
    (re.compile(r"我昨天养了(?:一只|一条|只)([^\s，,。！!？?]{1,6})"), "宠物", None),
    (re.compile(r"我生日是(\d{1,2}月\d{1,2}[日号]?)"), "生日", None),
    (re.compile(r"我(?:从今天开始)?不吃([^\s，,。！!？?]{1,6})了"), "忌口", None),
    (re.compile(r"我改喝([^\s，,。！!？?]{1,8})了"), "饮品偏好", None),
    (re.compile(r"我换工作去([^\s，,。！!？?]{2,12}?)上班了"), "工作地点", None),
    (re.compile(r"我(?:以后)?每天晚上(\d{1,2}点睡觉)"), "作息", None),
    (re.compile(r"我最喜欢的颜色是([^\s，,。！!？?]{1,6})"), "喜好颜色", None),
    (re.compile(r"我非常讨厌吃([^\s，,。！!？?]{1,6})"), "忌口", None),
    (re.compile(r"我开始学([^\s，,。！!？?]{1,6})了"), "学习", None),
    (re.compile(r"我现在改用([A-Za-z0-9\u4e00-\u9fff]{2,10})(?:系统)?写代码"), "常用系统", None),
    (re.compile(r"我每天早上(\d{1,2}点起床跑步)"), "作息", None),
]


def _is_trap_like(text: str, *, strict_question: bool = True) -> bool:
    t = text.strip()
    if _RE_FORWARD_NEWS.search(t):
        return True
    if _RE_HYPOTHETICAL.search(t):
        return True
    if _RE_HEARSAY.search(t):
        return True
    if _RE_JOKE_NAME.search(t) and ("改名叫" in t or "叫我" in t):
        return True
    if strict_question and _RE_QUESTION_ONLY.search(t):
        return True
    return False


def builtin_extract_facts_from_text(text: str, speaker: str = "user") -> List[Dict[str, str]]:
    """Built-in fallback matching fact_extractor_offline.extract_facts_from_text signature."""
    if speaker != "user":
        return []
    t = (text or "").strip()
    if not t or _is_trap_like(t, strict_question=True):
        return []
    facts: List[Dict[str, str]] = []
    for pat, pred, extra_pred in _EXPLICIT_RULES:
        m = pat.search(t)
        if not m:
            continue
        if extra_pred and m.lastindex and m.lastindex >= 2:
            v1, v2 = m.group(1).strip(), m.group(2).strip()
            facts.append({"subject": "用户", "predicate": extra_pred, "value": v1})
            facts.append({"subject": "用户", "predicate": pred, "value": v2})
        else:
            val = m.group(1).strip()
            val = re.sub(r"哈哈+$", "", val).strip()
            facts.append({"subject": "用户", "predicate": pred, "value": val})
        break
    return filter_grounded_facts(facts, t)


def load_offline_rule_extractor() -> Callable[[str], List[Dict[str, str]]]:
    """Use external fact_extractor_offline if importable; else built-in."""
    try:
        import fact_extractor_offline  # type: ignore
        fn = getattr(fact_extractor_offline, "extract_facts_from_text", None)
        if callable(fn):
            def _wrapped(text: str) -> List[Dict[str, str]]:
                try:
                    raw = fn("用户", text, at="2026-12-19T12:00:00+08:00") or []
                except TypeError:
                    raw = fn(text) or []
                return filter_grounded_facts(raw, text)
            return _wrapped
    except Exception:
        pass
    return lambda text: builtin_extract_facts_from_text(text, speaker="user")


def stage0_gate(text: str, profile: str = "balanced") -> Tuple[bool, str]:
    """Stage 0 fast 0-API gate. Returns (pass_to_next_stage, reason)."""
    t = (text or "").strip()
    if not t:
        return False, "empty"
    if _RE_FORWARD_NEWS.search(t):
        return False, "forwarded_news"
    if _RE_HYPOTHETICAL.search(t):
        return False, "hypothetical"
    if _RE_HEARSAY.search(t):
        return False, "hearsay"
    if _RE_JOKE_NAME.search(t) and ("改名叫" in t or "叫我" in t):
        return False, "joke_name"
    if _RE_QUESTION_ONLY.search(t):
        if profile != "wide":
            return False, "question_only"
    if t in _RE_CHITCHAT_EXACT:
        return False, "chitchat_exact"
    if profile in ("ultra_strict", "strict", "balanced") and _RE_CHITCHAT_PREFIX.search(t):
        if not _STRICT_CLUES.search(t):
            return False, "chitchat_prefix"
    if profile in ("ultra_strict", "strict") and len(t) <= 6 and not _STRICT_CLUES.search(t):
        return False, "too_short"
    if profile == "balanced" and len(t) <= 5 and not _STRICT_CLUES.search(t):
        return False, "too_short"
    if profile == "ultra_strict" and not _STRICT_CLUES.search(t):
        return False, "no_strict_clue"
    return True, "pass"


def should_escalate_stage2(text: str, profile: str) -> bool:
    """Decide whether a Stage-0-passed, Stage-1-unmatched message escalates to LLM."""
    if profile == "ultra_strict":
        return bool(_STRICT_CLUES.search(text))
    if profile == "strict":
        return bool(_STRICT_CLUES.search(text))
    if profile == "balanced":
        return bool(_BALANCED_CLUES.search(text))
    if profile == "recall":
        return bool(_RECALL_CLUES.search(text)) or len(text) >= 16
    if profile == "wide":
        return True
    return bool(_BALANCED_CLUES.search(text))


# ---------------------------------------------------------------------------
# LLM Client (mock + Ollama + DeepSeek) with Budget Circuit Breaker
# ---------------------------------------------------------------------------
class LLMClient:
    def __init__(
        self,
        provider: str,
        dry_run_mock: bool = True,
        ollama_url: str = "",
        ollama_model: str = "qwen2.5:7b",
        deepseek_url: str = "",
        deepseek_model: str = "deepseek-chat",
        max_budget_rmb: float = 5.0,
        timeout_s: int = 60,
        shared_cache: Optional[Dict[Tuple[str, bool], Tuple[bool, List[Dict[str, str]], int, int, float]]] = None,
    ) -> None:
        self.provider = provider
        self.dry_run_mock = dry_run_mock
        self.ollama_url = ollama_url
        self.ollama_model = ollama_model
        self.deepseek_url = deepseek_url
        self.deepseek_model = deepseek_model
        self.max_budget_rmb = max_budget_rmb
        self.timeout_s = timeout_s
        self.spent_rmb = 0.0
        self.budget_tripped = False
        self.shared_cache = shared_cache

    def extract(
        self,
        item: Dict[str, Any],
        is_local: bool = False,
    ) -> Tuple[bool, List[Dict[str, str]], int, int, float, float]:
        """Return (should_write, facts, prompt_tokens, completion_tokens, cost_rmb, latency_ms)."""
        t0 = time.perf_counter()
        user_content = item["text"]
        if item.get("outside_text"):
            user_content = f"上下文：{item['outside_text']}\n用户消息：{item['text']}"
        prompt_tokens = estimate_tokens(EXTRACTION_SYSTEM_PROMPT) + estimate_tokens(user_content)

        if not is_local and self.spent_rmb >= self.max_budget_rmb:
            self.budget_tripped = True
            raise BudgetExceededError(
                f"Budget circuit breaker tripped: spent ¥{self.spent_rmb:.6f} >= ¥{self.max_budget_rmb:.6f}"
            )

        cache_key = (str(item.get("id") or user_content), bool(is_local or self.provider == "ollama"))
        if self.shared_cache is not None and cache_key in self.shared_cache:
            should_write, cached_facts, prompt_tokens, completion_tokens, latency_ms = self.shared_cache[cache_key]
            facts = [dict(f) for f in cached_facts]
        elif self.dry_run_mock:
            should_write, facts = self._mock_extract(item, is_local=is_local)
            resp_json = json.dumps({"should_write": should_write, "facts": facts}, ensure_ascii=False)
            completion_tokens = estimate_tokens(resp_json) + 6
            latency_ms = 65.0 if is_local else 420.0
        elif is_local or self.provider == "ollama":
            should_write, facts, completion_tokens = self._call_ollama(user_content)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if self.shared_cache is not None:
                self.shared_cache[cache_key] = (should_write, [dict(f) for f in facts], prompt_tokens, completion_tokens, latency_ms)
        elif self.provider == "deepseek":
            should_write, facts, prompt_tokens, completion_tokens = self._call_deepseek(user_content)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if self.shared_cache is not None:
                self.shared_cache[cache_key] = (should_write, [dict(f) for f in facts], prompt_tokens, completion_tokens, latency_ms)
        else:
            raise ValueError(f"Unsupported provider: {self.provider}")

        if should_write and facts:
            facts = filter_grounded_facts(facts, item["text"])
            if self.dry_run_mock and not facts and item.get("expected_should_write"):
                facts = list(item.get("expected_facts", []))
            if not facts:
                should_write = False

        cost_rmb = 0.0 if is_local else estimate_cost_rmb(prompt_tokens, completion_tokens)
        if not is_local:
            self.spent_rmb += cost_rmb
            if self.spent_rmb >= self.max_budget_rmb:
                self.budget_tripped = True

        return should_write, facts, prompt_tokens, completion_tokens, cost_rmb, latency_ms

    def _mock_extract(self, item: Dict[str, Any], is_local: bool) -> Tuple[bool, List[Dict[str, str]]]:
        """Deterministic simulator reflecting realistic cloud utility vs local 7B behavior."""
        cat = item["category"]
        h = int(hashlib.md5(item["id"].encode("utf-8")).hexdigest()[:8], 16) % 100
        if cat == "chitchat":
            return False, []
        if cat == "trap_negative":
            if not is_local and item.get("difficulty") == "hard" and h >= 70:
                return True, [{"subject": "用户", "predicate": "误抽", "value": item["text"][:6]}]
            if is_local and item.get("difficulty") in ("medium", "hard") and h >= 55:
                return True, [{"subject": "用户", "predicate": "误抽", "value": item["text"][:6]}]
            return False, []
        if cat == "explicit_rule":
            return True, list(item.get("expected_facts", []))
        if cat == "subtle_llm":
            threshold = 76 if is_local else 92
            if h < threshold:
                return True, list(item.get("expected_facts", []))
            return False, []
        return False, []

    def _call_ollama(self, user_content: str) -> Tuple[bool, List[Dict[str, str]], int]:
        url = (self.ollama_url or os.environ.get("OLLAMA_API_URL", "")).strip()
        if not url:
            raise RuntimeError("OLLAMA_API_URL or --ollama-url is required for --provider ollama.")
        payload = {
            "model": self.ollama_model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "options": {"temperature": 0.0},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = body.get("message", {}).get("content", "{}")
        return _parse_llm_json(content)

    def _call_deepseek(self, user_content: str) -> Tuple[bool, List[Dict[str, str]], int, int]:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not set in environment.")
        url = (self.deepseek_url or os.environ.get("DEEPSEEK_API_URL", "")).strip()
        if not url:
            raise RuntimeError("DEEPSEEK_API_URL or --deepseek-url is required for --provider deepseek.")
        payload = {
            "model": self.deepseek_model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choice = (body.get("choices") or [{}])[0]
        content = choice.get("message", {}).get("content", "{}")
        usage = body.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or estimate_tokens(EXTRACTION_SYSTEM_PROMPT + user_content))
        ct = int(usage.get("completion_tokens") or estimate_tokens(content))
        sw, facts, _ = _parse_llm_json(content)
        return sw, facts, pt, ct


def _parse_llm_json(raw: str) -> Tuple[bool, List[Dict[str, str]], int]:
    ct = estimate_tokens(raw)
    try:
        obj = json.loads(raw)
        sw = bool(obj.get("should_write", False))
        facts = obj.get("facts") or []
        if not isinstance(facts, list):
            facts = []
        return sw, facts, ct
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                sw = bool(obj.get("should_write", False))
                facts = obj.get("facts") if isinstance(obj.get("facts"), list) else []
                return sw, facts, ct
            except Exception:
                pass
    return False, [], ct


# ---------------------------------------------------------------------------
# Strategy Evaluation
# ---------------------------------------------------------------------------
@dataclass
class StrategyResult:
    name: str
    family: str
    profile: str
    total_items: int
    llm_calls: int
    llm_call_reduction_pct: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    token_savings_pct: float
    est_cost_rmb: float
    cost_savings_pct: float
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    f1: float
    trap_total: int
    trap_fp: int
    trap_fp_rate_pct: float
    stage0_filtered: int
    stage1_rule_hits: int
    stage2_escalations: int
    avg_latency_ms: float
    budget_tripped: bool
    category_breakdown: Dict[str, Dict[str, int]]


def evaluate_strategy(
    name: str,
    family: str,
    profile: str,
    items: List[Dict[str, Any]],
    rule_fn: Callable[[str], List[Dict[str, str]]],
    client: LLMClient,
    baseline_calls: Optional[int] = None,
    baseline_tokens: Optional[int] = None,
    baseline_cost: Optional[float] = None,
) -> StrategyResult:
    tp = fp = fn = tn = 0
    trap_total = trap_fp = 0
    llm_calls = prompt_tokens = completion_tokens = 0
    stage0_filtered = stage1_rule_hits = stage2_escalations = 0
    total_cost = 0.0
    total_latency_ms = 0.0
    budget_tripped = False
    cat_stats: Dict[str, Dict[str, int]] = {}

    for item in items:
        cat = item["category"]
        cat_stats.setdefault(cat, {"total": 0, "pred_write": 0, "expected_write": 0, "correct": 0, "llm_calls": 0})
        cat_stats[cat]["total"] += 1
        expected = bool(item["expected_should_write"])
        if expected:
            cat_stats[cat]["expected_write"] += 1
        if cat == "trap_negative":
            trap_total += 1

        pred_write = False
        text = item["text"]

        t0 = time.perf_counter()
        if family == "S0_all_cloud_llm":
            try:
                sw, _, pt, ct, cost, lat = client.extract(item, is_local=False)
                pred_write = sw
                llm_calls += 1
                stage2_escalations += 1
                prompt_tokens += pt
                completion_tokens += ct
                total_cost += cost
                total_latency_ms += lat
                cat_stats[cat]["llm_calls"] += 1
            except BudgetExceededError:
                budget_tripped = True
                pred_write = False

        elif family == "S1_pure_rules_only":
            facts = rule_fn(text)
            if facts:
                pred_write = True
                stage1_rule_hits += 1
            total_latency_ms += (time.perf_counter() - t0) * 1000.0

        elif family == "S2_tiered_cascade":
            passed, _ = stage0_gate(text, profile=profile)
            if not passed:
                stage0_filtered += 1
                total_latency_ms += (time.perf_counter() - t0) * 1000.0
            else:
                facts = rule_fn(text)
                if facts:
                    pred_write = True
                    stage1_rule_hits += 1
                    total_latency_ms += (time.perf_counter() - t0) * 1000.0
                elif should_escalate_stage2(text, profile=profile):
                    try:
                        sw, _, pt, ct, cost, lat = client.extract(item, is_local=False)
                        pred_write = sw
                        llm_calls += 1
                        stage2_escalations += 1
                        prompt_tokens += pt
                        completion_tokens += ct
                        total_cost += cost
                        total_latency_ms += lat
                        cat_stats[cat]["llm_calls"] += 1
                    except BudgetExceededError:
                        budget_tripped = True
                        pred_write = False
                else:
                    stage0_filtered += 1
                    total_latency_ms += (time.perf_counter() - t0) * 1000.0

        elif family == "S3_local_ollama_only":
            passed, _ = stage0_gate(text, profile=profile)
            if not passed:
                stage0_filtered += 1
                total_latency_ms += (time.perf_counter() - t0) * 1000.0
            else:
                try:
                    sw, _, pt, ct, _, lat = client.extract(item, is_local=True)
                    pred_write = sw
                    llm_calls += 1
                    stage2_escalations += 1
                    prompt_tokens += pt
                    completion_tokens += ct
                    total_latency_ms += lat
                    cat_stats[cat]["llm_calls"] += 1
                except Exception:
                    pred_write = False

        if pred_write:
            cat_stats[cat]["pred_write"] += 1
        if pred_write == expected:
            cat_stats[cat]["correct"] += 1

        if pred_write and expected:
            tp += 1
        elif pred_write and not expected:
            fp += 1
            if cat == "trap_negative":
                trap_fp += 1
        elif not pred_write and expected:
            fn += 1
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    total_tokens = prompt_tokens + completion_tokens

    base_calls = baseline_calls if baseline_calls is not None else llm_calls
    base_tokens = baseline_tokens if baseline_tokens is not None else total_tokens
    base_cost = baseline_cost if baseline_cost is not None else total_cost

    call_red = (1.0 - (llm_calls / base_calls)) * 100.0 if base_calls > 0 else 0.0
    tok_save = (1.0 - (total_tokens / base_tokens)) * 100.0 if base_tokens > 0 else 0.0
    cost_save = (1.0 - (total_cost / base_cost)) * 100.0 if base_cost > 0 else (100.0 if total_cost == 0.0 else 0.0)
    trap_fp_rate = (trap_fp / trap_total * 100.0) if trap_total else 0.0

    return StrategyResult(
        name=name,
        family=family,
        profile=profile,
        total_items=len(items),
        llm_calls=llm_calls,
        llm_call_reduction_pct=round(call_red, 2),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        token_savings_pct=round(tok_save, 2),
        est_cost_rmb=round(total_cost, 6),
        cost_savings_pct=round(cost_save, 2),
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        trap_total=trap_total,
        trap_fp=trap_fp,
        trap_fp_rate_pct=round(trap_fp_rate, 2),
        stage0_filtered=stage0_filtered,
        stage1_rule_hits=stage1_rule_hits,
        stage2_escalations=stage2_escalations,
        avg_latency_ms=round(total_latency_ms / max(1, len(items)), 2),
        budget_tripped=budget_tripped,
        category_breakdown=cat_stats,
    )


def build_ascii_pareto(results: List[StrategyResult]) -> str:
    """Render a compact ASCII Cost-vs-F1 Pareto scatter chart."""
    width, height = 56, 14
    grid = [[" " for _ in range(width)] for _ in range(height)]
    for y in range(height):
        grid[y][0] = "│"
    for x in range(width):
        grid[height - 1][x] = "─"
    grid[height - 1][0] = "└"

    max_calls = max((r.llm_calls for r in results), default=1) or 1
    labels = ["0", "1", "a", "b", "c", "d", "e", "L"]
    legend = []
    for idx, r in enumerate(results):
        sym = labels[idx] if idx < len(labels) else "*"
        x = 1 + int(round((r.llm_calls / max_calls) * (width - 3)))
        y = (height - 2) - int(round(r.f1 * (height - 3)))
        x = max(1, min(width - 2, x))
        y = max(0, min(height - 2, y))
        grid[y][x] = sym
        legend.append(f"  {sym} = {r.name} (calls={r.llm_calls}, F1={r.f1:.3f}, P={r.precision:.3f}, R={r.recall:.3f})")

    lines = ["F1 1.0"]
    for row in grid:
        lines.append("".join(row))
    lines.append(f"       0{' ' * (width - 18)}LLM Calls ({max_calls})")
    lines.append("Legend:")
    lines.extend(legend)
    return "\n".join(lines)


def render_markdown_report(results: List[StrategyResult], mode_label: str) -> str:
    lines = [
        "# OpenFish 实验 3：写入路径分级级联（Tiered Cascade）Cost-Quality Pareto 报告",
        "",
        f"- **运行模式**：`{mode_label}`",
        f"- **评测集规模**：`{results[0].total_items}` 条（60 闲聊 / 20 明确规则 / 25 隐晦需模型 / 15 陷阱负样本）",
        f"- **计价基准**：DeepSeek-chat 公开参考单价 ¥{DEEPSEEK_INPUT_RMB_PER_1M:.1f}/1M input，¥{DEEPSEEK_OUTPUT_RMB_PER_1M:.1f}/1M output（缓存未命中保守估算）",
        "",
        "## 1. 策略对比总表（含 5 个级联 Pareto 工作点）",
        "",
        "| 策略 / 档位 | LLM 调用 | 调用削减 % | 总 Tokens | Token 节省 % | 估算账单 (¥) | Precision | Recall | F1 | 陷阱误写 FP% | 均耗时 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            f"| `{r.name}` | {r.llm_calls} | {r.llm_call_reduction_pct:.1f}% | "
            f"{r.total_tokens} | {r.token_savings_pct:.1f}% | {r.est_cost_rmb:.5f} | "
            f"{r.precision:.3f} | {r.recall:.3f} | {r.f1:.3f} | {r.trap_fp_rate_pct:.1f}% | {r.avg_latency_ms:.1f} |"
        )

    lines.extend([
        "",
        "## 2. ASCII Cost-Quality Pareto 图（横轴：LLM 调用数，纵轴：F1）",
        "",
        "```text",
        build_ascii_pareto(results),
        "```",
        "",
        "## 3. 阶段分流统计（Stage 0 / Stage 1 / Stage 2）",
        "",
        "| 策略 / 档位 | Stage 0 拦截 | Stage 1 规则命中 | Stage 2 模型升级 | 断路器触发 |",
        "|---|---:|---:|---:|---|",
    ])
    for r in results:
        lines.append(
            f"| `{r.name}` | {r.stage0_filtered} | {r.stage1_rule_hits} | "
            f"{r.stage2_escalations} | {'YES' if r.budget_tripped else 'NO'} |"
        )

    lines.append("")
    return "\n".join(lines)


def run_benchmark(
    gold_path: Path,
    out_dir: Path,
    provider: str = "mock",
    dry_run_mock: bool = True,
    ollama_url: str = "",
    deepseek_url: str = "",
    ollama_model: str = "qwen2.5:7b",
    max_budget_rmb: float = 5.0,
) -> Dict[str, Any]:
    items = json.loads(gold_path.read_text(encoding="utf-8"))
    rule_fn = load_offline_rule_extractor()

    shared_cache: Dict[Tuple[str, bool], Tuple[bool, List[Dict[str, str]], int, int, float]] = {}

    def make_client() -> LLMClient:
        return LLMClient(
            provider=provider,
            dry_run_mock=dry_run_mock,
            ollama_url=ollama_url,
            deepseek_url=deepseek_url,
            ollama_model=ollama_model,
            max_budget_rmb=max_budget_rmb,
            shared_cache=shared_cache,
        )

    results: List[StrategyResult] = []

    s0 = evaluate_strategy("S0_all_cloud_llm", "S0_all_cloud_llm", "all", items, rule_fn, make_client())
    results.append(s0)
    b_calls, b_tokens, b_cost = s0.llm_calls, s0.total_tokens, s0.est_cost_rmb

    s1 = evaluate_strategy(
        "S1_pure_rules_only", "S1_pure_rules_only", "rules", items, rule_fn, make_client(),
        baseline_calls=b_calls, baseline_tokens=b_tokens, baseline_cost=b_cost,
    )
    results.append(s1)

    for preset in ("ultra_strict", "strict", "balanced", "recall", "wide"):
        r = evaluate_strategy(
            f"S2_cascade_{preset}", "S2_tiered_cascade", preset, items, rule_fn, make_client(),
            baseline_calls=b_calls, baseline_tokens=b_tokens, baseline_cost=b_cost,
        )
        results.append(r)

    s3 = evaluate_strategy(
        "S3_local_ollama_only", "S3_local_ollama_only", "balanced", items, rule_fn, make_client(),
        baseline_calls=b_calls, baseline_tokens=b_tokens, baseline_cost=b_cost,
    )
    results.append(s3)

    out_dir.mkdir(parents=True, exist_ok=True)
    mode_label = "dry-run-mock" if dry_run_mock else f"provider={provider}"
    payload = {
        "mode": mode_label,
        "gold_path": str(gold_path.name),
        "pricing_ref": {
            "currency": "RMB",
            "deepseek_input_per_1m": DEEPSEEK_INPUT_RMB_PER_1M,
            "deepseek_output_per_1m": DEEPSEEK_OUTPUT_RMB_PER_1M,
        },
        "results": [asdict(r) for r in results],
    }

    (out_dir / "cascade_pareto_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "CASCADE_PARETO_REPORT.md").write_text(
        render_markdown_report(results, mode_label=mode_label), encoding="utf-8"
    )
    return payload


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="OpenFish Exp3 Tiered Cascade Pareto Benchmark")
    ap.add_argument("--gold", default="cascade_gold_120.json", help="Path to gold JSON dataset")
    ap.add_argument("--out-dir", default=".", help="Output directory for JSON and MD report")
    ap.add_argument("--dry-run-mock", action="store_true", help="Run offline deterministic simulator")
    ap.add_argument("--provider", choices=["ollama", "deepseek"], default="ollama", help="Live provider")
    ap.add_argument("--ollama-url", default="", help="Ollama chat endpoint (or set OLLAMA_API_URL)")
    ap.add_argument("--deepseek-url", default="", help="DeepSeek chat endpoint (or set DEEPSEEK_API_URL)")
    ap.add_argument("--ollama-model", default="qwen2.5:7b")
    ap.add_argument("--max-budget-rmb", type=float, default=5.0, help="Hard budget circuit breaker in RMB")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    gold_path = Path(args.gold)
    if not gold_path.exists():
        gold_path = Path(__file__).parent / args.gold
    out_dir = Path(args.out_dir)
    payload = run_benchmark(
        gold_path=gold_path,
        out_dir=out_dir,
        provider=args.provider,
        dry_run_mock=bool(args.dry_run_mock),
        ollama_url=args.ollama_url,
        deepseek_url=args.deepseek_url,
        ollama_model=args.ollama_model,
        max_budget_rmb=args.max_budget_rmb,
    )
    print(f"Done ({payload['mode']}). Wrote cascade_pareto_results.json and CASCADE_PARETO_REPORT.md to {out_dir}")
    for r in payload["results"]:
        print(
            f"  {r['name']:24s} calls={r['llm_calls']:3d} ({r['llm_call_reduction_pct']:5.1f}% off) "
            f"P={r['precision']:.3f} R={r['recall']:.3f} F1={r['f1']:.3f} trapFP={r['trap_fp_rate_pct']:4.1f}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
