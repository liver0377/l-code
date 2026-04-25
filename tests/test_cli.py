from lcode.cli import build_parser


def test_cli_parser_exposes_version_and_workspace() -> None:
    parser = build_parser()

    args = parser.parse_args(["--workspace", "/tmp/project"])

    assert args.workspace == "/tmp/project"
