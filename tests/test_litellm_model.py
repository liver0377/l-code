from lcode.models.client import LiteLLMModelClient, ModelEventKind, create_model_client


def test_create_model_client_defaults_to_echo() -> None:
    client = create_model_client(provider_model_id="local/echo")

    events = list(client.stream("hello"))

    assert events[0].kind is ModelEventKind.MESSAGE_DELTA
    assert events[0].delta == "Echo: hello"


def test_litellm_client_converts_text_chunks_to_model_events() -> None:
    chunks = [
        {"choices": [{"delta": {"content": "Hello"}}]},
        {"choices": [{"delta": {"content": " world"}}]},
        {"choices": [{"finish_reason": "stop", "delta": {}}]},
    ]
    client = LiteLLMModelClient(provider_model_id="openai/gpt-test", completion_stream=lambda **_: chunks)

    events = list(client.stream("hi"))

    assert [event.kind for event in events] == [
        ModelEventKind.MESSAGE_DELTA,
        ModelEventKind.MESSAGE_DELTA,
        ModelEventKind.COMPLETED,
    ]
    assert "".join(event.delta for event in events) == "Hello world"
