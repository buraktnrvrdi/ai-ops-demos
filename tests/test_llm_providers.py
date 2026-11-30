import pytest

from shared.llm import GeminiClient, LLMError, OllamaClient, get_llm


def test_gemini_requires_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        get_llm("gemini")


def test_gemini_uses_openai_compatible_endpoint(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    client = get_llm("gemini")
    assert isinstance(client, GeminiClient)
    assert client.name == "gemini"
    assert "generativelanguage.googleapis.com" in str(client._client.base_url)


def test_ollama_needs_no_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = get_llm("ollama")
    assert isinstance(client, OllamaClient)
    assert "11434" in str(client._client.base_url)
