# Launch Posts v2 (EN / ZH) — Holdout-100 Edition

> Every number below was checked against repository artifacts; the verification table and every correction to the task brief are in `DELIVERY_NOTES.md`.
> Nothing here has been posted. Publication needs the owner's explicit confirmation.
> **Table 4 (53-day 4-arm cloud replay): protocol and code open-sourced, 4-arm live run pending.**
> Privacy: aggregate numbers and abstract categories only. No raw chat text, no personal names.

**Metric note used throughout:** on the constructed 120-item cascade set, the recall-profile cascade reached **F1 0.9286** and **recall 0.8667**. On the real Holdout-100, the same cascade and the all-LLM baseline both reached **recall 0.100 (1/10)** and **F1 0.1667**. The like-for-like drop is recall 0.8667 → 0.100.

---

## Post 1 — Show HN

**Title:** Show HN: We hand-labeled 100 real messages from 53 days with an AI companion. Structured fact recall fell from 0.867 on a constructed set to 0.100 in the wild

**Body:**

~~~text
We hand-labeled 100 real user messages sampled from 53 days (2026-10-28 to 2026-12-19) of one person's chats with a local AI companion, split into five strata of 20: short casual, state-change candidate, quote/forward, sarcasm/hypothetical, long multi-clause. Only 10 of the 100 were labeled as containing something worth writing as a structured fact. We then ran our write-path extractors locally with qwen2.5:14b via Ollama.

What happened:

- All-LLM baseline (S0): 100 calls, recall 0.100 (1/10), precision 0.500, F1 0.1667.
- Recall-profile cascade (S2): 66 calls (-34.0% calls, -23.46% tokens), recall 0.100 (1/10), precision 0.500, F1 0.1667, 1 false write, 89 true negatives, trap false positives 0/3.
- Pure rules (S1) and the balanced cascade: recall 0.000.
- S2 vs S0: exact McNemar, 0 discordant pairs, p = 1.0. The cascade did not lose recall relative to calling the model on every turn; both missed 9 of the 10 gold facts.

On our constructed 120-item diagnostic set the same recall-profile cascade scored F1 0.9286 (recall 0.8667), with 67.5% fewer LLM calls and 0 trap false positives. So the drop is real, but please read it as recall 0.867 -> 0.100 on a set with only 10 positives; the Wilson 95% CI for 1/10 is 0.018-0.404.

Our reading: a fact extractor tuned on tidy profile-style facts does not capture what a long-running companion is asked to remember. The 11 gold facts in the 10 positive turns are mostly shared codes, reply and emoji conventions, small mutual agreements, a relationship note and an event note, rather than "favorite drink" style slots. That is a qualitative look at 10 turns, not a measured "90%" share. It motivates keeping a narrative episodic store (the "books" table) next to the structured bitemporal fact ledger, and treating open relational anchors as their own memory type.

Other measured results in the repo:

1. In-the-wild audit and 30-day replay (1,865 human turns): a self-tested rule extractor fell to 4.55% precision; short-entity leak 7/7 -> 0/7; dream resurrection 23/23 nights -> 0; hippocampus consolidation median 340.85 -> 43.17 ms (7.9x).
2. Exp 1, low-overlap Chinese retrieval (n=100): FTS5 R@1 0.16, fixed hybrid 0.35, dense-only 0.56.
3. Exp 1B, coverage-adaptive RRF (n=150): low-overlap R@1 0.53 (alpha=0.20); high-overlap R@1 0.96 vs dense 0.90.
4. Exp 2, dedup scaling 1k -> 30k: at 30k, single-write 103.38 -> 16.72 ms (6.18x), peak RAM 235.81 -> 9.92 MB (23.8x).
5. Exp 2B, polarity guard (120 pairs + 1,000 distractors): fatal conflict merges 13.33% -> 0.00%; conflict-detection recall only 40%.
6. Exp 3, constructed cascade set (n=120, local qwen2.5:14b): all-LLM F1 0.8837, trap FP 20.0%; recall cascade 39 calls (-67.5%), F1 0.9286, trap FP 0.0%.
7. Native Node.js dedup scaling (Node v26.13.0, 30k): P50 9.7879 -> 0.7582 ms (12.91x); polarity false merges 0.
8. Bilingual grounding guard: 60/60 (20 Chinese, 20 English, 20 mixed; Wilson 95% CI 0.9398-1.0). Cross-persona N=3: all hygiene invariants pass, max hot-path P95 0.958 ms.
9. Real Holdout-100 (above), plus a deterministic 64-token block prefix-cache simulation: -86.68% (DeepSeek-style 0.1x hit pricing) / -58.77% (Anthropic/OpenAI-style 0.5x hit pricing) vs an uncached header. This is a simulation, not a provider bill.

Regression tests: the current repository README states "479 Python + 13 Node Tests Passing" (492 in total). The 13 Node.js tests passed when run here, but one local run of the Python suite reported 479 tests with 6 failures and 5 skipped, so we do not describe the suite as all green.

