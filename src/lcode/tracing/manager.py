from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Span, Status, StatusCode, set_span_in_context


@dataclass(slots=True)
class TraceSpan:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    attributes: dict[str, Any]
    otel_span: Span
    status: str = "running"


class JsonlSpanExporter(SpanExporter):  # type: ignore[misc]
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.exported: list[dict[str, Any]] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = [self._span_to_dict(span) for span in spans]
        self.exported.extend(rows)
        with self.path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        _ = timeout_millis
        return True

    def _span_to_dict(self, span: ReadableSpan) -> dict[str, Any]:
        parent_span_id = f"{span.parent.span_id:016x}" if span.parent else None
        return {
            "trace_id": f"{span.context.trace_id:032x}",
            "span_id": f"{span.context.span_id:016x}",
            "parent_span_id": parent_span_id,
            "name": span.name,
            "attributes": dict(span.attributes or {}),
            "started_at_unix_nano": span.start_time,
            "ended_at_unix_nano": span.end_time,
            "status": span.status.status_code.name.lower(),
            "events": [
                {
                    "name": event.name,
                    "attributes": dict(event.attributes or {}),
                    "timestamp_unix_nano": event.timestamp,
                }
                for event in span.events
            ],
        }


class TraceManager:
    def __init__(self, *, local_file_path: Path | None = None) -> None:
        self.local_file_path = local_file_path
        self._provider = TracerProvider()
        self._exporter = JsonlSpanExporter(local_file_path) if local_file_path is not None else None
        if self._exporter is not None:
            self._provider.add_span_processor(SimpleSpanProcessor(self._exporter))
        self._tracer = self._provider.get_tracer("lcode")
        self._spans: dict[str, TraceSpan] = {}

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
        parent = self._spans.get(parent_span_id or "")
        context = set_span_in_context(parent.otel_span) if parent is not None else None
        otel_span = self._tracer.start_span(
            name,
            context=context,
            attributes=attributes,
        )
        span_context = otel_span.get_span_context()
        trace_span = TraceSpan(
            trace_id=f"{span_context.trace_id:032x}",
            span_id=f"{span_context.span_id:016x}",
            parent_span_id=parent_span_id,
            name=name,
            attributes=attributes or {},
            otel_span=otel_span,
        )
        self._spans[trace_span.span_id] = trace_span
        return trace_span

    def add_event(
        self,
        span_id: str,
        name: str,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        self._spans[span_id].otel_span.add_event(name, attributes=attributes or {})

    def end_span(self, span_id: str, *, status: str) -> None:
        span = self._spans[span_id]
        if span.status != "running":
            return
        span.status = status
        status_code = StatusCode.OK if status == "completed" else StatusCode.ERROR
        span.otel_span.set_status(Status(status_code))
        span.otel_span.end()

    def flush(self) -> None:
        self._provider.force_flush()
