from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from lcode.context import EnvironmentInfo, SystemPromptBuilder, load_agents_memory
from lcode.models import ModelProfile
from lcode.sessions import SessionState
from lcode.skills import SkillStore
from lcode.tools.base import ToolRegistry


@dataclass(frozen=True, slots=True)
class AgentTurnResult:
    output: str
    output_tokens: int


class EchoModelClient:
    def stream(self, user_input: str) -> Iterable[str]:
        yield f"Echo: {user_input}"


class AgentLoop:
    def __init__(
        self,
        *,
        model: EchoModelClient,
        model_profile: ModelProfile,
        skills: SkillStore,
        tools: ToolRegistry,
    ) -> None:
        self._model = model
        self._model_profile = model_profile
        self._skills = skills
        self._tools = tools

    def run_turn(self, *, session: SessionState, user_input: str) -> list[object]:
        events: list[object] = []
        events.append(session.event(kind="turn_started", payload={"input": user_input}))

        memory = load_agents_memory(session.workspace)
        events.append(
            session.event(
                kind="memory_loaded",
                payload={
                    "path": str(memory.path),
                    "exists": memory.exists,
                    "content_hash": memory.content_hash,
                    "size": memory.size,
                },
            )
        )

        visible_skills = self._skills.visible_index()
        events.append(
            session.event(
                kind="skill_index_injected",
                payload={"skills": [skill.name for skill in visible_skills]},
            )
        )

        environment = EnvironmentInfo.from_runtime(
            model=self._model_profile,
            working_directory=session.workspace,
            workspace_root=session.workspace,
            current_date=session.runtime_state.get("current_date", "1970-01-01"),
        )
        prompt = SystemPromptBuilder(
            base_prompt="You are L-code, a local code agent.",
            role_definition=f"You are the {session.agent_type.value} agent.",
            environment=environment,
            tool_descriptions=[
                f"{tool.name}: {tool.description}" for tool in self._tools.list_tools(session.agent_type.value)
            ],
            agents_memory=memory.content,
            visible_skills=visible_skills,
        ).build()
        session.context["system_prompt"] = prompt

        events.append(session.event(kind="model_started", payload={"model": self._model_profile.name}))
        output_parts: list[str] = []
        for delta in self._model.stream(user_input):
            output_parts.append(delta)
            events.append(session.event(kind="model_delta", payload={"delta": delta}))
        output = "".join(output_parts)
        output_tokens = len(output.split())
        session.message_history.append({"role": "user", "content": user_input})
        session.message_history.append({"role": "assistant", "content": output})
        session.runtime_state["last_turn_output_tokens"] = output_tokens
        events.append(
            session.event(
                kind="model_completed",
                payload={"output_tokens": output_tokens},
            )
        )
        events.append(
            session.event(
                kind="turn_completed",
                payload={"output": output, "output_tokens": output_tokens},
            )
        )
        return events
