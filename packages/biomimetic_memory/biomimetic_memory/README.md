# biomimetic-memory (60-Second Quickstart / 60 秒上手)

Zero-dependency, SQLite-backed biomimetic memory engine for any AI agent or chat platform.
零强制第三方依赖、单文件 SQLite、保 KV Cache 静态前缀的可插拔仿生记忆引擎。

## Install / 安装

```bash
pip install -e .
# Optional / 可选加速:
# pip install -e ".[fast]"
```

Run the 1-second health check / 1 秒环境体检：

```bash
biomimetic-doctor
```

## 1. Python SDK (3 lines / 3 行接入)

```python
from biomimetic_memory import BiomimeticMemoryEngine, to_openai_messages

engine = BiomimeticMemoryEngine("./memory_data")
pre = engine.before_reply("u1", "Alice", "我昨天刚搬到上海")
messages = to_openai_messages(pre, "我昨天刚搬到上海")
```

## 2. MCP Server (1 line / 1 行接入)

```bash
biomimetic-mcp --data-dir ./memory_data
```

See `configs/mcp_claude_cursor.json` for Claude Desktop / Cursor / Antigravity / OpenClaw.

## 3. SillyTavern OpenAI-Compatible Proxy (1 line / 1 行接入)

```bash
biomimetic-proxy --data-dir ./memory_data --upstream <YOUR_UPSTREAM_BASE_URL> --port 8765
```

Point SillyTavern's Custom OpenAI Endpoint to `127.0.0.1:8765/v1` (with HTTP scheme).
See `configs/sillytavern_proxy_preset.json` for recommended `X-Biomimetic-*` headers.

## 4. Ecosystem Templates / 生态模板

- `configs/mcp_claude_cursor.json` — Standard MCP config template
- `configs/sillytavern_proxy_preset.json` — SillyTavern Custom OpenAI preset
- `configs/langgraph_minimal_example.py` — LangGraph node integration (runs with mock graph)
- `configs/generic_bot_webhook_example.py` — Minimal WeChat/QQ/Telegram/Discord bot template
