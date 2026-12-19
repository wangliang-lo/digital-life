# 5 分钟可插拔接入指南（QUICKSTART_PLUGINS）

所有适配器均为 **100% Python 标准库，零 pip 依赖，零外部图库**。把 `deliverables/`（或合并后的 `chat_bridge/tools/`）放到 `PYTHONPATH` 下即可直接启动。

## 1. SillyTavern / 任意 Bot（OpenAI-Compatible Memory Proxy，0 代码接入）

启动本地代理（默认监听本机端口 `8765`，`--upstream` 填入 DeepSeek / OpenAI / 本地 Ollama 的 API 地址）：
```bash
python biomimetic_openai_proxy.py \
  --port 8765 \
  --data-dir ./my_agent_data \
  --upstream <YOUR_UPSTREAM_BASE_URL>
```
在 SillyTavern → API Connections → Chat Completion Source → Custom (OpenAI-compatible)：
- **Custom Endpoint**: 本机代理的 `/v1` 地址（端口 `8765`）
- **API Key**: 填入你自己的上游 Key（代理原样透传 `Authorization` 头，不落盘）
- 可选请求头：`X-Biomimetic-User` / `X-Biomimetic-Speaker` / `X-Biomimetic-Channel` / `X-Biomimetic-Owner`
- 观测状态：请求代理的 `GET /v1/biomimetic/stats`

## 2. Claude Desktop / Cursor / OpenClaw（MCP `mcp_config.json`）

```json
{
  "mcpServers": {
    "biomimetic-memory": {
      "command": "python",
      "args": [
        "biomimetic_mcp_server.py",
        "--data-dir",
        "./my_agent_data"
      ]
    }
  }
}
```
自动注册 5 个工具：`biomimetic_before_reply`、`biomimetic_after_reply`、`biomimetic_soft_forget`、`biomimetic_inspect`、`biomimetic_sleep_consolidate`。

## 3. LangGraph（零依赖鸭子类型 `BaseStore` 替换）

```python
from langgraph_store_adapter import BiomimeticLangGraphStore

store = BiomimeticLangGraphStore("./my_agent_data")
store.put(("user_1", "爸爸"), "早上饮品", {"value": "热大麦茶", "predicate": "早上饮品"})
pre = store.before_node(("user_1", "爸爸"), "早上喝点啥？")
# 将 pre["static_prefix_rules"] 置顶，pre["dynamic_tail"] 紧贴 user 消息前
post = store.after_node(("user_1", "爸爸"), "早上喝点啥？", "热大麦茶呗。")
```

## 4. Python 3 行直连（任意自研 Agent）

```python
from biomimetic_sdk import BiomimeticMemoryEngine, to_openai_messages

engine = BiomimeticMemoryEngine("./my_agent_data")
pre = engine.before_reply("u1", "爸爸", "外面下雨了")
messages = to_openai_messages(pre, "外面下雨了", system_persona="你是一个真实陪伴型助手。")
```
