"""Tek panel: genel bakış, e-postalar, yanıt taslakları, günlük özet ve sistem durumu.

Belgeler bu uygulamanın kendi veritabanından, e-postalar e-posta servisinin API'sinden okunur.
Kullanıcı yalnızca bu adresi (http://localhost:8000) kullanır; Mailpit ve n8n arka planda çalışır.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from threading import Lock
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.limits import client_ip, get_budget
from shared.llm import get_llm

from . import service, walkthrough
from .db import PENDING, Document
from .integrations import EmailAgentClient, ServiceUnavailable, mailpit_info, n8n_ok, send_sample_emails
from .localagent import InProcessEmailAgent
from .sampleload import load_sample_emails
from .schemas import DocType
from .settings import Settings

TZ = ZoneInfo("Europe/Istanbul")
CATEGORIES = {
    "teklif_talebi": "Teklif talebi",
    "siparis": "Sipariş",
    "sevkiyat_gumruk": "Sevkiyat / Gümrük",
    "odeme_finans": "Ödeme / Finans",
    "sikayet": "Şikayet",
    "bilgi": "Bilgi",
    "spam": "Spam",
}
PRIORITIES = {"acil": "Acil", "normal": "Normal", "düşük": "Düşük"}


def _go(path: str, **params) -> RedirectResponse:
    query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return RedirectResponse(f"{path}?{query}" if query else path, status_code=303)


def add_panel_routes(
    app: FastAPI,
    *,
    settings: Settings,
    templates: Jinja2Templates,
    ui_auth: Callable,
    get_session: Callable,
    email_client: EmailAgentClient,
    llm,
    sample_agent=None,
) -> None:
    demo_lock = Lock()

    def render(request: Request, name: str, **ctx):
        return templates.TemplateResponse(request, name, ctx)

    def try_call(fn, *args, **kwargs):
        """(sonuç, hata mesajı) döndürür; servis kapalıysa sayfa yine açılır."""
        try:
            return fn(*args, **kwargs), None
        except ServiceUnavailable as exc:
            return None, str(exc)

    @app.get("/")
    def overview(request: Request, _: str = Depends(ui_auth), session: Session = Depends(get_session)):
        pending = list(
            session.scalars(
                select(Document)
                .where(Document.status == PENDING)
                .order_by(Document.overall_confidence.asc())
                .limit(5)
            )
        )
        email_stats, email_error = try_call(email_client.stats)
        urgent, _err = try_call(email_client.emails, oncelik="acil", limit=5)
        human, _err2 = try_call(email_client.emails, insan="true", limit=5)
        return render(
            request,
            "overview.html",
            page="genel",
            doc_stats=service.stats(session),
            pending=pending,
            email_stats=email_stats,
            email_error=email_error,
            urgent=[e for e in (urgent or []) if e["kategori_kodu"] != "spam"],
            human=human or [],
        )

    @app.get("/eposta")
    def email_list(
        request: Request,
        kategori: str | None = None,
        oncelik: str | None = None,
        insan: str | None = None,
        _: str = Depends(ui_auth),
    ):
        flt = {
            "kategori": kategori,
            "oncelik": oncelik,
            "insan": {"1": "true", "0": "false"}.get(insan or ""),
        }
        emails, error = try_call(email_client.emails, **flt)
        stats, _err = try_call(email_client.stats)
        return render(
            request, "email_list.html", page="eposta", emails=emails or [], stats=stats, error=error,
            kategori=kategori or "", oncelik=oncelik or "", insan=insan or "",
            categories=CATEGORIES, priorities=PRIORITIES,
        )  # fmt: skip

    @app.get("/eposta/{email_id}")
    def email_detail(
        request: Request,
        email_id: int,
        notice: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        email, error = try_call(email_client.email, email_id)
        attachments = (email or {}).get("ekler", [])
        document_ids = {item["belge_id"] for item in attachments if item["belge_id"]}
        invoice_ids = set()
        if document_ids:
            invoice_ids = set(
                session.scalars(
                    select(Document.id).where(
                        Document.id.in_(document_ids),
                        Document.doc_type.in_((DocType.COMMERCIAL_INVOICE, DocType.PROFORMA_INVOICE)),
                    )
                )
            )
        return render(
            request, "email_detail.html", page="eposta", e=email, error=error, notice=notice,
            invoice_ids=invoice_ids,
        )  # fmt: skip

    @app.post("/eposta/{email_id}/taslak")
    def save_draft(email_id: int, metin: str = Form(...), _: str = Depends(ui_auth)):
        _res, error = try_call(email_client.update_draft, email_id, metin)
        return _go(f"/eposta/{email_id}", notice=error or "Taslak kaydedildi.")

    @app.post("/eposta/{email_id}/durum")
    def draft_status(
        email_id: int, durum: str = Form(...), metin: str | None = Form(None), _: str = Depends(ui_auth)
    ):
        if durum not in ("taslak", "onaylandi"):
            return _go(f"/eposta/{email_id}", notice="Geçersiz durum.")
        if metin:  # onaylamadan önce ekrandaki son metni kaydet
            _res, error = try_call(email_client.update_draft, email_id, metin)
            if error:
                return _go(f"/eposta/{email_id}", notice=error)
        _res, error = try_call(email_client.set_draft_status, email_id, durum)
        ok = "Taslak onaylandı: gönderime hazır. Sistem göndermez; e-posta programınızdan gönderin."
        return _go(
            f"/eposta/{email_id}", notice=error or (ok if durum == "onaylandi" else "Taslak geri alındı.")
        )

    @app.get("/ozet")
    def digest(request: Request, tarih: str | None = None, _: str = Depends(ui_auth)):
        tarih = tarih or datetime.now(TZ).date().isoformat()
        data, error = try_call(email_client.digest, tarih)
        return render(request, "digest.html", page="ozet", tarih=tarih, d=data, error=error)

    @app.get("/sistem")
    def system(request: Request, notice: str | None = None, _: str = Depends(ui_auth)):
        email_health, email_error = try_call(email_client.health)
        email_stats, _err = try_call(email_client.stats)
        checks = [
            {"ad": "Panel ve evrak işleme", "ok": True, "detay": "Bu sayfa çalışıyor."},
            {
                "ad": "E-posta analiz servisi", "ok": email_error is None,
                "detay": f"LLM sağlayıcısı: {email_health['llm_provider']}" if email_health else email_error,
            },
        ]  # fmt: skip
        mailpit = None
        if settings.demo_mode:
            checks.append(
                {
                    "ad": "Mailpit ve n8n", "ok": None,
                    "detay": "Bu herkese açık demoda kapalı: örnek veri doğrudan yüklenir. Tam kurulumda (Docker Compose) gelen kutusunu n8n her dakika işler.",
                }
            )  # fmt: skip
        else:
            mailpit, mailpit_error = try_call(mailpit_info, settings)
            checks += [
                {
                    "ad": "Mailpit (test e-posta sunucusu)", "ok": mailpit_error is None,
                    "detay": (f"{mailpit['Messages']} e-posta, {mailpit['Unread']} okunmamış" if mailpit else mailpit_error),
                },
                {
                    "ad": "n8n (otomasyon)", "ok": n8n_ok(settings),
                    "detay": "Gelen kutusunu her dakika işler, her gün 18:00'de özet üretir.",
                },
            ]  # fmt: skip
        budget = get_budget()
        return render(
            request, "system.html", page="sistem", checks=checks, email_stats=email_stats,
            unread=(mailpit or {}).get("Unread"), notice=notice, settings=settings,
            budget=budget.status() if budget else None,
            seen_ip=client_ip(request, settings.trust_proxy, settings.trust_proxy_hops),
            rate_limit=settings.rate_limit_per_minute, login_limit=settings.login_failures_per_minute,
        )  # fmt: skip

    @app.post("/demo/fatura")
    def invoice_demo(_: str = Depends(ui_auth), session: Session = Depends(get_session)):
        with demo_lock:
            try:
                email_id = walkthrough.open_invoice_demo(session, settings, email_client)
            except ServiceUnavailable as exc:
                return _go("/sistem", notice=str(exc))
        return _go(
            f"/eposta/{email_id}",
            notice="Örnek tedarikçi e-postası. Ekli faturayı açıp toplam kontrolüne bakın, ardından yanıt taslağına dönün.",
        )

    @app.post("/sistem/ornek-epostalar")
    def seed(_: str = Depends(ui_auth), session: Session = Depends(get_session)):
        if settings.demo_mode:  # Mailpit yok: örnekler doğrudan işlenir (tekrarlanabilir)
            with demo_lock:
                count, error = try_call(
                    load_sample_emails,
                    session,
                    settings,
                    sample_agent or InProcessEmailAgent(),
                    get_llm("mock"),
                )
            if error:
                return _go("/sistem", notice=error)
            msg = (
                f"{count} yeni örnek e-posta işlendi."
                if count
                else "Örnek e-postalar zaten yüklü; bir şey eklenmedi."
            )
            return _go("/sistem", notice=f"{msg} E-postalar sayfasından bakabilirsiniz.")
        count, error = try_call(send_sample_emails, settings)
        if error:
            return _go("/sistem", notice=error)
        return _go(
            "/sistem",
            notice=f"{count} örnek e-posta Mailpit'e gönderildi. n8n bunları 1-3 dakika içinde işler; "
            "ardından E-postalar sayfasını yenileyin.",
        )
