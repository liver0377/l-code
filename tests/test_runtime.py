from pathlib import Path

from lcode.models.client import ModelEvent, ModelEventKind, ScriptedModelClient, ToolCall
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


def test_server_runtime_can_cancel_session(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path)
    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    session_id = runtime.root_session_id
    assert session_id is not None

    runtime.handle_command(AgentCommand(kind=CommandKind.CANCEL_SESSION, session_id=session_id))

    session = runtime.sessions.get(session_id)
    assert session.status.value == "cancelled"
    assert "session_status_changed" in drain_events(bridge)


def test_server_runtime_can_load_skill(tmp_path: Path) -> None:
    skill_dir = tmp_path / "skills" / "planner"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: planner\ndescription: Plan work\n---\n# Planner\n",
        encoding="utf-8",
    )
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path)
    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )

    runtime.handle_command(AgentCommand(kind=CommandKind.LOAD_SKILL, payload={"name": "planner"}))

    events = []
    while event := bridge.receive_event_nowait():
        events.append(event)
    loaded = [event for event in events if event.kind == "skill_loaded"]
    assert loaded
    assert loaded[0].payload["name"] == "planner"
    assert "# Planner" in loaded[0].payload["content"]


def test_server_runtime_runs_pending_subagent_task(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(
        bridge=bridge,
        workspace=tmp_path,
        model=ScriptedModelClient(
            [
                ModelEvent(
                    kind=ModelEventKind.TOOL_CALL_READY,
                    tool_call=ToolCall(
                        call_id="task_1",
                        name="task",
                        args={"agent_type": "explore", "prompt": "inspect files"},
                    ),
                )
            ]
        ),
    )
    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    session_id = runtime.root_session_id
    assert session_id is not None

    runtime.handle_command(
        AgentCommand(
            kind=CommandKind.RUN_TURN,
            session_id=session_id,
            payload={"input": "delegate"},
        )
    )

    assert "task_completed" in drain_events(bridge)
    assert runtime.sessions.children_of(session_id)
