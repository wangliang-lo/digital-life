# arXiv + 2026–2027 顶会 / Workshop 投稿作战图

> 数据口径：本文数字只来自 7 份只读参考源（\`exp12_results.json\`、\`rrf_ablation_results.json\`、\`exp2b_paraphrase_results.json\`、\`cascade_pareto_results.json\`、\`cross_persona_n3_results.json\`、\`OPENFISH_V2_TS_PR_BLUEPRINT.md\`、\`LONGITUDINAL_RESEARCH_VALUE.md\`）。
> 日期说明：今天是 2026-12-19。下文所有会议截止日期均为**估计节奏**，投稿前必须逐一核对官方 CFP；本文不把估计日期当作事实。
> **Table 4（53 天云端 4 臂回放）：协议与代码已开源，4 臂实跑待执行。本文不引用任何 Table 4 结果数字。**

---

## 1. 当前证据盘点（投稿叙事的地基）

| 证据 | 已有结果 | 强度 | 主要短板 |
|---|---|---|---|
| Exp 1 低重叠检索 | FTS5 R@1 0.16 → 固定混合 0.35（p = 3.81e-06）→ 纯向量 0.56 | 中 | 负向发现：固定混合不如纯向量 |
| Adaptive RRF | 低重叠 R@1 0.53；高重叠 0.96（与 FTS5 相同）；合并 0.6733（与纯向量持平） | 中 | 低重叠上对纯向量 6 胜 / 9 负，p = 0.60723877，未显著胜出 |
| Exp 2 去重规模 | 拐点 1k → 5k；30k 单写 6.18×、内存 23.8×，一致率 1.00 | 中高（工程） | 属系统优化，不是学术新意核心 |
| Exp 2B 极性冲突 | 纯向量 fatal conflict merge 0.1333 → 守卫后 0.0 | 中 | 守卫 conflict_detect_recall 仅 0.4；冲突保护检验 p = 0.125 |
| Exp 3 级联提取 | All-LLM 陷阱误写 20.0%、F1 0.8837；recall 档调用减少 67.5%、陷阱误写 0.0%、F1 0.9286 | 中 | 金标仅 120 条 |
| N=3 跨人格 | 3 个人格各 20 轮，\`all_pass: true\`；软遗忘复活率、短实体污染率均为 0.0 | 中低 | 合成压测脚本，非真实多用户 |
| 53 天真实数据 | 1,865 条纯人类对话；1,352 条记忆分化为 4 态 | 高（独特性） | N=1；前 53 天未记录 \`git_commit\` / \`prompt_hash\` |
| 真实数据打脸审计 | 自测 100% 的纯正则双时态抽取器在真实对话上 Precision 4.55%；\`is_grounded\` 短实体 7/7 被打穿 | 高（诚实审计） | 需要修复后的复测对照 |
| Table 4 回放 | **协议与代码已开源，4 臂实跑待执行** | 待产出 | 是主会级别最关键的缺口 |

---

## 2. 四个目标场域

> 「命中率」是基于当前证据完整度的主观估计区间，不是历史统计数据；用于排优先级，不用于对外宣传。

### 档 1：arXiv 预印本（\`cs.CL\` 主分类，\`cs.AI\` 交叉）

- **定位**：先挂出，确立时间戳，给 OpenFish 作者和社区一个可引用链接。
- **命中率估计**：通过审核公示的概率高（约 90% 以上），但 arXiv 不做同行评审，不等于学术认可。
- **节奏**：Table 4 未出也可以先发 v1，但必须在正文明确写「Table 4 pending」；Table 4 出结果后再发 v2。
- **当前还差的拼图**：
  1. 匿名化与脱敏（见 Checklist 第 1、4 项）；
  2. 所有表格数字与 JSON 一一对应的核对表。

### 档 2：ACL / EMNLP / ICLR / NeurIPS 的 Agents、Memory 或 Human-AI Interaction 相关 Workshop

- **定位**：最现实的同行评审出口。Workshop 更看重新问题、真实数据和新发现，对完整 SOTA 对比要求相对低。
- **命中率估计**：在补齐真实脏数据标注子集后，约 35%–55%；若只靠现有合成/离线实验，约 20%–35%。
- **节奏**：关注 2027 年上半年 ACL/ICLR 系与下半年 EMNLP/NeurIPS 系 Workshop 的征稿；具体日期以官方 CFP 为准。
- **当前还差的拼图**：
  1. **真实脏数据留出集**：从 1,865 条真实对话中抽取留出子集，至少双人标注，报告一致性；
  2. **3 人盲测 κ ≥ 0.75**：目前没有 3 人盲测一致性结果。

### 档 3：ACL / EMNLP System Demonstrations Track

- **定位**：展示可插拔记忆引擎、可复现实验脚本和本地运行方式，配演示视频。
- **命中率估计**：约 30%–50%，前提是系统可安装、可演示、文档完整。
- **节奏**：跟随 ACL / EMNLP 主会周期；以官方 CFP 为准。
- **当前还差的拼图**：
  1. 一条从安装到演示的干净路径（公开 README 记录的是 \`pip install -r requirements.txt\`；可插拔包 README 记录的是 \`pip install -e .\`)，需要在干净环境实测一次；
  2. 演示脚本与 2–3 分钟视频，且演示中不出现任何私人数据。

### 档 4：ACL / EMNLP 主会或 Findings；或 CHI / CSCW / IUI 的长程人机交互方向

- **定位**：长期目标。主会审稿人会要求端到端对照实验、多用户泛化和统计严谨性。
- **命中率估计**：当前状态约 10%–20%；补齐 Table 4 与盲测后约 20%–30%。
- **节奏**：以 2027 年各会议周期为准。
- **当前还差的拼图**：
  1. **Table 4 53 天云端 4 臂回放**（协议与代码已开源，4 臂实跑待执行），并按纵向评估文档处理 Off-Policy Drift（主轨 Teacher-Forced + 副轨闭环微窗口）；
  2. **N=1 局限**：需要更多用户或人格的真实数据，或明确降维为 In-the-Wild 诊断集；
  3. 纵向人格漂移方向需要从第 54 天起记录版本指纹，并维持 14–30 天 Prompt 冻结窗口。

---

## 3. 建议时间线（估计）

| 阶段 | 目标 | 产出 |
|---|---|---|
| 第 0–2 周 | 完成脱敏、数字核对、arXiv v1 | arXiv 预印本（标注 Table 4 pending） |
| 第 2–6 周 | 执行 Table 4 4 臂回放；组织 3 人盲测 | Table 4 实测结果；κ 值 |
| 第 4–8 周 | 真实脏数据留出集双人标注 | 留出集 + 一致性报告 |
| 视 CFP 而定 | 投 Workshop 与 Demo Track | 投稿包 |
| Table 4 + 盲测完成后 | 评估是否冲主会 / Findings / HCI 会议 | 更新版论文 |

---

## 4. 投稿前 10 项硬核 Checklist

1. **匿名化双盲清理**
   - [ ] 删除作者姓名、单位、GitHub 用户名、致谢中的可识别信息。
   - [ ] 匿名仓库链接使用匿名托管服务；PDF 元数据（Author 字段）清空。
   - [ ] 代码与日志中搜索并移除私有微信桥接模块名及其路径。

2. **开源 Artifacts Availability Statement**
   - [ ] 写明公开内容：实验脚本、结果 JSON、Table 4 回放协议与代码。
   - [ ] 写明不公开内容及原因：原始私人对话、第三方群聊原文。
   - [ ] 草稿：
     > *Artifacts Availability.* We release the experiment scripts, raw result JSON files, and the protocol and code for the 53-day timeline replay. The 4-arm live run of the replay is pending execution at the time of submission. Raw personal conversation logs are not released for privacy reasons; we provide desensitized structural statistics instead.

3. **单用户 53 天数据知情同意与伦理声明草稿**
   - [ ] 草稿：
     > *Ethics Statement.* The longitudinal data comes from a single consenting adult user interacting with one persona over 53 consecutive days. The user is also the system developer and has given informed consent for the use of desensitized data in research. Messages from third parties in group chats who have not given explicit written consent are excluded entirely or replaced with desensitized structural features. Names, identifiers, locations, and private facts are replaced through irreversible mapping or semantic substitution. No raw private text appears in the paper, appendix, or repository.
   - [ ] 确认第三方群聊内容处理符合纵向评估文档的红线。

4. **Overleaf \`pdflatex\` 编译排雷清单**
   - [ ] 编译器设为 \`pdfLaTeX\`；中文字符如必须出现，改用 XeLaTeX 并确认模板兼容。
   - [ ] 检查缺失宏包、未定义引用（\`??\`）、重复 label。
   - [ ] 表格不超页宽；使用官方会议模板与正确的 review/final 选项。
   - [ ] 图片为矢量 PDF 或高分辨率 PNG；字体全部嵌入。
   - [ ] 页数符合限制（含/不含参考文献与附录按 CFP）。

5. **数字逐项核对**
   - [ ] 论文中每个数字都能在结果 JSON 或文档中找到字段。
   - [ ] 四舍五入口径一致（例如 0.8837 与 0.884、0.9286 与 0.929 只选一种写法并注明）。

6. **Table 4 状态声明**
   - [ ] 若 Table 4 仍未实跑，正文、摘要、结论均写明「协议与代码已开源，4 臂实跑待执行」，不出现任何预测结果。

7. **局限性章节**
   - [ ] 写明 N=1、Adaptive RRF 未显著超过纯向量、冲突守卫 recall 0.4、级联金标仅 120 条、前 53 天缺少版本指纹。

8. **统计检验报告完整**
   - [ ] 报告 McNemar 的胜/负对数和精确 p 值，包括不显著的结果。

9. **隐私扫描**
   - [ ] 对论文源文件、附录、代码仓库执行真实人名、IP、本地路径、私有微信桥接模块名扫描，结果为 0。

10. **许可证与第三方内容**
    - [ ] 确认依赖模型（如 bge-small-zh-v1.5）与数据集的许可证允许研究使用与再分发。
    - [ ] 不引用未授权的第三方原文。
