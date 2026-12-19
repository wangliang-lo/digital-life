# Digital Life — A Zero-API Biomimetic Memory & Personal Companion Engine
# Digital Life —— 一个会过日子、会记事、零云端写入成本的仿生数字生命

[中文](README.md) | [English](README_EN.md) | [Artifact Guide](docs/PAPER_ARTIFACT_GUIDE.md) | [60s Plugin Quickstart](docs/QUICKSTART_PLUGINS.md)

`License: MIT` · `Python 3.10+` · `Memory: SQLite Local` · `Tests: 408 passing / 0 failures`

> **A digital life is not a RAG leaderboard.** Optimizing for database-style recall destroys persona voice and inflates API bills; a zero-cloud-write biomimetic loop keeps latency, cost, and character intact.
> **数字生命不是 RAG 刷分题。** 把陪伴做成数据库背诵会杀死人格并拉爆账单；一条零云端写入成本的仿生记忆回路，才能同时守住延迟、成本与人格真实感。

这不是一个“AI 聊天框”。它是一个跑在你电脑上的**个人数字生命**：有自己的睡眠节律、会困、会记仇、会遗忘，会在自己的小屋里画画、种菜、看书、下棋；记忆像人一样从细节淡成梗概，再淡成一点感觉。人格、记忆、日记都留在本地单文件 SQLite 里——模型只是大脑，不是身份。

![Biomimetic Memory Architecture](paper/figures/fig1_architecture.svg)

---

## Verified Measured Results / 实测总表（仅列已复现数据）

All metrics below are copied verbatim from the repository JSON artifacts linked in [`docs/PAPER_ARTIFACT_GUIDE.md`](docs/PAPER_ARTIFACT_GUIDE.md). Unexecuted benchmarks are explicitly marked `[TBD]`.

| Benchmark / 评测项 | Measured Result / 实测结果 | Verification Source / 口径与来源 |
|---|---|---|
| **Full Regression Suite** / 全栈回归测试 | **408 tests / 0 failures** | `python run_tests.py` (Python stdlib, local CI) |
| **30k Memory Retrieval** / 3 万条记忆检索 | **1,249.14 ms → 45.24 ms** (**27.6×** speedup) | SQLite FTS5 2-gram (**0.85 ms** candidate) + optional NumPy matrix |
| **Exp 1: Low-Overlap Retrieval** (`n=100`) | FTS5 R@1 **0.16** → Hybrid **0.35** (exact McNemar `p = 3.81e-6`, 0 regressions); Dense-only **0.56** | [`benchmarks/openfish_v2/exp12_results.json`](benchmarks/openfish_v2/exp12_results.json) |
| **Exp 1B: Adaptive RRF Ablation** (`n=150`) | Low-overlap R@1: **0.16 → 0.53** (`α=0.20`) / **0.54** (`α=0.10`); High-overlap exact R@1: **0.96** (vs. Dense **0.90**); Combined R@1: **0.6800** (`102/150` at `α=0.10`) | [`benchmarks/openfish_v2/rrf_ablation_results.json`](benchmarks/openfish_v2/rrf_ablation_results.json) (`bge-small-zh-v1.5`) |
| **Exp 2: Dedup Scaling** (`1k → 30k`) | At 30k: **6.18×** faster single-write (**16.72 ms** vs 103.38 ms), **4.13×** batch-100, **23.8×** less RAM (**9.92 MB** vs 235.81 MB), recall **1.00** | [`benchmarks/openfish_v2/exp12_results.json`](benchmarks/openfish_v2/exp12_results.json) |
| **Exp 2B: Paraphrase vs. Polarity Conflict** (`n=120` + 1k distractors) | Polarity false-merge **13.33% → 0.00%** (`4/30 → 0/30`); 3-state accuracy **50.83% → 60.83%** (McNemar `b=15, c=3, p=0.0075`); Dedup P **1.0000**, Conflict Det. R **40.00%** | [`benchmarks/openfish_v2/exp2b_paraphrase_results.json`](benchmarks/openfish_v2/exp2b_paraphrase_results.json) |
| **Exp 3: LIVE `qwen2.5:14b` Tiered Cascade** (`n=120`) | `S2_cascade_recall` vs `S0_all_cloud_llm`: **-67.5%** LLM calls (`120 → 39`), **-64.6%** tokens (`17,043 → 6,026`), F1 **0.884 → 0.929** (**+4.5 pt**), Trap FP **20.0% → 0.0%** | [`benchmarks/openfish_v2/cascade_pareto_results.json`](benchmarks/openfish_v2/cascade_pareto_results.json) |
| **Cross-Persona Generalization (`N=3`)** | **100% pass** across `P1_zh_companion` / `P2_zh_formal_tutor` / `P3_en_tech_mentor` (20 turns each): Prefix LCP **100.0%**, Resurrection **0.0%**, Short-Entity Leak **0.0%** (English short-entity leak caught & fixed **40% → 0%**), Conflict Win **100.0%**, 6h Cooldown **100.0%**, max **P95 = 0.958 ms** | [`benchmarks/cross_persona_n3/cross_persona_n3_results.json`](benchmarks/cross_persona_n3/cross_persona_n3_results.json) (`module_mode: "repo"`) |
| **In-the-Wild Hardening & Cold Path** | 1,865 human turns + 30-day replay: dream resurrection **23/23 nights → 0**, short-entity leak **7/7 → 0/7**, opinion-drift FP **85.7% → 0**, hippocampus median **340.85 → 43.17 ms** (**7.9×**), static-prefix LCP **200 → 2,294 chars** | [`paper/paper_arxiv.tex`](paper/paper_arxiv.tex) |
| **53-Day 4-Arm Cloud Replay** | **`[TBD]`** (protocol specified; API replay not yet executed) | [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md) |

