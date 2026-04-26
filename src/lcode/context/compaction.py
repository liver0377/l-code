from __future__ import annotations

from dataclasses import dataclass
from typing import Any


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
    content = "\n".join(str(message.get("content", "")) for message in message_history).strip()
    return {
        "summary": content,
        "open_tasks": [],
        "important_files": [],
        "constraints": [],
        "recent_user_intent": "",
        "discarded_range": {},
    }
