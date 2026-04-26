from pathlib import Path

from lcode.agent import AgentLoop
from lcode.agent.sessions import AgentType, SessionStore
from lcode.context.compaction import CompactionPolicy
from lcode.models import ModelProfile
from lcode.models.client import EchoModelClient
from lcode.skills import SkillStore
from lcode.tools.base import ToolRegistry


def test_agent_loop_compacts_when_last_output_predicts_context_pressure(tmp_path: Path) -> None:
    store = SessionStore()
    session = store.create_root(agent_type=AgentType.MAIN, workspace=tmp_path)
    session.runtime_state["last_turn_output_tokens"] = 10
    session.message_history.extend(
        [
            {"role": "user", "content": "old question"},
            {"role": "assistant", "content": "old answer"},
        ]
    )
    loop = AgentLoop(
        model=EchoModelClient(),
        model_profile=ModelProfile(
            name="echo",
            provider="local",
            provider_model_id="local/echo",
            context_window=12,
        ),
        skills=SkillStore(tmp_path / "skills"),
        tools=ToolRegistry(),
        create_child_session=lambda parent, agent_type: store.create_child(
            parent_session_id=parent.session_id,
            agent_type=agent_type,
        ),
        compaction_policy=CompactionPolicy(threshold_ratio=0.5),
    )

    events = loop.run_turn(session=session, user_input="new question")

    assert "compaction_requested" in [event.kind for event in events]
    assert "compaction_started" in [event.kind for event in events]
    assert "compaction_completed" in [event.kind for event in events]
    child_id = store.children_of(session.session_id)[0]
    assert store.get(child_id).agent_type is AgentType.COMPACTION
    assert session.context["compaction_summary"]["summary"] == "old question\nold answer"
