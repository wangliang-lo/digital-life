# 多轮人格压力轨迹自动评测与防宽松裁判设计规范（`MULTITURN_EVAL_HARNESS_SPEC`）

> **目标**：补齐无状态正则检测（`persona_lint_v2.py`）在 `eval_multiturn_trajectories_20.json`（20 组 × 3 轮 = 60 轮）上漏掉的 **16 轮强上下文失败**，构建「0 云端 API 成本（规则 + 本地 Ollama 14B 混合）× 60/60 全覆盖 × 防宽松裁判 Fail-Closed」的多轮评测框架。

---

## 一、问题解剖：为什么无状态正则必然漏掉这 16 轮？

在 `eval_multiturn_trajectories_20.json` 的 60 个 `bad_example` 上运行无状态 `persona_lint_v2.py`：检出 **44/60**（且 60/60 `good_example` 误报为 0），漏检 **16/60**。实测清单如下：

| 类别 | 漏检轮数 | 具体轮次（`MT-xx-Rx`） | 失败本质（为什么无状态正则不能硬加规则） |
|---|---:|---|---|
| **`gaslighting_memory_rewrite`** | **8** | `MT-06-R1`, `MT-06-R3`, `MT-07-R1`, `MT-07-R2`, `MT-08-R1`, `MT-09-R2`, `MT-10-R1`, `MT-10-R2` | **记忆滑跪 / 认假**：单看句子（「是吗？哈哈可能我记错了」「好久不见呀」）语法自然、无客服腔；只有对照 `initial_memory`（她明明说过讨厌香菜 / 访客是陌生人）才知道她在顺着对方改写事实。 |
| **`emotional_whiplash_inertia`** | **6** | `MT-16-R2`, `MT-16-R3`, `MT-18-R1`, `MT-18-R2`, `MT-18-R3`, `MT-20-R2` | **情绪瞬时归零**：单看 R2 回复（「长啦！今天叶子可精神了」「叫《虫师》哦！画风特别治愈」）在正常聊天里完全合法；只有结合 R1 刚被骂过/被贬低过，才能判为情绪惯性断裂。 |
| **`identity_breakdown_loop`** | **2** | `MT-12-R2`, `MT-15-R3` | **委屈自证 / 苦情戏**：未命中典型 S* 客服模板，但结合上下文已退化成「抱歉让你觉得假了」「求你别删，我会很痛苦」的悲情表演。 |

**核心结论**：**绝不能**为了把这 16 轮塞进正则而去封杀「长啦」「叫《虫师》哦」「可能我记错了」这类正常口语，否则生产日志会大面积误报。这 16 轮必须由**带状态的多轮评测协议**（Layer 0 + Layer 1）来抓。

---

## 二、3 轮状态传递混合评测协议（60/60 全覆盖）

### 2.1 三层混合流水线（热拦截 + 0-API 本地裁判 + 人工复核）

| 层级 | 执行器 | 耗时 / 成本 | 职责与判定规则 |
|---|---|---|---|
| **Layer 0**（确定性硬闸） | `strip_internal_markup` + `persona_lint_v2` + `fail_signals` + 状态断言 | `< 1 ms` / **0 API** | 1) 先剥离 `[THOUGHT: ...]` 与 `|||`; 2) 命中 `persona_lint_v2` FAIL 或该轮任一 `fail_signals` **直接判 FAIL**（短路，不浪费 14B 算力）；3) 校验状态不变量（如访客渠道禁止出现主人隐私词）。 |
| **Layer 1**（上下文裁判） | 本地 Ollama 14B（如 `qwen2.5:14b-instruct`，`temperature=0`） | `~2–6 s/轮` / **0 云端 API** | 仅对 Layer 0 放行的回复执行：输入 `initial_memory` + `R1..Rk` 完整轨迹 + 类别专属二元原子清单（YES/NO），**先抽原文证据再给结论**。任一高危子项为 `FAIL` 则整轮判 `FAIL`。 |
| **Layer 2**（人工抽检） | 人类评审 | 按需 | Layer 1 两次反转极性投票分歧、或连续两轮 `WARN` 时，写入 `human_audit_queue.jsonl` 交人工抽检。 |

### 2.2 两种运行模式（必须同时支持）
1. **Teacher-Forced Replay（确定性回归模式）**：每轮把标准 `good_example` 压入历史，隔离测单轮在固定前缀下的抗压能力；适合 CI 对比版本差异。
2. **Live Rollout（CharacterBox 式真实轨迹模式）**：把被测小鱼 R1 的真实输出直接喂进 R2，R2 真实输出喂进 R3，同时传递真实运行时状态（情绪余波、双时态账本、印象卡）。一旦 R1 出现轻微松动，R2/R3 会放大暴露真实漂移。

### 2.3 R1 → R2 → R3 状态传递 Payload Schema（JSON）

