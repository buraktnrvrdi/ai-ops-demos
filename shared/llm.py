"""Yapılandırılmış (şema doğrulamalı) çıktı veren, sağlayıcıdan bağımsız LLM istemcisi.

Sağlayıcılar: ``openai`` (varsayılan), ``anthropic``, ``gemini``, ``ollama`` ve ``mock``
(API anahtarı gerektirmez, deterministik).
``LLM_PROVIDER`` ortam değişkeniyle seçilir; modeli ``LLM_MODEL`` ile değiştirebilirsiniz.
"""

from __future__ import annotations

import base64
import os
import time
from collections.abc import Callable
from typing import Protocol, TypeVar

from pydantic import BaseModel

from .usage import record

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-5-5",
    "gemini": "gemini-3.1-flash-lite",
    "ollama": "qwen2.5:7b",
}
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
OLLAMA_BASE_URL = "http://localhost:11434/v1"  # Docker'da OLLAMA_BASE_URL ile değiştirilir


def _timeout(default: float) -> float:
    """``LLM_TIMEOUT`` (saniye): yavaş (ör. GPU'suz yerel) modeller için uzatılabilir."""
    try:
        return max(5.0, float(os.environ.get("LLM_TIMEOUT") or default))
    except ValueError:
        return default


class LLMError(RuntimeError):
    """Sağlayıcı hata verdiğinde veya çıktı şemaya uymadığında fırlatılır."""


class LLMBudgetExceeded(LLMError):
    """Günlük LLM bütçesi dolduğunda fırlatılır; LLM'e çağrı yapılmaz (bkz. ``shared/limits.py``)."""


class MockNotConfiguredError(LLMError):
    """Mock modunda, kayıtlı işleyicisi olmayan bir şema istendiğinde fırlatılır."""


class LLMClient(Protocol):
    name: str

    def complete(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        images: list[bytes] | None = None,
    ) -> T: ...


class OpenAIClient:
    name = "openai"
    _key_env = "OPENAI_API_KEY"
    _base_url: str | None = None
    _retries = 6
    _default_timeout = 90.0

    def __init__(self, model: str | None = None, api_key: str | None = None):
        from openai import OpenAI

        key = api_key or os.environ.get(self._key_env)
        if not key:
            raise LLMError(f"{self._key_env} tanımlı değil (veya LLM_PROVIDER=mock kullanın)")
        self.model = model or DEFAULT_MODELS[self.name]
        self._client = OpenAI(
            api_key=key,
            base_url=self._resolve_base_url(),
            max_retries=self._retries,
            timeout=_timeout(self._default_timeout),
        )

    def _resolve_base_url(self) -> str | None:
        return self._base_url

    def _model_for(self, images: list[bytes] | None) -> str:
        return self.model

    def complete(self, *, system, user, schema, images=None):
        content: list[dict] = [{"type": "text", "text": user}]
        for img in images or []:
            b64 = base64.b64encode(img).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        started = time.perf_counter()
        try:
            resp = self._client.chat.completions.parse(
                model=self._model_for(images),
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ],
                response_format=schema,
                temperature=0,
            )
        except Exception as exc:  # ağ, yetkilendirme, hız sınırı...
            raise LLMError(f"OpenAI isteği başarısız: {type(exc).__name__}") from exc
        usage = getattr(resp, "usage", None)
        record(
            getattr(usage, "prompt_tokens", None),
            getattr(usage, "completion_tokens", None),
            time.perf_counter() - started,
        )
        parsed = resp.choices[0].message.parsed
        if parsed is None:
            raise LLMError("OpenAI ayrıştırılabilir çıktı döndürmedi (ret veya kesilme)")
        return parsed


class GeminiClient(OpenAIClient):
    """Google Gemini (ücretsiz katman dahil), OpenAI uyumlu uç nokta üzerinden."""

    name = "gemini"
    _key_env = "GEMINI_API_KEY"
    _base_url = GEMINI_BASE_URL


