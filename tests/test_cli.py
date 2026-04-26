from lcode.cli import build_parser


def test_cli_parser_exposes_version_and_workspace() -> None:
    parser = build_parser()

    args = parser.parse_args(
        [
            "--workspace",
            "/tmp/project",
            "--model",
            "openai/gpt-4.1",
            "--otlp-endpoint",
            "http://collector:4318/v1/traces",
        ]
    )

    assert args.workspace == "/tmp/project"
    assert args.model == "openai/gpt-4.1"
    assert args.otlp_endpoint == "http://collector:4318/v1/traces"
