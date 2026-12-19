"""Minimal LangGraph node integration example (<45 lines, runs without langgraph)."""
from __future__ import annotations

import tempfile
from typing import Any

from biomimetic_memory import LangGraphBiomimeticStore


def build_memory_node(store: LangGraphBiomimeticStore, namespace: tuple[str, ...]):
    def memory_node(state: dict[str, Any]) -> dict[str, Any]:
        user_msg = str(state["user_message"])
        pre = store.before_node(namespace, user_msg)
        reply = f"Got it: {user_msg}"
        post = store.after_node(namespace, user_msg, reply)
        return {
            **state,
            "dynamic_tail": pre["dynamic_tail"],
            "reply": reply,
            "grounded": post["is_grounded"],
        }

    return memory_node


def run_demo() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        store = LangGraphBiomimeticStore(tmp)
        ns = ("user_1", "Alice")
        store.put(ns, "city", {"predicate": "city", "value": "Shanghai"})
        node = build_memory_node(store, ns)
        # Swap with StateGraph when langgraph is installed.
        state = node({"user_message": "What city does Alice live in?"})
        assert state["grounded"] is True
        assert "Shanghai" in state["dynamic_tail"]
        return state


if __name__ == "__main__":
    print(run_demo())
