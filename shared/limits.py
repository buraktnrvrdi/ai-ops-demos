"""Canlı demo için kötüye kullanım ve harcama sınırları.

Herkese açık bir demoda iki risk vardır: (1) biri LLM çağıran uçları sürekli tetikleyip kotanızı veya
faturanızı tüketir, (2) tek paylaşımlı panel şifresine kaba kuvvetle saldırılır. Bu modül üç parça sağlar;
**hepsi varsayılan olarak kapalıdır ya da zararsızdır** (yerel geliştirme ve n8n akışı etkilenmez):

- ``SlidingWindowLimiter``: kaydıran pencereli, anahtar başına (ör. IP) hız sınırı.
- ``DailyBudget``: günlük LLM çağrı ve token bütçesi; dosyada saklanır, süreçler arası ``flock`` ile korunur
  (docker-compose'ta iki servis aynı ``./data`` birimini paylaşır).
- ``BudgetedLLM``: bütçe dolunca LLM çağrısını **yapmadan** ``LLMBudgetExceeded`` fırlatan sarmalayıcı.

Ortam değişkenleri: ``LLM_DAILY_CALL_LIMIT``, ``LLM_DAILY_TOKEN_LIMIT`` (0 = sınırsız), ``LLM_BUDGET_FILE``,
``RATE_LIMIT_PER_MINUTE`` (0 = kapalı), ``LOGIN_FAILURES_PER_MINUTE`` (varsayılan 10), ``TRUST_PROXY``,
``TRUST_PROXY_HOPS`` (varsayılan 1).

**Sınırlar (dürüstçe):** hız sınırı süreç belleğindedir (çok işçili/çok kopyalı kurulumda paylaşılmaz);
IP tabanlıdır (dağıtık saldırgan aşar); bütçe *çağrı ve token* sayar, para değil;
embedding çağrıları sayılmaz.
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .llm import LLMBudgetExceeded, LLMClient
from .usage import add_listener, remove_listener


class SlidingWindowLimiter:
    """Anahtar başına, son ``window`` saniyede en fazla ``limit`` olay (kaydıran pencere)."""

    def __init__(self, limit: int, window: float = 60.0, *, clock: Callable[[], float] = time.monotonic,
                 max_keys: int = 10_000):  # fmt: skip
        self.limit, self.window, self._clock, self._max_keys = limit, window, clock, max_keys
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._events.setdefault(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        if not q:
            self._events.pop(key, None)
            q = self._events.setdefault(key, deque())
        return q

    def _evict_if_needed(self) -> None:
        if len(self._events) > self._max_keys:  # bellek sınırı: en eski anahtarları at
            for k in list(self._events)[: len(self._events) - self._max_keys]:
                self._events.pop(k, None)

    def retry_after(self, key: str) -> float:
        with self._lock:
            now = self._clock()
            q = self._prune(key, now)
            return max(0.0, self.window - (now - q[0])) if len(q) >= self.limit and q else 0.0

    def blocked(self, key: str) -> bool:
        """Olay EKLEMEDEN: bu anahtar şu an sınırda mı?"""
        with self._lock:
            return len(self._prune(key, self._clock())) >= self.limit > 0

    def hit(self, key: str) -> None:
        """Bir olay kaydet (ör. başarısız giriş)."""
        with self._lock:
            self._prune(key, self._clock()).append(self._clock())
            self._evict_if_needed()

    def allow(self, key: str) -> bool:
        """Olayı kaydeder ve izin verilip verilmediğini döndürür. ``limit <= 0`` ise her zaman izin verir."""
        if self.limit <= 0:
            return True
        with self._lock:
            now = self._clock()
            q = self._prune(key, now)
            if len(q) >= self.limit:
                return False
            q.append(now)
            self._evict_if_needed()
            return True


def client_ip(request, trust_proxy: bool = False, hops: int = 1) -> str:
    """İstemci IP'si.

    ``trust_proxy`` yalnızca güvenilir vekil ardında açılmalıdır. Vekiller ``X-Forwarded-For`` listesinin
    **sonuna** bağlantıyı kuranın IP'sini ekler; istemcinin yazdığı değerler solda kalır ve sahtelenebilir.
    Bu yüzden soldan değil **sağdan** ``hops``'uncu girdi alınır: ``hops=1`` (varsayılan) önünüzdeki
    tek vekilin eklediği değerdir. İki vekil varsa (ör. CDN + platform vekili) ``hops=2`` yapın.
    """
    if trust_proxy:
        entries = [e.strip() for e in request.headers.get("x-forwarded-for", "").split(",") if e.strip()]
        if entries:
            return entries[max(0, len(entries) - max(1, hops))]
    return request.client.host if request.client else "bilinmiyor"


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


class DailyBudget:
    """Günlük LLM çağrı/token bütçesi. ``path`` verilirse dosyada saklanır ve süreçler arası kilitlenir."""

    def __init__(self, max_calls: int = 0, max_tokens: int = 0, path: Path | None = None,
                 today: Callable[[], str] = _today):  # fmt: skip
        self.max_calls, self.max_tokens, self.path, self._today = max_calls, max_tokens, path, today
        self._mem = {"day": today(), "calls": 0, "tokens": 0}
        self._lock = threading.Lock()

    @contextmanager
    def _state(self):
        """Durumu okur, ``with`` içinde değiştirilmesine izin verir, geri yazar (thread + süreç kilidi)."""
        with self._lock:
            if self.path is None:
                if self._mem["day"] != self._today():
                    self._mem = {"day": self._today(), "calls": 0, "tokens": 0}
                yield self._mem
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a+", encoding="utf-8") as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                try:
                    fh.seek(0)
                    try:
                        state = json.loads(fh.read() or "{}")
                    except ValueError:
                        state = {}
                    if state.get("day") != self._today():
                        state = {"day": self._today(), "calls": 0, "tokens": 0}
                    yield state
                    fh.seek(0)
                    fh.truncate()
                    fh.write(json.dumps(state))
                    fh.flush()
                    os.fsync(fh.fileno())
                finally:
                    fcntl.flock(fh, fcntl.LOCK_UN)

    @property
    def enabled(self) -> bool:
        return self.max_calls > 0 or self.max_tokens > 0

    def exceeded(self) -> str | None:
        """Bütçe dolduysa nedenini (Türkçe), değilse ``None`` döndürür."""
        with self._state() as s:
            if self.max_calls and s["calls"] >= self.max_calls:
                return f"günlük LLM çağrı sınırı ({self.max_calls}) doldu"
            if self.max_tokens and s["tokens"] >= self.max_tokens:
                return f"günlük token sınırı ({self.max_tokens}) doldu"
        return None

    def check(self) -> None:
        reason = self.exceeded()
        if reason:
            raise LLMBudgetExceeded(
                f"Günlük yapay zekâ kullanım bütçesi doldu: {reason}. Yarın tekrar deneyin."
            )

    def add_calls(self, n: int = 1) -> None:
        with self._state() as s:
            s["calls"] += n

    def add_tokens(self, n: int) -> None:
        with self._state() as s:
            s["tokens"] += n

    def on_usage(self, input_tokens: int | None, output_tokens: int | None, seconds: float) -> None:
        """``shared.usage`` dinleyicisi: sağlayıcı token bildirdiyse bütçeye ekler."""
        if input_tokens is not None and output_tokens is not None:
            self.add_tokens(int(input_tokens) + int(output_tokens))

    def status(self) -> dict:
        with self._state() as s:
            return {
                "gun": s["day"],
                "cagri": s["calls"], "cagri_siniri": self.max_calls or None,
                "token": s["tokens"], "token_siniri": self.max_tokens or None,
                "dolu": bool((self.max_calls and s["calls"] >= self.max_calls)
                             or (self.max_tokens and s["tokens"] >= self.max_tokens)),
            }  # fmt: skip


class BudgetedLLM:
    """Bütçe dolduysa LLM'e HİÇ çağrı yapmadan ``LLMBudgetExceeded`` fırlatan sarmalayıcı."""

    def __init__(self, inner: LLMClient, budget: DailyBudget):
        self._inner, self._budget = inner, budget
        self.name = inner.name
        if hasattr(inner, "model"):
            self.model = inner.model

    def complete(self, *, system, user, schema, images=None):
        self._budget.check()
        self._budget.add_calls(1)
        return self._inner.complete(system=system, user=user, schema=schema, images=images)


