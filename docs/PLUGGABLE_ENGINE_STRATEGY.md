# 可插拔仿生记忆引擎：产品定位、生态切入策略与反过拟合宣言

> **战略背景**：暂停重展示 UI，把「小鱼」沉淀的 0-API 仿生记忆内核抽离为**可插拔通用引擎**，同时正面承接今天两份真打脸红队审计（真实数据 4.55% Precision、7/7 短实体泄漏、80% Lint 误报、30 天冷路径 14 个地雷），把伤疤锻造成开源界最硬的信任护城河。

---

## 一、正面硬刚 Mem0 / Zep (Graphiti) / Letta / OpenFish：为什么拔掉他们换你？

站在一个已经在用 OpenClaw / LangGraph / SillyTavern / 个人聊天 Bot 的开发者视角看，市场不缺「又一个向量检索包装器」。开发者愿意花 10 分钟拔掉 Mem0/Zep、插上你的引擎，只可能因为以下 **3 个在 10 分钟内能亲眼见效的硬差异化卖点**：

### 1.1 三个不可替代的硬差异化卖点（全部必须 10 分钟可验证）

1. **零图库单文件 SQLite + 0-API 写路径 + 静态前缀 KV Cache 省钱引擎**
   - **痛点**：Mem0 写一条调一次 LLM，Zep 要起 Neo4j/FalkorDB + 调 LLM 抽图谱，OpenClaw 靠裸 Markdown（`MEMORY.md` + `memory/YYYY-MM-DD.md`）跑满一个月直接把上下文撑爆。
   - **10 分钟体感**：`pip install` 后零外部服务启动，跑完 50 轮对话，开发者打开计费日志直接看到两行硬数字——**写入额外云端 API 调用 = 0**，且动态记忆严格锁死在 System Prompt 尾部 ≤ 450 字预算内，**KV Prefix Cache 命中率从 <10% 拉到 60%+**。
2. **生产级「记忆卫生层」（反自回声 / 反软遗忘复活 / 原话立场防滑跪）**
   - **痛点**：商用框架只管「怎么存进去、怎么搜出来」，完全不管长期跑 30 天后的**记忆腐烂（Memory Rot）**：Bot 反复复读自己的旧回复、被删/软遗忘的记忆从关联边偷偷复活、用户随口一句玩笑就把第 1 天的核心事实覆写掉。
   - **10 分钟体感**：内置三道硬护栏——`opinions` 原话硬锚账本（抗煤气灯变脸）、6h 状态/口头禅冷却（止住复读机）、来源隔离与严格单调衰减状态机（软遗忘永不从冷路径复活，降级旧记忆不刷新 `last_accessed` 顶掉新记忆）。
3. **无数字情绪余波 + 0-API 低能输入沉默闸门（Persona Guardrails）**
   - **痛点**：接了 Mem0/Zep 的 Bot 依然是「被骂完下一秒换话题就满血微笑」「收到一个『哦』就热情追问有什么可以帮你」的塑料助手。
   - **10 分钟体感**：插上引擎自带 `attention_gate`（对「哦/嗯/在吗」直接返回 `[SKIP]` 省掉整轮云端 API）和无数字情绪余波注入（骂完换话题依然冷淡 2–3 轮），角色扮演与个人陪伴的「活人感」肉眼可见拉升一档。

### 1.2 三个听起来很酷、但开发者根本不在乎的「假卖点」（立刻从 Core 砍掉！）

| 假卖点 | 为什么会劝退 95% 的外部开发者 | 正确处置 |
|---|---|---|
| **1. `HORMONE` 拟真内分泌方程**（皮质醇 / 褪黑素 / 多巴胺数值模拟） | 开发者要的是「深夜话短、被骂冷两轮」的行为结果，不是在 README 里看你推导生物激素微分方程。一上来大讲激素，极易被贴上「民科/过度设计」标签，30 秒关闭页面。 | **从 Core 移除**；Core 只暴露极简的 `mood_residue` 与 `energy_budget` 状态钩子，激素仿真降级为独立的 `examples/xiaoyu-hormone-plugin` 可选插件。 |
| **2. 夜间做梦 / 写日记 / 院子种薄荷 / 井字棋 `life_loop`** | 这是「小鱼」这个具体产品的角色世界观（类似 OpenFish 的整套个人 Harness），不是通用记忆引擎。把它们塞进内核，等于逼着做科研助手或 SillyTavern 角色的开发者跟着你种薄荷。 | **彻底剥离**；Core 只提供通用的 `consolidate_offline()` 夜间压缩/遗忘回调接口，做梦与院子留在小鱼宿主应用层。 |
| **3. 程序化画布涂鸦 + 本地 TTS / RVC 语音** | 与记忆内核零耦合，强行打包只会把 Python 依赖树撑爆（PyTorch / 音频编解码），让 `pip install` 变成安装地狱。 | **彻底剥离**，不在记忆引擎仓库出现一行音视频/画布代码。 |