Plug-in quickstart:
  pip install -e packages/biomimetic_memory
  biomimetic-doctor
  biomimetic-mcp --data-dir ./memory_data
  biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765

Not done yet: Table 4, the 53-day 4-arm cloud replay. Protocol and code are open-sourced; the live run is pending, so we make no end-to-end superiority claim. The wild data is one human-agent pair (N=1). Raw chat logs stay private.

Criticism of the labeling and the interpretation is welcome.
~~~

---

## Post 2 — r/LocalLLaMA

**Title:** Local-only memory evals (bge-small-zh-v1.5 + qwen2.5:14b): our fact extractor kept 0.929 F1 on a constructed set, then found 1 of 10 gold facts in 100 real companion messages

~~~markdown
All evaluations below ran locally. Dense retrieval and dedup use local `bge-small-zh-v1.5` embeddings; the cascade (Exp 3) and Holdout-100 runs are recorded with `provider=ollama`, model `qwen2.5:14b`. No cloud API was needed for these runs.

### Holdout-100: real messages, local qwen2.5:14b

100 hand-labeled user turns sampled from 53 days of one companion deployment, five strata of 20. 10 turns carry gold facts (11 facts total); 3 turns are traps.

| Strategy | LLM calls | Call reduction | Precision | Recall | F1 | Trap FP |
|---|---:|---:|---:|---:|---:|---:|
| S0 all-LLM | 100 | 0.0% | 0.500 | 0.100 (1/10) | 0.1667 | 0/3 |
| S1 pure rules | 0 | 100.0% | - | 0.000 | 0.0000 | 0/3 |
| S2 cascade balanced | 12 | 88.0% | - | 0.000 | 0.0000 | 0/3 |
| S2 cascade recall | 66 | 34.0% | 0.500 | 0.100 (1/10) | 0.1667 | 0/3 |

S2 recall vs S0: 0 discordant pairs, McNemar p = 1.0. S2 recall wrote 1 false positive and 89 true negatives.

For comparison, on the constructed 120-item set (15 traps):

| Config | LLM calls | Trap FP | F1 |
|---|---:|---:|---:|
| All-LLM | 120 | 20.0% | 0.8837 |
| Cascade recall | 39 (-67.5%) | 0.0% | 0.9286 |
| Local Ollama only | 47 | 0.0% | 0.9157 |

Takeaway for local setups: cutting calls is cheap to keep, but recall on real, messy companion turns is the unsolved part. Most of the missed gold facts were conventions and shared references rather than profile fields.

### Other local numbers

- Polarity guard (Exp 2B, bge-small-zh-v1.5): fatal conflict merges 13.33% (4/30) -> 0.00% (0/30); conflict-detection recall 40%.
- Retrieval, low-overlap Chinese (n=100): FTS5 R@1 0.16, fixed hybrid 0.35, dense-only 0.56, adaptive RRF 0.53.
- Node.js dedup at 30k: P50 9.7879 -> 0.7582 ms (12.91x).
- Bilingual grounding: 60/60.
- KV-cache prefix simulation (deterministic, not billing): -86.68% / -58.77%.

### Try it locally

Install the package:
~~~bash
pip install -e packages/biomimetic_memory
biomimetic-doctor
~~~

MCP (Claude Desktop / Cursor):
~~~bash
biomimetic-mcp --data-dir ./memory_data
~~~

SillyTavern or any OpenAI-compatible client, through the local proxy:
~~~bash
biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765
~~~
In SillyTavern, set Chat Completion Source to Custom (OpenAI-compatible) and point the endpoint at the local proxy's `/v1` on port 8765.

Offline interactive sandbox (single-file stdlib HTTP server, loopback only, isolated temp sandbox directory, never touches the production database):
~~~bash
python chat_bridge/tools/biomimetic_inspector_ui.py
~~~

Tests:
~~~bash
python run_tests.py
~~~

Raw chat logs are private; scripts and aggregate JSON are in the repo. Happy to hear where the labeling or the interpretation is weak.
~~~

---

## Post 3 — 知乎 / 微信公众号深度技术长文（v2）

# 我们人工标注了 53 天真实陪伴中的 100 条消息：结构化事实抽取在真实数据上只找回 1/10

> 本文只使用抽象类别与聚合数字，不包含任何原始聊天内容或真实人名。

## 一、先说结论

在构造的 120 条诊断集上，召回档级联抽取的 F1 为 0.9286，召回率为 0.8667；在从 53 天真实陪伴记录中抽出并人工标注的 100 条消息上，同一条级联和逐条调用本地 `qwen2.5:14b` 的基线，召回率都只有 **0.100（1/10）**，F1 均为 0.1667。两者逐条判定完全一致（McNemar 分歧样本 0，p = 1.0）。问题不在于级联省掉了模型调用，而在于这类「结构化事实抽取」本身在真实陪伴语料上几乎找不到该记的东西。

## 二、实验室里的成绩

项目把数字生命的记忆拆成热路径与冷路径：热路径零云端写入，保护静态前缀；冷路径在夜间用本地模型巩固。写入端采用分级级联：先用确定性规则过滤，再把不确定的条目交给本地模型。

