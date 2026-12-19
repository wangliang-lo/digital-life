# Cross-Persona Generalization Benchmark Report (`N=3`)

- **Generated at**: `2026-12-19T08:20:23+00:00`
- **Module Mode**: `repo`
- **Tools Dir**: `chat_bridge/tools`
- **Privacy Scan Hits**: `0`

> **Scope Note**: When `module_mode` is `standalone_fallback`, metrics validate the
> benchmark harness and reference invariants in isolation. Pass `--tools-dir <chat_bridge/tools>`
> and `--strict-repo` on the local repository to certify production module execution.

## Summary Matrix (`N=3` Personas × 20 Turns Each)

| Persona | Lang | Prefix LCP | Soft-Forget Resurrect | Short-Entity Leak | Own-Echo FP | Conflict Win | 6h Cooldown | P95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `P1_zh_companion` | `zh` | 100.0% | 0.0% | 0.0% | 0.0% | 100.0% | 100.0% | 0.814 |
| `P2_zh_formal_tutor` | `zh` | 100.0% | 0.0% | 0.0% | 0.0% | 100.0% | 100.0% | 0.958 |
| `P3_en_tech_mentor` | `en` | 100.0% | 0.0% | 0.0% | 0.0% | 100.0% | 100.0% | 0.728 |

## Aggregate Invariant Check

- **All Personas Pass**: `True`
- **Mean `static_prefix_lcp_ratio`**: `100.0%` (target: `100.0%`)
- **Max `soft_forget_resurrection_rate`**: `0.0%` (target: `0.0%`)
- **Max `short_entity_pollution_rate`**: `0.0%` (target: `0.0%`)
- **Max `own_echo_false_reject_rate`**: `0.0%` (target: `0.0%`)
- **Min `conflict_supersede_accuracy`**: `100.0%` (target: `100.0%`)
- **Min `cooldown_suppression_rate`**: `100.0%` (target: `100.0%`)
- **Max `hot_path_p95_ms`**: `0.958 ms`

## Per-Persona Details

### `P1_zh_companion` — 中文轻松陪伴人格
- Style: 口语短句、日常情绪与生活习惯变更（对标小鱼类型）
- Soft-forget checks: `0/9` resurrections (dynamic tail leaks: `0`)
- Grounding guard: `0/5` external leaks, `0/3` own-echo false rejects
- Bitemporal conflict: `5/5` latest state wins
- 6h cooldown gate: `2/2` intercepted (`>6h` recovery ok: `True`)

### `P2_zh_formal_tutor` — 正式中文学术/考研学习伙伴人格
- Style: 书面语、专业术语、学习计划变更与引用文献外部文本防污染
- Soft-forget checks: `0/9` resurrections (dynamic tail leaks: `0`)
- Grounding guard: `0/5` external leaks, `0/3` own-echo false rejects
- Bitemporal conflict: `5/5` latest state wins
- 6h cooldown gate: `2/2` intercepted (`>6h` recovery ok: `True`)

### `P3_en_tech_mentor` — English Task-Oriented Tech Mentor
- Style: Concise English engineering mentor, stack migrations, short-entity guards
- Soft-forget checks: `0/9` resurrections (dynamic tail leaks: `0`)
- Grounding guard: `0/5` external leaks, `0/3` own-echo false rejects
- Bitemporal conflict: `5/5` latest state wins
- 6h cooldown gate: `2/2` intercepted (`>6h` recovery ok: `True`)