_BUDGET: DailyBudget | None = None
_BUDGET_LOADED = False


def get_budget() -> DailyBudget | None:
    """Ortam değişkenlerinden bir kez kurulan günlük bütçe; sınır ayarlı değilse ``None``."""
    global _BUDGET, _BUDGET_LOADED
    if _BUDGET_LOADED:
        return _BUDGET
    _BUDGET_LOADED = True

    def num(name: str) -> int:
        try:
            return max(0, int(os.environ.get(name, "0") or 0))
        except ValueError:
            return 0

    calls, tokens = num("LLM_DAILY_CALL_LIMIT"), num("LLM_DAILY_TOKEN_LIMIT")
    if not (calls or tokens):
        return None
    _BUDGET = DailyBudget(calls, tokens, Path(os.environ.get("LLM_BUDGET_FILE", "./data/llm_budget.json")))
    add_listener(_BUDGET.on_usage)
    return _BUDGET


def reset_budget() -> None:
    """Testler ve ortam değişikliği sonrası için."""
    global _BUDGET, _BUDGET_LOADED
    if _BUDGET is not None:
        remove_listener(_BUDGET.on_usage)
    _BUDGET, _BUDGET_LOADED = None, False


def wrap_with_budget(llm: LLMClient) -> LLMClient:
    """Mock dışındaki sağlayıcıları, bütçe ayarlıysa sarmalar (mock ücretsizdir, sınırlanmaz)."""
    budget = get_budget()
    return BudgetedLLM(llm, budget) if budget and llm.name != "mock" else llm