在 120 条构造金标、15 条陷阱的诊断集上：

- 逐条调用模型：陷阱误写率 20.0%（3/15），F1 0.8837；
- 召回档级联：调用从 120 次降到 39 次（减少 67.5%），词元减少 64.6%，F1 0.9286，陷阱误写 0；
- 本地 Ollama 档：47 次调用，F1 0.9157。

如果只看这组数字，写入端似乎已经足够可靠。

## 三、转折：Holdout-100

我们从 2026-10-28 至 2026-12-19 的真实记录中分层抽样 100 条用户消息，分为五个桶，每桶 20 条：短闲聊、状态变化候选、引用或转发、反讽或假设、长多句。人工逐条标注「是否应当写入结构化事实」以及陷阱标记。标注结果显示：

- 100 条中只有 **10 条**含有应写入的事实，共 11 条事实，真实信息密度为 10%；
- 另外 90 条被标注为不应写入结构化事实；
- 陷阱样本共 3 条。

在本地 `qwen2.5:14b` 上的结果：

| 策略 | 模型调用 | 调用削减 | 精确率 | 召回率 | F1 | 陷阱误写 |
|---|---:|---:|---:|---:|---:|---:|
| 全量模型 S0 | 100 | 0.0% | 0.500 | 0.100（1/10） | 0.1667 | 0/3 |
| 纯规则 S1 | 0 | 100.0% | — | 0.000 | 0.0000 | 0/3 |
| 均衡档级联 | 12 | 88.0% | — | 0.000 | 0.0000 | 0/3 |
| 召回档级联 S2 | 66 | 34.0% | 0.500 | 0.100（1/10） | 0.1667 | 0/3 |

召回档级联的混淆矩阵为：真正例 1、假正例 1、假负例 9、真负例 89。也就是说，它确实误写了 1 条；保持为零的是 3 条陷阱上的误写（0/3）。召回率 1/10 的 Wilson 95% 置信区间为 0.018 至 0.404，样本很小。

分层看，召回档级联的 9 个漏写分布为：短闲聊 1、状态变化候选 2、引用或转发 1、反讽或假设 4、长多句 1；唯一的误写出现在反讽或假设桶。

## 四、为什么会这样

需要先把「90%」说准确。90% 指的是 100 条消息中有 90 条不应写入结构化事实，主要是闲聊、转发和系统相关内容；它并不等于「应当记住的内容中有 90% 是关系锚点」。

真正值得注意的是那 10 条正例里的 11 条事实。按标注字段归类，它们大多是共同暗号、回复约定、表情符号使用规则、朋友圈小约定、一条人际关系说明和一条事件记录，而不是「喜欢喝什么」「住在哪个城市」这类传统画像槽位。这是对 10 条样本的定性观察，目前还没有更大规模的类别统计。

由此得到的判断是：如果记忆系统只维护一张结构化画像表，它会系统性地漏掉陪伴关系中那些开放式、依赖上下文的约定与共同经历。项目已有的叙事性情景记忆（`books` 表，按 detail → summary → ghost 衰减）和结构化双时态事实账本（`facts` 表，保留替代链）正好覆盖了两类不同的记忆；Holdout-100 提示还需要显式处理第三类：**开放式关系锚点**，即共同暗号、内部约定、起源故事和行为边界。三者互补的双轨（情景 + 结构化）并纳入关系锚点的架构，是下一步要验证的设计，而不是已经被证明优于其他方案的结论。

## 五、其余实测结果

- 真实数据审计与 30 天回放：1,865 条纯人类对话；规则抽取精确率 4.55%；短实体泄漏 7/7 → 0/7；梦境复活 23/23 晚 → 0；夜间巩固 340.85 → 43.17 毫秒（7.9 倍）。
- 低重叠口语检索（n=100）：纯全文 0.16，固定混合 0.35，纯向量 0.56；自适应融合 0.53，高重叠集保持 0.96。
- 去重规模（30k）：单写 103.38 → 16.72 毫秒（6.18 倍），峰值内存 235.81 → 9.92 兆字节。
- 极性冲突守卫：致命误并 13.33% → 0.00%，冲突检测召回 40%。
- 原生 Node.js 30k 去重：9.7879 → 0.7582 毫秒（12.91 倍）。
- 双语防污染：60/60。
- 前缀缓存模拟（确定性模拟，不是服务商账单）：-86.68% / -58.77%。

## 六、还没做完的事

- **Table 4（53 天云端 4 臂回放）：协议与代码已开源，4 臂实跑待执行。**
- 真实数据来自单一用户与单一人格（N=1），Holdout-100 只有 10 个正例。
- 需要扩充真实脏数据留出集，并组织 3 人独立标注，一致性系数目标不低于 0.75。

## 七、结语

构造集上的 0.929 没有说谎，但它回答的是一个比真实陪伴更规整的问题。把真实数据上的 1/10 如实写出来，并据此重新审视记忆应当以什么形式存在，比再刷高一个合成分数更有意义。
