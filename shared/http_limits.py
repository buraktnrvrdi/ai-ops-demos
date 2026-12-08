"""FastAPI için hız sınırı, kaba kuvvet koruması ve günlük bütçe ön kontrolü (bkz. ``shared/limits.py``)."""

from __future__ import annotations

import html
import math
from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .limits import SlidingWindowLimiter, client_ip, get_budget

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def budget_reason() -> str | None:
    """Bütçe dolduysa kullanıcıya gösterilecek Türkçe neden; ayarlı değilse veya dolmadıysa ``None``."""
    budget = get_budget()
    if budget is None:
        return None
    reason = budget.exceeded()
    return f"Günlük yapay zekâ kullanım bütçesi doldu: {reason}. Yarın tekrar deneyin." if reason else None


def require_budget() -> None:
    """Bağımlılık: bütçe doluysa LLM çalıştırmadan, dosya okumadan 429 döndürür."""
    reason = budget_reason()
    if reason:
        raise HTTPException(429, reason, headers={"Retry-After": "3600"})


def _too_many(request: Request, retry_after: float, message: str):
    seconds = max(1, math.ceil(retry_after))
    headers = {"Retry-After": str(seconds)}
    if "text/html" in request.headers.get("accept", ""):
        page = (
            "<!doctype html><meta charset=utf-8><title>Çok fazla istek</title>"
            f"<body style='font-family:sans-serif;max-width:32rem;margin:4rem auto'><h1>Çok fazla istek</h1>"
            f"<p>{html.escape(message)} Lütfen {seconds} saniye sonra tekrar deneyin.</p>"
            "<p><a href='/'>← Ana sayfa</a></p></body>"
        )
        return HTMLResponse(page, status_code=429, headers=headers)
    return JSONResponse({"detail": message, "retry_after": seconds}, status_code=429, headers=headers)


def install_http_limits(
    app: FastAPI,
    *,
    expensive: Callable[[str, str], bool],
    per_minute: int = 0,
    login_failures_per_minute: int = 10,
    trust_proxy: bool = False,
    trust_proxy_hops: int = 1,
) -> dict[str, SlidingWindowLimiter]:
    """İstek başına IP ile:

    - ``expensive(method, path)`` doğru olan yazma istekleri dakikada en fazla ``per_minute`` (0 = kapalı),
    - ``401`` dönen istekler (hatalı şifre/token) dakikada en fazla ``login_failures_per_minute`` kez;
      aşılırsa o IP'den gelen **her** istek (doğru token dahil) pencere bitene kadar 429 alır.
    Sınırlayıcılar test ve izleme için döndürülür.
    """
    rate = SlidingWindowLimiter(per_minute)
    failures = SlidingWindowLimiter(login_failures_per_minute)

    @app.middleware("http")
    async def http_limits(request: Request, call_next):
        ip = client_ip(request, trust_proxy, trust_proxy_hops)
        if failures.blocked(ip):
            return _too_many(request, failures.retry_after(ip), "Çok fazla hatalı giriş denemesi.")
        if per_minute and request.method in WRITE_METHODS and expensive(request.method, request.url.path):
            if not rate.allow(ip):
                return _too_many(
                    request, rate.retry_after(ip), "Bu işlem için dakikalık istek sınırı aşıldı."
                )
        response = await call_next(request)
        if response.status_code == 401:
            failures.hit(ip)
        return response

    return {"rate": rate, "failures": failures}
