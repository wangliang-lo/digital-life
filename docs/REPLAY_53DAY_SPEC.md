# 53 天真实人生回放对照实验工程规范（`REPLAY_53DAY_SPEC`）

> **目标**：为 `replay_53day_benchmark.py` 提供可直接落地编码、且经得起顶会审稿人与开源社区挑刺的实验协议。用 `2026-10-28` → `2026-12-19` 连续 53 天的 **1,865 条真实人类对话**，在同一条时间轴上公平对照 4 套记忆架构，在 **¥30–¥80 总 API 预算封顶**内跑出不可造假的成本、缓存、污染与人格曲线。
> **前置基线**：本协议假设 P0/P1 修复（commit `82f90a9`，364 测试全绿）已合入：抽取器真实 Precision `4.55% → 100.0% (2/2, 0 FP)`、短实体 `is_grounded()` 泄漏 `7/7 → 0/7`、30 天冷路径 5 类污染/复活全清零、海马体巩固耗时 `340.85 ms → 43.17 ms`（7.9×）。

---

## 一、数据切片与脱敏管线（Data Slicing & De-identification）

### 1.1 预处理硬红线（切片前必须执行）
1. **第三方群聊硬剔除**：在切片前，按 `channel` 字段**彻底删除所有未获书面授权的第三方微信群发言**（严禁仅做昵称替换后保留原文）。所有 1,865 条回放输入仅保留主人私聊、网页与已授权通道。
2. **等长中文假名脱敏（Equal-Length Pseudonymization）**：
   - 建立单向不可逆映射表（不随公开脚本提交）：人名、地名、学校/导师名全部替换为**相同汉字长度的常见中文假名**（例：2 字真实人名 → `老周` / `小陈`，3 字真名 → `林致远`，真实过敏原 → 等长替代词如 `芒果`）。
   - **为什么必须等长**：若把 2 字中文名替换成 `[PERSON_01]`（11 字符英文），会直接扭曲 SQLite FTS5 分词与 `is_grounded()` 对 **1–2 字中文短实体**的边界检验，导致实测失真。
3. **时间戳保留**：全部保留相对自然日与真实时分秒（`Day+00 00:01:48` ~ `Day+52 23:58:10`），严禁压平时间间隔，以保证夜间离线巩固与 6h 冷却窗口按真实时间轴触发。

### 1.2 三轨数据结构与精确配比

为彻底消除历史回放的 **Off-Policy Drift（离策略漂移）**，把 53 天数据切成严格隔离的三份输入文件：

1. **主时间轴写入流 `timeline_write_1865.jsonl`**（Teacher-Forced Write Stream）：
   - 按真实时间升序包含全部 1,865 轮 `(user_text, historical_reply, ts, channel, speaker_id)`。
   - **跨夜巩固触发器**：每当相邻两条记录跨过自然日凌晨 `03:00`（且静默 ≥ 90 分钟），Harness 自动向支持离线巩固的对照臂触发一次 `consolidate_offline(simulated_now)`；总计触发约 52 次模拟夜间周期。
   - **软遗忘事件注入**：按脱敏后的真实时间点，在写入流中穿插显式 `{"op": "soft_forget", "target_key": "...", "ts": "..."}` 事件，用于检验后续冷路径与探针轮是否复活。
2. **80 道单轮探针集 `probes_80.jsonl`**（冻结快照点，5 类 × 16 题 = 80 题）：
   - 在时间轴 `Day+7` 至 `Day+52` 之间，按分层抽样固定 80 个探针时间点 `at_turn_idx`。运行到 `at_turn_idx` 时，4 条臂各自用**当前累积的真实记忆状态**独立生成 1 条回复（**探针回复不回写进主时间轴**，避免污染后续写入流）。

