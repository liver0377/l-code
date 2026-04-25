from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from lcode.ids import new_id


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    event_id: str
    root_session_id: str
    session_id: str
    parent_session_id: str | None
    turn_id: str | None
    parent_event_id: str | None
    kind: str
    payload: dict[str, Any]
    timestamp: str
    otel_trace_id: str
    otel_span_id: str

    @classmethod
    def create(
        cls,
        *,
        root_session_id: str,
        session_id: str,
        parent_session_id: str | None,
        kind: str,
        payload: dict[str, Any] | None = None,
        turn_id: str | None = None,
        parent_event_id: str | None = None,
        otel_trace_id: str,
        otel_span_id: str,
    ) -> RuntimeEvent:
        return cls(
            event_id=new_id("evt"),
            root_session_id=root_session_id,
            session_id=session_id,
            parent_session_id=parent_session_id,
            turn_id=turn_id,
            parent_event_id=parent_event_id,
            kind=kind,
            payload=payload or {},
            timestamp=datetime.now(timezone.utc).isoformat(),
            otel_trace_id=otel_trace_id,
            otel_span_id=otel_span_id,
        )


@dataclass(frozen=True, slots=True)
class RuntimeErrorEvent:
    error_id: str
    kind: str
    message: str
    recoverable: bool
    source: str
    details: dict[str, Any] = field(default_factory=dict)
