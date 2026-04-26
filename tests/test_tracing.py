import json
from pathlib import Path

from lcode.tracing import TraceManager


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
