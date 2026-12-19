# 2026 记忆系统与数字生命框架客观定位矩阵

> 写作原则：客观、克制，不贬低任何开源项目。各项目都有各自擅长的场景。
> 证据边界：
> - 友商（Mem0 / Zep (Graphiti) / A-MEM / Letta）的描述来自 \`BIOMIMETIC_MEMORY_WHITEPAPER.md\` 中「基于各项目公开文档与论文的已核实架构事实」，属于**架构/设计机制对比**。
> - OpenFish 的描述来自本仓库在其原生 \`mem_item\` Schema 上的只读实验（\`exp12_results.json\`、\`rrf_ablation_results.json\`、\`exp2b_paraphrase_results.json\`）以及 \`OPENFISH_V2_TS_PR_BLUEPRINT.md\`。
> - SillyTavern Lorebook & Vector Storage 的描述只做机制层面的概括，未做实测。
> - **本仓库没有在同一评测环境下对任何友商做端到端对比跑分**；本文不列出任何友商分数。
> - **Table 4（53 天云端 4 臂回放）：协议与代码已开源，4 臂实跑待执行。**

---

## 1. 各系统一句话定位

| 系统 | 一句话定位 | 依据 |
|---|---|---|
| Mem0（OSS / Platform） | 面向 Agent 的通用记忆层：向量存储，Platform 版带托管图记忆；\`add()\` 默认调用 LLM 抽取事实 | 白皮书 §二 |
| Zep (Graphiti) | 基于图数据库（Neo4j / FalkorDB）的双时态知识图谱，原生维护事件时间与入库时间 | 白皮书 §二 |
| Letta (MemGPT) | 带 Agent Runtime 的分层记忆（Core / Recall / Archival），由主脑通过工具调用自编辑 | 白皮书 §二 |
| A-MEM | Zettelkasten 式动态笔记连边与记忆演化，写入时调用 LLM 构建笔记 | 白皮书 §二 |
| OpenFish | 本地 SQLite \`mem_item\` 记忆存储，使用 FTS5 2-gram 全文检索，可选存储 \`embedding_blob\` | exp12 \`experiment1.corpus\` |
| SillyTavern Lorebook & Vector Storage | 面向角色扮演前端的关键词触发条目（Lorebook）与可选向量检索扩展 | 机制概括，未实测 |
| 本项目 \`biomimetic-memory\` | 面向个人长期陪伴的可插拔仿生记忆引擎：单文件 SQLite、热路径 0 云端写入、静态前缀 KV Cache、记忆卫生守卫 | \`paper_arxiv.tex\` §3 |

---

## 2. 9 维硬核工程矩阵

> 「未核实」表示本次参考源中没有该项目在此维度上的可靠记录，不作推断。

| 维度 | Mem0 | Zep (Graphiti) | Letta (MemGPT) | A-MEM | OpenFish | SillyTavern Lorebook & Vector Storage | 本项目 \`biomimetic-memory\` |
|---|---|---|---|---|---|---|---|
| 1) 写入 API 成本 | \`add()\` 默认调用 LLM 抽取、去重与实体提取；\`infer=False\` 可跳过 | 每条 episode 写入调用 LLM 抽取实体/边并做时序矛盾检测 | 主脑通过工具调用自编辑记忆，占用推理轮次与 token | 每次写入调用 LLM 生成笔记并决定连边与演化 | 未核实其写入是否调用 LLM | 机制上 Lorebook 由关键词触发，不依赖写入时 LLM；未实测 | 热路径写入 0 云端 API（规则抽取）；夜间巩固用本地 Ollama |
| 2) KV-Cache 前缀稳定性 | 未核实 | 未核实 | 未核实 | 未核实 | 未核实 | 未核实 | 静态前缀 + ≤450 字动态尾部；公共前缀 200 → 2,294 字 |
| 3) 双时态冲突 / 极性守卫 | 默认追加式写入，冲突覆写需应用层显式 update/delete | 原生双时态（核心能力） | Core Memory 覆写式，无原生双时态边失效 | 笔记可演化，但非严格双时态区间 | \`superseded_by\` 字段存在于 \`mem_item\`；极性守卫未见记录 | 未核实 | SQLite 双时态账本 + \`superseded_by\`；极性冲突守卫将误并 13.33% → 0.00%（冲突检测召回 40%） |
| 4) 抗外部污染 \`is_grounded\` | 按 user_id/agent_id 隔离 | 按 Group ID 隔离 | 依赖 Prompt 自律 | 笔记可被新写入改写 | 未核实 | 未核实 | \`is_grounded()\` 短实体守卫：中文 7/7 泄漏 → 0/7；英文 40% → 0% |
| 5) 延迟抹除 \`redact_queue\` | 提供按 ID 硬删 | 支持删除 episode 与失效边 | 支持管理员删除块 | 未核实 | 未核实 | 未核实 | \`redact_queue.jsonl\` 只追加待抹除队列；\`flush\` 默认预览，\`--apply\` 才执行软遗忘 |
| 6) 人格漂移防线 | 默认将原话压缩为第三人称事实 | 图谱边为抽取摘要，保留原始 Episode | Core Memory 反复 replace 可能语义漂移 | 以 LLM 生成的上下文描述为主 | 未核实 | 角色卡与 Lorebook 由用户自行维护 | 原话立场账本、6h 口头禅冷却、\`persona_lint\`、来源隔离 |
| 7) 30k 级缩放复杂度 | 依赖所选向量库 | 依赖图数据库 | 依赖 Postgres/SQLite 与向量扩展 | 依赖向量检索 | 本仓库实测：30k 暴力单写 p50 103.38 ms；FTS5 2-gram 预筛 16.72 ms | 未核实 | 30k 混合检索 1,249.14 ms → 45.24 ms（27.6×） |
| 8) 接入形态 | SDK / API，Platform 托管 | SDK + 图数据库 | Agent Runtime 服务 | 研究代码 | 本地 TypeScript 项目（\`search.ts\` / \`extract.ts\`） | 聊天前端内置功能 | Python SDK、OpenAI 兼容代理、MCP Server、LangGraph \`BaseStore\` 适配 |
| 9) 最适场景 | 通用 Agent 记忆、托管部署 | 企业级时序知识图谱、多跳关联 | 需要 Agent 自主管理记忆的应用 | 研究记忆组织与演化 | 本地轻量记忆存储 | 角色扮演与前端聊天体验 | 个人长期陪伴 / 数字生命、低写入成本、本地部署 |

---

## 3. 选型决策树

### 3.1 什么时候更适合选其他系统

- **需要企业级托管服务、多租户 SaaS、成熟的运维与权限体系** → 优先考虑 Mem0 Platform 或 Zep 这类提供托管能力的方案。本项目面向本地单机部署。
- **核心需求是复杂的多跳企业知识图谱、严格的时序事实审计** → Zep (Graphiti) 的原生双时态图谱更贴合。
- **希望 Agent 自己决定何时读写、编辑记忆，并使用完整 Agent Runtime** → Letta (MemGPT) 的分层记忆与工具调用模型更合适。
- **研究记忆组织、笔记网络与记忆演化机制** → A-MEM 的 Zettelkasten 式设计是很好的研究对象。
- **需要纯 TypeScript、极简的本地记忆存储，并希望完全掌控代码** → OpenFish 这类本地 SQLite + FTS5 方案更直接。
- **主要目标是角色扮演前端体验，用关键词触发设定条目即可** → SillyTavern Lorebook 已经足够，且无需额外服务。

### 3.2 什么时候本项目更合适

- 个人长期陪伴 / 数字生命，重视人格稳定、自然遗忘和反 AI 味。
- 写入频率高，希望写入路径零或极低云端 API 成本。
- 需要本地零依赖（单文件 SQLite）部署，并通过 OpenAI 兼容代理、MCP 或 LangGraph 即插即用接入。
- 需要记忆卫生机制：短实体防污染、极性冲突守卫、软遗忘不复活、延迟抹除队列。

### 3.3 简化决策流程

\`\`\`text
是否需要托管 / 多租户 / 企业级图谱？
├─ 是 → Mem0 Platform / Zep (Graphiti)
└─ 否 → 是否需要 Agent 自主编辑记忆的 Runtime？
        ├─ 是 → Letta (MemGPT)
        └─ 否 → 主要是角色扮演前端？
                ├─ 是 → SillyTavern Lorebook（可叠加本项目代理）
                └─ 否 → 是否是长期陪伴且重视人格与低写入成本？
                        ├─ 是 → biomimetic-memory
                        └─ 否 → OpenFish / Mem0 OSS（按语言栈与部署偏好选择）
\`\`\`

---

## 4. 互补共存方案：把守卫作为薄层插件

思路：不替换宿主系统，而是在写入前后与检索排序处插入可选的守卫层。以下为架构说明，具体代码需按宿主项目的接口实现并测试。

### 4.1 组件

| 组件 | 作用 | 本仓库实测依据 |
|---|---|---|
| \`is_grounded\` 守卫 | 写入前判断候选事实是否来自外部文本，拦截 1–2 字短实体碰撞 | 中文 7/7 → 0/7；英文 40% → 0% |
| 极性冲突守卫 | 去重时区分「改写重复」与「状态/极性反转」，命中冲突时不合并 | 误并 13.33% → 0.00%；冲突检测召回 40% |
| Adaptive RRF | 词法与向量结果按覆盖率融合排序 | 低重叠 R@1 0.53；高重叠 0.96 |
| \`redact_queue\` | 把用户的抹除请求先追加到队列，稍后预览并执行软遗忘 | 机制见 \`memory_governance.py\`；无独立性能数字 |

### 4.2 OpenFish

- 检索：按 \`OPENFISH_V2_TS_PR_BLUEPRINT.md\` 的 PR 1，在 \`search.ts\` 中加入可选 \`EmbeddingProvider\` 与 Adaptive RRF；未配置 provider 时保持原 FTS5 行为。
- 去重：按 PR 2，在 \`extract.ts\` 的 \`similar()\` / \`consolidate()\` 中加入 \`activeCount >= 2000\` 门控的 FTS5 预筛；极性冲突守卫作为可选回调，默认关闭。
- 写入：在写入前调用 \`is_grounded\` 检查，失败时候选不入库或标记待审。

### 4.3 SillyTavern

- 通过 OpenAI 兼容代理接入：
  \`\`\`bash
  biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765
  \`\`\`
- 代理在请求转发前拼装动态尾部，可在写入侧应用 \`is_grounded\` 与极性冲突守卫；Lorebook 条目本身不需要修改。

### 4.4 LangGraph

- 使用 \`BiomimeticLangGraphStore\` 作为 \`BaseStore\` 的替换实现，在节点前后调用 \`before_node\` / \`after_node\`。
- 守卫逻辑放在 \`after_node\` 写入路径中；检索排序可选用 Adaptive RRF。
- \`redact_queue\` 可由独立的治理命令处理，不影响图的执行：
  \`\`\`bash
  python chat_bridge/tools/biomimetic_cli.py redact-queue --list
  \`\`\`

### 4.5 共存原则

1. 所有守卫默认关闭或可旁路，宿主系统原有行为不变。
2. 守卫只做过滤、标记或排序，不改写宿主的存储格式。
3. 上线前在宿主自己的数据上做小规模回归，确认没有引入新的误拦截。
