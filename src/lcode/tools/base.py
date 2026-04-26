from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ToolEffect(str, Enum):
    READONLY = "readonly"
    SIDE_EFFECT = "side_effect"


@dataclass(frozen=True, slots=True)
class ToolContext:
    session_id: str
    agent_type: str
    workspace_root: str


ToolHandler = Callable[[dict[str, Any], ToolContext | None], "ToolResult"]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    effect: ToolEffect
    available_to: tuple[str, ...] = ("main", "general", "explore")


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    content: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


class ToolRegistry:
    def __init__(self) -> None:
        self._definitions: dict[str, ToolDefinition] = {}
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, definition: ToolDefinition, handler: ToolHandler) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"Tool already registered: {definition.name}")
        self._definitions[definition.name] = definition
        self._handlers[definition.name] = handler

    def definition(self, name: str) -> ToolDefinition:
        return self._definitions[name]

    def list_tools(self, agent_type: str | None = None) -> list[ToolDefinition]:
        definitions = list(self._definitions.values())
        if agent_type is None:
            return definitions
        return [tool for tool in definitions if agent_type in tool.available_to]

    def call(self, name: str, args: dict[str, Any], tool_context: ToolContext | None = None) -> ToolResult:
        try:
            handler = self._handlers[name]
        except KeyError as exc:
            raise KeyError(f"Unknown tool: {name}") from exc
        try:
            return handler(args, tool_context)
        except OSError as exc:
            return ToolResult(ok=False, error=str(exc), data={"error_type": type(exc).__name__})
