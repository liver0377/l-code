import json
import threading
import time
from pathlib import Path
from typing import Any

from lcode.agent import AgentLoop
from lcode.agent.sessions import AgentType, SessionStore
from lcode.cancellation import CancellationToken
from lcode.models import ModelProfile
from lcode.models.client import ModelEvent, ModelEventKind, ScriptedModelClient, ToolCall
from lcode.skills import SkillStore
from lcode.tools.base import ToolContext, ToolDefinition, ToolEffect, ToolRegistry, ToolResult
from lcode.tools.builtin import register_builtin_file_tools, register_builtin_process_tools


class RecordingScriptedModelClient(ScriptedModelClient):
    def __init__(self, events: Any) -> None:
        super().__init__(events)
        self.inputs: list[list[dict[str, Any]]] = []
        self.system_prompts: list[str] = []

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: Any = None,
        system_prompt: str | None = None,
    ) -> Any:
        self.inputs.append(list(messages))
        self.system_prompts.append(system_prompt or "")
        yield from super().stream(messages, tools=tools, system_prompt=system_prompt)


def test_agent_loop_executes_tool_call_ready_and_commits_result(tmp_path: Path) -> None:
    target = tmp_path / "note.txt"
    target.write_text("hello from file", encoding="utf-8")
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_1", name="read", args={"path": str(target)}),
            ),
            ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="Read complete."),
            ModelEvent(kind=ModelEventKind.COMPLETED),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    events = loop.run_turn(session=session, user_input="read note")

    assert [event.kind for event in events if event.kind in {"tool_call_started", "tool_call_completed"}] == [
        "tool_call_started",
        "tool_call_completed",
    ]
    assert session.tool_history == [
        {
            "call_id": "call_1",
            "name": "read",
            "ok": True,
            "content": "hello from file",
            "data": {"path": str(target), "size": len("hello from file")},
            "error": None,
        }
    ]
    assert session.message_history[-1] == {"role": "assistant", "content": "Read complete."}


def test_agent_loop_preserves_tool_result_order_for_multiple_ready_calls(tmp_path: Path) -> None:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_1", name="read", args={"path": str(first)}),
            ),
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_2", name="read", args={"path": str(second)}),
            ),
            ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="Done."),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    loop.run_turn(session=session, user_input="read both")

    assert [entry["call_id"] for entry in session.tool_history] == ["call_1", "call_2"]
    assert [entry["content"] for entry in session.tool_history] == ["first", "second"]


def test_agent_loop_batches_consecutive_ready_readonly_calls_before_next_non_tool_event(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_1", name="read", args={"path": str(first)}),
            ),
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_2", name="read", args={"path": str(second)}),
            ),
            ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="Done."),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    events = loop.run_turn(session=session, user_input="read both")
    tool_events = [
        event.kind for event in events if event.kind in {"tool_call_started", "tool_call_completed"}
    ]

    assert tool_events == [
        "tool_call_started",
        "tool_call_started",
        "tool_call_completed",
        "tool_call_completed",
    ]


def test_agent_loop_runs_consecutive_readonly_tools_concurrently_and_commits_in_order(
    tmp_path: Path,
) -> None:
    registry = ToolRegistry()
    barrier = threading.Barrier(2)

    def wait_one(args: dict[str, object], tool_context: ToolContext | None = None) -> ToolResult:
        _ = args, tool_context
        barrier.wait(timeout=0.5)
        time.sleep(0.05)
        return ToolResult(ok=True, content="first")

    def wait_two(args: dict[str, object], tool_context: ToolContext | None = None) -> ToolResult:
        _ = args, tool_context
        barrier.wait(timeout=0.5)
        return ToolResult(ok=True, content="second")

    registry.register(
        ToolDefinition(
            name="wait_one",
            description="First readonly tool.",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        wait_one,
    )
    registry.register(
        ToolDefinition(
            name="wait_two",
            description="Second readonly tool.",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        wait_two,
    )
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_1", name="wait_one", args={}),
            ),
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_2", name="wait_two", args={}),
            ),
            ModelEvent(kind=ModelEventKind.COMPLETED),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    events = loop.run_turn(session=session, user_input="run two readonly tools")

    assert [entry["call_id"] for entry in session.tool_history] == ["call_1", "call_2"]
    assert [entry["content"] for entry in session.tool_history] == ["first", "second"]
    assert [event.kind for event in events if event.kind in {"tool_call_started", "tool_call_completed"}] == [
        "tool_call_started",
        "tool_call_started",
        "tool_call_completed",
        "tool_call_completed",
    ]


