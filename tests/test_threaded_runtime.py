from pathlib import Path

from lcode.service import AgentCommand, AgentServiceBridge, CommandKind
from lcode.service.runtime import ThreadedServerRuntime


def test_threaded_runtime_processes_commands(tmp_path: Path) -> None:
    bridge = AgentServiceBridge()
    threaded = ThreadedServerRuntime(bridge=bridge, workspace=tmp_path)

    threaded.start()
    bridge.send_command(AgentCommand(kind=CommandKind.START_SESSION, payload={"workspace": str(tmp_path)}))
    event = bridge.receive_event(timeout=2)
    bridge.send_command(AgentCommand(kind=CommandKind.SHUTDOWN))
    threaded.join(timeout=2)

    assert event is not None
    assert event.kind == "session_created"
    assert not threaded.is_alive()
