from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from shared import llm
from shared.llm import (
    AnthropicClient,
    LLMError,
    MockClient,
    MockNotConfiguredError,
    OpenAIClient,
    get_llm,
    register_mock,
)


class Out(BaseModel):
    label: str
    score: float


class Unregistered(BaseModel):
    x: int


@pytest.fixture(autouse=True)
def _clean_registry():
    saved = dict(llm._MOCK_HANDLERS)
    yield
    llm._MOCK_HANDLERS.clear()
    llm._MOCK_HANDLERS.update(saved)


def test_default_provider_is_mock(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert get_llm().name == "mock"


def test_unknown_provider_rejected():
    with pytest.raises(LLMError, match="Unknown"):
        get_llm("nope")


def test_openai_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        get_llm("openai")


def test_anthropic_requires_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        get_llm("anthropic")


def test_model_override_from_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "custom-model")
    assert get_llm("openai").model == "custom-model"


def test_mock_uses_registered_handler():
    register_mock(Out, lambda s, u: Out(label=u.upper(), score=0.9))
    result = MockClient().complete(system="s", user="abc", schema=Out)
    assert result == Out(label="ABC", score=0.9)


def test_mock_is_deterministic():
    register_mock(Out, lambda s, u: Out(label=u, score=0.5))
    c = MockClient()
    assert c.complete(system="s", user="x", schema=Out) == c.complete(
        system="s", user="x", schema=Out
    )


def test_mock_unregistered_schema_fails_loudly():
    with pytest.raises(MockNotConfiguredError):
        MockClient().complete(system="s", user="u", schema=Unregistered)


def test_openai_parses_structured_output(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = OpenAIClient()
    captured = {}

    def fake_parse(**kwargs):
        captured.update(kwargs)
        msg = SimpleNamespace(parsed=Out(label="ok", score=1.0))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(parse=fake_parse))
    )
    out = client.complete(system="s", user="u", schema=Out, images=[b"png"])
    assert out.label == "ok"
    assert captured["response_format"] is Out
    assert captured["messages"][1]["content"][1]["type"] == "image_url"


def test_openai_refusal_raises(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = OpenAIClient()
    msg = SimpleNamespace(parsed=None)
    client._client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                parse=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=msg)])
            )
        )
    )
    with pytest.raises(LLMError, match="no parsable"):
        client.complete(system="s", user="u", schema=Out)


def test_openai_error_does_not_leak_message(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = OpenAIClient()

    def boom(**kw):
        raise RuntimeError("secret invoice text")

    client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=boom)))
    with pytest.raises(LLMError) as ei:
        client.complete(system="s", user="u", schema=Out)
    assert "secret invoice text" not in str(ei.value)


def test_anthropic_tool_output_validated(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    client = AnthropicClient()
    block = SimpleNamespace(type="tool_use", input={"label": "ok", "score": 0.7})
    client._client = SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: SimpleNamespace(content=[block]))
    )
    assert client.complete(system="s", user="u", schema=Out).score == 0.7


def test_anthropic_invalid_output_raises(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    client = AnthropicClient()
    block = SimpleNamespace(type="tool_use", input={"label": "ok"})  # score missing
    client._client = SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kw: SimpleNamespace(content=[block]))
    )
    with pytest.raises(LLMError, match="schema validation"):
        client.complete(system="s", user="u", schema=Out)
