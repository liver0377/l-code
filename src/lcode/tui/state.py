from __future__ import annotations

from dataclasses import dataclass, field

from lcode.events import RuntimeEvent

_OUTPUT_PREVIEW = 200


@dataclass(slots=True)
class TuiSessionPane:
    session_id: str
    parent_session_id: str | None
    agent_type: str
    title: str
    status: str
    transcript: list[str] = field(default_factory=list)
    child_sessions: list[str] = field(default_factory=list)
    collapsed: bool = False


class TuiSessionState:
    def __init__(self) -> None:
        self.root_session_id: str | None = None
        self.sessions: dict[str, TuiSessionPane] = {}

    def affected_session_ids(self, event: RuntimeEvent) -> list[str]:
        ids = [event.session_id]
        child_id = event.payload.get("child_session_id")
        if isinstance(child_id, str) and child_id:
            ids.append(child_id)
        return ids

    def apply(self, event: RuntimeEvent) -> None:
        if event.kind == "session_created":
            self.root_session_id = event.session_id
            self.sessions[event.session_id] = TuiSessionPane(
                session_id=event.session_id,
                parent_session_id=None,
                agent_type="main",
                title="main",
                status="running",
            )
            return
        if event.kind == "child_session_created":
            self._on_child_session_created(event)
            return
        if event.kind in {"task_completed", "task_failed", "task_cancelled"}:
            child_session_id = str(event.payload.get("child_session_id", ""))
            pane = self.sessions.get(child_session_id)
            if pane is not None:
                pane.status = str(event.payload.get("status", event.kind.removeprefix("task_")))
                summary = event.payload.get("summary")
                if summary:
                    pane.transcript.append(str(summary))
            return
        if event.kind == "session_ended":
            pane = self.sessions.get(event.session_id)
            if pane is not None:
                status = str(event.payload.get("status", pane.status))
                pane.status = status
            return
        if event.kind == "session_status_changed":
            pane = self.sessions.get(event.session_id)
            if pane is not None:
                pane.status = str(event.payload.get("status", pane.status))
            return

        pane = self.sessions.get(event.session_id)
        if pane is None:
            return
        if pane.collapsed and event.kind not in {"compaction_completed", "turn_completed", "error"}:
            return

        if event.kind == "turn_started":
            user_input = str(event.payload.get("input", ""))
            if user_input:
                pane.transcript.append(f"you: {user_input}")
        elif event.kind == "model_delta":
            pane.transcript.append(str(event.payload.get("delta", "")))
        elif event.kind == "tool_call_started":
            name = event.payload.get("name", "")
            pane.transcript.append(f"[tool] {name} started")
        elif event.kind == "tool_call_output":
            stream = event.payload.get("stream", "stdout")
            chunk = str(event.payload.get("chunk", ""))
            if len(chunk) > _OUTPUT_PREVIEW:
                chunk = chunk[:_OUTPUT_PREVIEW] + "..."
            pane.transcript.append(f"[{stream}] {chunk}")
        elif event.kind == "tool_call_completed":
            name = event.payload.get("name", "")
            if event.payload.get("ok", True):
                pane.transcript.append(f"[tool] {name} completed")
            else:
                error = event.payload.get("error") or "error"
                pane.transcript.append(f"[tool] {name} failed: {error}")
        elif event.kind == "error":
            pane.transcript.append(f"[error] {event.payload.get('message', '')}")
        elif event.kind == "compaction_completed":
            tokens = event.payload.get("after_tokens_estimate", 0)
            pane.transcript.append(f"[compaction] {tokens} tokens summarized")
        elif event.kind == "turn_completed":
            tokens = event.payload.get("output_tokens", 0)
            pane.transcript.append(f"[turn] completed ({tokens} tokens)")

    def _on_child_session_created(self, event: RuntimeEvent) -> None:
        child_session_id = str(event.payload.get("child_session_id", ""))
        if not child_session_id:
            return
        parent = self.sessions.get(event.session_id)
        if parent is not None and child_session_id not in parent.child_sessions:
            parent.child_sessions.append(child_session_id)
        agent_type = str(event.payload.get("agent_type", "general"))
        title = str(event.payload.get("title") or agent_type)
        if child_session_id in self.sessions:
            return
        self.sessions[child_session_id] = TuiSessionPane(
            session_id=child_session_id,
            parent_session_id=event.session_id,
            agent_type=agent_type,
            title=title,
            status=str(event.payload.get("status", "running")),
            collapsed=agent_type == "compaction",
        )
