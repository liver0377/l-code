from lcode.models.client import LiteLLMModelClient, ModelEventKind, create_model_client


def test_create_model_client_defaults_to_echo() -> None:
    client = create_model_client(provider_model_id="local/echo")

    events = list(client.stream([{"role": "user", "content": "hello"}]))

    assert events[0].kind is ModelEventKind.MESSAGE_DELTA
    assert events[0].delta == "Echo: hello"


def test_litellm_client_converts_text_chunks_to_model_events() -> None:
    chunks = [
        {"choices": [{"delta": {"content": "Hello"}}]},
        {"choices": [{"delta": {"content": " world"}}]},
        {"choices": [{"finish_reason": "stop", "delta": {}}]},
    ]
    client = LiteLLMModelClient(provider_model_id="openai/gpt-test", completion_stream=lambda **_: chunks)

    events = list(client.stream([{"role": "user", "content": "hi"}]))

    assert [event.kind for event in events] == [
        ModelEventKind.MESSAGE_DELTA,
        ModelEventKind.MESSAGE_DELTA,
        ModelEventKind.COMPLETED,
    ]
    assert "".join(event.delta for event in events) == "Hello world"


def test_litellm_client_accumulates_tool_call_deltas() -> None:
    chunks = [
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {"name": "read", "arguments": '{"path": '},
                            }
                        ]
                    }
                }
            ]
        },
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": '"/tmp/a.txt"}'},
                            }
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
    ]
    client = LiteLLMModelClient(provider_model_id="openai/gpt-test", completion_stream=lambda **_: chunks)

    events = list(client.stream([{"role": "user", "content": "read file"}]))

    assert events[-1].kind is ModelEventKind.TOOL_CALL_READY
    assert events[-1].tool_call is not None
    assert events[-1].tool_call.call_id == "call_1"
    assert events[-1].tool_call.name == "read"
    assert events[-1].tool_call.args == {"path": "/tmp/a.txt"}


def test_litellm_client_emits_multiple_ready_tool_calls_in_order() -> None:
    chunks = [
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {"name": "read", "arguments": '{"path": "/tmp/a.txt"}'},
                            },
                            {
                                "index": 1,
                                "id": "call_2",
                                "function": {"name": "grep", "arguments": '{"pattern": "TODO"}'},
                            },
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        }
    ]
    client = LiteLLMModelClient(provider_model_id="openai/gpt-test", completion_stream=lambda **_: chunks)

    events = list(client.stream([{"role": "user", "content": "inspect repo"}]))

    assert [event.kind for event in events] == [
        ModelEventKind.TOOL_CALL_READY,
        ModelEventKind.TOOL_CALL_READY,
    ]
    assert [event.tool_call.call_id for event in events if event.tool_call is not None] == [
        "call_1",
        "call_2",
    ]
    assert [event.tool_call.name for event in events if event.tool_call is not None] == [
        "read",
        "grep",
    ]


def test_litellm_client_forwards_tool_schemas_to_completion_stream() -> None:
    captured: dict[str, object] = {}

    def fake_stream(**kwargs: object) -> list[dict[str, object]]:
        captured.update(kwargs)
        return [{"choices": [{"finish_reason": "stop", "delta": {}}]}]

    client = LiteLLMModelClient(provider_model_id="openai/gpt-test", completion_stream=fake_stream)
    tools = [{"type": "function", "function": {"name": "read"}}]

    list(client.stream([{"role": "user", "content": "hi"}], tools=tools, system_prompt="System instructions"))

    assert captured["tools"] == tools
    assert captured["messages"] == [
        {"role": "system", "content": "System instructions"},
        {"role": "user", "content": "hi"},
    ]
