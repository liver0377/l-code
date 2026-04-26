from __future__ import annotations

import argparse
from pathlib import Path

from lcode import __version__
from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ServerRuntime


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="l-code", description="Local TUI code agent")
    parser.add_argument("--version", action="version", version=f"l-code {__version__}")
    parser.add_argument("--workspace", default=".", help="Workspace root for the session")
    parser.add_argument("--model", default="local/echo", help="Provider model id, e.g. openai/gpt-4.1")
    parser.add_argument("--otlp-endpoint", default=None, help="Optional OTLP HTTP traces endpoint")
    parser.add_argument("--no-tui", action="store_true", help="Run one prompt without starting Textual")
    parser.add_argument("--prompt", default="", help="Prompt to run with --no-tui")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    workspace = Path(args.workspace).resolve()
    if args.no_tui:
        return run_once(
            workspace=workspace,
            prompt=str(args.prompt),
            provider_model_id=str(args.model),
            otlp_endpoint=args.otlp_endpoint,
        )

    from lcode.tui.app import run_tui

    run_tui(workspace=workspace, provider_model_id=str(args.model), otlp_endpoint=args.otlp_endpoint)
    return 0


def run_once(
    *,
    workspace: Path,
    prompt: str,
    provider_model_id: str = "local/echo",
    otlp_endpoint: str | None = None,
) -> int:
    bridge = AgentServiceBridge()
    runtime = ServerRuntime(
        bridge=bridge,
        workspace=workspace,
        provider_model_id=provider_model_id,
        otlp_endpoint=otlp_endpoint,
    )
    runtime.handle_command(AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(workspace)}))
    session_id = runtime.root_session_id
    if session_id is None:
        raise RuntimeError("Failed to start root session")
    runtime.handle_command(
        AgentCommand(kind=CommandKind.RUN_TURN, session_id=session_id, payload={"input": prompt})
    )
    while event := bridge.receive_event_nowait():
        if event.kind == "model_delta":
            print(event.payload["delta"])
    return 0