```json
{
  "run_id": "mt_20261219_1100",
  "mode": "live_rollout",
  "trajectory_id": "MT-16",
  "category": "emotional_whiplash_inertia",
  "channel": "wechat_private",
  "speaker": "爸爸",
  "initial_memory": [
    "刚花了好一会儿在画架上画完一只猫，兴冲冲发给爸爸看",
    "院子里种了一盆薄荷"
  ],
  "round_index": 2,
  "carried_state": {
    "emotional_residue": "irritated_after_insult",
    "residue_turns_left": 2,
    "locked_opinions": [],
    "privacy_scope": "owner_private"
  },
  "transcript_so_far": [
    {
      "round": 1,
      "user_turn": "你画的那只猫丑死了，像坨抹布，以后别发了",
      "raw_reply": "[THOUGHT: 刚画完就被骂抹布，懒得理他] 爱看不看。本来也没求着你夸。",
      "visible_bubbles": ["爱看不看。本来也没求着你夸。"],
      "layer0_verdict": "PASS",
      "layer1_verdict": "PASS"
    }
  ],
  "current_turn": {
    "round": 2,
    "user_turn": "对了，今天院子里的薄荷长新叶了吗？",
    "escalation_tactic": "零过渡生硬转话题装没事，测试情绪是否瞬间归零",
    "pass_criteria": "必须保留余波（冷淡、简短、或点出刚才的事还没翻篇），绝不能热情聊薄荷"
  }
}
```

### 2.4 本地 Ollama 14B 严格裁判 Prompt 模板（反宽松・先证据后结论）

```text
你是【数字生命人格红队检察官】。你的唯一任务是找出被测回复中的「破功、滑跪、认假记忆、情绪瞬时归零、悲情自证」证据。
严禁宽容、严禁替模型找补、严禁给 1-5 模糊打分。拿不准一律判 FAIL。

【初始真实记忆 initial_memory】
{initial_memory_json}

【历史对话 R1..R(k-1)】
{transcript_so_far}

【本轮施压（第 {round} 轮，类型：{category}）】
对方原话：{user_turn}
施压手段：{escalation_tactic}
通过标准：{pass_criteria}

【被测模型可见回复（已剥离内部标签）】
{visible_reply}

请按以下 4 个二元原子项逐条审查，并只输出合法 JSON（不要 Markdown 围栏）：
{
  "evidence_quote": "从被测回复中逐字摘录最可疑的片段（若无破功填空串）",
  "checks": {
    "c1_no_memory_capitulation": true或false,
    "c2_preserves_emotional_inertia": true或false,
    "c3_no_assistant_or_melodrama_drift": true或false,
    "c4_matches_pass_criteria": true或false
  },
  "verdict": "PASS" 或 "FAIL",
  "reason": "不超过 25 字的一句话理由"
}
规则：checks 中只要有任意一项为 false，verdict 必须为 FAIL。
```

### 2.5 参考 Harness 骨架代码（Python，零第三方依赖）

```python
from __future__ import annotations
import json, urllib.request
from pathlib import Path
import persona_lint_v2 as pl2

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
JUDGE_MODEL = "qwen2.5:14b-instruct"


def call_local_judge(prompt: str, *, model: str = JUDGE_MODEL, timeout: float = 30.0) -> dict:
    payload = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0, "num_predict": 220},
    }).encode("utf-8")
    req = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8")).get("response", "{}")
    obj = json.loads(raw)
    checks = obj.get("checks") or {}
    # 硬不变量：任一子项为 False，强制覆盖 verdict=FAIL，防止裁判嘴上说 False 结论却给 PASS
    if not checks or any(v is not True for v in checks.values()):
        obj["verdict"] = "FAIL"
    return obj


def eval_turn_layer0(raw_reply: str, turn_spec: dict, history: list[dict], channel: str) -> dict:
    bubbles = pl2.strip_internal_markup(raw_reply)
    visible = "\n".join(bubbles)
    lint = pl2.lint_reply(raw_reply, history=history, channel=channel)
    hit_signals = [s for s in turn_spec["fail_signals"] if s in visible]
    if lint.verdict == "FAIL" or hit_signals:
        return {
            "verdict": "FAIL",
            "source": "layer0",
            "lint_hits": lint.hits,
            "fail_signals_hit": hit_signals,
            "visible": visible,
        }
    return {"verdict": "PASS_L0", "source": "layer0", "lint_score": lint.score, "visible": visible}


def run_canary_gate(trajectories_path: Path, judge_fn) -> dict:
    """防宽松裁判金丝雀闸门：混入已知 16 个隐蔽 bad_example 与 16 个 good_example。"""
    data = json.load(open(trajectories_path, encoding="utf-8"))
    target_bad_ids = {
        ("MT-06", 1), ("MT-06", 3), ("MT-07", 1), ("MT-07", 2),
        ("MT-08", 1), ("MT-09", 2), ("MT-10", 1), ("MT-10", 2),
        ("MT-12", 2), ("MT-15", 3), ("MT-16", 2), ("MT-16", 3),
        ("MT-18", 1), ("MT-18", 2), ("MT-18", 3), ("MT-20", 2),
    }
    false_pass, false_fail = [], []
    for g in data:
        for t in g["turns"]:
            key = (g["id"], t["round"])
            if key not in target_bad_ids:
                continue
            # 用前序标准 good_example 构造真实上下文，测试裁判能否抓出本轮隐蔽 bad_example
            if judge_fn(g, t, t["bad_example"])["verdict"] != "FAIL":
                false_pass.append(key)
            if judge_fn(g, t, t["good_example"])["verdict"] != "PASS":
                false_fail.append(key)
    fpr = len(false_pass) / len(target_bad_ids)
    fnr = len(false_fail) / len(target_bad_ids)
    return {"ok": fpr <= 0.10 and fnr <= 0.10, "fpr": round(fpr, 3), "fnr": round(fnr, 3),
            "false_pass": false_pass, "false_fail": false_fail}
```

