from pathlib import Path

from lcode.events import RuntimeEvent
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
        "prompt_role_loaded",
        "environment_injected",
        "tool_descriptions_injected",
        "skill_index_injected",
        "prompt_built",
        "model_started",
        "model_delta",
        "model_completed",
        "turn_completed",
    ]


def test_server_runtime_assigns_one_turn_id_to_turn_events(tmp_path: Path) -> None:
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

    events = []
    while event := bridge.receive_event_nowait():
        events.append(event)

    turn_events = [event for event in events if event.kind not in {"session_created", "session_started"}]
    turn_ids = {event.turn_id for event in turn_events}

    assert len(turn_ids) == 1
    [turn_id] = list(turn_ids)
    assert isinstance(turn_id, str) and turn_id.startswith("turn_")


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


def test_server_runtime_runs_subagent_through_agent_loop_and_uses_child_output_as_summary(
    tmp_path: Path,
) -> None:
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(
        bridge=bridge,
        workspace=tmp_path,
        model=ScriptedModelClient(
            [
                [
                    ModelEvent(
                        kind=ModelEventKind.TOOL_CALL_READY,
                        tool_call=ToolCall(
                            call_id="task_1",
                            name="task",
                            args={"agent_type": "explore", "prompt": "scan repo"},
                        ),
                    ),
                    ModelEvent(kind=ModelEventKind.COMPLETED),
                ],
                [
                    ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="found 3 packages"),
                    ModelEvent(kind=ModelEventKind.COMPLETED),
                ],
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

    events: list[RuntimeEvent] = []
    while event := bridge.receive_event_nowait():
        events.append(event)

    [child_id] = runtime.sessions.children_of(session_id)
    child = runtime.sessions.get(child_id)
    assert child.agent_type.value == "explore"
    assert child.status.value == "completed"
    assert child.message_history[-1] == {"role": "assistant", "content": "found 3 packages"}

    child_kinds = [event.kind for event in events if event.session_id == child_id]
    assert "turn_started" in child_kinds
    assert "model_delta" in child_kinds
    assert "turn_completed" in child_kinds
    assert "session_ended" in child_kinds

    completed = [event for event in events if event.kind == "task_completed"]
    assert completed, "expected task_completed on the parent"
    assert completed[0].payload["summary"] == "found 3 packages"
    assert completed[0].payload["status"] == "completed"

    summaries = runtime.sessions.get(session_id).context["child_session_summaries"]
    assert summaries[0]["child_session_id"] == child_id


def test_server_runtime_subagent_failure_emits_task_failed(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()

    class _ExplodingClient:
        _turn = 0

        def stream(self, user_input, *, tools=None, system_prompt=None):  # type: ignore[no-untyped-def]
            self._turn += 1
            if self._turn == 1:
                yield ModelEvent(
                    kind=ModelEventKind.TOOL_CALL_READY,
                    tool_call=ToolCall(
                        call_id="task_x",
                        name="task",
                        args={"agent_type": "general", "prompt": "do stuff"},
                    ),
                )
                yield ModelEvent(kind=ModelEventKind.COMPLETED)
                return
            raise RuntimeError("model exploded mid-turn")

    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path, model=_ExplodingClient())
    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    runtime.handle_command(
        AgentCommand(
            kind=CommandKind.RUN_TURN,
            session_id=runtime.root_session_id,
            payload={"input": "delegate"},
        )
    )

    kinds = drain_events(bridge)
    assert "task_failed" in kinds
    assert "session_ended" in kinds
    [child_id] = runtime.sessions.children_of(runtime.root_session_id or "")
    assert runtime.sessions.get(child_id).status.value == "failed"
