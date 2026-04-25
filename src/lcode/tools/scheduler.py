from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from lcode.tools.base import ToolEffect


@dataclass(frozen=True, slots=True)
class ToolCallPlan:
    call_id: str
    tool_name: str
    effect: ToolEffect
    args: dict[str, Any]


class ToolScheduler:
    def __init__(self) -> None:
        self._pending: deque[ToolCallPlan] = deque()

    def add(self, call: ToolCallPlan) -> None:
        self._pending.append(call)

    def next_runnable_batch(self) -> list[ToolCallPlan]:
        if not self._pending:
            return []

        first = self._pending.popleft()
        if first.effect is ToolEffect.SIDE_EFFECT:
            return [first]

        batch = [first]
        while self._pending and self._pending[0].effect is ToolEffect.READONLY:
            batch.append(self._pending.popleft())
        return batch
