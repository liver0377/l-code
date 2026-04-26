from __future__ import annotations

from pathlib import Path

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Input, RichLog, Static, Tree
from textual.widgets.tree import TreeNode

from lcode.events import RuntimeEvent
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ThreadedServerRuntime
from lcode.tui.state import TuiSessionPane, TuiSessionState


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
        self._session_nodes: dict[str, TreeNode[str]] = {}
        self._selected_session_id: str | None = None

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
        self.bridge.send_command(
            AgentCommand(
                kind=CommandKind.RUN_TURN,
                session_id=self.root_session_id,
                payload={"input": text},
            )
        )

    def on_tree_node_selected(self, event: Tree.NodeSelected[str]) -> None:
        data = event.node.data
        if isinstance(data, str) and data in self.session_state.sessions:
            self.set_selected_session(data)

    def set_selected_session(self, session_id: str) -> None:
        self._selected_session_id = session_id
        self._render_transcript()

    def _drain_events(self) -> None:
        sessions = self.query_one("#sessions", Tree)
        affected: set[str] = set()
        while event := self.bridge.receive_event_nowait():
            self.session_state.apply(event)
            for sid in self.session_state.affected_session_ids(event):
                affected.add(sid)
            self._sync_tree(sessions, event)
            if event.kind == "session_created":
                self.root_session_id = event.session_id
                if self._selected_session_id is None:
                    self._selected_session_id = event.session_id
        if self._selected_session_id and self._selected_session_id in affected:
            self._render_transcript()

    def _sync_tree(self, sessions: Tree[str], event: RuntimeEvent) -> None:
        if event.kind == "session_created":
            pane = self.session_state.sessions.get(event.session_id)
            if pane is None or event.session_id in self._session_nodes:
                return
            node = sessions.root.add(self._label_for(pane), data=event.session_id, expand=True)
            self._session_nodes[event.session_id] = node
            sessions.root.expand()
            return
        if event.kind == "child_session_created":
            child_id = str(event.payload.get("child_session_id", ""))
            if not child_id or child_id in self._session_nodes:
                return
            parent_node = self._session_nodes.get(event.session_id)
            if parent_node is None:
                return
            child_pane = self.session_state.sessions.get(child_id)
            if child_pane is None:
                return
            node = parent_node.add(
                self._label_for(child_pane),
                data=child_id,
                expand=False,
            )
            self._session_nodes[child_id] = node
            parent_node.expand()
        for sid in self.session_state.affected_session_ids(event):
            node = self._session_nodes.get(sid)
            pane = self.session_state.sessions.get(sid)
            if node is not None and pane is not None:
                node.set_label(self._label_for(pane))

    def _render_transcript(self) -> None:
        transcript = self.query_one("#transcript", RichLog)
        transcript.clear()
        if self._selected_session_id is None:
            return
        pane = self.session_state.sessions.get(self._selected_session_id)
        if pane is None:
            return
        if pane.collapsed:
            transcript.write(
                f"[dim]{pane.agent_type} {pane.title} [{pane.status}] (collapsed)[/]"
            )
            return
        for line in pane.transcript:
            transcript.write(line)

    def _label_for(self, pane: TuiSessionPane) -> str:
        marker = " ⟪compact⟫" if pane.collapsed else ""
        return f"{pane.agent_type} {pane.title} [{pane.status}]{marker}"


def run_tui(
    *,
    workspace: Path,
    provider_model_id: str = "local/echo",
    otlp_endpoint: str | None = None,
) -> None:
    LCodeApp(workspace=workspace, provider_model_id=provider_model_id, otlp_endpoint=otlp_endpoint).run()
