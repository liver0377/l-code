from __future__ import annotations

from collections import deque
from datetime import date
from pathlib import Path
from threading import Thread

from lcode.agent import AgentLoop
from lcode.cancellation import CancellationToken
from lcode.models import ModelProfile
from lcode.models.client import create_model_client
from lcode.models.client import ModelClient
from lcode.ids import new_id
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.agent.sessions import AgentType, SessionState, SessionStatus, SessionStore
from lcode.skills import SkillStore
from lcode.subagents import PendingTask, StartedTask, SubAgentManager
from lcode.tools.base import ToolRegistry
from lcode.tools.builtin import (
    register_builtin_file_tools,
    register_builtin_process_tools,
    register_builtin_skill_tools,
    register_builtin_task_tool,
)
from lcode.tracing import TraceManager, TraceSpan


class ServerRuntime:
    def __init__(
        self,
        *,
        bridge: AgentServiceBridge,
        workspace: str | Path,
        trace_path: str | Path | None = None,
        otlp_endpoint: str | None = None,
        provider_model_id: str = "local/echo",
        model: ModelClient | None = None,
        run_subagents_in_background: bool = False,
    ) -> None:
        self.bridge = bridge
        self.workspace = Path(workspace)
        self.trace_manager = TraceManager.with_exporters(
            local_file_path=trace_path or self.workspace / ".lcode" / "traces" / "latest.jsonl",
            otlp_endpoint=otlp_endpoint,
        )
        self._session_spans: dict[str, TraceSpan] = {}
        self.sessions = SessionStore()
        self.subagents = SubAgentManager(session_store=self.sessions)
        self.run_subagents_in_background = run_subagents_in_background
        self.running = True
        self.root_session_id: str | None = None
        self._active_turn_tokens: dict[str, CancellationToken] = {}
        self._deferred_commands: deque[AgentCommand] = deque()
        self.tools = ToolRegistry()
        register_builtin_file_tools(self.tools)
        register_builtin_process_tools(self.tools)
        register_builtin_skill_tools(self.tools, skill_root=self.workspace / "skills")
        register_builtin_task_tool(self.tools)
        self.agent_loop = AgentLoop(
            model=model or create_model_client(provider_model_id=provider_model_id),
            model_profile=ModelProfile(
                name=provider_model_id,
                provider=provider_model_id.split("/", 1)[0],
                provider_model_id=provider_model_id,
                context_window=8192,
            ),
            skills=SkillStore(self.workspace / "skills"),
            tools=self.tools,
            create_child_session=lambda parent, agent_type: self.sessions.create_child(
                parent_session_id=parent.session_id,
                agent_type=agent_type,
            ),
            start_task=self._start_subagent_task,
            trace=self.trace_manager,
        )

    def handle_command(self, command: AgentCommand) -> None:
        if command.kind is CommandKind.START_SESSION:
            self._start_session(command)
        elif command.kind is CommandKind.RUN_TURN:
            self._run_turn(command)
        elif command.kind is CommandKind.SHUTDOWN:
            self.running = False
        elif command.kind is CommandKind.CANCEL_SESSION:
            self._cancel_session(command)
        elif command.kind is CommandKind.CANCEL_TURN:
            self._cancel_turn(command)
        elif command.kind is CommandKind.LOAD_SKILL:
            self._load_skill(command)
        else:
            self.bridge.emit_event(
                self._root_session().event(
                    kind="error",
                    payload={"message": f"Unsupported command: {command.kind.value}"},
                )
            )

    def _start_session(self, command: AgentCommand) -> None:
        workspace = Path(str(command.payload.get("workspace", self.workspace)))
        session = self.sessions.create_root(agent_type=AgentType.MAIN, workspace=workspace)
        session_span = self.trace_manager.start_span(
            name="session",
            attributes={
                "session.id": session.session_id,
                "session.root_id": session.root_session_id,
                "agent.type": session.agent_type.value,
                "workspace": str(workspace),
            },
        )
        self._session_spans[session.session_id] = session_span
        session.otel_trace_id = session_span.trace_id
        session.otel_span_id = session_span.span_id
        session.status = SessionStatus.RUNNING
        session.runtime_state["current_date"] = date.today().isoformat()
        self.root_session_id = session.session_id
        self._emit(session.event(kind="session_created", payload={"workspace": str(workspace)}))
        self._emit(session.event(kind="session_started", payload={"status": session.status.value}))

    def _run_turn(self, command: AgentCommand) -> None:
        session = self.sessions.get(command.session_id or self._root_session().session_id)
        user_input = str(command.payload.get("input", ""))
        parent_span = self._session_spans[session.session_id]
        turn_id = new_id("turn")
        turn_span = self.trace_manager.start_span(
            name="turn",
            parent_span_id=parent_span.span_id,
            attributes={"session.id": session.session_id, "turn.id": turn_id, "input.size": len(user_input)},
        )
        token = self._active_turn_token(session.session_id)
        turn_status = "completed"

        def emit_turn_event(event: object) -> None:
            nonlocal turn_status
            if getattr(event, "kind", "") == "turn_cancelled":
                turn_status = "cancelled"
            self.trace_manager.add_event(
                turn_span.span_id,
                "runtime.event_emitted",
                {"kind": getattr(event, "kind"), "session.id": getattr(event, "session_id")},
            )
            self._emit(event)

        try:
            self.agent_loop.run_turn(
                session=session,
                user_input=user_input,
                turn_id=turn_id,
                turn_span_id=turn_span.span_id,
                cancellation_token=token,
                event_sink=emit_turn_event,
            )
            if turn_status != "cancelled" and not self.run_subagents_in_background:
                self._drain_pending_subagents()
        finally:
            self._active_turn_tokens.pop(session.session_id, None)
            self.trace_manager.end_span(turn_span.span_id, status=turn_status)
            self.trace_manager.flush()

    def _drain_pending_subagents(self) -> None:
        while self.subagents.has_pending():
            task = self.subagents.pop_next()
            if task is None:
                break
            self._run_child_task(task)

    def process_next_pending_subagent(self) -> bool:
        task = self.subagents.pop_next()
        if task is None:
            return False
        self._run_child_task(task)
        self.trace_manager.flush()
        return True

    def _run_child_task(self, task: PendingTask) -> None:
        child = task.child_session
        prompt = task.data["prompt"]
        child_session_span = self._session_spans[child.session_id]
        turn_id = new_id("turn")
        child_turn_span = self.trace_manager.start_span(
            name="turn",
            parent_span_id=child_session_span.span_id,
            attributes={"session.id": child.session_id, "turn.id": turn_id, "input.size": len(prompt)},
        )
        token = self._active_turn_token(child.session_id)
        turn_status = "completed"

        def emit_child_event(event: object) -> None:
            nonlocal turn_status
            if getattr(event, "kind", "") == "turn_cancelled":
                turn_status = "cancelled"
            self.trace_manager.add_event(
                child_turn_span.span_id,
                "runtime.event_emitted",
                {"kind": getattr(event, "kind"), "session.id": getattr(event, "session_id")},
            )
            self._emit(event)

        try:
            self.agent_loop.run_turn(
                session=child,
                user_input=prompt,
                turn_id=turn_id,
                turn_span_id=child_turn_span.span_id,
                cancellation_token=token,
                event_sink=emit_child_event,
            )
        except Exception as exc:  # noqa: BLE001 — surface as task_failed
            self._active_turn_tokens.pop(child.session_id, None)
            self._fail_child_task(task, child_turn_span.span_id, child_session_span.span_id, exc)
            return

        self._active_turn_tokens.pop(child.session_id, None)
        if turn_status == "cancelled":
            self.trace_manager.end_span(child_turn_span.span_id, status="cancelled")
            child.status = SessionStatus.CANCELLED
            cancelled_result: dict[str, object] = {
                "task_id": task.data["task_id"],
                "child_session_id": child.session_id,
                "agent_type": task.data["agent_type"],
                "status": "cancelled",
                "summary": "",
                "artifacts": [],
                "error": None,
            }
            task.parent_session.context.setdefault("child_session_summaries", []).append(cancelled_result)
            self._emit(task.parent_session.event(kind="task_cancelled", payload=cancelled_result))
            self._emit(child.event(kind="session_ended", payload={"status": child.status.value}))
            self.trace_manager.end_span(child_session_span.span_id, status="cancelled")
            return

        self.trace_manager.end_span(child_turn_span.span_id, status="completed")
        child.status = SessionStatus.COMPLETED
        summary = _last_assistant_message(child) or (
            f"Completed {child.agent_type.value} task: {prompt}"
        )
        result: dict[str, object] = {
            "task_id": task.data["task_id"],
            "child_session_id": child.session_id,
            "agent_type": task.data["agent_type"],
            "status": "completed",
            "summary": summary,
            "artifacts": [],
            "error": None,
        }
        task.parent_session.context.setdefault("child_session_summaries", []).append(result)
        self._emit(task.parent_session.event(kind="task_completed", payload=result))
        self._emit(child.event(kind="session_ended", payload={"status": child.status.value}))
        self.trace_manager.add_event(
            child_session_span.span_id,
            "task.status_changed",
            {"status": "completed", "task.id": task.data["task_id"], "session.id": child.session_id},
        )
        self.trace_manager.set_attributes(
            child_session_span.span_id,
            {"status": "completed"},
        )
        self.trace_manager.end_span(child_session_span.span_id, status="completed")

    def _fail_child_task(
        self,
        task: PendingTask,
        child_turn_span_id: str,
        child_session_span_id: str,
        exc: BaseException,
    ) -> None:
        child = task.child_session
        child.status = SessionStatus.FAILED
        self.trace_manager.end_span(child_turn_span_id, status="failed")
        result: dict[str, object] = {
            "task_id": task.data["task_id"],
            "child_session_id": child.session_id,
            "agent_type": task.data["agent_type"],
            "status": "failed",
            "summary": "",
            "artifacts": [],
            "error": str(exc),
        }
        task.parent_session.context.setdefault("child_session_summaries", []).append(result)
        self._emit(task.parent_session.event(kind="task_failed", payload=result))
        self._emit(child.event(kind="session_ended", payload={"status": child.status.value}))
        self.trace_manager.add_event(
            child_session_span_id,
            "task.status_changed",
            {"status": "failed", "task.id": task.data["task_id"], "session.id": child.session_id},
        )
        self.trace_manager.set_attributes(
            child_session_span_id,
            {"status": "failed"},
        )
        self.trace_manager.end_span(child_session_span_id, status="failed")

    def _cancel_session(self, command: AgentCommand) -> None:
        session = self.sessions.get(command.session_id or self._root_session().session_id)
        session.status = SessionStatus.CANCELLED
        token = self._active_turn_tokens.get(session.session_id)
        if token is not None:
            token.cancel("session cancelled")
        self._emit(
            session.event(
                kind="session_status_changed",
                payload={"status": session.status.value},
            )
        )

    def _cancel_turn(self, command: AgentCommand) -> None:
        session = self.sessions.get(command.session_id or self._root_session().session_id)
        token = self._active_turn_tokens.get(session.session_id)
        if token is not None:
            token.cancel("turn cancelled")
            self.trace_manager.add_event(
                session.otel_span_id,
                "turn.cancel_requested",
                {"session.id": session.session_id},
            )
            return
        self._emit(session.event(kind="turn_cancelled", payload={"status": "cancelled"}))

    def _load_skill(self, command: AgentCommand) -> None:
        session = self._root_session()
        skill_name = str(command.payload["name"])
        loaded = SkillStore(self.workspace / "skills").load(skill_name)
        self._emit(
            session.event(
                kind="skill_loaded",
                payload={
                    "name": loaded.name,
                    "description": loaded.description,
                    "root_path": str(loaded.root_path),
                    "content": loaded.skill_md_content,
                    "files_preview": list(loaded.files_preview),
                    "directories": list(loaded.directories),
                },
            )
        )

    def _start_subagent_task(
        self,
        parent: SessionState,
        task_id: str,
        agent_type: AgentType,
        prompt: str,
        title: str,
    ) -> StartedTask:
        started = self.subagents.start_task(
            parent_session=parent,
            task_id=task_id,
            agent_type=agent_type,
            prompt=prompt,
            title=title,
        )
        parent_span = self._session_spans[parent.session_id]
        child = started.child_session
        child_span = self.trace_manager.start_span(
            name="session",
            parent_span_id=parent_span.span_id,
            attributes={
                "session.id": child.session_id,
                "session.parent_id": parent.session_id,
                "session.root_id": child.root_session_id,
                "agent.type": child.agent_type.value,
                "workspace": str(child.workspace),
                "task.id": task_id,
            },
        )
        self._session_spans[child.session_id] = child_span
        child.otel_trace_id = child_span.trace_id
        child.otel_span_id = child_span.span_id
        self.trace_manager.add_event(
            child_span.span_id,
            "task.status_changed",
            {"status": "started", "task.id": task_id, "session.id": child.session_id},
        )
        return started

    def _root_session(self) -> SessionState:
        if self.root_session_id is None:
            raise RuntimeError("No root session has been started")
        return self.sessions.get(self.root_session_id)

    def _active_turn_token(self, session_id: str) -> CancellationToken:
        token = CancellationToken()
        token.set_check_hook(lambda: self._poll_cancellation_commands())
        self._active_turn_tokens[session_id] = token
        return token

    def _poll_cancellation_commands(self) -> None:
        while command := self.bridge.receive_command_nowait():
            if command.kind in {CommandKind.CANCEL_TURN, CommandKind.CANCEL_SESSION, CommandKind.SHUTDOWN}:
                self.handle_command(command)
            else:
                self._deferred_commands.append(command)

    def receive_command(self, timeout: float | None = None) -> AgentCommand | None:
        if self._deferred_commands:
            return self._deferred_commands.popleft()
        return self.bridge.receive_command(timeout=timeout)

    def _emit(self, event: object) -> None:
        if hasattr(event, "otel_span_id") and self.trace_manager.has_span(getattr(event, "otel_span_id")):
            self.trace_manager.add_event(
                getattr(event, "otel_span_id"),
                "runtime.event_emitted",
                {"kind": getattr(event, "kind"), "session.id": getattr(event, "session_id")},
            )
        self.bridge.emit_event(event)  # type: ignore[arg-type]

    def flush_traces(self) -> None:
        for span in self._session_spans.values():
            if span.status == "running":
                self.trace_manager.end_span(span.span_id, status="completed")
        self.trace_manager.flush()


class ThreadedServerRuntime:
    def __init__(
        self,
        *,
        bridge: AgentServiceBridge,
        workspace: str | Path,
        provider_model_id: str = "local/echo",
        otlp_endpoint: str | None = None,
        model: ModelClient | None = None,
    ) -> None:
        self.bridge = bridge
        self.runtime = ServerRuntime(
            bridge=bridge,
            workspace=workspace,
            provider_model_id=provider_model_id,
            otlp_endpoint=otlp_endpoint,
            model=model,
            run_subagents_in_background=True,
        )
        self._thread = Thread(target=self._run, name="lcode-server", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        while self.runtime.running:
            command = self.runtime.receive_command(timeout=0.1)
            if command is not None:
                self.runtime.handle_command(command)
                continue
            self.runtime.process_next_pending_subagent()


def _last_assistant_message(session: SessionState) -> str:
    for message in reversed(session.message_history):
        if message.get("role") == "assistant":
            content = message.get("content")
            if content:
                return str(content)
    return ""
