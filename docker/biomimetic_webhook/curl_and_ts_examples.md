# Cross-Language Webhook Integration Examples (`curl` & TypeScript)

Replace `<WEBHOOK_BASE_URL>` with your local or private service endpoint (default port `8788`) and `<YOUR_API_KEY>` with the secret passed to `--api-key`.

## 1. `curl` Quick Verification

### Health Check (unauthenticated)

```bash
curl -sS "<WEBHOOK_BASE_URL>/health"
```

### Before-Reply Hook (KV-Cache-safe prefix + dynamic memory tail)

```bash
curl -sS -X POST "<WEBHOOK_BASE_URL>/v1/hook/before-reply" \
  -H "Content-Type: application/json; charset=utf-8" \
  -H "X-Biomimetic-Key: <YOUR_API_KEY>" \
  -d '{
    "user_id": "user_001",
    "speaker": "owner",
    "text": "今晚想喝点温热的茶",
    "channel": "private",
    "is_owner": true,
    "max_budget_chars": 400
  }'
```

### After-Reply Hook (grounding guard + AI-taste lint + cooldown)

```bash
curl -sS -X POST "<WEBHOOK_BASE_URL>/v1/hook/after-reply" \
  -H "Content-Type: application/json; charset=utf-8" \
  -H "X-Biomimetic-Key: <YOUR_API_KEY>" \
  -d '{
    "user_id": "user_001",
    "speaker": "owner",
    "user_text": "今晚想喝点温热的茶",
    "assistant_reply": "嗯，给你泡杯温热的大麦茶吧。",
    "outside_text": "",
    "channel": "private"
  }'
```

### Forget Preview (default safe dry-run: `apply: false`)

```bash
curl -sS -X POST "<WEBHOOK_BASE_URL>/v1/hook/forget" \
  -H "Content-Type: application/json; charset=utf-8" \
  -H "X-Biomimetic-Key: <YOUR_API_KEY>" \
  -d '{
    "book_ids": [],
    "keywords": ["示例关键词"],
    "reason": "manual cleanup preview",
    "apply": false
  }'
```

### Nightly Sleep Consolidation & Runtime Stats

```bash
curl -sS -X POST "<WEBHOOK_BASE_URL>/v1/hook/sleep" \
  -H "Content-Type: application/json; charset=utf-8" \
  -H "X-Biomimetic-Key: <YOUR_API_KEY>" \
  -d '{"sleep_hours": 7.5}'

curl -sS "<WEBHOOK_BASE_URL>/v1/hook/stats" \
  -H "X-Biomimetic-Key: <YOUR_API_KEY>"
```

## 2. TypeScript / Node.js / OpenFish Bot (`fetch`, 15 lines)

```ts
const BASE_URL = process.env.BIOMIMETIC_WEBHOOK_URL ?? "<WEBHOOK_BASE_URL>";
const API_KEY = process.env.BIOMIMETIC_API_KEY ?? "<YOUR_API_KEY>";

export async function biomimeticHook<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    method: body ? "POST" : "GET",
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "X-Biomimetic-Key": API_KEY,
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`Webhook ${path} failed: HTTP ${res.status}`);
  return (await res.json()) as T;
}
```
