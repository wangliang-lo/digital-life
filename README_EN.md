# Digital Life — A Local-First Companion That Lives, Remembers, and Forgets

[English](README_EN.md) | [中文](README.md)

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)
![SQLite](https://img.shields.io/badge/Memory-SQLite%20Local-003B57.svg)

**This is not another "AI chatbox".**

Digital Life is a personal digital companion that runs locally on your machine: it follows a melatonin/cortisol circadian rhythm, gets drowsy at night, reads books chapter by chapter, tends a garden across real days, holds onto unresolved thoughts, and lets memories decay like a human mind — fading from vivid turns into summaries, and eventually into lingering emotional ghosts.

All personality traits, diaries, semantic facts, and episodic memories live inside **a single local SQLite file**. The LLM is only the voice; the database is the life.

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

## Why This Isn't Just Another RAG Wrapper

| Dimension | Typical Chatbot RAG | Digital Life |
|---|---|---|
| **Memory Lifecycle** | Append-only chunks kept forever at equal weight | 3-tier human decay: `detail → summary → ghost` (emotion without details) → expiry |
| **Contradictory Facts** | Old high-frequency habits keep haunting retrieval | Dedicated `facts` ledger (`upsert_fact`) + `supersede_book` mark outdated beliefs `superseded` while keeping history |
| **Emotional Bias** | Emotionless cosine similarity | `impulse` & `hurt` drive `mood_congruent` recall, trauma suppression (`suppressed` unlocked only in night dreams), and ghost numbness |
| **Factual Grounding** | Easily gaslit ("Didn't you finish that book?") | **State Gate** verifies reading progress & time-of-day directly against SQLite before the model answers |
| **Scale & Speed** | Full-table Python scan degrades linearly | Sub-second 2-stage hybrid coarse retrieval (lexical + escaped `LIKE` + cached in-memory vector union `XIAOYU_COARSE_NO_VECTOR=1` + bounded bigram fallback), **534 ms p50 @ 30k memories** |
| **Sovereignty** | Cloud vector DB lock-in | 100% local SQLite + channel-agnostic HTTP service |

---

## Architecture

```text
                 ┌─────────────────────────────────────────┐
  Any Channel ──▶│  Bridge Layer (Web UI / IM / Voice CLI) │
                 │  chat_bridge/                           │
                 └────────────────────┬────────────────────┘
                                      ▼
                 ┌─────────────────────────────────────────┐
                 │  Prompt & State Assembly                │
                 │  dl_server/prompt_builder + State Gate  │
                 └────────────────────┬────────────────────┘
                                      ▼
        ┌───────────────────────────────────────────────────┐
        │  digital_life.py — Mind, Body & Daily Routines    │
        │  Hormones / Sleep / Reading / Garden / Dreams     │
        └──────────┬────────────────────────────┬───────────┘
                   ▼                            ▼
        ┌─────────────────────────┐  ┌─────────────────────┐
        │  memory.py (SQLite)     │  │  Local Runtime Data │
        │  - books (episodic)     │  │  data/*.json        │
        │  - facts (superseded)   │  └─────────────────────┘
        │  - dreams & diaries     │
        └─────────────────────────┘
```

Inside `chat_bridge/dl_server/`:

| Module | Responsibility |
|---|---|
| `text_utils.py` | Bubble splitting, stage-direction stripping, human-like typing cadence |
| `media.py` | Image fetching and sticker emotion tagging |
| `social.py` | Speaker recognition, aliases, guest isolation (`hide_owner_*`) |
| `physiology.py` | Melatonin/cortisol curves and sleep state machine |
| `prompt_builder.py` | Layered system prompt assembly |
| `http_handler.py` | Decoupled HTTP API endpoints |

---

## 30-Second Quickstart

### Run the Full Service + Web Chat

```bash
pip install -r requirements.txt

# Start the core Digital Life API (default port 8000)
python chat_bridge/dl_api.py --port 8000 --db data/life.db --offline

# Start the Web Chat UI (default port 8899)
python chat_bridge/web_ui.py --port 8899 --api http://127.0.0.1:8000
```

Open `http://127.0.0.1:8899` in your browser to talk to her.

### Use `LibraryMemory` Standalone in Python

You can embed the 3-tier episodic + semantic fact engine directly into your own Python agent with zero external services:

```python
from datetime import datetime
from memory import LibraryMemory

lib = LibraryMemory("life.db", user_id="demo")

# 1. Episodic memories + explicit belief superseding
old = lib.add_book("Thinking of hiking this Saturday", "Saturday hike plan", "happy", "2026-12-01", "owner", "plan", mv=60.0)
new = lib.add_book("Changed plans: museum on Sunday", "Sunday museum plan", "excited", "2026-12-02", "owner", "plan", mv=65.0)
lib.supersede_book(old["id"], new["id"])  # retires old plan from normal retrieval

# 2. Semantic Fact Ledger (auto-supersedes outdated preferences with full audit trail)
lib.upsert_fact("owner", "drink_pref", "Iced Americano", category="preference")
lib.upsert_fact("owner", "drink_pref", "Hot oolong tea", category="preference")
print(lib.prompt_facts_block("What should I drink?"))
# 【记得的稳定事实（以最新为准）】
# - [偏好] owner：Hot oolong tea

# 3. Read-only retrieval with probe isolation & BM25 length normalization
res = lib.retrieve("Sunday museum", impulse=0.0, now=datetime.now(), deep=True, read_only=True)
print([(h.book_id, h.summary, round(h.score, 2)) for h in res.hits])
```

---

## Benchmarks (Frozen 30,000-Memory Evaluation, n = 300)

Paired evaluation on a frozen 30,000-row production-style library (`lib_30000_v2.db`, strictly read-only `mode=ro` proxy, 300 LLM-paraphrased conversational queries without dataset leakage; `deep=True`, `XIAOYU_MAX_HITS=25`):

| Arm | All-300 R@1 | All-300 R@5 | All-300 R@25 | Low-Overlap Slice (262q) R@1 | Median Latency (p50) |
|---|---:|---:|---:|---:|---:|
| Baseline Coarse (`read-only`) | 44.3% (133/300) | 69.7% | 87.0% | 43.9% (115/262) | 512.7 ms |
| **Hybrid Coarse + TF Cap** | **80.3% (241/300)** | **90.7%** | **96.3%** | **78.2% (205/262)** | **534.1 ms** |
| Full 30k Scan (no coarse) | 74.7% (224/300) | 89.3% | 97.0% | 72.5% (190/262) | 6468.8 ms |

- **Exact Paired McNemar Test**: **+108 net R@1 gains** (`113 won / 5 lost`, `p = 1.10e-27`), and **+90 net gains** on the low lexical-overlap slice (`p = 1.25e-22`), while running **~12.1x faster** than full-table scoring.

---

## Persona & Seed Memories

A blank companion always opens like a customer-support bot (*"Hello! How can I help you today?"*). Two lightweight folders solve that:

- **Voice & Cadence (`chat_bridge/persona/`)**:
  - `voice.md` defines pacing, sentence length, and boundaries.
  - `samples.json` supplies short emotion-tagged phrasing rotated hourly (preserving LLM prompt prefix cache!).
- **Seed Memories (`chat_bridge/seed/`)**:
  ```bash
  python tools/import_memories.py --seed --dry-run  # preview starter memories
  python tools/import_memories.py --seed            # idempotent import
  ```
  Tip: write **specific objects and unfinished questions** (`unresolved: 1`) rather than generic adjectives — a named folder or half-finished book carries far more weight than a vague *"I miss you"*.

---

## Privacy & Security

- API keys, auth tokens, and local runtime DBs (`data/`, `*.db`, `*.jsonl`, `.env`, `*.bak-*`) are excluded via `.gitignore`.
- **Never** force-add (`git add -f`) `memory_ledger.jsonl` or any runtime `*.jsonl` / `*.db` files — they contain personal conversation payloads.
- Guest interactions automatically enforce `hide_owner_names` / `hide_owner_users` boundaries across episodic books, active facts, and fact history (`casefold()` matched).
- Expose the Web UI publicly only behind login (`web_ui.py` includes session auth + invite codes) and a reverse proxy / allowlist.

## License

[MIT](LICENSE) — built for personal companionship, local-first memory research, and experimentation. Please do not use it to impersonate real individuals or harass others.
