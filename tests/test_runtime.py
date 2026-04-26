from pathlib import Path

from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ServerRuntime


def drain_events(bridge: AgentServiceBridge) -> list[str]:
    kinds: list[str] = []
    while event := bridge.receive_event_nowait():
        kinds.append(event.kind)
    return kinds


def test_server_runtime_starts_session_and_runs_turn(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path)

    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    session_id = runtime.root_session_id
    assert session_id is not None

    runtime.handle_command(
        AgentCommand(
            kind=CommandKind.RUN_TURN,
            session_id=session_id,
            payload={"input": "hello"},
        )
    )

    assert drain_events(bridge) == [
        "session_created",
        "session_started",
        "turn_started",
        "memory_loaded",
        "skill_index_injected",
        "model_started",
        "model_delta",
        "model_completed",
        "turn_completed",
    ]


def test_server_runtime_shutdown_changes_running_state(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path)

    assert runtime.running
    runtime.handle_command(AgentCommand(kind=CommandKind.SHUTDOWN))

    assert not runtime.running