def test_agent_loop_emits_tool_call_output_for_tool_content(tmp_path: Path) -> None:
    registry = ToolRegistry()
    register_builtin_process_tools(registry)
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(
                    call_id="bash_1",
                    name="bash",
                    args={"cmd": "printf hello", "cwd": str(tmp_path)},
                ),
            ),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    events = loop.run_turn(session=session, user_input="run bash")
    output_events = [event for event in events if event.kind == "tool_call_output"]
    started_event = next(event for event in events if event.kind == "tool_call_started")
    completed_event = next(event for event in events if event.kind == "tool_call_completed")

    assert output_events
    assert output_events[0].payload["call_id"] == "bash_1"
    assert output_events[0].payload["stream"] == "stdout"
    assert output_events[0].payload["chunk"] == "hello"
    assert output_events[0].parent_event_id == started_event.event_id
    assert completed_event.parent_event_id == started_event.event_id


def test_agent_loop_task_tool_creates_child_session(tmp_path: Path) -> None:
    registry = ToolRegistry()
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(
                    call_id="task_1",
                    name="task",
                    args={"agent_type": "explore", "prompt": "inspect files", "title": "Explore"},
                ),
            ),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
        create_child_session=lambda parent, agent_type: store.create_child(
            parent_session_id=parent.session_id,
            agent_type=agent_type,
        ),
    )

    events = loop.run_turn(session=session, user_input="delegate")

    child_events = [event for event in events if event.kind in {"child_session_created", "task_started"}]
    assert [event.kind for event in child_events] == ["child_session_created", "task_started"]
    assert store.children_of(session.session_id)
    assert session.tool_history[0]["name"] == "task"
    assert session.tool_history[0]["data"]["child_session_id"] == store.children_of(session.session_id)[0]


def test_agent_loop_loads_role_definition_from_prompt_file(tmp_path: Path) -> None:
    prompt_dir = tmp_path / "prompts" / "agents"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "main.txt").write_text("Persistent main role.", encoding="utf-8")
    registry = ToolRegistry()
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient([ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="ok")])
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    loop.run_turn(session=session, user_input="hello")

    assert "Persistent main role." in session.context["system_prompt"]


def test_agent_loop_injects_prior_context_into_model_input(tmp_path: Path) -> None:
    registry = ToolRegistry()
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    # Set up a prior turn that included a tool call — tool result is a structured message
    session.message_history.extend([
        {"role": "user", "content": "previous question"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_prev",
                "type": "function",
                "function": {"name": "read", "arguments": json.dumps({"path": "note.txt"})},
            }],
        },
        {"role": "tool", "tool_call_id": "call_prev", "content": "contents from previous tool"},
        {"role": "assistant", "content": "previous answer"},
    ])
    session.context["child_session_summaries"] = [
        {"task_id": "task_1", "status": "completed", "summary": "child found target file"}
    ]
    session.context["compaction_summary"] = {"summary": "condensed state"}
    model = RecordingScriptedModelClient(
        [[ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="ok"), ModelEvent(kind=ModelEventKind.COMPLETED)]]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    loop.run_turn(session=session, user_input="current question")

    assert len(model.inputs) == 1
    messages = model.inputs[0]

    def _all_text(msgs: list[dict[str, Any]]) -> str:
        parts = []
        for m in msgs:
            if m.get("content"):
                parts.append(str(m["content"]))
            for tc in m.get("tool_calls") or []:
                if isinstance(tc, dict):
                    parts.append(str(tc.get("function", {}).get("arguments", "")))
        return " ".join(parts)

    text = _all_text(messages)
    assert "previous question" in text
    assert "previous answer" in text
    assert "contents from previous tool" in text
    assert "child found target file" in text
    assert "current question" in text
    # Compaction summary lives in the system prompt, not in messages
    assert "condensed state" in model.system_prompts[0]