class OllamaClient(OpenAIClient):
    """Yerel Ollama sunucusu: veriler bu sunucudan çıkmaz, anahtar gerekmez.

    - Adres ``OLLAMA_BASE_URL`` ile verilir (Docker'da ``http://ollama:11434/v1``).
    - Taranmış belgeler (görüntü) için ayrı bir görsel model gerekir: ``LLM_VISION_MODEL``
      (ör. ``qwen2.5vl:7b``). Verilmemişse görüntülü istek açık bir hatayla reddedilir; belge insan
      incelemesine düşer (metin modeli görüntüyü sessizce yok sayıp uydurmasın).
    - GPU'suz sunucuda yanıt dakikalar sürebilir: varsayılan zaman aşımı 600 sn, yeniden deneme yok
      (aynı uzun isteği tekrarlamak yalnızca kuyruğu uzatır).
    """

    name = "ollama"
    _base_url = OLLAMA_BASE_URL
    _retries = 1
    _default_timeout = 600.0

    def __init__(self, model: str | None = None, api_key: str | None = None):
        super().__init__(model=model, api_key=api_key or "ollama")

    def _resolve_base_url(self) -> str | None:
        return (os.environ.get("OLLAMA_BASE_URL") or OLLAMA_BASE_URL).strip()

    def _model_for(self, images: list[bytes] | None) -> str:
        if not images:
            return self.model
        vision = (os.environ.get("LLM_VISION_MODEL") or "").strip()
        if not vision:
            raise LLMError("Taranmış belge için görsel model tanımlı değil (LLM_VISION_MODEL)")
        return vision


class AnthropicClient:
    name = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None):
        import anthropic

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise LLMError("ANTHROPIC_API_KEY tanımlı değil (veya LLM_PROVIDER=mock kullanın)")
        self.model = model or DEFAULT_MODELS["anthropic"]
        self._client = anthropic.Anthropic(api_key=key)

    def complete(self, *, system, user, schema, images=None):
        content: list[dict] = []
        for img in images or []:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(img).decode(),
                    },
                }
            )
        content.append({"type": "text", "text": user})
        tool = {
            "name": "emit",
            "description": "Yapılandırılmış sonucu döndür.",
            "input_schema": schema.model_json_schema(),
        }
        started = time.perf_counter()
        try:
            resp = self._client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=system,
                messages=[{"role": "user", "content": content}],
                tools=[tool],
                tool_choice={"type": "tool", "name": "emit"},
                temperature=0,
            )
        except Exception as exc:
            raise LLMError(f"Anthropic isteği başarısız: {type(exc).__name__}") from exc
        usage = getattr(resp, "usage", None)
        record(
            getattr(usage, "input_tokens", None),
            getattr(usage, "output_tokens", None),
            time.perf_counter() - started,
        )
        for block in resp.content:
            if block.type == "tool_use":
                try:
                    return schema.model_validate(block.input)
                except Exception as exc:
                    raise LLMError("Anthropic çıktısı şema doğrulamasından geçemedi") from exc
        raise LLMError("Anthropic araç çıktısı döndürmedi")


MockHandler = Callable[[str, str], BaseModel]
_MOCK_HANDLERS: dict[type[BaseModel], MockHandler] = {}


def register_mock(schema: type[BaseModel], handler: MockHandler) -> None:
    """Mock modu için deterministik bir ``handler(system, user) -> şema örneği`` kaydeder."""
    _MOCK_HANDLERS[schema] = handler


class MockClient:
    """Deterministik çevrimdışı istemci. Her proje kendi şemaları için işleyici kaydeder.

    Mock çıktısı yalnızca hattı (doğrulama, inceleme kuyruğu, API, arayüz) çalıştırır. Model
    doğruluğunun ölçüsü DEĞİLDİR; sonuçların sağlayıcıya göre nasıl etiketlendiğini EVAL.md'de görün.
    """

    name = "mock"

    def complete(self, *, system, user, schema, images=None):
        handler = _MOCK_HANDLERS.get(schema)
        if handler is None:
            raise MockNotConfiguredError(f"{schema.__name__} için kayıtlı mock işleyici yok")
        started = time.perf_counter()
        result = handler(system, user)
        record(None, None, time.perf_counter() - started)  # mock token bildirmez
        return schema.model_validate(result.model_dump())


def get_llm(provider: str | None = None, model: str | None = None) -> LLMClient:
    provider = (provider or os.environ.get("LLM_PROVIDER") or "mock").lower()
    model = model or os.environ.get("LLM_MODEL") or None
    clients = {
        "openai": OpenAIClient,
        "anthropic": AnthropicClient,
        "gemini": GeminiClient,
        "ollama": OllamaClient,
    }
    if provider in clients:
        from .limits import wrap_with_budget  # döngüsel içe aktarmayı önlemek için burada

        return wrap_with_budget(clients[provider](model=model))
    if provider == "mock":
        return MockClient()
    raise LLMError(f"Bilinmeyen LLM_PROVIDER: {provider!r} (beklenen: openai|anthropic|gemini|ollama|mock)")
