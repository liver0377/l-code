from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from lcode.context import EnvironmentInfo, SystemPromptBuilder, load_agents_memory, load_role_definition
from lcode.context.compaction import CompactionPolicy, build_compaction_summary
from lcode.events import RuntimeEvent
from lcode.models import ModelProfile
from lcode.models.client import ModelClient, ModelEventKind, ToolCall
from lcode.agent.sessions import AgentType, SessionState
from lcode.skills import SkillStore
from lcode.subagents import StartedTask
from lcode.tools.base import ToolEffect, ToolRegistry, ToolResult
from lcode.tools.scheduler import ToolCallPlan, ToolScheduler


@dataclass(frozen=True, slots=True)
class AgentTurnResult:
    output: str
    output_tokens: int


class AgentLoop:
    def __init__(
        self,
        *,
        model: ModelClient,
        model_profile: ModelProfile,
        skills: SkillStore,
        tools: ToolRegistry,
        create_child_session: Callable[[SessionState, AgentType], SessionState] | None = None,
        start_task: Callable[[SessionState, str, AgentType, str, str], StartedTask] | None = None,
        compaction_policy: CompactionPolicy | None = None,
    ) -> None:
        self._model = model
        self._model_profile = model_profile
        self._skills = skills
        self._tools = tools
        self._create_child_session = create_child_session
        self._start_task = start_task
        self._compaction_policy = compaction_policy or CompactionPolicy()

    def run_turn(self, *, session: SessionState, user_input: str) -> list[RuntimeEvent]:
        events: list[RuntimeEvent] = []
        events.append(session.event(kind="turn_started", payload={"input": user_input}))
        events.extend(self._maybe_compact(session))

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
        role_definition = load_role_definition(
            session.workspace,
            agent_type=session.agent_type.value,
            fallback=f"You are the {session.agent_type.value} agent.",
        )
        prompt = SystemPromptBuilder(
            base_prompt="You are L-code, a local code agent.",
            role_definition=role_definition.content,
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
        pending_tool_calls: list[ToolCall] = []
        for model_event in self._model.stream(user_input, tools=self._tool_schemas(session)):
            if model_event.kind is ModelEventKind.MESSAGE_DELTA:
                events.extend(self._flush_tool_calls(session=session, tool_calls=pending_tool_calls))
                pending_tool_calls.clear()
                output_parts.append(model_event.delta)
                events.append(session.event(kind="model_delta", payload={"delta": model_event.delta}))
            elif model_event.kind is ModelEventKind.TOOL_CALL_READY and model_event.tool_call is not None:
                pending_tool_calls.append(model_event.tool_call)
            elif model_event.kind is ModelEventKind.FAILED:
                events.extend(self._flush_tool_calls(session=session, tool_calls=pending_tool_calls))
                pending_tool_calls.clear()
                events.append(session.event(kind="error", payload={"message": model_event.error or "model failed"}))
            elif model_event.kind is ModelEventKind.COMPLETED:
                events.extend(self._flush_tool_calls(session=session, tool_calls=pending_tool_calls))
                pending_tool_calls.clear()
        events.extend(self._flush_tool_calls(session=session, tool_calls=pending_tool_calls))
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

    def _flush_tool_calls(self, *, session: SessionState, tool_calls: list[ToolCall]) -> list[RuntimeEvent]:
        if not tool_calls:
            return []
        scheduler = ToolScheduler()
        for tool_call in tool_calls:
            scheduler.add(
                ToolCallPlan(
                    call_id=tool_call.call_id,
                    tool_name=tool_call.name,
                    effect=self._tool_effect(tool_call.name),
                    args=tool_call.args,
                )
            )

        events: list[RuntimeEvent] = []
        calls_by_id = {tool_call.call_id: tool_call for tool_call in tool_calls}
        while batch := scheduler.next_runnable_batch():
            if len(batch) == 1 and batch[0].effect.value == "side_effect":
                events.extend(self._execute_tool_call(session=session, tool_call=calls_by_id[batch[0].call_id]))
                continue
            batch_calls = [calls_by_id[plan.call_id] for plan in batch]
            for tool_call in batch_calls:
                events.append(
                    session.event(
                        kind="tool_call_started",
                        payload={"call_id": tool_call.call_id, "name": tool_call.name},
                    )
                )
            for tool_call in batch_calls:
                events.extend(self._execute_regular_tool_result(session=session, tool_call=tool_call))
        return events

    def _tool_effect(self, tool_name: str) -> ToolEffect:
        if tool_name == "task":
            return ToolEffect.SIDE_EFFECT
        return self._tools.definition(tool_name).effect

    def _tool_schemas(self, session: SessionState) -> list[dict[str, object]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in self._tools.list_tools(session.agent_type.value)
        ]

    def _maybe_compact(self, session: SessionState) -> list[RuntimeEvent]:
        last_output_tokens = int(session.runtime_state.get("last_turn_output_tokens", 0))
        context_estimate = _estimate_history_tokens(session.message_history)
        if not self._compaction_policy.should_compact(
            current_context_estimate_tokens=context_estimate,
            last_turn_output_tokens=last_output_tokens,
            model_context_window=self._model_profile.context_window,
        ):
            return []

        payload = {
            "trigger_reason": "last_turn_output_tokens",
            "last_turn_output_tokens": last_output_tokens,
            "before_tokens_estimate": context_estimate,
        }
        events = [session.event(kind="compaction_requested", payload=payload)]
        if self._create_child_session is not None:
            child = self._create_child_session(session, AgentType.COMPACTION)
            payload["child_session_id"] = child.session_id
            events.append(session.event(kind="child_session_created", payload=payload))
        events.append(session.event(kind="compaction_started", payload=payload))
        summary = build_compaction_summary(session.message_history)
        session.context["compaction_summary"] = summary
        session.message_history.clear()
        events.append(
            session.event(
                kind="compaction_completed",
                payload={**payload, "after_tokens_estimate": len(summary["summary"].split())},
            )
        )
        return events

    def _execute_tool_call(self, *, session: SessionState, tool_call: ToolCall) -> list[RuntimeEvent]:
        if tool_call.name == "task":
            return self._execute_task_tool(session=session, tool_call=tool_call)

        events: list[RuntimeEvent] = [
            session.event(
                kind="tool_call_started",
                payload={"call_id": tool_call.call_id, "name": tool_call.name},
            )
        ]
        result = self._tools.call(tool_call.name, tool_call.args)
        events.extend(self._record_tool_result(session=session, tool_call=tool_call, result=result))
        return events

    def _execute_regular_tool_result(self, *, session: SessionState, tool_call: ToolCall) -> list[RuntimeEvent]:
        result = self._tools.call(tool_call.name, tool_call.args)
        return self._record_tool_result(session=session, tool_call=tool_call, result=result)

    def _record_tool_result(
        self,
        *,
        session: SessionState,
        tool_call: ToolCall,
        result: ToolResult,
    ) -> list[RuntimeEvent]:
        session.tool_history.append(
            {
                "call_id": tool_call.call_id,
                "name": tool_call.name,
                "ok": result.ok,
                "content": result.content,
                "data": result.data,
                "error": result.error,
            }
        )
        events: list[RuntimeEvent] = []
        if result.content:
            events.append(
                session.event(
                    kind="tool_call_output",
                    payload={
                        "call_id": tool_call.call_id,
                        "name": tool_call.name,
                        "stream": "stdout",
                        "chunk": result.content,
                    },
                )
            )
        stderr = result.data.get("stderr")
        if stderr:
            events.append(
                session.event(
                    kind="tool_call_output",
                    payload={
                        "call_id": tool_call.call_id,
                        "name": tool_call.name,
                        "stream": "stderr",
                        "chunk": str(stderr),
                    },
                )
            )
        events.append(
            session.event(
                kind="tool_call_completed",
                payload={
                    "call_id": tool_call.call_id,
                    "name": tool_call.name,
                    "ok": result.ok,
                    "error": result.error,
                },
            )
        )
        return events

    def _execute_task_tool(self, *, session: SessionState, tool_call: ToolCall) -> list[RuntimeEvent]:
        if self._start_task is None and self._create_child_session is None:
            error = "task tool is not available in this session"
            session.tool_history.append(
                {
                    "call_id": tool_call.call_id,
                    "name": "task",
                    "ok": False,
                    "content": "",
                    "data": {},
                    "error": error,
                }
            )
            return [
                session.event(
                    kind="tool_call_completed",
                    payload={"call_id": tool_call.call_id, "name": "task", "ok": False, "error": error},
                )
            ]

        requested_agent = AgentType(str(tool_call.args.get("agent_type", AgentType.GENERAL.value)))
        prompt = str(tool_call.args.get("prompt", ""))
        title = str(tool_call.args.get("title", ""))
        if self._start_task is not None:
            started = self._start_task(session, tool_call.call_id, requested_agent, prompt, title)
            data = started.data
            events = started.events
        else:
            if self._create_child_session is None:
                raise RuntimeError("task tool is not available in this session")
            child = self._create_child_session(session, requested_agent)
            data = {
                "task_id": tool_call.call_id,
                "child_session_id": child.session_id,
                "agent_type": requested_agent.value,
                "status": "started",
                "title": title,
                "prompt": prompt,
            }
            events = [
                session.event(kind="child_session_created", payload=data),
                session.event(kind="task_started", payload=data),
            ]
        session.tool_history.append(
            {
                "call_id": tool_call.call_id,
                "name": "task",
                "ok": True,
                "content": "",
                "data": data,
                "error": None,
            }
        )
        return events


def _estimate_history_tokens(message_history: list[dict[str, object]]) -> int:
    return sum(len(str(message.get("content", "")).split()) for message in message_history)
