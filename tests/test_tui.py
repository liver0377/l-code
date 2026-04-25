from pathlib import Path

from lcode.tui.app import LCodeApp


def test_tui_app_can_be_constructed(tmp_path: Path) -> None:
    app = LCodeApp(workspace=tmp_path)

    assert app.workspace == tmp_path
    assert app.title == "L-code"