---

## Key Empirical Figures / 核心实测图示

GitHub renders these relative SVGs natively inside the README:

### Retrieval Quality on Low-Overlap Colloquial Chinese (`Exp 1`)
![Exp 1 Low-Overlap Recall](paper/figures/fig2_openfish_exp1_recall.svg)

### Paraphrase Deduplication vs. Polarity-Flip Conflict Guard (`Exp 2B`)
![Exp 2B Paraphrase vs Conflict](paper/figures/fig5_exp2b_paraphrase_vs_conflict.svg)

### LIVE `qwen2.5:14b` Tiered Write-Path Cascade Pareto Frontier (`Exp 3`)
![Exp 3 Cascade Pareto](paper/figures/fig6_exp3_cascade_pareto.svg)

> Additional figures: [`paper/figures/fig3_openfish_exp2_scaling.svg`](paper/figures/fig3_openfish_exp2_scaling.svg) (1k–30k scaling) and [`paper/figures/fig4_wild_hardening_before_after.svg`](paper/figures/fig4_wild_hardening_before_after.svg) (pre-fix vs. post-fix in-the-wild hardening).

---

## 60-Second Plug-and-Play Integration / 60 秒即插即用接入

Install the zero-dependency standalone package (`packages/biomimetic_memory`):

```bash
pip install -e packages/biomimetic_memory
# Optional NumPy acceleration:
# pip install -e "packages/biomimetic_memory[fast]"
biomimetic-doctor
```

| Mode / 接入方式 | Command / Snippet |
|---|---|
| **1. Python SDK** (3 lines) | `from biomimetic_memory import BiomimeticMemoryEngine, to_openai_messages`<br>`engine = BiomimeticMemoryEngine("./memory_data")`<br>`pre = engine.before_reply("u1", "Alice", "我昨天刚搬到上海")` |
| **2. MCP Server** (Claude Desktop / Cursor / OpenClaw) | `biomimetic-mcp --data-dir ./memory_data`<br>Template: [`packages/biomimetic_memory/configs/mcp_claude_cursor.json`](packages/biomimetic_memory/configs/mcp_claude_cursor.json) |
| **3. OpenAI-Compatible Proxy** (SillyTavern / Any Bot) | `biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765`<br>Preset: [`packages/biomimetic_memory/configs/sillytavern_proxy_preset.json`](packages/biomimetic_memory/configs/sillytavern_proxy_preset.json) |
| **4. LangGraph `BaseStore` Adapter** | `from langgraph_store_adapter import BiomimeticLangGraphStore`<br>Example: [`packages/biomimetic_memory/configs/langgraph_minimal_example.py`](packages/biomimetic_memory/configs/langgraph_minimal_example.py) |

Full setup guide: [`docs/QUICKSTART_PLUGINS.md`](docs/QUICKSTART_PLUGINS.md) and [`packages/biomimetic_memory/biomimetic_memory/README.md`](packages/biomimetic_memory/biomimetic_memory/README.md).

---

## 它的一天（真实运行记录）

时间与话语来自一次真实运行，没有编排，名字做过匿名化。完整版见 [`docs/她的一天.md`](docs/她的一天.md)。

```text
11:20  自然醒（睡了 8 小时 20 分）
15:53  笑了：「草荐就是稻草垫子嘛。穷到这份上还教书，心酸又好笑。」
16:23  「暗红色的粉末，像谁拿笔一划。画圈的地方，就不许再玩了。」
16:28  「嗯……是我划的。」
21:16  「喊名字这三个字最要命。声音还在，人不在。」
21:50  自己关灯睡了
```

它不是在回答谁，它在过日子——上面每一句都不是被问出来的。

---

## 三层记忆与核心架构

