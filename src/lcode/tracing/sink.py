from __future__ import annotations

from typing import Any, Protocol

from lcode.tracing.manager import TraceSpan


class TraceSink(Protocol):
    def start_span(
        self,
        *,
        name: str,
        parent_span_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> TraceSpan:
        ...

    def add_event(
        self,
        span_id: str,
        name: str,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        ...

    def set_attributes(self, span_id: str, attributes: dict[str, Any]) -> None:
        ...

    def end_span(self, span_id: str, *, status: str) -> None:
        ...

    def has_span(self, span_id: str) -> bool:
        ...


class NullTraceSink:
    def start_span(
        self,
        *,
        name: str,
        parent_span_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> TraceSpan:
        return TraceSpan(
            trace_id="",
            span_id="",
            parent_span_id=parent_span_id,
            name=name,
            attributes=dict(attributes or {}),
        )

    def add_event(
        self,
        span_id: str,
        name: str,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        _ = span_id, name, attributes

    def set_attributes(self, span_id: str, attributes: dict[str, Any]) -> None:
        _ = span_id, attributes

    def end_span(self, span_id: str, *, status: str) -> None:
        _ = span_id, status

    def has_span(self, span_id: str) -> bool:
        _ = span_id
        return False
