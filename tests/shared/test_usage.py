from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from shared.llm import AnthropicClient, GeminiClient, MockClient, register_mock
from shared.usage import Usage, capture, estimate_cost, record


class Out(BaseModel):
    ok: bool


def test_capture_sums_calls_and_marks_measured():
    with capture() as u:
        record(100, 20, 0.5)
        record(50, 10, 0.25)
    assert (u.input_tokens, u.output_tokens, u.calls) == (150, 30, 2)
    assert u.total_tokens == 180 and u.seconds == pytest.approx(0.75) and u.measured


def test_record_outside_capture_is_a_noop():
    record(1, 1, 0.1)  # hata vermemeli


def test_unreported_tokens_are_not_counted_as_measured():
    with capture() as u:
        record(None, None, 0.2)
    assert u.calls == 1 and not u.measured and u.total_tokens == 0 and u.seconds == pytest.approx(0.2)


def test_captures_are_isolated_when_nested():
    with capture() as outer:
        record(10, 1, 0.1)
        with capture() as inner:
            record(5, 5, 0.1)
        record(20, 2, 0.1)
    assert (inner.input_tokens, outer.input_tokens) == (5, 30)


# -- maliyet: fiyat uydurulmaz --------------------------------------------------------------------------
def test_cost_is_none_without_prices(monkeypatch):
    monkeypatch.delenv("LLM_PRICE_INPUT_PER_MTOK", raising=False)
    monkeypatch.delenv("LLM_PRICE_OUTPUT_PER_MTOK", raising=False)
    assert estimate_cost(Usage(1000, 1000, 1.0, 1, True)) is None


def test_cost_uses_configured_prices_per_million_tokens(monkeypatch):
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "2")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_MTOK", "10")
    assert estimate_cost(Usage(500_000, 100_000, 1.0, 1, True)) == pytest.approx(2.0)  # 1.0 + 1.0


def test_cost_is_none_when_tokens_were_not_measured(monkeypatch):
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "2")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_MTOK", "10")
    assert estimate_cost(Usage(0, 0, 1.0, 1, False)) is None


def test_invalid_price_is_ignored(monkeypatch):
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "abc")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_MTOK", "10")
    assert estimate_cost(Usage(10, 10, 1.0, 1, True)) is None


# -- sağlayıcı istemcileri kullanımı bildirir --------------------------------------------------------
def test_openai_compatible_client_records_usage():
    client = GeminiClient(api_key="test")
    parsed = Out(ok=True)
    resp = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=321, completion_tokens=45),
        choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed))],
    )
    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(parse=lambda **kw: resp))
    )
    with capture() as u:
        assert client.complete(system="s", user="u", schema=Out) == parsed
    assert (u.input_tokens, u.output_tokens, u.calls, u.measured) == (321, 45, 1, True)


def test_anthropic_client_records_usage():
    client = AnthropicClient(api_key="test")
    block = SimpleNamespace(type="tool_use", input={"ok": True})
    resp = SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=200, output_tokens=30))
    client._client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: resp))
    with capture() as u:
        assert client.complete(system="s", user="u", schema=Out).ok is True
    assert (u.input_tokens, u.output_tokens, u.measured) == (200, 30, True)


def test_provider_without_usage_info_is_not_marked_measured():
    client = GeminiClient(api_key="test")
    resp = SimpleNamespace(
        usage=None, choices=[SimpleNamespace(message=SimpleNamespace(parsed=Out(ok=True)))]
    )
    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(parse=lambda **kw: resp))
    )
    with capture() as u:
        client.complete(system="s", user="u", schema=Out)
    assert u.calls == 1 and not u.measured


def test_mock_client_reports_time_but_no_tokens():
    register_mock(Out, lambda system, user: Out(ok=True))
    with capture() as u:
        MockClient().complete(system="s", user="u", schema=Out)
    assert u.calls == 1 and not u.measured and u.total_tokens == 0
