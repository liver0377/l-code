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
