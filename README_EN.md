# Digital Life — A Local-First Biomimetic Companion That Lives, Remembers, and Forgets

[English](README_EN.md) | [中文](README.md)

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![SQLite](https://img.shields.io/badge/Memory-SQLite%20FTS5%20Local-003B57.svg)
![Tests](https://img.shields.io/badge/Tests-325%20Passing-brightgreen.svg)

**This is not another "AI chatbox".**

Digital Life is a personal digital companion that runs locally on your machine: it follows a melatonin/cortisol circadian rhythm, gets drowsy at night, reads books chapter by chapter, tends a garden across real days, holds onto unresolved thoughts, and lets memories decay like a human mind — fading from vivid turns into summaries, and eventually into lingering emotional ghosts.

> **A digital life is not a RAG benchmark — optimizing for database-style recall kills persona and inflates API bills; a zero-API biomimetic loop keeps both latency and character intact.**

All personality traits, diaries, bi-temporal semantic facts, verbatim opinions, and episodic memories live inside **local SQLite & JSONL files**. The LLM is only the voice; the biomimetic memory loop is the life.

---

## Measured Numbers (Reproducible, Zero Cloud Write-Path Cost)

| Benchmark | Measured Result | Notes |
|---|---|---|
| **30k Memory Retrieval** | **1249.14 ms → 45.24 ms** (**27.6×** speedup) | SQLite FTS5 Chinese 2-gram candidate recall **0.85 ms** median + optional NumPy matrix |
| **11-Module 0-API Orchestrator** | **P50 2.02 ms / P99 3.03 ms** (200-turn stress) | Budget overflow / guest privacy leak / blank-turn mis-injection: **0 / 0 / 0** |
| **Offline Hippocampus** | **0.87 s** per 1,000 memories | **354** cross-day association edges; 1-hop traversal avg **1.52 ms** (fused into `memory.py`) |
| **Bi-Temporal CR & Anti-Pollution** | **CR 15/15 (100%)** · **Grounding 10/10 (100%)** | Zero-graph SQLite bi-temporal ledger + `memory.is_grounded()` (0 false positives) |
| **Production Persona Lint** | **95.8% PASS** / **0.6% FAIL** (500 replies, 822 bubbles) | Single-bubble length **P50 10.0 chars**, **P90 17.0 chars** |
| **Eval & Regression Suite** | **140** curated eval turns (**60/60** multi-turn) · **325** tests passing | 50 memory/CR/grounding + 30 single-turn + 60 multi-turn + anti-lenient canary gate + 10-dim blind rubric |

Full architectural whitepaper, benchmark reports, and evaluation specs:
- 8-dimension comparison vs Mem0 / Zep (Graphiti) / A-MEM / Letta & honest limitations: [`docs/BIOMIMETIC_MEMORY_WHITEPAPER.md`](docs/BIOMIMETIC_MEMORY_WHITEPAPER.md)
- Reproducible 0-API benchmark report: [`docs/BENCHMARK_REPORT.md`](docs/BENCHMARK_REPORT.md)
- Multi-turn adversarial evaluation & anti-lenient canary gate spec: [`docs/MULTITURN_EVAL_HARNESS_SPEC.md`](docs/MULTITURN_EVAL_HARNESS_SPEC.md)
- 10-dimension human blind rubric: [`docs/bionic_memory_blind_rubric_10.md`](docs/bionic_memory_blind_rubric_10.md)

---

## Hot / Cold Biomimetic Architecture

```mermaid
flowchart LR
    U["Incoming Turn"] --> G["Shadow Attention Gate & 6h Cooldown"]
    G -->|SKIP| S["0-API Silence"]
    G -->|Engage| O["11-Module 0-API Facade\nP50 2.02ms · 450-char Budget"]
    subgraph Hot["Hot Path - 0 Cloud Extraction Calls"]
        DB[("SQLite FTS5 + Bi-Temporal Ledger\n30k Memories · 45.24ms")] --> O
        OP["Verbatim Opinions & Non-Numeric Relationship Ledger"] --> O
        EM["Numberless Emotional Residue & Social Card"] --> O
    end
    O -->|Static Prefix KV Cache + Dynamic Tail| M["Main Brain LLM"]
    M --> L["persona_lint v2\nAnti-AI-Tone & Repeat Guard"]
    subgraph Cold["Cold Path - Nocturnal Local Consolidation"]
        DB -.->|Offline 0.87s / 1k mems| H["Offline Hippocampus\nEbbinghaus Decay · Cross-Day Links · Drift"]
        H -.->|Local Ollama · 0 API| DB
    end
```

---

## A Day in the Life (Unscripted Log)

Every timestamp and line below comes from a real autonomous run (anonymized; full log in [docs/她的一天.md](docs/她的一天.md)):

```text
11:20  Woke up naturally (8h 20m sleep)
15:53  Smiled while reading: "A straw mat is literally woven straw — still teaching in that poverty is both heartbreaking and funny."
16:23  "Dark red chalk dust, like someone drew a boundary. Where the circle is drawn, you don't cross it."
16:28  "Mmm... I drew it."
21:16  "Calling someone's name is the hardest part. The voice lingers; the person is gone."
21:50  Turned off the lights and went to sleep on her own
```

She wasn't answering prompts — she was simply living through her day.

---

## Design Trade-offs vs General-Purpose Memory Frameworks

| Dimension | Digital Life (11-Module 0-API Stack) | General-Purpose Cloud/Graph Frameworks (Mem0 / Zep / A-MEM / Letta) |
|---|---|---|
| **Runtime Dependencies** | Single-file SQLite (FTS5 + bi-temporal ledger) + optional local Ollama | Typically requires vector DB, graph DB (Neo4j/FalkorDB), or managed cloud |
| **Write-Path Cloud Cost** | **0 cloud API calls** (12-domain rule extractor + nocturnal local consolidation) | Usually triggers per-turn cloud LLM extraction, linking, or tool calls |
| **Forgetting & Isolation** | Ebbinghaus retention tiers, 6h phrase cooldown, `is_grounded()` anti-pollution, soft-forget governance | Primarily optimized for high-recall fact retention |
| **Persona & Eval Focus** | Static-prefix KV cache, verbatim stance preservation, 140-turn adversarial + 10-dim human blind rubric | Primarily evaluated on factual QA benchmarks (LoCoMo / LongMemEval) |

---

## Core Modules

Inside `chat_bridge/dl_server/` (7 decoupled modules):

| Module | Responsibility |
|---|---|
| `text_utils.py` | Bubble splitting, stage-direction stripping, human-like typing cadence |
| `media.py` | Image fetching and sticker emotion tagging |
| `social.py` | Speaker recognition, aliases, guest isolation (`hide_owner_*`) |
| `physiology.py` | Melatonin/cortisol curves, circadian sleep state & overnight resume backfill |
| `prompt_builder.py` | Static-prefix KV cache layout + 450-char budgeted biomimetic dynamic tail |
| `http_handler.py` | HTTP endpoints + Shadow attention gate + post-reply residue/cooldown hooks |
| `internal_auth.py` | `X-Internal-Token` + loopback authentication for internal wakeups |

0-API Biomimetic Memory & Eval Toolchain in `chat_bridge/tools/`:
- `biomimetic_orchestrator.py`: unified `< 3ms` dynamic-tail facade (P1–P5 priority + strict char budget + guest privacy) & 6-step nocturnal cycle
- `bitemporal_facts.py` + `fact_extractor_offline.py`: zero-graph SQLite bi-temporal ledger (`valid_from` / `valid_to` / `superseded_by`) + 12-domain offline extractor
- `sleep_hippocampus.py`: Ebbinghaus retention tiers (`vivid` / `fading` / `dormant`), A-MEM-inspired cross-day association edges, and verbatim opinion drift pairs
- `weekly_rollup.py`, `emotional_residue.py`, `social_impression.py`, `attention_gate.py`, `memory_governance.py`
- `persona_lint.py` (v2), `eval_runner.py`, `multiturn_eval_runner.py`, `benchmark_biomimetic_suite.py`, `biomimetic_cli.py`

---

## Quickstart & One-Command Reproducibility

```bash
pip install -r requirements.txt

# 1. Run all 325 isolated unit & integration tests
python3 run_tests.py

# 2. Reproduce the full 0-API biomimetic benchmark suite
python3 chat_bridge/tools/benchmark_biomimetic_suite.py

# 3. Explore the unified read-only-safe biomimetic console
python3 chat_bridge/tools/biomimetic_cli.py --help

# 4. Start core API (port 8000) & Web Chat UI (port 8899)
python3 chat_bridge/dl_api.py --port 8000 --db data/life.db --offline
python3 chat_bridge/web_ui.py --port 8899 --api http://127.0.0.1:8000
```

### Use `LibraryMemory` Standalone in Python

```python
from datetime import datetime
from memory import LibraryMemory, is_grounded

lib = LibraryMemory("life.db", user_id="demo")

old = lib.add_book("Thinking of hiking this Saturday", "Saturday hike plan", "happy", "2026-12-01", "owner", "plan", mv=60.0)
new = lib.add_book("Changed plans: museum on Sunday", "Sunday museum plan", "excited", "2026-12-02", "owner", "plan", mv=65.0)
lib.supersede_book(old["id"], new["id"])

lib.upsert_fact("owner", "drink_pref", "Iced Americano", category="preference")
lib.upsert_fact("owner", "drink_pref", "Hot oolong tea", category="preference")
print(lib.prompt_facts_block("What should I drink?"))

res = lib.retrieve("Sunday museum", impulse=0.0, now=datetime.now(), deep=True, read_only=True)
print([(h.book_id, h.summary, round(h.score, 2)) for h in res.hits])
```

---

## Frozen 30,000-Memory Retrieval Benchmarks

Paired evaluation on a frozen 30,000-row library (`lib_30000_v2.db`, strictly read-only, 300 LLM-paraphrased queries):

| Arm | All-300 R@1 | All-300 R@5 | All-300 R@25 | Low-Overlap Slice (262q) R@1 | Median Latency (p50) |
|---|---:|---:|---:|---:|---:|
| Baseline Coarse (`read-only`) | 44.3% (133/300) | 69.7% | 87.0% | 43.9% (115/262) | 512.7 ms |
| **Hybrid Coarse + TF Cap** | **80.3% (241/300)** | **90.7%** | **96.3%** | **78.2% (205/262)** | **534.1 ms** |
| Full 30k Scan (no coarse) | 74.7% (224/300) | 89.3% | 97.0% | 72.5% (190/262) | 6468.8 ms |

- **Exact Paired McNemar Test**: **+108 net R@1 gains** (`113 won / 5 lost`, `p = 1.10e-27`).
- **2026-12-19 FTS5 + NumPy Upgrade**: On a 30,000-row 512-dim benchmark copy, median latency dropped from **1,249.14 ms to 45.24 ms (27.6× speedup; FTS5 candidate median 0.85 ms)** while integrating Ebbinghaus retention weighting, 1-hop cross-day association links, and `is_grounded()` write-path protection.

---

## Privacy, Governance & Security

- API keys, `.internal_token`, and runtime DBs (`data/`, `*.db`, `*.jsonl`, `.env`, `*.bak-*`) are excluded via `.gitignore`.
- Internal wakeups require `X-Internal-Token` or verified loopback (`dl_server/internal_auth.py`), preventing external `SOLVER-*` sender spoofing.
- User-visible memory governance (`biomimetic_cli.py inspect / forget / restore`) defaults to `--dry-run` preview and uses reversible soft-forgetting (`status='suppressed'`) with append-only audit logs.
- Guest interactions strictly enforce `hide_owner_names` / `hide_owner_users` and exclude private owner summaries and facts.

## License

[MIT](LICENSE) — built for personal companionship, local-first biomimetic memory research, and experimentation. Please do not use it to impersonate real individuals or harass others.
