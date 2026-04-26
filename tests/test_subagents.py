from pathlib import Path

from lcode.agent.sessions import AgentType, SessionStore
from lcode.subagents import SubAgentManager


def test_subagent_manager_starts_and_completes_child_session(tmp_path: Path) -> None:
    store = SessionStore()
    parent = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    manager = SubAgentManager(session_store=store)

    started = manager.start_task(
        parent_session=parent,
        task_id="task_1",
        agent_type=AgentType.EXPLORE,
        prompt="inspect files",
        title="Explore",
    )
    completion_events = manager.run_pending()

    assert started.child_session.parent_session_id == parent.session_id
    assert started.data["child_session_id"] == started.child_session.session_id
    assert [event.kind for event in started.events] == ["child_session_created", "task_started"]
    assert [event.kind for event in completion_events] == [
        "turn_started",
        "model_delta",
        "turn_completed",
        "task_completed",
    ]
    assert parent.context["child_session_summaries"][0]["task_id"] == "task_1"
    assert parent.context["child_session_summaries"][0]["status"] == "completed"
    assert started.child_session.status.value == "completed"