---

## 二、目标生态优先级、接入形态对比与 MVP 边界

### 2.1 三种接入形态冷酷对比

| 接入形态 | 开发者接入门槛 | 10 分钟「Aha!」体感 | 目标人群 | 维护负担 |
|---|---|---|---|---|
| **OpenAI-Compatible Memory Proxy**（本地 HTTP 代理 `localhost:8765/v1`） | **最低（0 行代码）**：只改客户端的 `Base URL` | **最强**：立刻自动接管静态前缀重排、KV Cache 优化、450 字尾部注入、沉默闸门与记忆落盘 | SillyTavern 玩家、个人微信/QQ/Telegram Bot、OpenFish/开源聊天前端 | 中（需兼容 streaming / tool_calls 透传） |
| **MCP Server**（本地 stdio / SSE） | **很低（改 5 行 JSON 配置）** | **中强**：5 分钟替 OpenClaw / Claude Desktop / Cursor 接管长期记忆，但无法直接接管宿主 Prompt 前缀重排 | OpenClaw（替代臃肿的裸 `MEMORY.md`）、MCP 生态个人 Agent 用户 | 低（工具接口极稳） |
| **Python SDK**（含 LangGraph `BaseStore` 适配器） | **中（写 5–10 行集成代码）** | **强（可控性最高）**：开发者完全掌控 Prompt 拼装、双账本与 0-API 写路径 | LangGraph / 自研 Python Agent 工程师、学术复现用户 | **最低**（纯 Python + SQLite，零网络协议包袱） |

### 2.2 最值得优先插进的 Top 3 目标生态 & Phase 1 → 3 路线

1. **Phase 1（第 1–2 周）：Python Core SDK + LangGraph `BaseStore` 适配器（打地基）**
   - **生态切入点**：LangGraph 工程师想摆脱 Mem0/Zep 的图库运维与写路径 API 账单；直接提供一个符合 `BaseStore`（`put / get / search / delete`）的零依赖 SQLite 后端 + `build_context(budget_chars=450)` 门面。
   - **为什么放第一**：Proxy 和 MCP Server 都只是 Core SDK 的薄壳；先逼自己把 Core API 削到 5 个函数以内，绝不会长出耦合怪胎。
2. **Phase 2（第 3–4 周）：OpenAI-Compatible Memory Proxy（打爆 SillyTavern & 个人伴侣 Bot 破圈）**
   - **生态切入点**：SillyTavern 拥有全网最庞大的长周期角色扮演/数字陪伴用户群，原生支持自定义 `OpenAI-compatible` 代理地址。用户无需懂 Python，填上本地代理地址就能 0 代码获得「静态前缀省钱 + 反复读 + 情绪余波 + 反煤气灯」。
3. **Phase 3（第 5–6 周）：MCP Server（收割 OpenClaw / OpenFish / 个人 Agent 生态）**
   - **生态切入点**：OpenClaw 默认用 `USER.md` / `MEMORY.md` / `memory/YYYY-MM-DD.md` 裸文本存记忆，长期使用必然面临膨胀、冲突覆盖与无软遗忘治理；提供 4 个极简 MCP 工具（`mem_recall`, `mem_record_opinion`, `mem_soft_forget`, `mem_audit_stats`）精准补齐其短板。

### 2.3 严格 MVP 边界（防过度工程）

**Core Engine MVP 只暴露 5 个公开接口**：
1. `ingest(turn: Turn) -> IngestReceipt`（0-API 写入、来源标记、冷却记录）
2. `assemble_tail(speaker_id, user_text, budget_chars=450) -> TailContext`（`<5ms` 返回动态尾部块 + 命中的 `book_ids`，绝不触碰静态前缀）
3. `gate(turn: Turn) -> Literal['llm', 'minimal', 'skip']`（0-API 注意力与沉默闸门）
4. `soft_forget(memory_id, reason) -> None`（透明软遗忘，强制隔离热/冷双路径，永不复活）
5. `consolidate_offline(local_llm_fn=None) -> ConsolidationReport`（离线艾宾浩斯分层、压缩与印象卡刷新）

**MVP 明确禁止开发清单（DO NOT BUILD）**：
- 禁止内置 Web Dashboard / 炫酷知识图谱可视化前端；
- 禁止内置 `HORMONE`、画布、语音、种菜、小游戏；
- 禁止接入 Neo4j / Qdrant / Redis 等任何需要 Docker Compose 才能跑起来的外部中间件；
- 禁止在 Core 写路径里硬编码任何云端 LLM API 调用。

---

## 三、反过拟合宣言（Anti-Overfitting Manifesto）：把今天的真打脸做成最强开源护城河

