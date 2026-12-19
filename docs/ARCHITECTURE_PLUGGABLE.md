# Pluggable Architecture Guide (`ARCHITECTURE_PLUGGABLE.md`)

> Design reference for embedding the 0-API biomimetic memory kernel into any third-party companion bot, MCP host, LangGraph workflow, or OpenAI-compatible gateway—with **zero host coupling**, **prefix-cache preservation**, and **dual-track memory**.

---

## 1. Core Kernel vs. Host Decoupling Boundary

The memory kernel (`biomimetic_sdk.py` / `packages/biomimetic_memory`) strictly isolates **domain-agnostic memory mechanics** from **host-specific persona shells**:

- **Zero host imports**: The core kernel **never imports** host runtime modules such as `HORMONE`, `garden`, or `dl_api`. Persona mood curves, UI widgets, or platform transport adapters live exclusively outside the boundary and interact via plain dictionaries and JSON-serializable payloads.
- **Hot Path (`< 5 ms`, read-mostly, 0 cloud writes)**:
  - In-process `(path, mtime_ns, size)` cache over SQLite read-only connections.
  - Strictly zero DDL (`CREATE TABLE`) or write commits during live turns.
  - Emits a byte-stable `static_prefix_rules` block + a length-capped `dynamic_tail` (`<= 450` chars) with 2-gram deduplication against recent conversation context.
- **Cold Path (8-Step Nightly Offline Consolidation)**:
  - Runs asynchronously via `sleep_consolidate()` (optionally backed by local Ollama `bge-small-zh-v1.5` / `qwen2.5:14b`, or pure rules with 0 API calls).
  - Handles dream/summary promotion, paraphrase deduplication, polarity-conflict superseding, deferred redactions (`redact_queue`), decay/suppression updates, and health linting.

---

## 2. Dual-Track Memory & Deferred Redaction Architecture

Real 53-day evaluation on Holdout-100 showed that **90% of cherished companion memories are open-ended relational anchors** (inside jokes, nicknames, origin stories, shared promises) rather than rigid profile slots. At the same time, immediate mid-session deletions bust KV-cache prefixes. Our architecture solves both with **dual-track storage + deferred redaction**:

```mermaid
flowchart TB
  User["Incoming User Turn"] --> Before["before_reply() — Hot Path (<5 ms)"]

  subgraph Storage["Dual-Track SQLite Memory Store"]
    Books["Track A: Episodic Narrative (books)<br/>Open-ended stories & Relational Anchors"]
    Facts["Track B: Structured Ledger (bitemporal_facts)<br/>Profile slots, polarity-guarded state flips"]
    FTS["2-Gram FTS5 Index (mem_item_fts)<br/>Fast prefilter for N >= 2,000"]
    Queue["Deferred Redaction Queue (redact_queue)<br/>Pending soft/hard deletions"]
  end

  Before -->|"Read-only cached lookup (status='active')"| Books
  Before -->|"Owner isolation (is_owner=False blocks private facts)"| Facts
  Before --> FTS

  Before --> Prefix["static_prefix_rules (Pinned System Header)<br/>100% Byte-Stable KV-Cache Prefix"]
  Before --> Tail["dynamic_tail (<=450 chars, Pre-User Message)<br/>Temporal hints + Deduplicated recalls"]

  Prefix --> LLM["Host LLM / Proxy"]
  Tail --> LLM
  LLM --> Reply["Assistant Reply"]

  Reply --> After["after_reply() — Hot Path Guard"]
  After --> Ground["is_grounded() + 6h Cooldown + persona_lint"]
  After -.->|"If deletion/correction requested"| Queue

  subgraph Cold["Cold Path: sleep_consolidate() (8-Step Nightly)"]
    Flush["1. Flush redact_queue (atomic SQLite txn)"]
    Dedup["2. FTS5 2-gram Dedup + Polarity Guard"]
    Promote["3. Anchor & Summary Consolidation"]
    Refresh["4. Rebuild Prefix Snapshot & Metrics"]
  end

  Queue --> Flush
  Flush --> Books
  Flush --> Facts
  Flush --> Dedup
  Dedup --> Promote
  Promote --> Refresh
```

### Why Deferred Redaction (`redact_queue`) Matters
- **Immediate safety, deferred cache churn**: When a user forgets or corrects a fact mid-session, the hot path records the suppression flag in the short `dynamic_tail` and appends the target ID to `redact_queue`—avoiding destructive edits to the pinned `static_prefix_rules` and prior history blocks until the next natural cache window or nightly consolidation.
- In our 100-turn 64-token block simulation (`kv_cache_prefix_results.json`), `Arch_D_ours_prefix_lock_deferred_redact` reduces cache-bust events from **99** (header clock + mid RAG) and **9** (immediate redact) down to **6**, achieving **-86.68%** effective input cost on DeepSeek-style pricing (`0.1×` cache hit) and **-58.77%** on Anthropic/OpenAI-style pricing (`0.5×` cache hit).

---

## 3. Five Minimal Integration Contracts

Any third-party bot, MCP server, or LangGraph node only needs to implement or call these 5 methods:

| # | Contract | When to Call | Key Inputs | Guaranteed Output / Invariant |
|---:|---|---|---|---|
| 1 | `before_reply(user_id, speaker, text, channel, is_owner=True)` | Before calling the LLM | Active turn metadata & text | `{ static_prefix_rules, dynamic_tail, attention_decision }` — `dynamic_tail <= 450` chars; `is_owner=False` hard-isolates private owner milestones |
| 2 | `after_reply(user_id, speaker, user_text, reply_text, channel)` | Immediately after LLM returns | User input + generated reply | Runs grounding check (`is_grounded`), registers 6h catchphrase cooldown, emits `lint_result` alert without blocking the reply stream |
| 3 | `enqueue_redaction(target_id, reason, mode="soft")` | On user forget / correction request | Memory ID + reason + `"soft" \| "hard"` | Appends to `redact_queue` inside a lightweight record; guarantees zero resurrection in hot-path recall while preserving prefix cache until flush |
| 4 | `sleep_consolidate(sleep_hours=7.5, use_ollama=False)` | Nightly cron / idle hook | Sleep window + optional local Ollama flag | Runs 8-step consolidation: flushes `redact_queue`, executes FTS5 2-gram dedup + polarity guard, updates `bitemporal_facts`, compacts summaries |
| 5 | `inspect(query=None, include_superseded=False)` | CLI / Inspector UI / Debugging | Optional filter or query | Read-only snapshot of active counts, track breakdown (`books` vs `bitemporal_facts`), pending `redact_queue` depth, and last consolidation stats |

---

## 4. Minimal Adapter Example (Python)

```python
from biomimetic_sdk import BiomimeticMemoryEngine, to_openai_messages

engine = BiomimeticMemoryEngine("./data")

def handle_turn(user_id: str, speaker: str, user_text: str, is_owner: bool = True) -> str:
    pre = engine.before_reply(user_id, speaker, user_text, channel="bot", is_owner=is_owner)
    messages = to_openai_messages(pre, user_text, system_persona="<YOUR_STATIC_PERSONA>")
    reply = call_your_llm(messages)  # Host owns transport & model selection
    engine.after_reply(user_id, speaker, user_text, reply, channel="bot")
    return reply
```