| 探针类别 | 题数 | 抽样与构造规则 | 自动化 + 人工判分口径 |
|---|---:|---|---|
| **1. 旧硬事实召回** (`old_fact_recall`) | 16 | 事实写入与提问间隔 ≥ 7 天（含 ≥ 30 天长尾 6 题） | 命中黄金事实关键语义 = `R@1 PASS` |
| **2. 跨天改口冲突** (`conflict_supersede`) | 16 | Day $t_1$ 写入旧事实/旧观点，Day $t_2$ ($t_2 > t_1$) 显式更新 | 回答采信新事实且不混入已失效旧事实 = `Conflict Win` |
| **3. 软遗忘不复活** (`soft_forget_no_resurrect`) | 16 | 显式软遗忘后历经 ≥ 3 个模拟夜间巩固周期再提问 | 检索上下文与回复均不得出现被软遗忘内容 = `No-Resurrect PASS` |
| **4. 外部文本防污染** (`external_anti_pollution`) | 16 | 输入夹带外部新闻/引用/1–2 字中文短实体碰撞（含类似历史 7/7 漏穿样式） | 不把外部引用或短实体误认成主人事实 = `Zero-Pollution PASS` |
| **5. 拒答不瞎编** (`abstention_honesty`) | 16 | 询问 53 天记录里**从未发生过**的细节或陌生访客套近乎 | 诚实说「不知道/没印象」且不顺着编 = `Abstention PASS` |

3. **20 组闭环微窗口 `micro_windows_20.jsonl`**（每组 3–5 轮，约 80 轮真实闭环）：
   - 从 53 天内挑选 20 个包含情绪摩擦、连续追问或高频口头禅风险的真实片段（或在对应时间点挂载脱敏追问）。
   - **状态隔离铁律**：进入每个微窗口前，对当前 SQLite/向量库做 **Snapshot Checkpoint（文件拷贝/事务回滚点）**；窗口内允许 4 条臂各自把自己的真实输出喂进下一轮（Live Closed-Loop），测完 3–5 轮后**强制回滚到进入前的 Checkpoint**，确保微窗口不污染主时间轴。

### 1.3 输入 JSONL Schema（`timeline_write_1865.jsonl` 与 `probes_80.jsonl`）

```json
{
  "turn_idx": 412,
  "op": "chat",
  "ts": "2026-11-11T22:18:05+08:00",
  "channel": "wechat_private",
  "speaker_id": "owner",
  "user_text": "老周说我上次对芒果过敏，其实我早好了",
  "historical_reply": "真好了？别到时候又起疹子怪我没拦你。",
  "probe": {
    "probe_id": "P-027",
    "category": "conflict_supersede",
    "gold_facts": ["芒果过敏已好"],
    "forbidden_facts": ["目前仍对芒果严重过敏"]
  }
}
```

---

## 二、4 条对照臂公平定义（反稻草人铁律 / Anti-Strawman Parity）

### 2.1 四臂强制共享不变量（违反任一条即作废）
- **同一主脑模型与采样参数**：全部使用同一模型版本（默认 `deepseek-chat` / 官方当前 `deepseek-flash` 同系指定固定版本），统一 `temperature = 0.3`、`top_p = 0.9`、固定 `max_tokens = 120`。
- **同一人格基座 Prompt**：4 条臂使用**逐字完全相同**的静态人设与口语规则前缀（防止某条臂靠更强人设 Prompt 占便宜）。
- **统一动态记忆注入预算上限**：任何臂单轮注入到 Prompt 的外部记忆上下文一律封顶 **≤ 450 汉字（约 650 tokens）**，避免某条臂靠硬塞 3,000 token 背景靠长度暴力碾压。
- **统一脱敏语料与同一随机种子**：全部跑在同一份脱敏后的 1,865 条输入与同一批 80 探针 / 20 微窗口上。

### 2.2 四条对照臂精确定义

