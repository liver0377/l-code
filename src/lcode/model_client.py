from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol


class ModelEventKind(str, Enum):
    MESSAGE_DELTA = "message_delta"
    TOOL_CALL_DELTA = "tool_call_delta"
    TOOL_CALL_READY = "tool_call_ready"
    USAGE_DELTA = "usage_delta"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ModelEvent:
    kind: ModelEventKind
    delta: str = ""
    tool_call: ToolCall | None = None
    usage: dict[str, int] = field(default_factory=dict)
    error: str | None = None


class ModelClient(Protocol):
    def stream(self, user_input: str) -> Iterable[ModelEvent]:
        raise NotImplementedError


class EchoModelClient:
    def stream(self, user_input: str) -> Iterable[ModelEvent]:
        yield ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta=f"Echo: {user_input}")
        yield ModelEvent(kind=ModelEventKind.COMPLETED)


class ScriptedModelClient:
    def __init__(self, events: Iterable[ModelEvent]) -> None:
        self._events = list(events)

    def stream(self, user_input: str) -> Iterable[ModelEvent]:
        _ = user_input
        yield from self._events
