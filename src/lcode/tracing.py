from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from lcode.ids import new_id


@dataclass(frozen=True, slots=True)
class TraceEvent:
    name: str
    attributes: dict[str, Any]
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "attributes": self.attributes,
            "timestamp": self.timestamp,
        }


@dataclass(slots=True)
class TraceSpan:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    attributes: dict[str, Any]
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    ended_at: str | None = None
    status: str = "running"
    events: list[TraceEvent] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "attributes": self.attributes,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "status": self.status,
            "events": [event.as_dict() for event in self.events],
        }


class TraceManager:
    def __init__(self, *, trace_id: str | None = None, local_file_path: Path | None = None) -> None:
        self.trace_id = trace_id or new_id("trace")
        self.local_file_path = local_file_path
        self._spans: dict[str, TraceSpan] = {}
        self._order: list[str] = []

    @classmethod
    def local_file(cls, path: str | Path) -> TraceManager:
        return cls(local_file_path=Path(path))

    def start_span(
        self,
        *,
        name: str,
        parent_span_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> TraceSpan:
        span = TraceSpan(
            trace_id=self.trace_id,
            span_id=new_id("span"),
            parent_span_id=parent_span_id,
            name=name,
            attributes=attributes or {},
        )
        self._spans[span.span_id] = span
        self._order.append(span.span_id)
        return span

    def add_event(
        self,
        span_id: str,
        name: str,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        self._spans[span_id].events.append(TraceEvent(name=name, attributes=attributes or {}))

    def end_span(self, span_id: str, *, status: str) -> None:
        span = self._spans[span_id]
        span.status = status
        span.ended_at = datetime.now(timezone.utc).isoformat()

    def flush(self) -> None:
        if self.local_file_path is None:
            return
        self.local_file_path.parent.mkdir(parents=True, exist_ok=True)
        rows = [json.dumps(self._spans[span_id].as_dict(), ensure_ascii=False) for span_id in self._order]
        self.local_file_path.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
