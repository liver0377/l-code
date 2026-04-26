from __future__ import annotations

from collections.abc import Callable, Iterable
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


CompletionStream = Callable[..., Iterable[object]]


class LiteLLMModelClient:
    def __init__(
        self,
        *,
        provider_model_id: str,
        completion_stream: CompletionStream | None = None,
    ) -> None:
        self.provider_model_id = provider_model_id
        self._completion_stream = completion_stream

    def stream(self, user_input: str) -> Iterable[ModelEvent]:
        stream = self._completion_stream or _litellm_completion_stream
        for chunk in stream(
            model=self.provider_model_id,
            messages=[{"role": "user", "content": user_input}],
            stream=True,
        ):
            event = _chunk_to_event(chunk)
            if event is not None:
                yield event


def create_model_client(*, provider_model_id: str) -> ModelClient:
    if provider_model_id == "local/echo":
        return EchoModelClient()
    return LiteLLMModelClient(provider_model_id=provider_model_id)


def _litellm_completion_stream(**kwargs: object) -> Iterable[object]:
    from litellm import completion

    response = completion(**kwargs)
    yield from response


def _chunk_to_event(chunk: object) -> ModelEvent | None:
    if isinstance(chunk, dict):
        choices = chunk.get("choices", [])
    else:
        choices = getattr(chunk, "choices", [])
    if not choices:
        return None
    choice = choices[0]
    if isinstance(choice, dict):
        finish_reason = choice.get("finish_reason")
        delta = choice.get("delta", {})
        content = delta.get("content") if isinstance(delta, dict) else None
    else:
        finish_reason = getattr(choice, "finish_reason", None)
        delta = getattr(choice, "delta", None)
        content = getattr(delta, "content", None)
    if content:
        return ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta=str(content))
    if finish_reason:
        return ModelEvent(kind=ModelEventKind.COMPLETED)
    return None
