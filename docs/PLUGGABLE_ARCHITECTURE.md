# 可插拔 0-API 仿生记忆引擎架构说明（PLUGGABLE_ARCHITECTURE）

将「小鱼」验证过的 0-API 仿生记忆内核抽象为独立 SDK（`biomimetic_sdk.py`），不绑定 UI 壳子，可零依赖（纯 Python 标准库 + SQLite）插入任意第三方 Agent / 聊天平台。

## 与 Mem0 / Zep / Letta 的 3 个核心不可替代优势

1. **真 0-API 热冷双路径（零外部图库、零在线 LLM 抽取代价）**
   - Mem0 / Zep 默认依赖外部 LLM 做记忆提取与冲突消解，且 Zep/Graphiti 常伴随 Neo4j 等重型部署；本引擎全链路使用纯标准库 + SQLite 只读缓存，在线热路径零 `CREATE TABLE/commit`，进程内 `(path, mtime_ns, size)` 缓存使 `compose_dynamic_memory_tail` 稳压 `< 2ms`（30 天回放实测中位 ~4.8ms 的旧版无缓存痛点已消除）。
2. **原生 KV Cache 静态前缀保护 + 450 字硬预算**
   - `before_reply()` 严格分离永不变更的 `static_prefix_rules`（置顶首条 `system`）与短小受控的 `dynamic_tail`（紧贴最新 `user` 消息前，硬上限 450 字、支持与上游旧记忆 2-gram 自动去重），避免每轮动态拼装把 DeepSeek / OpenAI 的 Prefix Caching 全部打爆。
3. **陪伴场景原生的人格防复读 + 外部防污染 + 隐私硬隔离**
   - `after_reply()` 一次完成防污染校验（含 2 字纯外部专名绕过修补）、6 小时口头禅冷却登记（且编排器行级过滤 + `inject_with_hint` 防 6 小时后复读反弹）以及 `persona_lint v2.1` 体检（抓出裸 `THOUGHT:` 泄漏同时消除 `认亲，` / `\n\n` 分泡 / `啊？` 等高频误报）。
   - `is_owner=False` 硬隔离主人周度里程碑与 `爸爸·` 私密双时态事实，30 天压测零泄漏。

## 3 种 5 分钟接入方式

### 1. Python 3 行直连（Bot / LangGraph / OpenClaw）
```python
from biomimetic_sdk import BiomimeticMemoryEngine, to_openai_messages

engine = BiomimeticMemoryEngine("./data")
pre = engine.before_reply("u1", "爸爸", "今天外面又下雨了", channel="wechat_private")
messages = to_openai_messages(pre, "今天外面又下雨了", system_persona="你是小鱼，短句口语。")
# reply = call_llm(messages)
post = engine.after_reply("u1", "爸爸", "今天外面又下雨了", reply, channel="wechat_private")
```

### 2. OpenAI-Compatible Proxy 接入
在现有 `/v1/chat/completions` 反向代理层拦截请求：
- 调用 `engine.before_reply(...)` 获取 `static_prefix_rules` 与 `dynamic_tail`，用 `to_openai_messages(...)` 重排消息；
- 在 `attention_decision["effective"] == "skip"` 且 `shadow=False` 时直接返回沉默/跳过，省下整轮 LLM Token；
- 拿到下游回复后异步调用 `engine.after_reply(...)` 记录冷却与监控 `lint_result["alert"]`；
- 每日凌晨定时调用 `engine.sleep_consolidate(sleep_hours=7.5, use_ollama=False)` 完成 7 步离线巩固。

### 3. MCP Server 接入（Claude / Cursor / OpenFish / 任意 MCP Host）
直接把 `to_mcp_tool_schemas()` 暴露给 MCP `tools/list`，并将 `tools/call` 路由到对应 3 个方法：
- `biomimetic_before_reply`
- `biomimetic_after_reply`
- `biomimetic_sleep_consolidate`
