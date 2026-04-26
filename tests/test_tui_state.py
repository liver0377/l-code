from lcode.events import RuntimeEvent
from lcode.tui.state import TuiSessionState


def make_event(session_id: str, kind: str, payload: dict[str, object]) -> RuntimeEvent:
    return RuntimeEvent.create(
        root_session_id="root",
        session_id=session_id,
        parent_session_id=None,
        kind=kind,
        payload=payload,
        otel_trace_id="trace",
        otel_span_id="span",
    )


def _seed_root(state: TuiSessionState) -> None:
    state.apply(make_event("root", "session_created", {"workspace": "/repo"}))


def test_tui_state_tracks_session_tree_and_task_status() -> None:
    state = TuiSessionState()

    state.apply(make_event("root", "session_created", {"workspace": "/repo"}))
    state.apply(
        make_event(
            "root",
            "child_session_created",
            {
                "child_session_id": "child",
                "agent_type": "explore",
                "title": "Explore",
                "status": "started",
            },
        )
    )
    state.apply(
        make_event(
            "root",
            "task_completed",
            {
                "child_session_id": "child",
                "status": "completed",
                "summary": "done",
            },
        )
    )

    assert state.root_session_id == "root"
    assert state.sessions["child"].parent_session_id == "root"
    assert state.sessions["child"].status == "completed"
    assert state.sessions["child"].title == "Explore"
    assert state.sessions["child"].transcript == ["done"]


def test_tui_state_records_per_session_transcript_for_tools_and_errors() -> None:
    state = TuiSessionState()
    _seed_root(state)

    state.apply(make_event("root", "turn_started", {"input": "hello"}))
    state.apply(make_event("root", "model_delta", {"delta": "hi there"}))
    state.apply(make_event("root", "tool_call_started", {"call_id": "c1", "name": "read"}))
    state.apply(
        make_event(
            "root",
            "tool_call_output",
            {"call_id": "c1", "name": "read", "stream": "stdout", "chunk": "FILE-CONTENT"},
        )
    )
    state.apply(
        make_event(
            "root",
            "tool_call_completed",
            {"call_id": "c1", "name": "read", "ok": True},
        )
    )
    state.apply(make_event("root", "error", {"message": "boom"}))
    state.apply(make_event("root", "turn_completed", {"output_tokens": 3}))

    assert state.sessions["root"].transcript == [
        "you: hello",
        "hi there",
        "[tool] read started",
        "[stdout] FILE-CONTENT",
        "[tool] read completed",
        "[error] boom",
        "[turn] completed (3 tokens)",
    ]


def test_tui_state_marks_compaction_child_collapsed_and_omits_noise() -> None:
    state = TuiSessionState()
    _seed_root(state)

    state.apply(
        make_event(
            "root",
            "child_session_created",
            {
                "child_session_id": "compact_1",
                "agent_type": "compaction",
                "title": "compaction",
                "status": "running",
            },
        )
    )
    state.apply(make_event("compact_1", "model_delta", {"delta": "noise"}))
    state.apply(
        make_event(
            "compact_1",
            "compaction_completed",
            {"after_tokens_estimate": 12},
        )
    )

    pane = state.sessions["compact_1"]
    assert pane.collapsed is True
    assert "noise" not in pane.transcript
    assert pane.transcript == ["[compaction] 12 tokens summarized"]


def test_tui_state_status_changes_propagate_to_pane() -> None:
    state = TuiSessionState()
    _seed_root(state)

    state.apply(
        make_event(
            "root",
            "session_status_changed",
            {"status": "cancelled"},
        )
    )

    assert state.sessions["root"].status == "cancelled"


def test_tui_state_session_ended_updates_child_pane_status() -> None:
    state = TuiSessionState()
    _seed_root(state)

    state.apply(
        make_event(
            "root",
            "child_session_created",
            {
                "child_session_id": "child1",
                "agent_type": "explore",
                "title": "Explore",
                "status": "running",
            },
        )
    )
    state.apply(make_event("child1", "session_ended", {"status": "completed"}))

    assert state.sessions["child1"].status == "completed"
