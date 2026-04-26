from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from lcode.events import RuntimeEvent
from lcode.ids import new_id


class AgentType(str, Enum):
    MAIN = "main"
    EXPLORE = "explore"
    GENERAL = "general"
    COMPACTION = "compaction"


class SessionStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class SessionState:
    session_id: str
    parent_session_id: str | None
    root_session_id: str
    agent_type: AgentType
    workspace: Path
    otel_trace_id: str
    otel_span_id: str
    status: SessionStatus = SessionStatus.CREATED
    context: dict[str, Any] = field(default_factory=dict)
    message_history: list[dict[str, Any]] = field(default_factory=list)
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    runtime_state: dict[str, Any] = field(default_factory=dict)
    ui_state: dict[str, Any] = field(default_factory=dict)

    def event(
        self,
        *,
        kind: str,
        payload: dict[str, Any] | None = None,
        turn_id: str | None = None,
        parent_event_id: str | None = None,
    ) -> RuntimeEvent:
        return RuntimeEvent.create(
            root_session_id=self.root_session_id,
            session_id=self.session_id,
            parent_session_id=self.parent_session_id,
            turn_id=turn_id,
            parent_event_id=parent_event_id,
            kind=kind,
            payload=payload,
            otel_trace_id=self.otel_trace_id,
            otel_span_id=self.otel_span_id,
        )


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._children: dict[str, list[str]] = {}

    def create_root(self, *, agent_type: AgentType, workspace: str | Path) -> SessionState:
        session_id = new_id("sess")
        state = SessionState(
            session_id=session_id,
            parent_session_id=None,
            root_session_id=session_id,
            agent_type=agent_type,
            workspace=Path(workspace),
            otel_trace_id=new_id("trace"),
            otel_span_id=new_id("span"),
        )
        self._sessions[session_id] = state
        self._children[session_id] = []
        return state

    def create_child(self, *, parent_session_id: str, agent_type: AgentType) -> SessionState:
        parent = self.get(parent_session_id)
        session_id = new_id("sess")
        state = SessionState(
            session_id=session_id,
            parent_session_id=parent.session_id,
            root_session_id=parent.root_session_id,
            agent_type=agent_type,
            workspace=parent.workspace,
            otel_trace_id=parent.otel_trace_id,
            otel_span_id=new_id("span"),
        )
        self._sessions[session_id] = state
        self._children.setdefault(session_id, [])
        self._children.setdefault(parent.session_id, []).append(session_id)
        return state

    def get(self, session_id: str) -> SessionState:
        return self._sessions[session_id]

    def children_of(self, session_id: str) -> list[str]:
        return list(self._children.get(session_id, []))
