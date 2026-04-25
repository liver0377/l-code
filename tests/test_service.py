from lcode.events import RuntimeEvent
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind


def test_service_bridge_passes_command_and_event_dtos() -> None:
    bridge = AgentServiceBridge()
    command = AgentCommand(
        kind=CommandKind.RUN_TURN,
        session_id="sess_1",
        payload={"input": "hello"},
    )
    event = RuntimeEvent.create(
        root_session_id="sess_1",
        session_id="sess_1",
        parent_session_id=None,
        kind="turn_started",
        payload={"turn_id": "turn_1"},
        otel_trace_id="trace_1",
        otel_span_id="span_1",
    )

    bridge.send_command(command)
    bridge.emit_event(event)

    assert bridge.receive_command_nowait() == command
    assert bridge.receive_event_nowait() == event
    assert bridge.receive_command_nowait() is None
    assert bridge.receive_event_nowait() is None
