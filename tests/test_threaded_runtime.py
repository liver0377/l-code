import time
from pathlib import Path
from typing import Any

from lcode.models.client import ModelEvent, ModelEventKind, ScriptedModelClient, ToolCall
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ThreadedServerRuntime


def test_threaded_runtime_processes_commands(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    threaded = ThreadedServerRuntime(bridge=bridge, workspace=tmp_path)

    threaded.start()
    bridge.send_command(AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)}))
    event = bridge.receive_event(timeout=2)
    bridge.send_command(AgentCommand(kind=CommandKind.SHUTDOWN))
    threaded.join(timeout=2)

    assert event is not None
    assert event.kind == "session_created"
    assert not threaded.is_alive()


def test_threaded_runtime_runs_subagent_in_background_after_parent_turn(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    threaded = ThreadedServerRuntime(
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
                    ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="child result"),
                    ModelEvent(kind=ModelEventKind.COMPLETED),
                ],
            ]
        ),
    )

    threaded.start()
    bridge.send_command(AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)}))
    session_created = bridge.receive_event(timeout=2)
    assert session_created is not None
    root_session_id = session_created.session_id
    session_started = bridge.receive_event(timeout=2)
    assert session_started is not None and session_started.kind == "session_started"

    bridge.send_command(
        AgentCommand(kind=CommandKind.RUN_TURN, session_id=root_session_id, payload={"input": "delegate"})
    )

    parent_kinds: list[str] = []
    task_completed_seen = False
    for _ in range(32):
        event = bridge.receive_event(timeout=1)
        assert event is not None
        if event.session_id == root_session_id:
            parent_kinds.append(event.kind)
        if event.kind == "task_completed":
            task_completed_seen = True
            break

    bridge.send_command(AgentCommand(kind=CommandKind.SHUTDOWN))
    threaded.join(timeout=2)

    assert "turn_completed" in parent_kinds
    assert task_completed_seen
    assert parent_kinds.index("turn_completed") < parent_kinds.index("task_completed")


def test_threaded_runtime_cancel_turn_interrupts_active_model_stream(tmp_path: Path) -> None:
    class _SlowStreamingModel:
        def stream(
            self,
            messages: list[dict[str, Any]],
            *,
            tools: list[dict[str, Any]] | None = None,
            system_prompt: str | None = None,
        ) -> Any:
            _ = messages, tools, system_prompt
            for index in range(50):
                time.sleep(0.02)
                yield ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta=str(index))

    bridge = AgentServiceBridge()
    threaded = ThreadedServerRuntime(bridge=bridge, workspace=tmp_path, model=_SlowStreamingModel())

    threaded.start()
    bridge.send_command(AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)}))
    session_created = bridge.receive_event(timeout=2)
    assert session_created is not None
    root_session_id = session_created.session_id
    session_started = bridge.receive_event(timeout=2)
    assert session_started is not None and session_started.kind == "session_started"

    bridge.send_command(
        AgentCommand(kind=CommandKind.RUN_TURN, session_id=root_session_id, payload={"input": "stream"})
    )
    while True:
        event = bridge.receive_event(timeout=2)
        assert event is not None
        if event.kind == "model_delta":
            break

    bridge.send_command(AgentCommand(kind=CommandKind.CANCEL_TURN, session_id=root_session_id))

    seen: list[str] = []
    for _ in range(32):
        event = bridge.receive_event(timeout=0.1)
        if event is not None:
            seen.append(event.kind)
        if "turn_cancelled" in seen:
            break

    bridge.send_command(AgentCommand(kind=CommandKind.SHUTDOWN))
    threaded.join(timeout=2)

    assert "turn_cancelled" in seen
    assert "turn_completed" not in seen
