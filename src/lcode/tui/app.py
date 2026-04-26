from __future__ import annotations

from pathlib import Path

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Input, RichLog, Static, Tree

from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ThreadedServerRuntime
from lcode.tui.state import TuiSessionState


class LCodeApp(App[None]):  # type: ignore[misc]
    CSS = """
    Screen {
        layout: vertical;
    }

    #body {
        height: 1fr;
    }

    #sessions {
        width: 32;
        border: solid $accent;
    }

    #main {
        width: 1fr;
    }

    #transcript {
        height: 1fr;
        border: solid $primary;
    }

    #input {
        dock: bottom;
    }
    """

    BINDINGS = [("ctrl+c", "quit", "Quit")]

    def __init__(
        self,
        *,
        workspace: Path,
        provider_model_id: str = "local/echo",
        otlp_endpoint: str | None = None,
    ) -> None:
        super().__init__()
        self.workspace = workspace
        self.provider_model_id = provider_model_id
        self.title = "L-code"
        self.bridge = AgentServiceBridge()
        self.server = ThreadedServerRuntime(
            bridge=self.bridge,
            workspace=workspace,
            provider_model_id=provider_model_id,
            otlp_endpoint=otlp_endpoint,
        )
        self.root_session_id: str | None = None
        self.session_state = TuiSessionState()
        self._tree_labels: set[str] = set()

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="body"):
            yield Tree("sessions", id="sessions")
            with Vertical(id="main"):
                yield Static(
                    f"Workspace: {self.workspace} | Model: {self.provider_model_id}",
                    id="workspace",
                )
                yield RichLog(id="transcript", wrap=True, markup=True)
                yield Input(placeholder="Type a message and press Enter", id="input")
        yield Footer()

    def on_mount(self) -> None:
        self.server.start()
        self.bridge.send_command(
            AgentCommand(
                kind=CommandKind.START_SESSION,
                payload={"workspace": str(self.workspace)},
            )
        )
        self.set_interval(0.05, self._drain_events)

    def on_unmount(self) -> None:
        self.bridge.send_command(AgentCommand(kind=CommandKind.SHUTDOWN))
        self.server.join(timeout=1)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if not text or self.root_session_id is None:
            return
        event.input.value = ""
        self.query_one("#transcript", RichLog).write(f"[bold cyan]You:[/] {text}")
        self.bridge.send_command(
            AgentCommand(
                kind=CommandKind.RUN_TURN,
                session_id=self.root_session_id,
                payload={"input": text},
            )
        )

    def _drain_events(self) -> None:
        transcript = self.query_one("#transcript", RichLog)
        sessions = self.query_one("#sessions", Tree[str])
        while event := self.bridge.receive_event_nowait():
            self.session_state.apply(event)
            if event.kind == "session_created":
                self.root_session_id = event.session_id
                self._add_session_leaf(sessions, f"main {event.session_id}")
            elif event.kind == "child_session_created":
                child_session_id = str(event.payload["child_session_id"])
                agent_type = str(event.payload.get("agent_type", "general"))
                title = str(event.payload.get("title") or agent_type)
                self._add_session_leaf(sessions, f"{agent_type} {title} {child_session_id}")
                transcript.write(f"[dim]child session started: {title}[/]")
            elif event.kind == "model_delta":
                transcript.write(f"[bold green]Agent:[/] {event.payload['delta']}")
            elif event.kind == "task_completed":
                transcript.write(f"[dim]task completed: {event.payload.get('summary', '')}[/]")
            elif event.kind == "error":
                transcript.write(f"[bold red]Error:[/] {event.payload['message']}")
            elif event.kind.endswith("completed"):
                transcript.write(f"[dim]{event.kind}[/]")

    def _add_session_leaf(self, sessions: Tree[str], label: str) -> None:
        if label in self._tree_labels:
            return
        sessions.root.add_leaf(label)
        self._tree_labels.add(label)


def run_tui(
    *,
    workspace: Path,
    provider_model_id: str = "local/echo",
    otlp_endpoint: str | None = None,
) -> None:
    LCodeApp(workspace=workspace, provider_model_id=provider_model_id, otlp_endpoint=otlp_endpoint).run()
