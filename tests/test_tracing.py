import json
from pathlib import Path

from lcode.tracing import TraceManager
from lcode.tracing.manager import JsonlSpanExporter


def test_trace_manager_records_spans_and_events_to_jsonl(tmp_path: Path) -> None:
    trace_path = tmp_path / "traces.jsonl"
    manager = TraceManager.local_file(trace_path)

    session = manager.start_span(name="session", attributes={"session.id": "sess_1"})
    turn = manager.start_span(
        name="turn",
        parent_span_id=session.span_id,
        attributes={"turn.id": "turn_1"},
    )
    manager.add_event(turn.span_id, "model.delta", {"size": 5})
    manager.end_span(turn.span_id, status="completed")
    manager.end_span(session.span_id, status="completed")
    manager.flush()

    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    rows_by_name = {row["name"]: row for row in rows}
    assert rows_by_name["session"]["span_id"] == session.span_id
    assert rows_by_name["turn"]["parent_span_id"] == session.span_id
    assert rows_by_name["turn"]["events"][0]["name"] == "model.delta"
    assert rows_by_name["turn"]["status"] == "ok"


def test_trace_manager_configures_otlp_exporter_when_endpoint_is_set(tmp_path: Path) -> None:
    created_endpoints: list[str] = []

    def fake_otlp_factory(endpoint: str) -> JsonlSpanExporter:
        created_endpoints.append(endpoint)
        return JsonlSpanExporter(tmp_path / "otlp.jsonl")

    manager = TraceManager.with_exporters(
        local_file_path=tmp_path / "local.jsonl",
        otlp_endpoint="http://collector:4318/v1/traces",
        otlp_exporter_factory=fake_otlp_factory,
    )
    span = manager.start_span(name="session")
    manager.end_span(span.span_id, status="completed")
    manager.flush()

    assert created_endpoints == ["http://collector:4318/v1/traces"]
    assert (tmp_path / "local.jsonl").exists()
    assert (tmp_path / "otlp.jsonl").exists()