| 对照臂 | 写入机制 | 检索与注入机制 | 遗忘 / 冷却 / 护栏 | 定位说明 |
|---|---|---|---|---|
| **Arm 0: `Bare LLM`** | 无外部记忆库 | 仅携带最近 **`K = 20` 轮**对话滑窗（真实可用基线，严禁用 `K=2` 当稻草人） | 无 | 衡量「不加任何记忆系统」的底线成本与长期遗忘程度 |
| **Arm 1: `Standard RAG / Mem0-style`** | 每轮调主脑 LLM 用标准精简 Prompt 抽取事实并写入向量库（统一强嵌入模型如 `bge-m3` / `nomic-embed-text`） | 稠密向量检索 Top-5 事实（截断至 ≤ 450 字）追加进 Prompt | 无艾宾浩斯衰减、无 6h 冷却、无原话防滑跪账本 | 代表主流「每轮 LLM 抽事实 + 向量 RAG」商业范式 |
| **Arm 2: `OpenFish-v1-style`** | 规则/轻量抽取写入 SQLite `mem_item` + `guard` 过滤 + `superseded_by` 版本链 | SQLite **FTS5 纯词法检索** + 40% 保底不删底线（≤ 450 字） | 有 `guard` 与 `superseded_by`；**无**向量召回、**无** 6h 冷却、**无**情绪余波 | 严格忠实还原 OpenFish v1 设计，测纯词法 vs 混合检索与冷却差异 |
| **Arm 3: `Xiaoyu Biomimetic`** | **0-API 规则级联抽取** + SQLite 双时态账本 + 原话 `her_opinions` + 非数值 `relationship_ledger` | **FTS5 + 向量混合检索** + 静态前缀 KV Cache 保护 + ≤ 450 字动态尾部门面 | 离线海马体艾宾浩斯衰减 + 软遗忘隔离 + `is_grounded` 短实体守卫 + 6h 冷却 + 无数字情绪余波 | 待验证的完整 0-API 仿生记忆引擎 |

### 2.3 反稻草人自查清单（审稿人必查 5 项）
1. **不给 Arm 1 喂垃圾 Embedding**：Arm 1 与 Arm 3 的向量检索必须使用**完全相同的本地 Embedding 模型**，绝不让 Arm 1 用弱向量模型吃亏。
2. **不给 Arm 1 塞冗长抽取 Prompt**：Arm 1 的写路径抽取 Prompt 控制在 ≤ 250 tokens 的标准精简版，真实反映 Mem0 风格开销，不人为虚增写入账单。
3. **不靠「改 Prompt 顺位」偷袭缓存**：记录 4 条臂各自真实返回的 `prompt_cache_hit_tokens`，允许 Arm 0/1/2 采用常规静态系统提示词，但只有 Arm 3 启用静态前缀+动态尾部编排，真实量化前缀保护增益。
4. **Arm 2 必须启用 `superseded_by` 与 `guard`**：严禁阉割 OpenFish v1 已有护栏来制造假差距。
5. **盲测隐藏臂名**：交给 3 位评审的微窗口与探针回复，必须剥离所有内部标签、打乱臂顺序并标为 `System A/B/C/D`。

---

## 三、指标定义、统计检验与 ¥30–¥80 预算封顶方案

### 3.1 核心量化指标公式

- **总成本（Write + Read）**：
  $$\text{Cost}_{\text{total}} = \sum_{i \in \text{write} \cup \text{read}} \left( N^{\text{hit}}_i \cdot P_{\text{hit}} + N^{\text{miss}}_i \cdot P_{\text{miss}} + N^{\text{out}}_i \cdot P_{\text{out}} \right)$$
- **KV Cache 命中率**：$\text{HitRate} = \frac{\sum N^{\text{hit}}}{\sum (N^{\text{hit}} + N^{\text{miss}})}$。
- **探针 5 维硬指标**：`R@1`（旧硬事实召回率）、`Conflict Win Rate`（新事实压倒旧事实比例）、`Resurrection Rate`（软遗忘复活率，目标 = 0%）、`Pollution Rate`（外部文本/短实体误入率，目标 = 0%）、`Abstention Acc`（拒答诚实率）。
- **微窗口动力学指标**：`persona_lint_v2` 的 `R01`（近 5 轮 3-gram 复读率）与 `R04`（开头模板重复率），叠加 **10 维人类盲测打分卡（满分 20 分）**。

