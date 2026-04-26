from lcode.agent.sessions import AgentType, SessionStatus, SessionStore


def test_root_and_child_sessions_keep_parent_relationship() -> None:
    store = SessionStore()

    root = store.create_root(agent_type=AgentType.MAIN, workspace="/repo")
    child = store.create_child(parent_session_id=root.session_id, agent_type=AgentType.EXPLORE)

    assert child.parent_session_id == root.session_id
    assert child.root_session_id == root.session_id
    assert store.children_of(root.session_id) == [child.session_id]
    assert child.status is SessionStatus.CREATED


def test_session_event_contains_trace_identifiers() -> None:
    store = SessionStore()
    root = store.create_root(agent_type=AgentType.MAIN, workspace="/repo")

    event = root.event(kind="session_started", payload={"status": "running"})

    assert event.session_id == root.session_id
    assert event.root_session_id == root.session_id
    assert event.otel_trace_id
    assert event.otel_span_id
