from pathlib import Path

from lcode.agent import AgentLoop
from lcode.agent.sessions import AgentType, SessionStore
from lcode.context.compaction import CompactionPolicy, prune_tool_outputs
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
    child = store.get(child_id)
    assert child.agent_type is AgentType.COMPACTION
    assert child.status.value == "completed"
    assert child.message_history == [
        {"role": "user", "content": "old question\nold answer"},
        {"role": "assistant", "content": "old question\nold answer"},
    ]
    assert session.context["compaction_summary"]["summary"] == "old question\nold answer"
    child_kinds = [event.kind for event in events if event.session_id == child_id]
    assert child_kinds == ["turn_started", "model_delta", "turn_completed", "session_ended"]


def test_prune_tool_outputs_clears_old_tool_results_beyond_budget() -> None:
    # Two old tool results each of 30k words; the second one (when walked backwards) will push
    # cumulative past PRUNE_PROTECT_TOKENS (40k), so the first one gets cleared.
    chunk = " ".join(["word"] * 30_000)
    recent_chunk = " ".join(["word"] * 30_000)
    history: list[dict[str, object]] = [
        {"role": "user", "content": "turn 1"},
        {"role": "assistant", "tool_calls": [{"id": "c0"}]},
        {"role": "tool", "tool_call_id": "c0", "content": chunk},   # oldest — should be cleared
        {"role": "assistant", "content": "done 0"},
        {"role": "user", "content": "turn 2"},
        {"role": "assistant", "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "tool_call_id": "c1", "content": chunk},   # second old — within 40k budget from end, triggers prune of older
        {"role": "assistant", "content": "done 1"},
        {"role": "user", "content": "turn 3"},                       # protect_from = index 8
        {"role": "assistant", "tool_calls": [{"id": "c2"}]},
        {"role": "tool", "tool_call_id": "c2", "content": recent_chunk},  # protected
        {"role": "assistant", "content": "done 2"},
        {"role": "user", "content": "turn 4"},
    ]

    prune_tool_outputs(history)

    # Tool result from turn 1 is the oldest unprotected result and exceeds 40k budget → cleared
    assert history[2]["content"] == "[old tool result content cleared]"
    # Tool result from turn 3 (within the last 2 user turns) should be untouched
    assert history[10]["content"] == recent_chunk


def test_prune_tool_outputs_leaves_history_intact_when_within_budget() -> None:
    small_content = "tiny result"
    history: list[dict[str, object]] = [
        {"role": "user", "content": "turn 1"},
        {"role": "tool", "tool_call_id": "c1", "content": small_content},
        {"role": "user", "content": "turn 2"},
        {"role": "tool", "tool_call_id": "c2", "content": small_content},
        {"role": "user", "content": "turn 3"},
    ]

    prune_tool_outputs(history)

    assert history[1]["content"] == small_content
    assert history[3]["content"] == small_content


def test_prune_tool_outputs_does_nothing_with_fewer_than_two_user_turns() -> None:
    history: list[dict[str, object]] = [
        {"role": "user", "content": "only turn"},
        {"role": "tool", "tool_call_id": "c1", "content": "big " * 50_000},
    ]

    prune_tool_outputs(history)

    assert history[1]["content"] != "[old tool result content cleared]"
