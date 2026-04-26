from __future__ import annotations

import hashlib
import json
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any, Callable

from lcode.cancellation import CancellationToken, TurnCancelled
from lcode.context import EnvironmentInfo, SystemPromptBuilder, load_agents_memory, load_role_definition
from lcode.context.compaction import CompactionPolicy, build_compaction_summary, prune_tool_outputs
from lcode.events import RuntimeEvent
from lcode.models import ModelProfile
from lcode.models.client import ModelClient, ModelEventKind, ToolCall
from lcode.agent.sessions import AgentType, SessionState, SessionStatus
from lcode.skills import SkillStore
from lcode.subagents import StartedTask
from lcode.tools.base import ToolContext, ToolEffect, ToolRegistry, ToolResult
from lcode.tools.scheduler import ToolCallPlan, ToolScheduler
from lcode.tracing import NullTraceSink, TraceSink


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
        trace: TraceSink | None = None,
    ) -> None:
        self._model = model
        self._model_profile = model_profile
        self._skills = skills
        self._tools = tools
        self._create_child_session = create_child_session
        self._start_task = start_task
        self._compaction_policy = compaction_policy or CompactionPolicy()
        self._trace: TraceSink = trace or NullTraceSink()

    def run_turn(
        self,
        *,
        session: SessionState,
        user_input: str,
        turn_id: str | None = None,
        turn_span_id: str | None = None,
        cancellation_token: CancellationToken | None = None,
        event_sink: Callable[[RuntimeEvent], None] | None = None,
    ) -> list[RuntimeEvent]:
        token = cancellation_token or CancellationToken()
        events: list[RuntimeEvent] = []

        def emit(event: RuntimeEvent) -> None:
            events.append(event)
            if event_sink is not None:
                event_sink(event)

        def emit_all(new_events: list[RuntimeEvent]) -> None:
            for event in new_events:
                emit(event)

        emit(session.event(kind="turn_started", payload={"input": user_input}, turn_id=turn_id))
        emit_all(self._maybe_compact(session, turn_id=turn_id, turn_span_id=turn_span_id))

        memory_span = self._trace.start_span(
            name="memory.load",
            parent_span_id=turn_span_id,
            attributes={"session.id": session.session_id},
        )
        memory = load_agents_memory(session.workspace)
        self._trace.set_attributes(
            memory_span.span_id,
            {
                "path": str(memory.path),
                "exists": memory.exists,
                "content_hash": memory.content_hash,
                "size": memory.size,
            },
        )
        self._trace.add_event(
            turn_span_id or "",
            "memory.loaded",
            {"path": str(memory.path), "exists": memory.exists, "size": memory.size},
        )
        self._trace.end_span(memory_span.span_id, status="completed")
        emit(
            session.event(
                kind="memory_loaded",
                payload={
                    "path": str(memory.path),
                    "exists": memory.exists,
                    "content_hash": memory.content_hash,
                    "size": memory.size,
                },
                turn_id=turn_id,
            )
        )

        visible_skills = self._skills.visible_index()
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
        self._trace.add_event(
            turn_span_id or "",
            "prompt.role_loaded",
            {
                "path": str(role_definition.path),
                "exists": role_definition.exists,
                "content_hash": role_definition.content_hash,
                "size": role_definition.size,
            },
        )
        emit(
            session.event(
                kind="prompt_role_loaded",
                payload={
                    "path": str(role_definition.path),
                    "exists": role_definition.exists,
                    "content_hash": role_definition.content_hash,
                    "size": role_definition.size,
                },
                turn_id=turn_id,
            )
        )
        self._trace.add_event(
            turn_span_id or "",
            "environment.injected",
            {
                "model": environment.model,
                "provider_model_id": environment.provider_model_id,
                "working_directory": str(environment.working_directory),
                "workspace_root": str(environment.workspace_root),
                "is_git_repo": environment.is_git_repo,
                "platform": environment.platform,
                "current_date": environment.current_date,
            },
        )
        emit(
            session.event(
                kind="environment_injected",
                payload={
                    "model": environment.model,
                    "provider_model_id": environment.provider_model_id,
                    "working_directory": str(environment.working_directory),
                    "workspace_root": str(environment.workspace_root),
                    "is_git_repo": environment.is_git_repo,
                    "platform": environment.platform,
                    "current_date": environment.current_date,
                },
                turn_id=turn_id,
            )
        )
        tool_descriptions = [
            f"{tool.name}: {tool.description}" for tool in self._tools.list_tools(session.agent_type.value)
        ]
        self._trace.add_event(
            turn_span_id or "",
            "tool_descriptions.injected",
            {"count": len(tool_descriptions)},
        )
        emit(
            session.event(
                kind="tool_descriptions_injected",
                payload={"count": len(tool_descriptions)},
                turn_id=turn_id,
            )
        )
        self._trace.add_event(
            turn_span_id or "",
            "skill.index_injected",
            {"count": len(visible_skills)},
        )
        emit(
            session.event(
                kind="skill_index_injected",
                payload={"skills": [skill.name for skill in visible_skills]},
                turn_id=turn_id,
            )
        )

        compaction_summary_dict = session.context.get("compaction_summary")
        compaction_summary_text = ""
        if isinstance(compaction_summary_dict, dict):
            compaction_summary_text = str(compaction_summary_dict.get("summary", "")).strip()

        prompt = SystemPromptBuilder(
            base_prompt="You are L-code, a local code agent.",
            role_definition=role_definition.content,
            environment=environment,
            tool_descriptions=tool_descriptions,
            agents_memory=memory.content,
            visible_skills=visible_skills,
            compaction_summary=compaction_summary_text,
        ).build()
        session.context["system_prompt"] = prompt
        self._trace.add_event(
            turn_span_id or "",
            "prompt.built",
            {
                "content_hash": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "size": len(prompt.encode("utf-8")),
            },
        )
        emit(
            session.event(
                kind="prompt_built",
                payload={
                    "content_hash": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                    "size": len(prompt.encode("utf-8")),
                },
                turn_id=turn_id,
            )
        )

        emit(
            session.event(kind="model_started", payload={"model": self._model_profile.name}, turn_id=turn_id)
        )
        model_span = self._trace.start_span(
            name="model.call",
            parent_span_id=turn_span_id,
            attributes={
                "session.id": session.session_id,
                "agent.type": session.agent_type.value,
                "provider": self._model_profile.provider,
                "model": self._model_profile.provider_model_id,
                "stream.enabled": True,
                "input.size": len(user_input),
                "input.tokens": len(prompt.split()) + len(user_input.split()),
            },
        )
        finish_reason = "stop"
        model_failed = False
        output_parts: list[str] = []
        pending_tool_calls: list[ToolCall] = []
        # Accumulates the messages for the current turn (user input + tool iterations)
        current_turn_messages: list[dict[str, Any]] = [{"role": "user", "content": user_input}]

        try:
            while True:
                token.raise_if_cancelled()
                executed_tool = False
                messages = _build_messages(session=session, current_turn_messages=current_turn_messages)
                for model_event in self._model.stream(
                    messages,
                    tools=self._tool_schemas(session),
                    system_prompt=prompt,
                ):
                    token.raise_if_cancelled()
                    if model_event.kind is ModelEventKind.MESSAGE_DELTA:
                        if pending_tool_calls:
                            executed_tool = any(tool_call.name != "task" for tool_call in pending_tool_calls)
                            finish_reason = "tool_calls"
                            emit_all(
                                self._flush_tool_calls(
                                    session=session,
                                    tool_calls=pending_tool_calls,
                                    turn_id=turn_id,
                                    turn_span_id=turn_span_id,
                                    current_turn_messages=current_turn_messages,
                                    cancellation_token=token,
                                )
                            )
                            pending_tool_calls.clear()
                            token.raise_if_cancelled()
                        output_parts.append(model_event.delta)
                        self._trace.add_event(
                            model_span.span_id,
                            "model.delta",
                            {"size": len(model_event.delta)},
                        )
                        emit(
                            session.event(kind="model_delta", payload={"delta": model_event.delta}, turn_id=turn_id)
                        )
                    elif model_event.kind is ModelEventKind.TOOL_CALL_READY and model_event.tool_call is not None:
                        pending_tool_calls.append(model_event.tool_call)
                    elif model_event.kind is ModelEventKind.FAILED:
                        if pending_tool_calls:
                            executed_tool = any(tool_call.name != "task" for tool_call in pending_tool_calls)
                            finish_reason = "tool_calls"
                            emit_all(
                                self._flush_tool_calls(
                                    session=session,
                                    tool_calls=pending_tool_calls,
                                    turn_id=turn_id,
                                    turn_span_id=turn_span_id,
                                    current_turn_messages=current_turn_messages,
                                    cancellation_token=token,
                                )
                            )
                            pending_tool_calls.clear()
                            token.raise_if_cancelled()
                        model_failed = True
                        finish_reason = "failed"
                        emit(
                            session.event(
                                kind="error",
                                payload={"message": model_event.error or "model failed"},
                                turn_id=turn_id,
                            )
                        )
                    elif model_event.kind is ModelEventKind.COMPLETED:
                        if pending_tool_calls:
                            executed_tool = any(tool_call.name != "task" for tool_call in pending_tool_calls)
                            finish_reason = "tool_calls"
                            emit_all(
                                self._flush_tool_calls(
                                    session=session,
                                    tool_calls=pending_tool_calls,
                                    turn_id=turn_id,
                                    turn_span_id=turn_span_id,
                                    current_turn_messages=current_turn_messages,
                                    cancellation_token=token,
                                )
                            )
                            pending_tool_calls.clear()
                            token.raise_if_cancelled()
                        continue
                if pending_tool_calls:
                    executed_tool = any(tool_call.name != "task" for tool_call in pending_tool_calls)
                    finish_reason = "tool_calls"
                    emit_all(
                        self._flush_tool_calls(
                            session=session,
                            tool_calls=pending_tool_calls,
                            turn_id=turn_id,
                            turn_span_id=turn_span_id,
                            current_turn_messages=current_turn_messages,
                            cancellation_token=token,
                        )
                    )
                    pending_tool_calls.clear()
                    token.raise_if_cancelled()
                if model_failed or not executed_tool:
                    break
        except TurnCancelled:
            output = "".join(output_parts)
            output_tokens = len(output.split())
            self._trace.add_event(
                turn_span_id or "",
                "turn.cancelled",
                {"reason": token.reason},
            )
            self._trace.set_attributes(
                model_span.span_id,
                {
                    "output.tokens": output_tokens,
                    "output.size": len(output),
                    "finish.reason": "cancelled",
                    "cancelled": True,
                },
            )
            self._trace.end_span(model_span.span_id, status="cancelled")
            session.message_history.extend(current_turn_messages)
            session.message_history.append({"role": "assistant", "content": output})
            session.runtime_state["last_turn_output_tokens"] = output_tokens
            emit(
                session.event(
                    kind="turn_cancelled",
                    payload={"output": output, "output_tokens": output_tokens, "reason": token.reason},
                    turn_id=turn_id,
                )
            )
            return events

        output = "".join(output_parts)
        output_tokens = len(output.split())
        self._trace.set_attributes(
            model_span.span_id,
            {
                "output.tokens": output_tokens,
                "output.size": len(output),
                "finish.reason": finish_reason,
            },
        )
        self._trace.end_span(model_span.span_id, status="failed" if model_failed else "completed")

        # Commit the full turn to message history: current turn messages + final assistant response
        session.message_history.extend(current_turn_messages)
        session.message_history.append({"role": "assistant", "content": output})
        session.runtime_state["last_turn_output_tokens"] = output_tokens

        # Prune old tool outputs to keep context manageable
        prune_tool_outputs(session.message_history)

        emit(
            session.event(
                kind="model_completed",
                payload={"output_tokens": output_tokens},
                turn_id=turn_id,
            )
        )
        emit(
            session.event(
                kind="turn_completed",
                payload={"output": output, "output_tokens": output_tokens},
                turn_id=turn_id,
            )
        )
        if turn_span_id is not None:
            self._trace.set_attributes(
                turn_span_id,
                {"output.tokens": output_tokens},
            )
        return events

    def _flush_tool_calls(
        self,
        *,
        session: SessionState,
        tool_calls: list[ToolCall],
        turn_id: str | None = None,
        turn_span_id: str | None = None,
        current_turn_messages: list[dict[str, Any]],
        cancellation_token: CancellationToken | None = None,
    ) -> list[RuntimeEvent]:
        if not tool_calls:
            return []
        token = cancellation_token or CancellationToken()
        if token.cancelled:
            return []

        # Record the assistant decision as a structured message
        current_turn_messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": tc.call_id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.args, default=str),
                        },
                    }
                    for tc in tool_calls
                ],
            }
        )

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
            if token.cancelled:
                return events
            if len(batch) == 1 and batch[0].effect.value == "side_effect":
                events.extend(
                    self._execute_tool_call(
                        session=session,
                        tool_call=calls_by_id[batch[0].call_id],
                        turn_id=turn_id,
                        turn_span_id=turn_span_id,
                    )
                )
                if token.cancelled:
                    return events
                continue
            batch_calls = [calls_by_id[plan.call_id] for plan in batch]
            tool_spans: dict[str, str] = {}
            started_events: dict[str, RuntimeEvent] = {}
            for tool_call in batch_calls:
                span = self._open_tool_span(
                    tool_call=tool_call,
                    turn_span_id=turn_span_id,
                    session=session,
                )
                tool_spans[tool_call.call_id] = span.span_id
                started_event = session.event(
                    kind="tool_call_started",
                    payload={"call_id": tool_call.call_id, "name": tool_call.name},
                    turn_id=turn_id,
                )
                started_events[tool_call.call_id] = started_event
                events.append(started_event)
            executor = ThreadPoolExecutor(max_workers=len(batch_calls))
            cancelled = False
            try:
                future_by_call_id: dict[str, Future[ToolResult]] = {
                    tool_call.call_id: executor.submit(
                        self._tools.call,
                        tool_call.name,
                        tool_call.args,
                        self._tool_context(session),
                    )
                    for tool_call in batch_calls
                }
                pending = set(future_by_call_id.values())
                while pending:
                    if token.cancelled:
                        cancelled = True
                        for future in pending:
                            future.cancel()
                        for tool_call in batch_calls:
                            events.append(
                                session.event(
                                    kind="tool_call_cancelled",
                                    payload={
                                        "call_id": tool_call.call_id,
                                        "name": tool_call.name,
                                        "reason": token.reason,
                                    },
                                    turn_id=turn_id,
                                    parent_event_id=started_events[tool_call.call_id].event_id,
                                )
                            )
                            self._trace.end_span(tool_spans[tool_call.call_id], status="cancelled")
                        return events
                    done, pending = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
                    for done_future in done:
                        _ = done_future
                for tool_call in batch_calls:
                    events.extend(
                        self._record_tool_result(
                            session=session,
                            tool_call=tool_call,
                            result=future_by_call_id[tool_call.call_id].result(),
                            turn_id=turn_id,
                            parent_event_id=started_events[tool_call.call_id].event_id,
                            tool_span_id=tool_spans[tool_call.call_id],
                        )
                    )
            finally:
                executor.shutdown(wait=not cancelled, cancel_futures=cancelled)

        # Add tool result messages in the original call order so the model sees results in sequence
        history_by_call_id = {entry["call_id"]: entry for entry in session.tool_history}
        for tool_call in tool_calls:
            entry = history_by_call_id.get(tool_call.call_id)
            if entry is None:
                content = ""
            elif not entry.get("ok") and entry.get("error"):
                content = f"Error: {entry['error']}"
            elif tool_call.name == "task" and entry.get("data"):
                content = json.dumps(entry["data"], default=str)
            else:
                content = str(entry.get("content") or "")
            current_turn_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.call_id,
                    "content": content,
                }
            )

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

    def _maybe_compact(
        self,
        session: SessionState,
        *,
        turn_id: str | None = None,
        turn_span_id: str | None = None,
    ) -> list[RuntimeEvent]:
        last_output_tokens = int(session.runtime_state.get("last_turn_output_tokens", 0))
        context_estimate = _estimate_history_tokens(session.message_history)
        if not self._compaction_policy.should_compact(
            current_context_estimate_tokens=context_estimate,
            last_turn_output_tokens=last_output_tokens,
            model_context_window=self._model_profile.context_window,
        ):
            return []

        payload: dict[str, Any] = {
            "trigger_reason": "last_turn_output_tokens",
            "last_turn_output_tokens": last_output_tokens,
            "before_tokens_estimate": context_estimate,
        }
        compaction_span = self._trace.start_span(
            name="compaction",
            parent_span_id=turn_span_id,
            attributes={
                "session.id": session.session_id,
                "trigger.reason": "last_turn_output_tokens",
                "last_turn.output_tokens": last_output_tokens,
                "before.tokens_estimate": context_estimate,
            },
        )
        events = [session.event(kind="compaction_requested", payload=payload, turn_id=turn_id)]
        if self._create_child_session is not None:
            child = self._create_child_session(session, AgentType.COMPACTION)
            child.status = SessionStatus.RUNNING
            payload["child_session_id"] = child.session_id
            payload["agent_type"] = child.agent_type.value
            events.append(session.event(kind="child_session_created", payload=dict(payload), turn_id=turn_id))
        else:
            child = None
        events.append(session.event(kind="compaction_started", payload=dict(payload), turn_id=turn_id))
        summary = build_compaction_summary(session.message_history)
        session.context["compaction_summary"] = summary
        session.message_history.clear()
        summary_text = str(summary["summary"])
        if child is not None:
            child.message_history.append({"role": "user", "content": summary_text})
            events.append(child.event(kind="turn_started", payload={"input": summary_text}))
            child.message_history.append({"role": "assistant", "content": summary_text})
            events.append(child.event(kind="model_delta", payload={"delta": summary_text}))
            events.append(child.event(kind="turn_completed", payload={"output": summary_text}))
            child.status = SessionStatus.COMPLETED
            events.append(child.event(kind="session_ended", payload={"status": child.status.value}))
        after_estimate = len(summary_text.split())
        summary_hash = hashlib.sha256(summary_text.encode("utf-8")).hexdigest()
        self._trace.set_attributes(
            compaction_span.span_id,
            {
                "after.tokens_estimate": after_estimate,
                "summary.hash": summary_hash,
            },
        )
        self._trace.add_event(
            compaction_span.span_id,
            "compaction.summary_created",
            {"summary.hash": summary_hash, "after.tokens_estimate": after_estimate},
        )
        self._trace.end_span(compaction_span.span_id, status="completed")
        events.append(
            session.event(
                kind="compaction_completed",
                payload={**payload, "after_tokens_estimate": after_estimate},
                turn_id=turn_id,
            )
        )
        return events

    def _execute_tool_call(
        self,
        *,
        session: SessionState,
        tool_call: ToolCall,
        turn_id: str | None = None,
        turn_span_id: str | None = None,
    ) -> list[RuntimeEvent]:
        if tool_call.name == "task":
            return self._execute_task_tool(
                session=session,
                tool_call=tool_call,
                turn_id=turn_id,
                turn_span_id=turn_span_id,
            )

        tool_span = self._open_tool_span(
            tool_call=tool_call,
            turn_span_id=turn_span_id,
            session=session,
        )
        started_event = session.event(
            kind="tool_call_started",
            payload={"call_id": tool_call.call_id, "name": tool_call.name},
            turn_id=turn_id,
        )
        events: list[RuntimeEvent] = [started_event]
        result = self._tools.call(tool_call.name, tool_call.args, self._tool_context(session))
        events.extend(
            self._record_tool_result(
                session=session,
                tool_call=tool_call,
                result=result,
                turn_id=turn_id,
                parent_event_id=started_event.event_id,
                tool_span_id=tool_span.span_id,
            )
        )
        return events

    def _record_tool_result(
        self,
        *,
        session: SessionState,
        tool_call: ToolCall,
        result: ToolResult,
        turn_id: str | None = None,
        parent_event_id: str | None = None,
        tool_span_id: str | None = None,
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
            if tool_span_id is not None:
                self._trace.add_event(
                    tool_span_id,
                    "tool.stdout_chunk",
                    {"size": len(result.content)},
                )
            events.append(
                session.event(
                    kind="tool_call_output",
                    payload={
                        "call_id": tool_call.call_id,
                        "name": tool_call.name,
                        "stream": "stdout",
                        "chunk": result.content,
                    },
                    turn_id=turn_id,
                    parent_event_id=parent_event_id,
                )
            )
        stderr = result.data.get("stderr")
        if stderr:
            if tool_span_id is not None:
                self._trace.add_event(
                    tool_span_id,
                    "tool.stderr_chunk",
                    {"size": len(str(stderr))},
                )
            events.append(
                session.event(
                    kind="tool_call_output",
                    payload={
                        "call_id": tool_call.call_id,
                        "name": tool_call.name,
                        "stream": "stderr",
                        "chunk": str(stderr),
                    },
                    turn_id=turn_id,
                    parent_event_id=parent_event_id,
                )
            )
        if tool_span_id is not None:
            touched = _touched_paths(tool_call.name, tool_call.args, result)
            self._trace.set_attributes(
                tool_span_id,
                {
                    "status": "ok" if result.ok else "failed",
                    "output.size": len(result.content),
                    "touched.paths": touched,
                },
            )
            self._trace.end_span(
                tool_span_id,
                status="completed" if result.ok else "failed",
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
                turn_id=turn_id,
                parent_event_id=parent_event_id,
            )
        )
        return events

    def _execute_task_tool(
        self,
        *,
        session: SessionState,
        tool_call: ToolCall,
        turn_id: str | None = None,
        turn_span_id: str | None = None,
    ) -> list[RuntimeEvent]:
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
                    turn_id=turn_id,
                )
            ]

        task_span = self._open_tool_span(
            tool_call=tool_call,
            turn_span_id=turn_span_id,
            session=session,
        )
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
                session.event(kind="child_session_created", payload=data, turn_id=turn_id),
                session.event(kind="task_started", payload=data, turn_id=turn_id),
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
        self._trace.set_attributes(
            task_span.span_id,
            {
                "status": "started",
                "task.id": str(data.get("task_id", tool_call.call_id)),
                "child_session.id": str(data.get("child_session_id", "")),
                "agent.type": str(data.get("agent_type", "")),
            },
        )
        self._trace.end_span(task_span.span_id, status="completed")
        return events

    def _open_tool_span(
        self,
        *,
        tool_call: ToolCall,
        turn_span_id: str | None,
        session: SessionState,
    ) -> Any:
        return self._trace.start_span(
            name="tool.call",
            parent_span_id=turn_span_id,
            attributes={
                "tool.name": tool_call.name,
                "tool.call_id": tool_call.call_id,
                "session.id": session.session_id,
                "args.hash": _args_hash(tool_call.args),
            },
        )

    def _tool_context(self, session: SessionState) -> ToolContext:
        return ToolContext(
            session_id=session.session_id,
            agent_type=session.agent_type.value,
            workspace_root=str(session.workspace),
        )