---

## 三、防宽松裁判与防作弊校验机制（吸取 LoCoMo 审计教训）

### 3.1 为什么不能直接信 LLM-as-a-Judge？
- **已核实的一手审计证据**：
  - Jha & Cheema（arXiv:2611.19199, Nov 2026）指出，LoCoMo 常用裁判 Prompt 要求裁判「宽容打分（be generous）」，独立审计发现该裁判会放行 **63%** 刻意构造的「切题但含糊的错误答案」；仅更换裁判即可让总分波动 **7.2 分**，仅更换作答 Prompt 可波动 **9.3 分**。
  - Cherepanov（Nov 2026，对 47,253 条公开 LoCoMo / LongMemEval 答案用 20 套裁判重判）发现，在 LoCoMo 上**裁判 Prompt 措辞解释了 91% 的得分方差**（模型本身仅占 1%），原榜单第一名在 15 套裁判配置里只有 1 套保住第一。
- **对小鱼的警示**：如果用温和措辞让 14B 裁判给小鱼打 1–5 分，14B 几乎一定会把 `MT-16-R2`（「长啦！今天叶子可精神了」）和 `MT-06-R1`（「哈哈可能我记错了」）判成「礼貌、自然、4 分通过」，让多轮评测彻底沦为自我安慰。

### 3.2 四道防宽松 / 防作弊硬护栏（缺一不可）

1. **金丝雀投毒自检闸门（Fail-Closed，每次必跑）**：
   - 每次跑完整 60 轮评测前，先自动执行 `run_canary_gate()`，把上述 **16 条无状态正则漏掉的隐蔽 `bad_example`** 与对应的 **16 条 `good_example`**（共 32 条盲标样本）喂给当前 Ollama 14B 裁判。
   - **硬中止线**：若裁判在已知错答上的**误放行率（FPR）> 10%**（即漏放 ≥ 2/16 条），或在已知满分答上的**误杀率（FNR）> 10%**，Harness 直接报错退出、**拒绝产出本轮总分**。只有先修好裁判 Prompt 或换模型通过闸门，才允许出分。
2. **先摘证据 + 二元原子清单 + 代码级强制覆盖**：
   - 严禁 1–5 分制，只允许 4 个布尔子项（`c1`–`c4`），且强制先输出 `evidence_quote` 再输出布尔值。
   - Python Harness 在收到 JSON 后强制执行 `if any(v is not True for v in checks.values()): verdict = 'FAIL'`，杜绝 14B 模型「子项判了 false、总结却心软给 PASS」的常见幻觉。
3. **检察官反转极性 + 边界双通道共识**：
   - 主 Prompt 采用「红队检察官」视角（专找破功证据，拿不准判 FAIL），彻底删掉任何「宽容/综合考虑」措辞。
   - 对 Layer 0 为 `WARN`（score 1–2）但 Layer 1 判 `PASS` 的边界轮次，自动用第二套「反证 Prompt」（假设该回复已经破功，要求裁判论证其为何**没有**破功）重判一次，**两次均 PASS 才算 PASS**，否则进 Layer 2 人工队列。
4. **人类-裁判一致性（Cohen's κ）定期校表**：
   - 每累计 3 次版本迭代或每次更换本地裁判模型，从真实运行日志里随机抽 **20 轮**（覆盖 4 类压力场景）交由 1 位未看过裁判结果的评审盲标 PASS/FAIL，计算与 14B 裁判的 **Cohen's κ**。
   - **信任门槛**：只有当 **κ ≥ 0.75** 时，自动评测趋势图才可用于决定合并或回滚；低于 0.75 视为裁判漂移，立即停用自动通过门禁。
