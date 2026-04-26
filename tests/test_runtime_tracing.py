import json
from pathlib import Path
from typing import Any

from lcode.models.client import ModelEvent, ModelEventKind, ScriptedModelClient, ToolCall
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ServerRuntime


def _read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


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

    rows = _read_rows(trace_path)
    assert any(row["name"] == "session" for row in rows)
    assert any(row["name"] == "turn" for row in rows)
    assert any(row["name"] == "model.call" for row in rows)
    assert any(row["name"] == "memory.load" for row in rows)
    assert any(event["name"] == "runtime.event_emitted" for row in rows for event in row["events"])
    assert any(event["name"] == "prompt.role_loaded" for row in rows for event in row["events"])
    assert any(event["name"] == "environment.injected" for row in rows for event in row["events"])
    assert any(event["name"] == "tool_descriptions.injected" for row in rows for event in row["events"])
    assert any(event["name"] == "prompt.built" for row in rows for event in row["events"])
    turn_spans = [row for row in rows if row["name"] == "turn"]
    assert turn_spans
    assert isinstance(turn_spans[0]["attributes"].get("turn.id"), str)


def test_server_runtime_emits_tool_call_span_with_args_hash_and_touched_paths(tmp_path: Path) -> None:
    target = tmp_path / "note.txt"
    target.write_text("scripted-tool-content", encoding="utf-8")
    bridge = AgentServiceBridge()
    trace_path = tmp_path / "trace.jsonl"
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_1", name="read", args={"path": str(target)}),
            ),
            ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="ok"),
            ModelEvent(kind=ModelEventKind.COMPLETED),
        ]
    )
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path, trace_path=trace_path, model=model)

    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    runtime.handle_command(
        AgentCommand(
            kind=CommandKind.RUN_TURN,
            session_id=runtime.root_session_id,
            payload={"input": "go"},
        )
    )
    runtime.flush_traces()

    rows = _read_rows(trace_path)
    tool_spans = [row for row in rows if row["name"] == "tool.call"]
    assert tool_spans, "expected a tool.call span"
    attrs = tool_spans[0]["attributes"]
    assert attrs["tool.name"] == "read"
    assert attrs["tool.call_id"] == "call_1"
    assert attrs["status"] == "ok"
    assert attrs["output.size"] == len("scripted-tool-content")
    assert list(attrs["touched.paths"]) == [str(target)]
    assert isinstance(attrs["args.hash"], str) and len(attrs["args.hash"]) == 64

    model_spans = [row for row in rows if row["name"] == "model.call"]
    assert model_spans
    model_attrs = model_spans[0]["attributes"]
    assert model_attrs["provider"] == "local"
    assert model_attrs["finish.reason"] in {"stop", "tool_calls"}
    assert model_attrs["output.tokens"] >= 1
    assert any(event["name"] == "model.delta" for event in model_spans[0]["events"])


def test_server_runtime_emits_compaction_span_when_threshold_exceeded(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    trace_path = tmp_path / "trace.jsonl"
    model = ScriptedModelClient(
        [
            ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta=" ".join(["word"] * 9000)),
            ModelEvent(kind=ModelEventKind.COMPLETED),
        ]
    )
    runtime = ServerRuntime(bridge=bridge, workspace=tmp_path, trace_path=trace_path, model=model)

    runtime.handle_command(
        AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)})
    )
    runtime.handle_command(
        AgentCommand(
            kind=CommandKind.RUN_TURN,
            session_id=runtime.root_session_id,
            payload={"input": "first"},
        )
    )
    runtime.handle_command(
        AgentCommand(
            kind=CommandKind.RUN_TURN,
            session_id=runtime.root_session_id,
            payload={"input": "second"},
        )
    )
    runtime.flush_traces()

    rows = _read_rows(trace_path)
    compaction_spans = [row for row in rows if row["name"] == "compaction"]
    assert compaction_spans, "expected a compaction span on the second turn"
    attrs = compaction_spans[0]["attributes"]
    assert attrs["trigger.reason"] == "last_turn_output_tokens"
    assert attrs["last_turn.output_tokens"] >= 1
    assert "summary.hash" in attrs
    assert any(event["name"] == "compaction.summary_created" for event in compaction_spans[0]["events"])


def test_server_runtime_emits_task_status_changed_trace_events(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    trace_path = tmp_path / "trace.jsonl"
    runtime = ServerRuntime(
        bridge=bridge,
        workspace=tmp_path,
        trace_path=trace_path,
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
    runtime.flush_traces()

    rows = _read_rows(trace_path)
    assert any(event["name"] == "task.status_changed" for row in rows for event in row["events"])
