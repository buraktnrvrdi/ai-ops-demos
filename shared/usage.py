"""LLM kullanım ölçümü: çağrı başına token ve süre.

Sağlayıcı istemcileri ``record`` ile bildirir, çağıran taraf ``capture`` bloğu içinde toplar;
``LLMClient`` arayüzü değişmez.

    with capture() as usage:
        result = llm.complete(...)
    usage.input_tokens, usage.output_tokens, usage.seconds, estimate_cost(usage)

**Maliyet fiyat uydurmaz.** Model fiyatları sık değiştiği için ``LLM_PRICE_INPUT_PER_MTOK`` ve
``LLM_PRICE_OUTPUT_PER_MTOK`` (USD / 1 milyon token) ortam değişkenleriyle verilir; verilmemişse maliyet
``None`` (token ve süre yine ölçülür). Ücretsiz katmanda gerçek maliyet 0'dır; verilen fiyat "liste fiyatı
eşdeğeri" anlamına gelir.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    calls: int = 0
    measured: bool = False  # sağlayıcı token sayısını bildirdi mi (mock bildirmez)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


_current: ContextVar[Usage | None] = ContextVar("llm_usage", default=None)
_LISTENERS: list[Callable[[int | None, int | None, float], None]] = []


def add_listener(fn: Callable[[int | None, int | None, float], None]) -> None:
    """Her ``record`` çağrısında bildirilecek bir dinleyici ekler (ör. günlük bütçe); bir kez eklenir."""
    if fn not in _LISTENERS:
        _LISTENERS.append(fn)


def remove_listener(fn: Callable[[int | None, int | None, float], None]) -> None:
    if fn in _LISTENERS:
        _LISTENERS.remove(fn)


@contextmanager
def capture() -> Iterator[Usage]:
    usage = Usage()
    token = _current.set(usage)
    try:
        yield usage
    finally:
        _current.reset(token)


def record(input_tokens: int | None, output_tokens: int | None, seconds: float) -> None:
    """Çağrının kullanımını etkin ``capture`` bloğuna ekler. Token ``None`` ise ölçülmemiştir."""
    for fn in _LISTENERS:
        fn(input_tokens, output_tokens, seconds)
    usage = _current.get()
    if usage is None:
        return
    usage.calls += 1
    usage.seconds += seconds
    if input_tokens is not None and output_tokens is not None:
        usage.input_tokens += int(input_tokens)
        usage.output_tokens += int(output_tokens)
        usage.measured = True


def _price(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def estimate_cost(usage: Usage) -> float | None:
    """Tahmini maliyet (USD). Fiyatlar ayarlı değilse veya token ölçülmediyse ``None``."""
    pin, pout = _price("LLM_PRICE_INPUT_PER_MTOK"), _price("LLM_PRICE_OUTPUT_PER_MTOK")
    if pin is None or pout is None or not usage.measured:
        return None
    return (usage.input_tokens * pin + usage.output_tokens * pout) / 1_000_000
