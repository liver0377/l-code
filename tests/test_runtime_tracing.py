import json
from pathlib import Path

from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ServerRuntime


def test_server_runtime_writes_local_trace_file(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    trace_path = tmp_path / "trace.jsonl"
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path, trace_path=trace_path)

    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    session_id = runtime.root_session_id
    assert session_id is not None
    runtime.handle_command(
        AgentCommand(kind=CommandKind.RUN_TURN, session_id=session_id, payload={"input": "hello"})
    )
    runtime.flush_traces()

    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    assert any(row["name"] == "session" for row in rows)
    assert any(row["name"] == "turn" for row in rows)
    assert any(event["name"] == "runtime.event_emitted" for row in rows for event in row["events"])
