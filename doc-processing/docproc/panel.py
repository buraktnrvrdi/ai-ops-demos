"""Tek panel: genel bakış, e-postalar, yanıt taslakları, günlük özet ve sistem durumu.

Belgeler bu uygulamanın kendi veritabanından, e-postalar e-posta servisinin API'sinden okunur.
Kullanıcı yalnızca bu adresi (http://localhost:8000) kullanır; Mailpit ve n8n arka planda çalışır.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
from threading import Lock
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from shared.limits import client_ip, get_budget
from shared.llm import get_llm

from . import mailbox, mailflow, mailimport, service, walkthrough
from .db import APPROVED, AUTO_APPROVED, FAILED, PENDING, Document, LineItemRow
from .integrations import EmailAgentClient, ServiceUnavailable, mailpit_info, n8n_ok, send_sample_emails
from .localagent import InProcessEmailAgent
from .sampleload import load_sample_emails
from .schemas import DocType
from .settings import Settings

TZ = ZoneInfo("Europe/Istanbul")


def due_date_of(doc: Document) -> date | None:
    """Belgenin ödeme vadesi (çıkarılan alanlardan); okunamıyorsa None."""
    try:
        field = json.loads(doc.raw_json or "{}").get("payment_due_date")
        value = field.get("value") if isinstance(field, dict) else field
        return date.fromisoformat(str(value)[:10]) if value else None
    except (ValueError, TypeError, AttributeError):
        return None


def upcoming_dues(session: Session, today: date, days: int = 30, limit: int = 6) -> list[dict]:
    """Vadesi geçmiş ya da önümüzdeki ``days`` gün içinde dolacak, henüz reddedilmemiş belgeler."""
    docs = session.scalars(
        select(Document).where(Document.status.in_((PENDING, AUTO_APPROVED, APPROVED))).limit(1000)
    )
    rows = []
    for d in docs:
        due = due_date_of(d)
        if due is None or due > today + timedelta(days=days):
            continue
        rows.append(
            {
                "doc": d,
                "due": due,
                "late": (today - due).days if due < today else 0,
                "left": (due - today).days,
            }
        )
    rows.sort(key=lambda r: r["due"])
    return rows[:limit]


def greeting(now: datetime) -> str:
    return "Günaydın" if now.hour < 12 else "İyi günler" if now.hour < 18 else "İyi akşamlar"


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
    ui_write: Callable | None = None,
    ui_admin: Callable | None = None,
) -> None:
    ui_write = ui_write or ui_auth
    ui_admin = ui_admin or ui_auth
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
        now = datetime.now(TZ)
        stats = service.stats(session)
        unread = list(
            session.scalars(
                select(Document).where(Document.status == FAILED).order_by(Document.id.desc()).limit(5)
            )
        )
        zero = [d for d in pending if (d.overall_confidence or 0) == 0]
        email_stats, email_error = try_call(email_client.stats)
        urgent, _err = try_call(email_client.emails, oncelik="acil", limit=5)
        human, _err2 = try_call(email_client.emails, insan="true", limit=5)
        return render(
            request,
            "overview.html",
            page="genel",
            hello=greeting(now),
            today=now.date(),
            dues=upcoming_dues(session, now.date()),
            failed_docs=unread,
            unreadable=zero,
            doc_stats=stats,
            pending=pending,
            email_stats=email_stats,
            email_error=email_error,
            urgent=[e for e in (urgent or []) if e["kategori_kodu"] != "spam"],
            human=human or [],
        )

    @app.get("/ara")
    def search(
        request: Request,
        q: str = "",
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        term = q.strip()[:100]
        docs, items, companies, emails, error = [], [], [], [], None
        if len(term) >= 2:
            like = lambda col: col.icontains(term, autoescape=True)  # noqa: E731
            docs = list(
                session.scalars(
                    select(Document)
                    .where(
                        or_(
                            like(Document.filename),
                            like(Document.document_number),
                            like(Document.seller_name),
                        )
                    )
                    .order_by(Document.id.desc())
                    .limit(30)
                )
            )
            items = list(
                session.execute(
                    select(Document, LineItemRow.description)
                    .join(LineItemRow, LineItemRow.document_id == Document.id)
                    .where(like(LineItemRow.description))
                    .order_by(Document.id.desc())
                    .limit(30)
                )
            )
            companies = list(
                session.execute(
                    select(Document.seller_name, func.count(Document.id), func.max(Document.issue_date))
                    .where(like(Document.seller_name))
                    .group_by(Document.seller_name)
                    .order_by(func.count(Document.id).desc())
                    .limit(10)
                )
            )
            rows, error = try_call(email_client.emails)
            low = term.lower()
            emails = [
                r
                for r in (rows or [])
                if low
                in f"{r.get('konu', '')} {r.get('gonderen', '')} {r.get('gonderen_adres') or ''} {r.get('ozet', '')}".lower()
            ][:30]
        return render(
            request, "search.html", page="ara", q=q.strip()[:100], short=0 < len(q.strip()) < 2,
            docs=docs, items=items, companies=companies, emails=emails, email_error=error,
        )  # fmt: skip

    @app.get("/eposta")
    def email_list(
        request: Request,
        kategori: str | None = None,
        oncelik: str | None = None,
        insan: str | None = None,
        ara: str | None = None,
        notice: str | None = None,
        _: str = Depends(ui_auth),
    ):
        flt = {
            "kategori": kategori,
            "oncelik": oncelik,
            "insan": {"1": "true", "0": "false"}.get(insan or ""),
        }
        emails, error = try_call(email_client.emails, **flt)
        stats, _err = try_call(email_client.stats)
        term = (ara or "").strip().lower()[:100]
        rows = emails or []
        if term:
            rows = [
                r
                for r in rows
                if term
                in f"{r.get('konu', '')} {r.get('gonderen', '')} {r.get('gonderen_adres') or ''}".lower()
            ]
        return render(
            request, "email_list.html", page="eposta", emails=rows, stats=stats, error=error,
            ara=ara or "", notice=notice,
            kategori=kategori or "", oncelik=oncelik or "", insan=insan or "",
            categories=CATEGORIES, priorities=PRIORITIES,
        )  # fmt: skip

    @app.get("/eposta/ice-aktar")
    def email_import_form(request: Request, error: str | None = None, _: str = Depends(ui_write)):
        return render(request, "email_import.html", page="eposta", error=error)

    @app.post("/eposta/ice-aktar")
    def email_import(
        eml: list[UploadFile] = File(default=[]),
        konu: str = Form(""),
        gonderen: str = Form(""),
        metin: str = Form(""),
        actor: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        files = [f for f in eml if f.filename][:20]
        mails: list[mailimport.ParsedMail] = []
        problems: list[str] = []
        try:
            if files:
                for f in files:
                    try:
                        mails.append(mailimport.parse_eml(f.file.read(mailimport.MAX_EML_BYTES + 1)))
                    except ValueError as exc:
                        problems.append(f"{f.filename}: {exc}")
            else:
                mails.append(mailimport.from_paste(konu, gonderen, metin))
        except ValueError as exc:
            return _go("/eposta/ice-aktar", error=str(exc))
        if not mails:
            return _go("/eposta/ice-aktar", error=" ".join(problems))
        added = dup = docs = 0
        last_id = None
        for m in mails:
            try:
                res = mailflow.process_mail(
                    session,
                    mail=m,
                    email_client=email_client,
                    llm=llm,
                    upload_dir=settings.upload_dir,
                    actor=actor,
                )
            except ServiceUnavailable as exc:
                return _go("/eposta/ice-aktar", error=f"E-posta servisine ulaşılamadı: {exc}")
            last_id = res.email_id
            if res.duplicate:
                dup += 1
                continue
            added += 1
            docs += res.documents
            problems += res.problems
        msg = f"{added} e-posta içe aktarıldı"
        msg += f", {dup} tanesi zaten kayıtlıydı" if dup else ""
        msg += f"; {docs} PDF eki belge olarak işlendi." if docs else "."
        if problems:
            msg += " Uyarılar: " + " ".join(problems)
        if len(mails) == 1 and last_id and added:
            return _go(f"/eposta/{last_id}", notice=msg)
        return _go("/eposta", notice=msg)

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
            can_delete=getattr(request.state, "role", "") == "admin" and not settings.demo_mode,
            can_reanalyze=not settings.demo_mode and mailbox.MailboxConfig.from_settings(settings).configured,
        )  # fmt: skip

    @app.post("/eposta/{email_id}/yeniden-analiz")
    def reanalyze_email(email_id: int, _: str = Depends(ui_write)):
        """E-postayı posta kutusundan (salt okunur) yeniden okuyup güncel kurallarla yeniden analiz eder."""
        back = f"/eposta/{email_id}"
        cfg = mailbox.MailboxConfig.from_settings(settings)
        if settings.demo_mode or not cfg.configured:
            return _go(back, notice="Yeniden analiz için gerçek posta kutusu (IMAP) bağlı olmalıdır.")
        email, error = try_call(email_client.email, email_id)
        if error or not email:
            return _go(back, notice=error or "E-posta bulunamadı.")
        try:
            raw = mailbox.fetch_by_message_id(cfg, email.get("message_id") or "")
        except mailbox.MailboxError as exc:
            return _go(back, notice=f"Posta sunucusuna bağlanılamadı: {exc}")
        if raw is None:
            return _go(
                back,
                notice="E-posta gelen kutusunda bulunamadı (taşınmış/silinmiş ya da elle içe aktarılmış olabilir).",
            )
        payload = mailimport.parse_eml(raw).payload()
        payload["account"] = cfg.user
        res, error = try_call(email_client.reanalyze_email, email_id, payload)
        if error:
            return _go(back, notice=error)
        old, new = res["onceki"], res["yeni"]
        msg = f"Yeniden analiz edildi: kategori {old['kategori']} → {new['kategori']}."
        if res["taslak_korundu"]:
            msg += " Düzeltilmiş/onaylanmış taslağınıza dokunulmadı."
        return _go(back, notice=msg)

    @app.post("/eposta/{email_id}/taslak")
    def save_draft(email_id: int, metin: str = Form(...), _: str = Depends(ui_write)):
        _res, error = try_call(email_client.update_draft, email_id, metin)
        return _go(f"/eposta/{email_id}", notice=error or "Taslak kaydedildi.")

    @app.post("/eposta/{email_id}/durum")
    def draft_status(
        email_id: int, durum: str = Form(...), metin: str | None = Form(None), _: str = Depends(ui_write)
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

    @app.post("/eposta/{email_id}/sil")
    def delete_email(email_id: int, _: str = Depends(ui_admin)):
        """Kalıcı silme (yalnızca yönetici). Herkese açık demoda kapalıdır."""
        if settings.demo_mode:
            return _go(f"/eposta/{email_id}", notice="Herkese açık demoda silme kapalıdır.")
        _res, error = try_call(email_client.delete_email, email_id)
        if error:
            return _go(f"/eposta/{email_id}", notice=error)
        return _go(
            "/eposta",
            notice="E-posta kaydı ve taslağı kalıcı olarak silindi. Bağlı belgeler Belgeler sayfasında kalır.",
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
    def invoice_demo(_: str = Depends(ui_write), session: Session = Depends(get_session)):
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
    def seed(_: str = Depends(ui_write), session: Session = Depends(get_session)):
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
