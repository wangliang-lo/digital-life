"""Minimal bot webhook template for WeChat/QQ/Telegram/Discord (<55 lines)."""
from __future__ import annotations

import tempfile
from typing import Any

from biomimetic_memory import BiomimeticMemoryEngine, to_openai_messages


def handle_bot_message(
    engine: BiomimeticMemoryEngine, *, user_id: str, speaker: str, text: str,
    channel: str = "private", outside_text: str = "",
) -> dict[str, Any]:
    pre = engine.before_reply(
        user_id=user_id, speaker=speaker, message=text, channel=channel, outside_text=outside_text,
    )
    if pre.attention_decision.get("effective") == "skip":
        return {"skipped": True, "reply": ""}
    messages = to_openai_messages(pre, text, system_persona="You are a concise assistant.")
    reply = f"Received ({len(messages)} msgs): {text}"  # Replace with LLM HTTP call.
    post = engine.after_reply(
        user_id=user_id, speaker=speaker, user_message=text, bot_reply=reply,
        outside_text=outside_text, channel=channel,
    )
    return {
        "skipped": False, "reply": reply,
        "is_grounded": post.is_grounded, "lint_verdict": post.lint_result.get("verdict"),
    }


def run_demo() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        engine = BiomimeticMemoryEngine(tmp)
        return handle_bot_message(engine, user_id="u1", speaker="Bob", text="Hello!")


if __name__ == "__main__":
    print(run_demo())