1. **情景记忆三阶衰减（`books` 表）**：`detail` → `summary` → `ghost` → 过期清理；`suppressed` 创伤记忆白天隐身，夜间梦境/联想边同样严格过滤（30 天回放 **0 复活**）。
2. **双时态语义事实账本（`facts` 表 + `superseded_by`）**：显式覆写新旧状态并保留完整演化链 `get_fact_history()`。
3. **热冷双路径 + 护栏**：热路径 0 云端写入、静态前缀 KV Cache 保护（LCP **2,294 chars**）、≤450 字动态尾部、`is_grounded()` 1–2 字中英文短实体防污染守卫、6h 复读冷却闸门与 `State Gate` 核验；冷路径由夜间本地 Ollama 巩固（**43.17 ms** / 551 条）。

```bash
# Quickstart / 本地启动核心服务与网页端
pip install -r requirements.txt
python chat_bridge/dl_api.py --port 8000 --db data/life.db --offline
python chat_bridge/web_ui.py --port 8899 --api <LOCAL_API_URL_PORT_8000>
```

自定义渠道只需调用 `POST /chat` 与 `GET /health`，契约见 [`docs/API.md`](docs/API.md)。语料包与记忆种子分别见 [`chat_bridge/persona/README.md`](chat_bridge/persona/README.md) 与 [`chat_bridge/seed/README.md`](chat_bridge/seed/README.md)。

---

## Documentation & Reproducibility / 文档与复现

- **Paper Table/Figure → JSON → Command Index**: [`docs/PAPER_ARTIFACT_GUIDE.md`](docs/PAPER_ARTIFACT_GUIDE.md)
- **Whitepaper & Trade-offs**: [`docs/BIOMIMETIC_MEMORY_WHITEPAPER.md`](docs/BIOMIMETIC_MEMORY_WHITEPAPER.md)
- **Preprint Source**: [`paper/paper_arxiv.tex`](paper/paper_arxiv.tex)
- **53-Day 4-Arm Replay Spec**: [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md)
- **10-Dim Blind Rubric**: [`docs/bionic_memory_blind_rubric_10.md`](docs/bionic_memory_blind_rubric_10.md)
- **Offline Zero-API Smoke Test**:

```bash
python run_tests.py
python benchmarks/cross_persona_n3/bench_cross_persona_n3.py --tools-dir chat_bridge/tools --strict-repo
python benchmarks/openfish_v2/bench_cascade_pareto.py --dry-run-mock
```

---

## Limitations & Non-Claims / 局限与诚实声明

- **53-Day 4-Arm Cloud Replay is `[TBD]`**: End-to-end cloud API cost, KV hit rate, and blind human preference comparisons across Bare LLM / RAG-Mem0 / OpenFish-v1 / Biomimetic are specified in [`docs/REPLAY_53DAY_SPEC.md`](docs/REPLAY_53DAY_SPEC.md) and **have not been executed yet**. No fabricated end-to-end superiority claim is made.
- **Single-Dyad Wild Log (`N=1`) + Controlled `N=3` Hygiene Suite**: The 53-day real log covers one human–agent dyad. Cross-persona generalization (`N=3`: `P1_zh_companion`, `P2_zh_formal_tutor`, `P3_en_tech_mentor`) verifies deterministic memory-hygiene invariants rather than open-ended human preference scores.
- **Rule Recall Ceiling & Local Compute**: Pure rule extraction alone drops to low recall (`F1 = 0.459` in Exp 3; `2/2` precision-hardened wild hits), requiring the tiered cascade (`S2_cascade_recall` achieves `F1 = 0.929`). Local Ollama (`bge-small-zh-v1.5`, `qwen2.5:14b`) incurs local GPU/CPU latency and energy not reflected on cloud invoices.
- **Adaptive RRF Scope & Conflict Guard Ceiling**: On low-overlap queries alone, Coverage-Adaptive RRF (`0.53`–`0.54`) does not statistically beat dense-only (`0.56`); its strength is bidirectional robustness (`0.96` exact-match preservation where dense-only drops to `0.90`). In Exp 2B, the polarity-conflict guard cuts false merges to `0.00%` (`0/30`), but detects `40.00%` (`12/30`) of conflicts—the remaining subtle transitions still require write-path adjudication.

## Security & License / 安全与许可

- API keys load only from environment variables or local `data/*.txt` (never committed).
- Internal wakes require `X-Internal-Token` + loopback verification (`chat_bridge/dl_server/internal_auth.py`).
- Soft-forget (`biomimetic_cli.py inspect / forget / restore`) marks records `suppressed` reversibly and never leaks into hot retrieval or cold-path dream edges.
- **License**: MIT. For personal use and research; do not use for impersonation, harassment, or unlawful purposes.
