from __future__ import annotations

from dataclasses import dataclass, field

from lcode.events import RuntimeEvent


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
        elif event.kind == "child_session_created":
            child_session_id = str(event.payload["child_session_id"])
            parent = self.sessions.get(event.session_id)
            if parent is not None and child_session_id not in parent.child_sessions:
                parent.child_sessions.append(child_session_id)
            agent_type = str(event.payload.get("agent_type", "general"))
            title = str(event.payload.get("title") or agent_type)
            self.sessions[child_session_id] = TuiSessionPane(
                session_id=child_session_id,
                parent_session_id=event.session_id,
                agent_type=agent_type,
                title=title,
                status=str(event.payload.get("status", "running")),
                collapsed=agent_type == "compaction",
            )
        elif event.kind in {"task_completed", "task_failed", "task_cancelled"}:
            child_session_id = str(event.payload["child_session_id"])
            pane = self.sessions.get(child_session_id)
            if pane is not None:
                pane.status = str(event.payload.get("status", event.kind.removeprefix("task_")))
                summary = event.payload.get("summary")
                if summary:
                    pane.transcript.append(str(summary))
        elif event.kind == "model_delta":
            pane = self.sessions.get(event.session_id)
            if pane is not None:
                pane.transcript.append(str(event.payload.get("delta", "")))