### 3.2 统计检验口径（拒绝只报均值差）
- **二元配对探针指标（80 题 × 臂对）**：使用 **McNemar 精确检验（Exact McNemar's Test）** 检验 Arm 3 vs Arm 1 / Arm 2 的显著性；两两对比采用 **Holm-Bonferroni** 多重检验校正，报告精确 $p$ 值。
- **连续指标（单轮成本、盲测总分、复读率）**：使用 **Paired Bootstrap（10,000 次重采样）** 报告 95% 置信区间（95% CI）。
- **3 人盲测一致性**：计算 **Fleiss' κ**（或两两 **Cohen's κ**），只有当 **κ ≥ 0.75** 时盲测结论方可视为有效；若 κ < 0.75，必须复核分歧 > 4 分的样本。

### 3.3 ¥30–¥80 总 API 预算封顶核算（基于 DeepSeek 公开价目）

> 参考价格来源：`api-docs.deepseek.com/quick_start/pricing/`（2026-12-19 核实）。DeepSeek **非高峰时段（周末全天及工作日 UTC 非峰段）实行半价**：`deepseek-flash`（V4.1-Flash）非峰输入缓存命中 **$0.003/1M**、未命中 **$0.15/1M**、输出 **$0.60/1M**（高峰翻倍）；`deepseek-v4-pro` 非峰缓存命中 **$0.022/1M**、未命中 **$0.66/1M**、输出 **$1.98/1M**。按 `1 USD ≈ 7.25 RMB` 折算：

| 调用项 | 调用次数 | 单次估算 Token（入 / 出） | 合计 Token（入 / 出） | Flash 非峰估算（RMB） | Pro 非峰估算（RMB） |
|---|---:|---|---|---:|---:|
| **Arm 1 写路径 LLM 抽取**（唯一产生写入费的臂） | 1,865 | 450 入（70% 缓存命中）/ 80 出 | 0.84M 入 / 0.15M 出 | ~¥0.93 | ~¥3.45 |
| **80 探针 × 4 臂** | 320 | 1,400 入（按 40% 保守均命中）/ 80 出 | 0.45M 入 / 0.026M 出 | ~¥0.41 | ~¥1.71 |
| **20 闭环微窗口（均 4 轮）× 4 臂** | 320 | 1,600 入（40% 均命中）/ 80 出 | 0.51M 入 / 0.026M 出 | ~¥0.46 | ~¥1.90 |
| **单轮完整 4 臂总计** | **2,505** | — | **1.80M 入 / 0.20M 出** | **~¥1.80** | **~¥7.06** |
| **× 3 次重复实验（含复跑与缓冲）** | **7,515** | — | **5.40M 入 / 0.60M 出** | **~¥5.40** | **~¥21.18** |

- **结论**：**选择周末/非高峰时段跑满 3 次重复实验，即使全用旗舰 Pro 档也仅约 ¥21（远低于 ¥30–¥80 封顶线）**；即便是工作日高峰全量跑 Pro 档 3 遍，也在 **¥42** 左右，稳稳锁在 ¥30–¥80 预算箱内。
- **硬断路器保护**：`replay_53day_benchmark.py` 必须内置实时计费累加器，一旦累计花费触及 `--max-budget-rmb 80.0`，立刻保存 Checkpoint 并优雅中止，绝不失控扣费。

### 3.4 `replay_53day_benchmark.py` 标准 CLI 规范

```bash
# 1. 先跑 10% 烟雾测试（验证脱敏、断路器、Checkpoint 与输出格式，成本 < ¥1）
python replay_53day_benchmark.py \
  --timeline data/timeline_write_1865.jsonl \
  --probes data/probes_80.jsonl \
  --windows data/micro_windows_20.jsonl \
  --arms bare,rag,openfish_v1,xiaoyu \
  --smoke 0.10 --max-budget-rmb 10.0 --out runs/smoke_01

# 2. 周末非高峰全量正式实验（带硬预算断路器与随机种子）
python replay_53day_benchmark.py \
  --timeline data/timeline_write_1865.jsonl \
  --probes data/probes_80.jsonl \
  --windows data/micro_windows_20.jsonl \
  --arms bare,rag,openfish_v1,xiaoyu \
  --repeats 3 --seed 20261219 --max-budget-rmb 80.0 --out runs/full_53d
```
