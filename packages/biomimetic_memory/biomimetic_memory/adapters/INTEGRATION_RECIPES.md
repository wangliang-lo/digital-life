# 多框架零依赖接入速查表（Integration Recipes）

所有适配器均为 **100% Python 标准库、零 pip 依赖**，不修改原项目架构即可插入。

## 1. OpenAI / DeepSeek / Ollama SDK（2 行包装）

```python
from openai import OpenAI  # 或任何兼容客户端
from adapters.openai_client_wrapper import BiomimeticOpenAIWrapper

client = BiomimeticOpenAIWrapper(OpenAI(), data_dir="./agent_data")
resp = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[{"role": "system", "content": "你是陪伴助手。"}, {"role": "user", "content": "我今天搬家了"}],
    biomimetic_user="u_001",
    biomimetic_speaker="Alice",
    outside_text="",  # 可选：传入转发/网页文本以启用防污染拦截
)
print(client.last_telemetry)  # 前缀 SHA256、动态尾字数、grounding 结果、AI 味 lint
```

## 2. FastAPI / Starlette / Quart ASGI（1 行中间件）

```python
from fastapi import FastAPI
from adapters.asgi_middleware import BiomimeticASGIMiddleware

app = FastAPI()
app.add_middleware(BiomimeticASGIMiddleware, data_dir="./agent_data", target_path="/v1/chat/completions")
```

- 仅拦截 `POST /v1/chat/completions` JSON 请求；其余路径零解析透传。
- 支持请求头：`X-Biomimetic-User`、`X-Biomimetic-Speaker`、`X-Biomimetic-Channel`、`X-Biomimetic-Owner`。
- 自动附加响应头：`X-Biomimetic-Tail-Chars`、`X-Biomimetic-Latency-Ms`。

## 3. Telegram / NoneBot2 / AstrBot / Discord / QQ Bot 插件

```python
from adapters.universal_bot_plugin import BiomimeticBotPlugin

plugin = BiomimeticBotPlugin("./agent_data", system_persona="自然口语、别装客服。")

async def handle_message(user_id: str, speaker: str, text: str, outside_text: str = "") -> str:
    if text.startswith(("别再提", "忘掉", "/forget")):
        plugin.on_forget_command(text)  # 默认仅写入 redact_queue，不破坏 KV Cache
        return "好，记下了，之后不提了。"
    pre = plugin.on_incoming(user_id, speaker, text, outside_text=outside_text)
    if pre["should_skip"]:
        return ""
    reply = await call_your_llm(pre["injection_block"], text)
    post = plugin.on_outgoing(user_id, speaker, text, reply, outside_text=outside_text)
    return "（先核实一下细节再回你）" if post["recommended_action"] == "block_ungrounded" else reply

# 每天凌晨定时任务：
# plugin.on_nightly_cron()
```

## 4. OpenFish / Node.js Webhook（走本地 ASGI 或 HTTP 代理）

```javascript
// 假设后端已挂上 BiomimeticASGIMiddleware（endpoint 指向本机 8765 端口的 /v1/chat/completions）
const resp = await fetch(`${BIOMIMETIC_PROXY_ORIGIN}/v1/chat/completions`, {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "X-Biomimetic-User": event.userId,
    "X-Biomimetic-Speaker": event.speaker,
    "X-Biomimetic-Channel": event.channel || "private",
    "X-Biomimetic-Owner": String(Boolean(event.isOwner)),
  },
  body: JSON.stringify({ model: "local-model", messages: event.messages }),
});
const tailChars = resp.headers.get("x-biomimetic-tail-chars");
const latencyMs = resp.headers.get("x-biomimetic-latency-ms");
```
