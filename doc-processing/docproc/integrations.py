"""Tek panelin diğer servislerle konuşması: e-posta servisi, Mailpit ve n8n.

Panel e-posta verisini doğrudan veritabanından değil, e-posta servisinin API'sinden okur;
böylece servisler ayrı kalır. Yalnızca standart kütüphane kullanılır.
"""

from __future__ import annotations

import json
import os
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .settings import Settings

# Yerel servis çağrıları sistem proxy ayarlarından (ör. macOS) etkilenmesin
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# Yapay zekâ çağrısı (+ posta sunucusundan yeniden okuma) 10 sn'den uzun sürebilir; GPU'suz yerel modelde
# dakikalar sürebildiği için AI_TIMEOUT (saniye) ile uzatılabilir.
try:
    AI_TIMEOUT = max(30.0, float(os.environ.get("AI_TIMEOUT") or 120))
except ValueError:
    AI_TIMEOUT = 120.0


class ServiceUnavailable(RuntimeError):
    """Bağlı servis yanıt vermedi veya hata döndürdü (mesaj kullanıcıya gösterilebilir)."""


def _request(method: str, url: str, token: str | None = None, body: Any = None, timeout: float = 10) -> bytes:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("detail", "")
        except Exception:  # noqa: BLE001
            detail = ""
        raise ServiceUnavailable(f"Servis hata döndürdü ({exc.code}) {detail}".strip()) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            raise ServiceUnavailable("Servis zamanında yanıt vermedi") from exc
        raise ServiceUnavailable("Servise ulaşılamadı") from exc


def with_company(source, payload: dict) -> dict:
    """Şirket bilgisini (panelin ilk kurulumunda girilen) e-posta ajanına giden isteğe ekler."""
    company = source() if source else None
    return {**payload, "company": company} if company else payload


class EmailAgentClient:
    """E-posta servisi (email-agent) için küçük istemci."""

    def __init__(self, base_url: str, token: str):
        self.base = base_url.rstrip("/")
        self.token = token
        self.company_source = None  # panel şirket bilgisini buradan verir (bkz. app.py)

    def _json(self, method: str, path: str, body: Any = None, timeout: float = 10, **params) -> Any:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        url = f"{self.base}{path}" + (f"?{query}" if query else "")
        extra = (
            {"timeout": timeout} if timeout != 10 else {}
        )  # varsayılan süre dışında yalnızca gerekince geçilir
        return json.loads(_request(method, url, self.token, body, **extra))

    def health(self) -> dict:
        return self._json("GET", "/health")

    def stats(self) -> dict:
        return self._json("GET", "/stats")

    def emails(self, **filters) -> list[dict]:
        return self._json("GET", "/emails", **filters)

    def email(self, email_id: int) -> dict:
        return self._json("GET", f"/emails/{email_id}")

    def process_email(self, payload: dict) -> dict:
        return self._json(
            "POST", "/emails/process", with_company(self.company_source, payload), timeout=AI_TIMEOUT
        )

    def link_attachment(self, email_id: int, payload: dict) -> dict:
        return self._json("POST", f"/emails/{email_id}/attachments", payload)

    def reanalyze_email(self, email_id: int, payload: dict) -> dict:
        return self._json(
            "POST",
            f"/emails/{email_id}/reanalyze",
            with_company(self.company_source, payload),
            timeout=AI_TIMEOUT,
        )

    def knowledge_list(self) -> list[dict]:
        return self._json("GET", "/knowledge")

    def knowledge_add(self, payload: dict) -> dict:
        return self._json("POST", "/knowledge", payload)

    def knowledge_update(self, item_id: int, payload: dict) -> dict:
        return self._json("PUT", f"/knowledge/{item_id}", payload)

    def knowledge_delete(self, item_id: int) -> dict:
        return self._json("DELETE", f"/knowledge/{item_id}")

    def add_style_sample(self, payload: dict) -> dict:
        return self._json("POST", "/style/samples", payload)

    def style_profile(self, owner: str, to: str | None = None) -> dict:
        return self._json("GET", "/style/profile", owner=owner, to=to)

    def style_overview(self) -> dict:
        return self._json("GET", "/style/overview")

    def style_settings(self, payload: dict) -> dict:
        return self._json("PUT", "/style/settings", payload)

    def delete_style(self, owner: str) -> dict:
        return self._json("DELETE", "/style/samples", owner=owner)

    def update_draft(self, email_id: int, body: str) -> dict:
        return self._json("PATCH", f"/emails/{email_id}/draft", {"body": body})

    def set_draft_status(self, email_id: int, status: str) -> dict:
        return self._json("POST", f"/emails/{email_id}/draft/status", {"status": status})

    def delete_email(self, email_id: int) -> dict:
        return self._json("DELETE", f"/emails/{email_id}")

    def digest(self, tarih: str | None = None) -> dict:
        company = self.company_source() if self.company_source else None
        return self._json("GET", "/digest", tarih=tarih, sirket=(company or {}).get("name"))


def mailpit_info(settings: Settings) -> dict:
    return json.loads(_request("GET", f"{settings.mailpit_api_url.rstrip('/')}/api/v1/info", timeout=5))


def n8n_ok(settings: Settings) -> bool:
    try:
        _request("GET", settings.n8n_health_url, timeout=5)
        return True
    except ServiceUnavailable:
        return False


def send_sample_emails(settings: Settings, clear_first: bool = True) -> int:
    """Örnek e-postaları yerel Mailpit'e gönderir (``make seed-mail`` ile aynı)."""
    from datetime import datetime

    from emailagent.seed_mail import LOCAL_HOSTS, SAMPLES, TZ, build_messages

    if settings.mailpit_smtp_host not in LOCAL_HOSTS:
        raise ServiceUnavailable("Güvenlik: örnek e-postalar yalnızca yerel Mailpit'e gönderilebilir.")
    path = SAMPLES / "emails" / "emails.json"
    if not path.exists():
        raise ServiceUnavailable("Örnek e-posta verisi bulunamadı (sample-data/emails).")
    emails = json.loads(path.read_text(encoding="utf-8"))
    if clear_first:
        _request("DELETE", f"{settings.mailpit_api_url.rstrip('/')}/api/v1/messages", timeout=10)
    messages = build_messages(emails, keep_dates=False, now=datetime.now(TZ))
    try:
        with smtplib.SMTP(settings.mailpit_smtp_host, settings.mailpit_smtp_port, timeout=10) as smtp:
            for msg in messages:
                smtp.send_message(msg)
    except OSError as exc:
        raise ServiceUnavailable("Mailpit SMTP sunucusuna ulaşılamadı") from exc
    return len(messages)
