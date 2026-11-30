# HTTP API

The core service listens on 127.0.0.1:8000 by default. Start it with:

~~~bash
python chat_bridge/dl_api.py --port 8000 --db data/life.db --offline
~~~

Requests and responses use UTF-8 JSON. The service accepts POST bodies up to 16 MiB.

## Health

GET /health returns HTTP 200 when the HTTP service is responding.

~~~json
{"ok": true, "service": "digital-life"}
~~~

## Chat

POST /chat sends a message to the digital-life instance selected by user_id.
The message field is required unless an image, audio clip, or emoji URL is supplied.
Text is trimmed and limited to 4,000 characters.

~~~json
{
  "message": "在吗？",
  "user_id": "example-user",
  "sender": "访客",
  "channel": "web"
}
~~~

The service also accepts optional media fields. A client may send a server-local
image_path or audio_path, an emoji_url, or image_base64 / audio_base64 with an
optional suffix. Base64 media is decoded and passed through the configured media
recognizer.

Other optional fields include group for group-chat context and internal for
system-generated requests. The channel identifies the caller and affects reply
formatting and pacing. Common values include web, web_guest, chat_private,
and chat_group.

A successful request returns HTTP 200. The main reply fields are:

| Field | Type | Meaning |
|---|---|---|
| ok | boolean | Request completed |
| user_id | string | Resolved digital-life instance ID |
| reply | string | User-facing reply with bubbles joined by newlines |
| replies | array of strings | Individual reply bubbles |
| delay_ms | integer | Suggested or selected reply delay |
| ignored | boolean | Whether the request was ignored |
| emotion | object or null | Current emotion values returned by the chat |
| source | string or null | Reply source, such as the language model or offline fallback |
| error | string or null | Error detail when the response used a fallback |
| elapsed | number | Processing time in seconds |

The response may also contain media and action fields such as sticker, drawing,
doodle, voice_parts, sing_parts, and solver_messages. Clients should ignore
fields they do not use. A deliberate silent reply can have an empty reply and an
empty replies array.

~~~json
{
  "ok": true,
  "user_id": "example-user",
  "reply": "嗯，我在。",
  "replies": ["嗯，我在。"],
  "delay_ms": 0,
  "ignored": false,
  "emotion": {"joy": 50.0, "hurt": 0.0, "impulse": 30.0},
  "source": "llm",
  "error": null,
  "elapsed": 1.24
}
~~~

Invalid JSON, an invalid body shape, a non-string message, and a request without
text or media return HTTP 400 with an ok: false JSON object. Oversized request
bodies return HTTP 413.

## Status

GET /status returns a read-only service snapshot, including loaded users, busy
state, media configuration, and the current emotion snapshot when available.

## OpenAI-compatible chat

POST /v1/chat/completions accepts the common OpenAI chat-completions message
shape. Streaming responses use server-sent events. This compatibility endpoint
does not promise support for every OpenAI parameter.
