from pathlib import Path

from lcode.agent import AgentLoop
from lcode.agent.sessions import AgentType, SessionStore
from lcode.models import ModelProfile
from lcode.models.client import ModelEvent, ModelEventKind, ScriptedModelClient, ToolCall
from lcode.skills import SkillStore
from lcode.tools.base import ToolRegistry
from lcode.tools.builtin import register_builtin_file_tools, register_builtin_process_tools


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


def test_agent_loop_batches_consecutive_readonly_tool_starts(tmp_path: Path) -> None:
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

    assert output_events
    assert output_events[0].payload["call_id"] == "bash_1"
    assert output_events[0].payload["stream"] == "stdout"
    assert output_events[0].payload["chunk"] == "hello"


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
