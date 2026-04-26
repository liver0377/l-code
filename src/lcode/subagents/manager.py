from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from lcode.agent.sessions import AgentType, SessionState, SessionStatus, SessionStore
from lcode.events import RuntimeEvent


@dataclass(frozen=True, slots=True)
class StartedTask:
    child_session: SessionState
    data: dict[str, str]
    events: list[RuntimeEvent]


@dataclass(frozen=True, slots=True)
class PendingTask:
    parent_session: SessionState
    child_session: SessionState
    data: dict[str, str]


class SubAgentManager:
    def __init__(self, *, session_store: SessionStore) -> None:
        self._session_store = session_store
        self._pending: deque[PendingTask] = deque()

    def start_task(
        self,
        *,
        parent_session: SessionState,
        task_id: str,
        agent_type: AgentType,
        prompt: str,
        title: str,
    ) -> StartedTask:
        child = self._session_store.create_child(
            parent_session_id=parent_session.session_id,
            agent_type=agent_type,
        )
        child.status = SessionStatus.RUNNING
        data = {
            "task_id": task_id,
            "child_session_id": child.session_id,
            "agent_type": agent_type.value,
            "status": "started",
            "title": title,
            "prompt": prompt,
        }
        started = StartedTask(
            child_session=child,
            data=data,
            events=[
                parent_session.event(kind="child_session_created", payload=data),
                parent_session.event(kind="task_started", payload=data),
            ],
        )
        self._pending.append(PendingTask(parent_session=parent_session, child_session=child, data=data))
        return started

    def has_pending(self) -> bool:
        return bool(self._pending)

    def pop_next(self) -> PendingTask | None:
        if not self._pending:
            return None
        return self._pending.popleft()

    def run_pending(self) -> list[RuntimeEvent]:
        events: list[RuntimeEvent] = []
        while self._pending:
            task = self._pending.popleft()
            events.extend(self._synth_complete(task))
        return events

    def _synth_complete(self, task: PendingTask) -> list[RuntimeEvent]:
        child = task.child_session
        prompt = task.data["prompt"]
        summary = f"Completed {task.data['agent_type']} task: {prompt}"
        child.message_history.append({"role": "user", "content": prompt})
        child.message_history.append({"role": "assistant", "content": summary})
        child.status = SessionStatus.COMPLETED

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
        return [
            child.event(kind="turn_started", payload={"input": prompt}),
            child.event(kind="model_delta", payload={"delta": summary}),
            child.event(kind="turn_completed", payload={"output": summary}),
            task.parent_session.event(kind="task_completed", payload=result),
        ]
