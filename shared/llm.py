"""Provider-agnostic LLM client with structured (schema-validated) output.

Providers: ``openai`` (default), ``anthropic``, ``mock`` (no API key, deterministic).
Select with the ``LLM_PROVIDER`` env var; override the model with ``LLM_MODEL``.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Callable
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODELS = {"openai": "gpt-4o-mini", "anthropic": "claude-sonnet-5-5"}


class LLMError(RuntimeError):
    """Raised when the provider fails or returns output that does not match the schema."""


class MockNotConfiguredError(LLMError):
    """Raised when mock mode is asked for a schema that has no registered handler."""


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

    def __init__(self, model: str | None = None, api_key: str | None = None):
        from openai import OpenAI

        key = api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise LLMError("OPENAI_API_KEY is not set (or use LLM_PROVIDER=mock)")
        self.model = model or DEFAULT_MODELS["openai"]
        self._client = OpenAI(api_key=key)

    def complete(self, *, system, user, schema, images=None):
        content: list[dict] = [{"type": "text", "text": user}]
        for img in images or []:
            b64 = base64.b64encode(img).decode()
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
            )
        try:
            resp = self._client.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ],
                response_format=schema,
                temperature=0,
            )
        except Exception as exc:  # network, auth, rate limit...
            raise LLMError(f"OpenAI request failed: {type(exc).__name__}") from exc
        parsed = resp.choices[0].message.parsed
        if parsed is None:
            raise LLMError("OpenAI returned no parsable output (refusal or truncation)")
        return parsed


class AnthropicClient:
    name = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None):
        import anthropic

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise LLMError("ANTHROPIC_API_KEY is not set (or use LLM_PROVIDER=mock)")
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
            "description": "Return the structured result.",
            "input_schema": schema.model_json_schema(),
        }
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
            raise LLMError(f"Anthropic request failed: {type(exc).__name__}") from exc
        for block in resp.content:
            if block.type == "tool_use":
                try:
                    return schema.model_validate(block.input)
                except Exception as exc:
                    raise LLMError("Anthropic output failed schema validation") from exc
        raise LLMError("Anthropic returned no tool output")


MockHandler = Callable[[str, str], BaseModel]
_MOCK_HANDLERS: dict[type[BaseModel], MockHandler] = {}


def register_mock(schema: type[BaseModel], handler: MockHandler) -> None:
    """Register a deterministic ``handler(system, user) -> schema instance`` for mock mode."""
    _MOCK_HANDLERS[schema] = handler


class MockClient:
    """Deterministic offline client. Each project registers handlers for its own schemas.

    Mock output only exercises the pipeline (validation, review queue, API, UI). It is NOT
    a measure of model accuracy; see EVAL.md for how results are labelled per provider.
    """

    name = "mock"

    def complete(self, *, system, user, schema, images=None):
        handler = _MOCK_HANDLERS.get(schema)
        if handler is None:
            raise MockNotConfiguredError(f"No mock handler registered for {schema.__name__}")
        result = handler(system, user)
        return schema.model_validate(result.model_dump())


def get_llm(provider: str | None = None, model: str | None = None) -> LLMClient:
    provider = (provider or os.environ.get("LLM_PROVIDER") or "mock").lower()
    model = model or os.environ.get("LLM_MODEL") or None
    if provider == "openai":
        return OpenAIClient(model=model)
    if provider == "anthropic":
        return AnthropicClient(model=model)
    if provider == "mock":
        return MockClient()
    raise LLMError(f"Unknown LLM_PROVIDER: {provider!r} (expected openai|anthropic|mock)")