def _estimate_history_tokens(message_history: list[dict[str, object]]) -> int:
    total = 0
    for message in message_history:
        content = message.get("content")
        if content:
            total += len(str(content).split())
        tool_calls = message.get("tool_calls")
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if isinstance(tc, dict):
                    args = tc.get("function", {})
                    if isinstance(args, dict):
                        total += len(str(args.get("arguments", "")).split())
    return total


def _build_messages(
    *,
    session: SessionState,
    current_turn_messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build the full messages list to send to the model for the current iteration."""
    messages: list[dict[str, Any]] = []

    # Previous turns' conversation history
    messages.extend(session.message_history)

    # Inject completed child-session summaries as user messages
    child_summaries = session.context.get("child_session_summaries", [])
    if isinstance(child_summaries, list):
        for summary in child_summaries:
            if isinstance(summary, dict):
                text = str(summary.get("summary", "")).strip()
                if text:
                    messages.append({"role": "user", "content": f"Background task completed: {text}"})

    # Current-turn messages (user input + any tool-call / tool-result iterations)
    messages.extend(current_turn_messages)

    return messages


def _args_hash(args: dict[str, Any]) -> str:
    try:
        encoded = json.dumps(args, sort_keys=True, default=str)
    except (TypeError, ValueError):
        encoded = repr(sorted(args.items()))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _touched_paths(name: str, args: dict[str, Any], result: ToolResult) -> list[str]:
    if name in {"read", "edit", "write"}:
        path = args.get("path")
        return [str(path)] if path else []
    if name == "glob":
        return [str(args.get("path", "."))]
    if name == "grep":
        path = args.get("path")
        return [str(path)] if path else []
    if name == "bash":
        cwd = args.get("cwd")
        return [str(cwd)] if cwd else []
    if name == "skill":
        root = result.data.get("root_path")
        return [str(root)] if root else []
    return []
