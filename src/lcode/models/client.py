from __future__ import annotations

import json
from collections import deque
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
    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
    ) -> Iterable[ModelEvent]:
        raise NotImplementedError


class EchoModelClient:
    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
    ) -> Iterable[ModelEvent]:
        _ = tools, system_prompt
        last_user = next(
            (
                str(m["content"])
                for m in reversed(messages)
                if m.get("role") == "user" and m.get("content")
            ),
            "",
        )
        yield ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta=f"Echo: {last_user}")
        yield ModelEvent(kind=ModelEventKind.COMPLETED)


class ScriptedModelClient:
    def __init__(
        self,
        events: Iterable[Any],
    ) -> None:
        items: list[Any] = list(events)
        turns: list[list[ModelEvent]]
        if items and isinstance(items[0], (list, tuple)):
            turns = [list(turn) for turn in items]
        elif items:
            turns = [[event for event in items if isinstance(event, ModelEvent)]]
        else:
            turns = []
        self._turns: deque[list[ModelEvent]] = deque(turns)

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
    ) -> Iterable[ModelEvent]:
        _ = messages, tools, system_prompt
        events = self._turns.popleft() if self._turns else []
        yield from events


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

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
    ) -> Iterable[ModelEvent]:
        stream = self._completion_stream or _litellm_completion_stream
        full_messages: list[dict[str, Any]] = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)
        kwargs: dict[str, object] = {
            "model": self.provider_model_id,
            "messages": full_messages,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = tools
        tool_calls: dict[int, dict[str, str]] = {}
        for chunk in stream(**kwargs):
            yield from _chunk_to_events(chunk, tool_calls=tool_calls)


def create_model_client(*, provider_model_id: str) -> ModelClient:
    if provider_model_id == "local/echo":
        return EchoModelClient()
    return LiteLLMModelClient(provider_model_id=provider_model_id)


def _litellm_completion_stream(**kwargs: object) -> Iterable[object]:
    from litellm import completion

    response = completion(**kwargs)
    yield from response


def _chunk_to_events(chunk: object, *, tool_calls: dict[int, dict[str, str]]) -> Iterable[ModelEvent]:
    if isinstance(chunk, dict):
        choices = chunk.get("choices", [])
    else:
        choices = getattr(chunk, "choices", [])
    if not choices:
        return []
    choice = choices[0]
    if isinstance(choice, dict):
        finish_reason = choice.get("finish_reason")
        delta = choice.get("delta", {})
        content = delta.get("content") if isinstance(delta, dict) else None
        tool_call_deltas = delta.get("tool_calls", []) if isinstance(delta, dict) else []
    else:
        finish_reason = getattr(choice, "finish_reason", None)
        delta = getattr(choice, "delta", None)
        content = getattr(delta, "content", None)
        tool_call_deltas = getattr(delta, "tool_calls", []) if delta is not None else []
    if tool_call_deltas:
        _accumulate_tool_calls(tool_calls, tool_call_deltas)
    if content:
        return [ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta=str(content))]
    if finish_reason == "tool_calls":
        return _ready_tool_calls(tool_calls)
    if finish_reason:
        return [ModelEvent(kind=ModelEventKind.COMPLETED)]
    return []


def _accumulate_tool_calls(
    tool_calls: dict[int, dict[str, str]],
    tool_call_deltas: object,
) -> None:
    for raw_delta in tool_call_deltas if isinstance(tool_call_deltas, list) else []:
        if isinstance(raw_delta, dict):
            index = int(raw_delta.get("index", 0))
            call_id = raw_delta.get("id")
            function = raw_delta.get("function", {})
            name = function.get("name") if isinstance(function, dict) else None
            arguments = function.get("arguments") if isinstance(function, dict) else None
        else:
            index = int(getattr(raw_delta, "index", 0))
            call_id = getattr(raw_delta, "id", None)
            function = getattr(raw_delta, "function", None)
            name = getattr(function, "name", None)
            arguments = getattr(function, "arguments", None)
        current = tool_calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
        if call_id:
            current["id"] = str(call_id)
        if name:
            current["name"] = str(name)
        if arguments:
            current["arguments"] += str(arguments)


def _ready_tool_calls(tool_calls: dict[int, dict[str, str]]) -> list[ModelEvent]:
    if not tool_calls:
        return []
    events: list[ModelEvent] = []
    for index in sorted(tool_calls):
        ready = tool_calls[index]
        try:
            args = json.loads(ready["arguments"] or "{}")
        except json.JSONDecodeError as exc:
            return [ModelEvent(kind=ModelEventKind.FAILED, error=f"Invalid tool arguments: {exc}")]
        if not isinstance(args, dict):
            return [ModelEvent(kind=ModelEventKind.FAILED, error="Tool arguments must decode to an object")]
        events.append(
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id=ready["id"], name=ready["name"], args=args),
            )
        )
    tool_calls.clear()
    return events
