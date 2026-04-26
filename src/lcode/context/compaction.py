from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PRUNE_PROTECT_TOKENS = 40_000


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    threshold_ratio: float = 0.8

    def should_compact(
        self,
        *,
        current_context_estimate_tokens: int,
        last_turn_output_tokens: int,
        model_context_window: int | None,
    ) -> bool:
        if model_context_window is None:
            return False
        predicted_next_total = current_context_estimate_tokens + last_turn_output_tokens
        return predicted_next_total >= model_context_window * self.threshold_ratio


def build_compaction_summary(message_history: list[dict[str, Any]]) -> dict[str, Any]:
    content = "\n".join(
        str(message.get("content", ""))
        for message in message_history
        if message.get("content")
    ).strip()
    return {
        "summary": content,
        "open_tasks": [],
        "important_files": [],
        "constraints": [],
        "recent_user_intent": "",
        "discarded_range": {},
    }


def prune_tool_outputs(message_history: list[dict[str, Any]]) -> None:
    """Replace content of old tool-result messages that exceed the protection budget.

    Walks backwards through messages older than the last 2 user turns, accumulating
    tool-result token counts. Once the budget (PRUNE_PROTECT_TOKENS) is exceeded,
    the content of that message and all older tool messages is replaced with a
    sentinel string.
    """
    user_indices = [i for i, m in enumerate(message_history) if m.get("role") == "user"]
    if len(user_indices) < 2:
        return

    protect_from = user_indices[-2]
    total_tokens = 0
    _CLEARED = "[old tool result content cleared]"

    for i in range(protect_from - 1, -1, -1):
        msg = message_history[i]
        if msg.get("role") != "tool":
            continue
        content = str(msg.get("content", ""))
        if content == _CLEARED:
            continue
        tokens = len(content.split())
        if total_tokens + tokens > PRUNE_PROTECT_TOKENS:
            for j in range(i, -1, -1):
                if message_history[j].get("role") == "tool" and message_history[j].get("content") != _CLEARED:
                    message_history[j] = {**message_history[j], "content": _CLEARED}
            break
        total_tokens += tokens