几乎所有商业记忆框架的 GitHub README 都在贴「93% LoCoMo 刷分截图」，却绝口不提这些分数是在合成英文对话和放行 63% 错答的宽松裁判下刷出来的。**你们今天敢把「自测 100% → 真实对话 4.55% Precision」和「30 天冷路径 14 个地雷」摊开在阳光下，反而会成为全开源社区最罕见、最值得工程师信任的差异化标签。**

### 3.1 可直接放进开源仓库的宣言正文（`docs/ANTI_OVERFITTING_MANIFESTO.md`）

> **我们拒绝拿自己写的 50 道理想测试题宣称 100% 准确率。**
> 2026 年 12 月 19 日，我们把自测 100% 通过的规则抽取器与 11 模块记忆栈，直接丢进连续 53 天积累的 1,865 条真实中文人类对话和 30 天冷路径连续回放里，得到了四记响亮的耳光：
> 1. 纯正则双时态抽取器在真实口语上的 Precision 跌到 **4.55%**；
> 2. `is_grounded` 实体校验在 1–2 字中文短实体上 **7/7 全部漏穿**；
> 3. `persona_lint` v2 告警在生产真实分布上产生了 **80% 误报率**；
> 4. 30 天冷路径连续模拟炸出 **14 个隐藏地雷**（软遗忘记忆经海马体/梦境联想边复活、降级旧记忆刷新 `last_accessed` 反超新记忆、同名主体覆盖 Day-1 过敏锚点、`opinion_drift` 产生 **85.7% 误配对**）。
>
> **我们选择公开这四份惨败数据，而不是删掉重跑合成测试集。** 任何记忆引擎只有在真实长周期脏数据里活下来，才有资格进入生产。

### 3.2 公开红队审计「修复前 vs 修复后」对照表模板

| 审计项 | 真实暴露数据（2026-12-19 审计） | 根因定位 | P0/P1 修复后复测结果 | 放行门槛（Hard Gate） |
|---|---|---|---|---|
| 双时态抽取器真实 Precision（1,865 条人类对话） | **4.55%**（自测 50 题为 100%） | 正则对中文口语/反讽/无主语句严重过拟合 | `[TBD: P0/P1 修复后复测回填]` | 真实抽样 200 条人工盲审 Precision ≥ 85% |
| `is_grounded` 1–2 字中文短实体泄漏 | **7/7 漏穿（100% 泄漏）** | 短子串在中文日常句子里高频偶发命中 | `[TBD: P0/P1 修复后复测回填]` | 短实体边界测试泄漏率 = 0/20 |
| `persona_lint` v2 真实生产告警误报率 | **80% FP** | 默认阈值与部分规则未按生产真实语料分布收口 | `[TBD: P0/P1 修复后复测回填]` | 真实 500 条抽检告警 FP ≤ 10% |
| 30 天冷路径模拟地雷（含软遗忘复活 / 旧书反超 / 过敏锚点覆盖） | **14 个地雷** | 联想边未过滤 `suppressed` 状态、降级写回刷新了访问时间、主体未做复合键消歧 | `[TBD: P0/P1 修复后复测回填]` | 30 天连续回放 P0 状态机不变量违例 = **0** |
| `opinion_drift` 立场配对误配率 | **85.7% 误配对** | 浅层关键词重合把不同话题的原话硬配成「观点反转」 | `[TBD: P0/P1 修复后复测回填]` | 真实抽样误配率 ≤ 10% |

### 3.3 开源仓库后续每一个 PR 必须遵守的 5 条铁律

1. **自造测试集禁令**：开发者自己手写的单元测试只证明「代码没语法错」，**绝不允许**作为 Precision/Recall 指标写进 README 或 Release Note；所有质量数字必须来自真实长周期语料或盲标集。
2. **不变量先行（Invariant-First CI）**：软遗忘永不复活、降级不刷新 `last_accessed`、高危关系锚点（如过敏/禁忌）禁止被弱匹配覆写——全部写成 30 天加速回放的状态机硬断言，任一违例直接红灯阻塞合并。
3. **裁判先过金丝雀闸门**：任何引入 LLM-as-a-Judge 的评测 PR，必须先通过 Fail-Closed 金丝雀投毒闸门（已知错答误放行率 FPR ≤ 10%），否则禁止出分。
4. **热路径 0-API 与 `<5ms` 硬预算守卫**：任何 PR 若在 `ingest` 或 `assemble_tail` 引入云端 LLM 调用、外部图库依赖或导致 P95 > 5ms，自动打回。
5. **每月公开一次「最惨失效榜」**：在仓库 `docs/audits/` 按月归档真实线上抽检的 Top 5 误报与漏检样本——**敢持续自曝其短的记忆引擎，才是开发者敢托付生产数据的记忆引擎。**
