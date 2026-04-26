from __future__ import annotations

from datetime import date
from pathlib import Path
from threading import Thread

from lcode.agent import AgentLoop
from lcode.models import ModelProfile
from lcode.models.client import create_model_client
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.agent.sessions import AgentType, SessionState, SessionStatus, SessionStore
from lcode.skills import SkillStore
from lcode.tools.base import ToolRegistry
from lcode.tools.builtin import (
    register_builtin_file_tools,
    register_builtin_process_tools,
    register_builtin_skill_tools,
)
from lcode.tracing import TraceManager, TraceSpan


class ServerRuntime:
    def __init__(
        self,
        *,
        bridge: AgentServiceBridge,
        workspace: str | Path,
        trace_path: str | Path | None = None,
        provider_model_id: str = "local/echo",
    ) -> None:
        self.bridge = bridge
        self.workspace = Path(workspace)
        self.trace_manager = TraceManager.local_file(
            trace_path or self.workspace / ".lcode" / "traces" / "latest.jsonl"
        )
        self._session_spans: dict[str, TraceSpan] = {}
        self.sessions = SessionStore()
        self.running = True
        self.root_session_id: str | None = None
        self.tools = ToolRegistry()
        register_builtin_file_tools(self.tools)
        register_builtin_process_tools(self.tools)
        register_builtin_skill_tools(self.tools, skill_root=self.workspace / "skills")
        self.agent_loop = AgentLoop(
            model=create_model_client(provider_model_id=provider_model_id),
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
        )

    def handle_command(self, command: AgentCommand) -> None:
        if command.kind is CommandKind.START_SESSION:
            self._start_session(command)
        elif command.kind is CommandKind.RUN_TURN:
            self._run_turn(command)
        elif command.kind is CommandKind.SHUTDOWN:
            self.running = False
        elif command.kind in {CommandKind.CANCEL_TURN, CommandKind.CANCEL_SESSION, CommandKind.LOAD_SKILL}:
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
        turn_span = self.trace_manager.start_span(
            name="turn",
            parent_span_id=parent_span.span_id,
            attributes={"session.id": session.session_id, "input.size": len(user_input)},
        )
        for event in self.agent_loop.run_turn(session=session, user_input=user_input):
            self.trace_manager.add_event(
                turn_span.span_id,
                "runtime.event_emitted",
                {"kind": event.kind, "session.id": event.session_id},
            )
            self._emit(event)
        self.trace_manager.end_span(turn_span.span_id, status="completed")
        self.trace_manager.flush()

    def _root_session(self) -> SessionState:
        if self.root_session_id is None:
            raise RuntimeError("No root session has been started")
        return self.sessions.get(self.root_session_id)

    def _emit(self, event: object) -> None:
        if hasattr(event, "otel_span_id"):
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
    ) -> None:
        self.bridge = bridge
        self.runtime = ServerRuntime(
            bridge=bridge,
            workspace=workspace,
            provider_model_id=provider_model_id,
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
            command = self.bridge.receive_command(timeout=0.1)
            if command is not None:
                self.runtime.handle_command(command)
