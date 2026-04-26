from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from queue import Empty, Queue
from typing import Any

from lcode.events import RuntimeEvent
from lcode.ids import new_id


class CommandKind(str, Enum):
    START_SESSION = "start_session"
    RUN_TURN = "run_turn"
    CANCEL_TURN = "cancel_turn"
    CANCEL_SESSION = "cancel_session"
    LOAD_SKILL = "load_skill"
    SHUTDOWN = "shutdown"


@dataclass(frozen=True, slots=True)
class AgentCommand:
    kind: CommandKind
    session_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    command_id: str = field(default_factory=lambda: new_id("cmd"))


class AgentServiceBridge:
    def __init__(self) -> None:
        self._commands: Queue[AgentCommand] = Queue()
        self._events: Queue[RuntimeEvent] = Queue()

    def send_command(self, command: AgentCommand) -> None:
        self._commands.put(command)

    def receive_command_nowait(self) -> AgentCommand | None:
        try:
            return self._commands.get_nowait()
        except Empty:
            return None

    def receive_command(self, timeout: float | None = None) -> AgentCommand | None:
        try:
            return self._commands.get(timeout=timeout)
        except Empty:
            return None

    def emit_event(self, event: RuntimeEvent) -> None:
        self._events.put(event)

    def receive_event_nowait(self) -> RuntimeEvent | None:
        try:
            return self._events.get_nowait()
        except Empty:
            return None

    def receive_event(self, timeout: float | None = None) -> RuntimeEvent | None:
        try:
            return self._events.get(timeout=timeout)
        except Empty:
            return None