def test_agent_loop_reinvokes_model_after_tool_result_in_same_turn(tmp_path: Path) -> None:
    target = tmp_path / "note.txt"
    target.write_text("tool output", encoding="utf-8")
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = RecordingScriptedModelClient(
        [
            [
                ModelEvent(
                    kind=ModelEventKind.TOOL_CALL_READY,
                    tool_call=ToolCall(call_id="call_1", name="read", args={"path": str(target)}),
                ),
                ModelEvent(kind=ModelEventKind.COMPLETED),
            ],
            [
                ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="Read complete."),
                ModelEvent(kind=ModelEventKind.COMPLETED),
            ],
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    events = loop.run_turn(session=session, user_input="read note")

    assert len(model.inputs) == 2
    # Second call includes tool result message with "tool output"
    assert any(
        m.get("role") == "tool" and "tool output" in str(m.get("content", ""))
        for m in model.inputs[1]
    )
    assert session.message_history[-1] == {"role": "assistant", "content": "Read complete."}
    assert [event.kind for event in events if event.kind == "model_completed"] == ["model_completed"]


def test_agent_loop_passes_session_metadata_as_tool_context(tmp_path: Path) -> None:
    registry = ToolRegistry()
    seen: list[ToolContext | None] = []

    def capture(args: dict[str, object], tool_context: ToolContext | None = None) -> ToolResult:
        seen.append(tool_context)
        return ToolResult(ok=True, content="captured")

    registry.register(
        ToolDefinition(
            name="capture",
            description="Capture tool context.",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        capture,
    )
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="call_ctx", name="capture", args={}),
            ),
            ModelEvent(kind=ModelEventKind.COMPLETED),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    loop.run_turn(session=session, user_input="capture context")

    assert seen == [
        ToolContext(
            session_id=session.session_id,
            agent_type=session.agent_type.value,
            workspace_root=str(session.workspace),
        )
    ]


def test_agent_loop_stops_model_stream_when_cancellation_token_is_cancelled(tmp_path: Path) -> None:
    token = CancellationToken()

    class _CancellingModel:
        def stream(
            self,
            messages: list[dict[str, Any]],
            *,
            tools: list[dict[str, Any]] | None = None,
            system_prompt: str | None = None,
        ) -> Any:
            _ = messages, tools, system_prompt
            yield ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="first")
            token.cancel("user requested cancellation")
            yield ModelEvent(kind=ModelEventKind.MESSAGE_DELTA, delta="second")

    registry = ToolRegistry()
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    loop = AgentLoop(
        model=_CancellingModel(),
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    events = loop.run_turn(session=session, user_input="cancel", cancellation_token=token)

    assert [event.kind for event in events if event.kind in {"model_delta", "turn_cancelled"}] == [
        "model_delta",
        "turn_cancelled",
    ]
    assert "model_completed" not in [event.kind for event in events]
    assert session.message_history[-1] == {"role": "assistant", "content": "first"}


def test_agent_loop_stops_waiting_for_parallel_tools_when_cancelled(tmp_path: Path) -> None:
    token = CancellationToken()
    tool_started = threading.Event()
    release_tool = threading.Event()
    registry = ToolRegistry()

    def slow_readonly(args: dict[str, object], tool_context: ToolContext | None = None) -> ToolResult:
        _ = args, tool_context
        tool_started.set()
        release_tool.wait(timeout=2)
        return ToolResult(ok=True, content="too late")

    registry.register(
        ToolDefinition(
            name="slow_readonly",
            description="Slow readonly tool.",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        slow_readonly,
    )
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    model = ScriptedModelClient(
        [
            ModelEvent(
                kind=ModelEventKind.TOOL_CALL_READY,
                tool_call=ToolCall(call_id="slow_1", name="slow_readonly", args={}),
            ),
            ModelEvent(kind=ModelEventKind.COMPLETED),
        ]
    )
    loop = AgentLoop(
        model=model,
        model_profile=ModelProfile(name="script", provider="test", provider_model_id="test/script"),
        skills=SkillStore(tmp_path / "skills"),
        tools=registry,
    )

    result: list[list[Any]] = []
    thread = threading.Thread(
        target=lambda: result.append(
            loop.run_turn(session=session, user_input="run slow", cancellation_token=token)
        )
    )
    thread.start()
    assert tool_started.wait(timeout=1)
    token.cancel("user requested cancellation")

    thread.join(timeout=0.5)
    release_tool.set()
    thread.join(timeout=1)

    assert not thread.is_alive()
    assert result
    kinds = [event.kind for event in result[0]]
    assert "turn_cancelled" in kinds
    assert "tool_call_completed" not in kinds
    assert session.tool_history == []
