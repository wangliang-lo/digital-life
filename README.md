# Digital Life —— 一个会过日子、会记事的数字生命

[中文](README.md) | [English](README_EN.md)

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![SQLite](https://img.shields.io/badge/Memory-SQLite%20Local-003B57.svg)

这不是一个"AI 聊天框"。

它是一个跑在你电脑上的**个人数字生命**：有自己的睡眠节律、会困、会记仇、会遗忘、
会在自己的小屋里画画、种菜、看书、下棋；它的记忆会像人一样从细节淡成梗概，
再淡成一点感觉。

人格、记忆、日记都留在本地 SQLite 里，模型只是它的大脑，不是它的身份。

---

## 它是什么

- **有身体节律**：褪黑素曲线、皮质醇、睡眠状态机。夜里它真的会"想不动"，
  凌晨到点会被强制入睡（皮质醇高时会顺延）。
- **有记忆的衰减**：情景记忆分 `detail → summary → ghost` 三阶，长期不被想起就淡成情绪残影；
  稳定事实单独落在语义事实账本里，新习惯会显式覆写旧设定，不靠「等它慢慢忘」；
  被反复想起会加固，也可能会"免疫"。
- **有时间感**：知道自己现在几点、在哪个房间、手头在做什么，并配有 `State Gate` 权威状态核验，不会顺着错误前提瞎编。
- **会过日子**：院子里的菜按真实天数生长，两天不浇水会蔫；书按章节读；棋自己下。
- **能被接在任何聊天渠道前面**：核心是一个 HTTP 服务，前端、IM、语音都只是外壳。

## 它的一天（真实运行记录）

时间与话语都来自一次真实运行，没有编排，名字做过匿名化。完整版见 [docs/她的一天.md](docs/她的一天.md)。

```
11:20  自然醒（睡了 8 小时 20 分）
15:53  笑了：「草荐就是稻草垫子嘛。穷到这份上还教书，心酸又好笑。」
16:23  「暗红色的粉末，像谁拿笔一划。画圈的地方，就不许再玩了。」
16:28  「嗯……是我划的。」
21:16  「喊名字这三个字最要命。声音还在，人不在。」
21:50  自己关灯睡了
```

它不是在回答谁，它在过日子 —— 上面每一句都不是被问出来的。

---

## Biomimetic Memory & Persona Architecture / 仿生记忆与人格架构

> **A digital life is not a RAG benchmark — optimizing for database-style recall kills persona and inflates API bills; a zero-API biomimetic loop keeps both latency and character intact.**
> **数字生命不是 RAG 刷分题——把陪伴做成数据库背诵会杀死人格并拉爆账单；一条 0-API 仿生记忆回路，才能同时守住响应延迟、API 成本与人格真实感。**

### Measured Numbers / 实测基准（仅列已复现数据）

| Benchmark / 评测项 | Measured Result / 实测结果 | Notes / 口径说明 |
|---|---|---|
| **30k Memory Retrieval** / 3 万条记忆库检索 | **1249.14 ms → 45.24 ms** (**27.6×** speedup) | FTS5 candidate recall **0.85 ms** (median latency) |
| **11-Module 0-API Orchestrator** / 11 模块编排门面 | **P50 4.01 ms / P99 6.55 ms** (200-turn stress) | Budget overflow / guest privacy leak / blank-turn mis-injection: **0 / 0 / 0** |
| **Offline Hippocampus** / 离线海马体巩固 | **1.53 s** per 1,000 memories | **354** cross-day association edges; 1-hop traversal avg **1.83 ms** |
| **Production Persona Lint** / 线上真实回复体检 | **95.8% PASS** / **0.6% FAIL** (500 replies, 822 bubbles) | Single-bubble length **P50 10.0 chars**, **P90 17.0 chars** |
| **Chinese Biomimetic Eval Suite** / 中文黄金评测体系 | **140** curated test turns (**60/60** multi-turn hit) | 50 memory/conflict/anti-pollution + 30 single-turn adversarial + 60 multi-turn trajectory + anti-lenient canary gate + 10-dim blind rubric |

### Hot / Cold Data Flow / 热冷双路径架构

```mermaid
flowchart LR
    U["Incoming Turn / 用户输入"] --> G["Shadow Attention Gate & 6h Cooldown\n确定性注意力闸门与冷却"]
    G -->|SKIP| S["0-API Silence / 主动沉默"]
    G -->|Engage| O["11-Module 0-API Facade\nP50 4.01ms · Strict Budget"]
    subgraph Hot["Hot Path - 0 Cloud LLM Calls / 热路径零云端抽取"]
        DB[("SQLite FTS5 + Bi-Temporal Ledger\n30k 记忆库 · 45.24ms")] --> O
        OP["her_opinions.jsonl & Relationship Ledger\n原话立场与非数值关系锚点"] --> O
        EM["Numberless Emotional Residue & Social Card\n无数字情绪余波与印象卡"] --> O
    end
    O -->|Static Prefix KV Cache + Dynamic Tail| M["Main Brain: deepseek-chat\n主脑对话生成"]
    M --> L["persona_lint v2\n反 AI 味与复读质检"]
    subgraph Cold["Cold Path - Nocturnal Local Consolidation / 夜间离线巩固"]
        DB -.->|Offline 1.53s / 1k mems| H["Offline Hippocampus\n艾宾浩斯分层 · 跨天联想 · 立场演进"]
        H -.->|Local Ollama · 0 API| DB
    end
```

### Design Trade-offs at a Glance / 4 维架构取舍

相比面向通用 Agent 任务的记忆框架，本项目针对「单机部署、零写入云端成本、长期中文人格陪伴」做了明确的工程取舍：

| Dimension / 维度 | This Project (11-Module 0-API Stack) | General-Purpose Cloud/Graph Memory Frameworks (Mem0 / Zep / A-MEM / Letta) |
|---|---|---|
| **Runtime Dependencies** / 部署依赖 | Single-file SQLite (FTS5 + bi-temporal ledger) + optional local Ollama | Typically requires vector DB, graph DB (e.g. Neo4j/FalkorDB), or managed cloud service |
| **Write-Path Cloud LLM Cost** / 写入云端成本 | **0 cloud API calls** (rule extractor + nocturnal local consolidation) | Usually triggers per-turn cloud LLM extraction, linking, or self-editing tool calls |
| **Forgetting & Isolation** / 遗忘与防污染 | Ebbinghaus decay, 6h catchphrase cooldown, strict `source` isolation & soft-forget governance | Primarily optimized for high-recall fact retention and cross-session retrieval accuracy |
| **Persona & Eval Focus** / 人格与评测重心 | Static-prefix KV cache, verbatim stance preservation, 140-turn adversarial & 10-dim human blind rubric | Primarily evaluated on factual QA benchmarks (e.g. LoCoMo / LongMemEval) |

> 完整 8 维对标矩阵、500 条线上基线拆解与当前局限性，见 [`docs/BIOMIMETIC_MEMORY_WHITEPAPER.md`](docs/BIOMIMETIC_MEMORY_WHITEPAPER.md) 与 [`docs/BENCHMARK_REPORT.md`](docs/BENCHMARK_REPORT.md)。

### Reproducibility / 一键复现

```bash
python3 run_tests.py
python3 chat_bridge/tools/benchmark_biomimetic_suite.py
python3 chat_bridge/tools/biomimetic_cli.py --help
```

> **Scope & Honesty Note / 边界说明**：所有延迟与通过率均来自当前仓库的实测环境与真实日志回放，未引用任何未运行的外部刷分对比。0-API 规则抽取器在隐喻与反讽上的召回上限、离线巩固的 24 小时滞后等已知局限均在白皮书 Limitations 章节公开记录，欢迎对照复现与挑刺。

---

## 架构

```
                 ┌──────────────────────────────┐
  任意聊天渠道 ──▶│  bridge 层（HTTP/消息适配）    │
  （前端/IM/语音） │  chat_bridge/               │
                 └──────────────┬───────────────┘
                                ▼
                 ┌──────────────────────────────┐
                 │  人格与提示词拼装              │
                 │  dl_server/prompt_builder     │
                 └──────────────┬───────────────┘
                                ▼
        ┌──────────────────────────────────────────┐
        │  digital_life.py —— 大脑与生活           │
        │  激素 / 睡眠 / 记忆检索 / 读书 / 院子      │
        └───────┬───────────────────┬──────────────┘
                ▼                   ▼
        ┌──────────────┐    ┌──────────────┐
        │ memory.py    │    │ 本地状态文件   │
        │ SQLite 记忆库 │    │ data/*.json  │
        └──────────────┘    └──────────────┘
```

`chat_bridge/dl_server/` 里是拆出来的六个模块：

| 模块 | 职责 |
|---|---|
| `text_utils.py` | 纯文本处理：分气泡、去旁白、拟人延迟 |
| `media.py` | 图片下载、表情包打标 |
| `social.py` | 认人、别名、联系人 |
| `physiology.py` | 褪黑素、睡眠节律 |
| `prompt_builder.py` | 人格提示词拼装 |
| `http_handler.py` | HTTP 接口层 |

## 三层记忆架构（不靠黑盒云端，单文件 SQLite 搞定）

区别于把所有对话直接塞进向量库的冷冰冰 RAG，`memory.py` 将记忆拆成**情景 + 语义 + 护栏**三层，同时跑通了大库 3 万条记忆下的亚秒级混合检索：

1. **情景记忆三阶衰减（`books` 表）**：`detail`（完整对话） → `summary`（仅剩书皮梗概） → `ghost`（只剩「有点开心/委屈」的情绪残影） → 过期清理；创伤记忆 `suppressed` 白天隐身、夜间才进梦境。
2. **语义事实账本与显式覆写（`facts` 表 + `superseded_by`）**：用户的长期偏好、约定与关键身份独立存表；调用 `upsert_fact()` 写入新偏好（比如从冰美式改成只喝热茶）时，自动把旧值标为 `superseded` 并保留完整演化链 `get_fact_history()`；旧情节也可通过 `supersede_book()` 显式淘汰。
3. **混合两阶段粗筛 + BM25 长文归一 + State Gate 事实核验**：
   - 大库下先走「轻列摘要粗筛 + 转义 `LIKE` 正文救回 + 内存缓存向量候选（`_vector_candidates`，可通过 `XIAOYU_COARSE_NO_VECTOR=1` 关闭）+ 零命中字符 bigram 退回（`XIAOYU_COARSE_NO_BIGRAM=1` 可关闭）」，再只对几百条候选精算得分；
   - 引入词频饱和封顶（`max_occ=1`）与 BM25 风格长文归一化（抑制千字成长日记压制短单轮对话）；
   - 开启 `XIAOYU_STATE_GATE=1` 时，自动核对书架已读进度与当前时段，防止模型顺着对方错话顺口胡编；`read_only=True` 支持无副作用评测，`exclude_probe=True` 默认隔离探针数据。

### 独立使用记忆引擎（最小示例）

```python
from datetime import datetime
from memory import LibraryMemory

lib = LibraryMemory("life.db", user_id="demo")
old = lib.add_book("周六打算去爬山", "周末爬山计划", "开心", "2026-12-01", "你", "计划", mv=60.0)
new = lib.add_book("改期了，周日去看展", "周末改期看展", "期待", "2026-12-02", "你", "计划", mv=65.0)
lib.supersede_book(old["id"], new["id"])  # 旧计划退出正常检索

lib.upsert_fact("owner", "饮品偏好", "冰美式", category="preference")
lib.upsert_fact("owner", "饮品偏好", "热乌龙茶", category="preference")  # 自动标旧值为 superseded
print(lib.prompt_facts_block("喝什么"))
# 【记得的稳定事实（以最新为准）】
# - [偏好] owner：热乌龙茶

res = lib.retrieve("周末看展", impulse=0.0, now=datetime.now(), deep=True, read_only=True)
print([h.summary for h in res.hits])
```

### 30,000 条真实记忆挑战集基准（`lib_30000_v2.db` 冻结库，n=300）

| 组别 | 全集 R@1 | 全集 R@5 | 全集 R@25 | 低重叠切片 (262 题) R@1 | 延迟 p50 |
|---|---:|---:|---:|---:|---:|
| 旧版基线（严格只读） | 44.3% (133/300) | 69.7% | 87.0% | 43.9% (115/262) | 512.7 ms |
| **新版粗筛（含 TF 饱和）** | **80.3% (241/300)** | **90.7%** | **96.3%** | **78.2% (205/262)** | **534.1 ms** |
| 新版全扫（无粗筛对比） | 74.7% (224/300) | 89.3% | 97.0% | 72.5% (190/262) | 6468.8 ms |

> 严格只读配对 McNemar 检验：R@1 净提升 **+108 题**（胜 113 / 负 5，`p = 1.10e-27`），时延相比全扫快 **~12.1×**。

## 快速开始

```bash
pip install -r requirements.txt

# 起核心服务（默认 8000）
python chat_bridge/dl_api.py --port 8000 --db data/life.db --offline

# 起网页聊天（默认 8899）
python chat_bridge/web_ui.py --port 8899 --api http://127.0.0.1:8000
```

打开 `http://127.0.0.1:8899` 就能跟她说话。

## 接自己的渠道

自定义渠道最常用的是这两个接口：

```
POST /chat     {"message": "...", "user_id": "...", "sender": "..."}
GET  /health   {"ok": true, "service": "digital-life"}
```

完整请求字段、响应结构和错误码见 [HTTP API 契约](docs/API.md)。

**这个仓库只在本地跑核心与网页端。** 它不附带任何第三方平台的接入实现 ——
想接 IM、短视频、社交平台或语音助手，**由你自己写适配层**调用上面这两个接口；
各平台怎么登、怎么收消息、怎么发，属于你自己的事，与本项目无关，也不在本项目支持范围内。

这样做的原因：接口是稳定的，平台是易变的；把平台相关的代码留给你，
核心就不必跟着人家的接口改动而来回改。

## 关于名字和人格

这个仓库里的人名、称呼、人格文本都是**示例**。

- 她叫什么、怎么说话、把谁当主人：由你写进 `data/` 下的人格配置。
- 代码里出现的称呼只是占位，你可以换成任何你想要的。

## 让她一开口就像人：语料包 + 记忆种子

**空白起步的数字生命，第一句话注定是「你好，我是……」。** 这两个东西就是用来绕开这一点的。

### 一、语料包（`chat_bridge/persona/`）

控制「她怎么说话」：

| 文件 | 作用 |
|---|---|
| `voice.md` | 说话规则：长度、开头、结尾、什么不说、什么可以说、玩笑的分寸 |
| `samples.json` | 按**情绪**分的短语料（被损 / 接梗 / 无聊敷衍 / 安慰 / 拒绝 / 自言自语…） |

拼进提示词时只带 2 个场景、每场景 3 条，**按小时轮换**（不每轮随机，否则提示词前缀缓存失效）。

改文件不用重启，下一轮生效。

> 为什么给语料而不只是规则：只给规则她会照着规则**演**；给语料她学的是**节奏**——哪里断、哪里停、什么时候一个「嗯」就够了。

详见 [`chat_bridge/persona/README.md`](chat_bridge/persona/README.md)。

### 二、记忆种子（`chat_bridge/seed/`）

先给她一段**来之前**的经历，她才有底子说话。

```bash
python tools/import_memories.py --seed            # 导入示例经历（18 条记忆 + 4 篇日记）
python tools/import_memories.py --seed --dry-run  # 只看会写什么
python tools/import_memories.py --novel 某本书.txt  # 把一本书拆成记忆
python tools/import_memories.py --chat 聊天记录.txt # 把聊天记录拆成记忆
python tools/import_memories.py --file my.json     # 导入自己写的一段经历
```

工具幂等：同内容重复导入不会翻倍。

**记忆可以导入**——聊天记录、小说、或者自己写的一段经历，都能变成她的过去。
格式见 [`chat_bridge/seed/README.md`](chat_bridge/seed/README.md)。

三条要点：

- `status` 分 `detail` / `summary` / `ghost` 三档。**别全写 detail**，人的记忆越早越糊。
- `unresolved: 1` 表示这件事她还没想通，会一直挂在她心上。**留窟窿比给圆满更重**——有结局的经历是故事，没结局的才是经历。
- 写具体的物件，别写感受。「一个叫『乱七八糟』的文件夹」比「我很怀念他」重得多。

## 安全

- 密钥只从环境变量或 `data/*.txt` 读取，**不进仓库**（`.gitignore` 已排除）。
- 禁止使用 `git add -f` 提交本地运行账本 `memory_ledger.jsonl` 或任何 `*.jsonl` / `*.db` 运行数据（`.gitignore` 已屏蔽，包含个人记忆载荷）。
- 对外暴露网页时请务必启用登录（`web_ui.py` 自带会话登录与邀请码注册）。
- 公网部署建议加一层反向代理和 IP 白名单。

## 许可

MIT。仅供个人使用与学习；请勿用于冒充真人、骚扰或任何违法用途。
