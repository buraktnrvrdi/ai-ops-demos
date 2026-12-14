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


def test_ollama_address_and_timeout_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama:11434/v1")
    monkeypatch.delenv("LLM_TIMEOUT", raising=False)
    client = get_llm("ollama")
    assert str(client._client.base_url).startswith("http://ollama:11434/v1")
    assert client._client.timeout == 600 and client._client.max_retries == 1  # yavaş yerel model: tekrar yok
    monkeypatch.setenv("LLM_TIMEOUT", "120")
    assert get_llm("ollama")._client.timeout == 120


def test_ollama_uses_the_vision_model_for_scanned_pages_and_refuses_without_one(monkeypatch):
    monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    client = get_llm("ollama")
    assert client._model_for(None) == client.model
    with pytest.raises(LLMError, match="LLM_VISION_MODEL"):
        client._model_for([b"png"])
    monkeypatch.setenv("LLM_VISION_MODEL", "qwen2.5vl:7b")
    assert client._model_for([b"png"]) == "qwen2.5vl:7b"


def test_ollama_embeddings_only_when_a_model_is_named(monkeypatch, tmp_path):
    from emailagent.rag import build_embedder

    monkeypatch.delenv("OLLAMA_EMBED_MODEL", raising=False)
    assert build_embedder("ollama", tmp_path) is None
    monkeypatch.setenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama:11434/v1")
    assert build_embedder("ollama", tmp_path) is not None
