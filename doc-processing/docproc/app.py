"""FastAPI uygulaması: REST API + sunucu tarafında üretilen inceleme ekranı.

``uvicorn docproc.app:create_app --factory`` ile çalıştırın (bkz. ``make run``).
"""

from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from shared.http_limits import budget_reason, install_http_limits, require_budget
from shared.limits import client_ip
from shared.llm import LLMClient, get_llm

from . import accounts, efatura, folderwatch, muhasebe, outbox, policy, products, service
from .admin import add_admin_routes
from .db import AUTO_APPROVED, FAILED, PENDING, AuditLog, Document, make_session_factory
from .doctypes import REGISTRY
from .edits import FIELD_LABELS, ITEM_LABELS, EditError, format_value
from .exports import build_csv, build_xlsx
from .extract import render_pages
from .features import add_feature_routes
from .i18n import add_language_support, current_lang
from .integrations import EmailAgentClient
from .labels import doc_type_labels, tur_filter
from .panel import add_panel_routes
from .quality import add_quality_routes
from .schemas import ValidatedDocument
from .settings import MAX_UPLOAD_BYTES, Settings
from .setup import add_setup_routes
from .worker import Worker

TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
STATUS_LABELS = {
    "pending_review": "İnceleme bekliyor",
    "auto_approved": "Otomatik onaylı",
    "approved": "Onaylandı",
    "rejected": "Reddedildi",
    "failed": "İşlenemedi",
}
GROUPS = [
    ("Belge", ["document_type", "document_number", "issue_date", "payment_due_date", "incoterms", "currency"]),
    ("Taraflar", ["seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id"]),
    ("Sevkiyat", ["shipping_from", "shipping_to", "package_count", "gross_weight_kg", "net_weight_kg"]),
    ("Tutarlar", ["subtotal", "vat_amount", "total_amount"]),
]  # fmt: skip


def _redirect(path: str, **params: object) -> RedirectResponse:
    query = urlencode({k: v for k, v in params.items() if v is not None})
    return RedirectResponse(f"{path}?{query}" if query else path, status_code=303)


class FieldChanges(BaseModel):
    changes: dict[str, str | float | int | None]


def _level(conf: float, value, messages: list[str]) -> str:
    if messages or (value is not None and conf < 0.5):
        return "bad"
    return "warn" if value is not None and conf < 0.8 else "ok"


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    email_client: EmailAgentClient | None = None,
    sample_agent=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if not settings.api_token:
        raise RuntimeError("API_TOKEN tanımlı olmalı (bkz. .env.example).")
    REGISTRY.load(settings.doc_types_file or None)  # hatalı dosyada açılışta açık bir hata verir
    _, SessionLocal = make_session_factory(settings.database_url)
    TEMPLATES.env.filters["tur"] = tur_filter
    TEMPLATES.env.filters["money"] = lambda v: products.money(v) if v is not None else "—"
    TEMPLATES.env.filters["num"] = lambda v: (
        (f"{v:.3f}".rstrip("0").rstrip(".")).replace(".", ",") if v is not None else "—"
    )
    TEMPLATES.env.filters["trdate"] = lambda v: (
        ".".join(reversed(v.split("-"))) if v and v.count("-") == 2 else v
    )
    policy.configure(settings)
    outbox.configure(settings)
    email_client = email_client or EmailAgentClient(settings.email_agent_url, settings.api_token)
    # Şirket bilgisi (ilk kurulumda girilir) her e-posta analizine eklenir; yapay zekâ şirketi buradan tanır.
    email_client.company_source = lambda: getattr(app.state, "company_ai", None)
    worker_ref: dict[str, Worker] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        w = Worker(
            settings,
            SessionLocal,
            llm_client,
            email_client,
        )
        worker_ref["w"] = w
        w.start()  # ayarlı bir özellik yoksa başlamaz
        try:
            yield
        finally:
            w.stop()

    app = FastAPI(title="docbee", version="0.7.0", lifespan=lifespan)
    app.state.worker_ref = worker_ref
    add_language_support(app, TEMPLATES, settings.default_lang)
    llm_client = llm or get_llm()
    app.state.demo_mode = settings.demo_mode
    app.state.llm_name = getattr(llm_client, "name", "")
    # Giriş ekranı ipucu: demo şifresi herkese açıktır; varsayılan şifre de yerel kurulum içindir.
    app.state.login_hint = settings.demo_password_hint or (
        "change-me" if settings.api_token == "change-me" else ""
    )

    # ---- altyapı ----------------------------------------------------------------------
    def get_session():
        with SessionLocal() as session:
            yield session

    SESSION_COOKIE = "oturum"
    MFA_COOKIE = "mfa"  # şifre doğru, doğrulama kodu bekleniyor (5 dk)
    users_mode = settings.auth_mode == "users"
    app.state.auth_mode = "users" if users_mode else "token"
    app.state.team_enabled = settings.team_enabled
    # "demo (sentetik veri)" etiketi yalnızca herkese açık demoda; gerçek kullanımda hiçbir test izi yok.
    app.state.brand_note = (
        settings.brand_note
        if settings.brand_note is not None
        else ("demo (sentetik veri)" if settings.demo_mode else "")
    )

    def _cookie_secure(request: Request) -> bool:
        """Çerez yalnızca HTTPS üzerinden gitsin: doğrudan HTTPS'te veya güvenilir vekil HTTPS bildiriyorsa."""
        if settings.cookie_secure in ("1", "true", "yes"):
            return True
        if settings.cookie_secure in ("0", "false", "no"):
            return False
        proto = (
            request.headers.get("x-forwarded-proto", "").split(",")[-1].strip()
            if settings.trust_proxy
            else ""
        )
        return request.url.scheme == "https" or proto == "https"

    def _identify(request: Request, session: Session) -> tuple[str, str] | None:
        """(kullanıcı/aktör adı, rol) veya None. Servisler Bearer token ile gelir (rol: admin)."""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
            if token and secrets.compare_digest(token, settings.api_token):
                return request.headers.get("x-actor", "api")[:60], "admin"
            return None
        if users_mode:
            user = accounts.user_for_session(session, request.cookies.get(SESSION_COOKIE))
            return (user.username, user.role) if user else None
        token = request.cookies.get("api_token")
        if token and secrets.compare_digest(token, settings.api_token):
            return request.headers.get("x-actor", "api")[:60], "admin"
        return None

    def api_auth(request: Request, session: Session = Depends(get_session)) -> str:
        who = _identify(request, session)
        if who is None:
            raise HTTPException(
                401, "Geçersiz veya eksik kimlik bilgisi", headers={"WWW-Authenticate": "Bearer"}
            )
        request.state.username, request.state.role = who
        return who[0]

    def api_write(request: Request, actor: str = Depends(api_auth)) -> str:
        if request.state.role == "viewer":
            raise HTTPException(403, "Bu işlem için yetkiniz yok (salt okunur hesap).")
        return actor

    def api_admin(request: Request, actor: str = Depends(api_auth)) -> str:
        if request.state.role != "admin":
            raise HTTPException(403, "Bu işlem yalnızca yöneticiler içindir.")
        return actor

    def ui_auth(request: Request, session: Session = Depends(get_session)) -> str:
        who = _identify(request, session)
        if who is None or request.headers.get("authorization"):
            raise HTTPException(303, headers={"Location": "/login"})
        request.state.username, request.state.role = who
        return "reviewer" if not users_mode else who[0]

    def ui_write(request: Request, actor: str = Depends(ui_auth)) -> str:
        if request.state.role == "viewer":
            raise HTTPException(403, "Bu işlem için yetkiniz yok (salt okunur hesap).")
        return actor

    def ui_admin(request: Request, actor: str = Depends(ui_auth)) -> str:
        if request.state.role != "admin":
            raise HTTPException(403, "Bu sayfa yalnızca yöneticiler içindir.")
        return actor

    if users_mode and settings.admin_password:
        # Sunucu kurulumu (ADMIN_PASSWORD verilmiş): ilk yönetici .env'den oluşturulur. Verilmemişse hesap
        # oluşturulmaz; ilk ziyarette kurulum sihirbazı (/kurulum) şirket ve yönetici hesabını sorar.
        with SessionLocal() as boot:
            accounts.ensure_admin(boot, settings.admin_username, settings.admin_password)

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        """Tarayıcıdan gelen yazma isteklerinde Origin/Referer aynı siteyi göstermeli (CSRF koruması).

        Çerez zaten ``SameSite=Strict``; bu, eski tarayıcılar ve yanlış yapılandırmalar için ikinci kattır.
        Bearer token'lı servis istekleri etkilenmez.
        """
        if request.method not in ("GET", "HEAD", "OPTIONS") and "authorization" not in request.headers:
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin:
                host = urlparse(origin).netloc
                allowed = {request.headers.get("host", "")}
                if settings.trust_proxy and request.headers.get("x-forwarded-host"):
                    allowed.add(request.headers["x-forwarded-host"].split(",")[-1].strip())
                if host not in allowed:
                    detail = (
                        "Başka bir siteden gelen istek reddedildi. "
                        f"(İstek kaynağı: {host or 'bilinmiyor'}; sunucu adresi: {request.headers.get('host', '?')}. "
                        "Vekil arkasındaysanız TRUST_PROXY=1 ayarlayın ve vekilin Host başlığını koruduğundan emin olun.)"
                    )
                    return JSONResponse({"detail": detail}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        # same-origin: Origin/Referer yalnızca aynı siteye gider (no-referrer, tarayıcıda form POST için "Origin: null" gönderir
        # ve CSRF kontrolünü kırar); başka sitelere yine hiçbir şey sızmaz.
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    # Canlı demo sınırları: LLM çağıran yükleme uçları için IP başına hız sınırı (varsayılan kapalı) ve
    # hatalı şifre/token denemelerine karşı kaba kuvvet koruması (varsayılan dakikada 10 hata).
    llm_routes = {"/ui/upload", "/documents", "/webhooks/document", "/sistem/ornek-epostalar"}
    install_http_limits(
        app,
        expensive=lambda method, path: path in llm_routes,
        per_minute=settings.rate_limit_per_minute,
        login_failures_per_minute=settings.login_failures_per_minute,
        trust_proxy=settings.trust_proxy,
        trust_proxy_hops=settings.trust_proxy_hops,
    )

    def get_doc(session: Session, doc_id: int) -> Document:
        doc = session.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "Belge bulunamadı")
        return doc

    def read_pdf(file: UploadFile) -> bytes:
        if service.uploads_full(settings):
            raise HTTPException(
                507,
                f"Demo depolama sınırı ({settings.demo_max_upload_total_mb} MB) doldu. "
                "Sunucu yeniden başlayınca temizlenir.",
            )
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"Dosya {MAX_UPLOAD_BYTES // 1024 // 1024} MB sınırını aşıyor")
        if service.file_kind(data) is None:
            raise HTTPException(415, "Yalnızca PDF veya e-Fatura (XML) dosyaları kabul edilir")
        return data

    def summary(d: Document) -> dict:
        return {
            "id": d.id, "filename": d.filename, "status": d.status,
            "document_type": d.doc_type, "document_number": d.document_number,
            "seller_name": d.seller_name, "currency": d.currency, "total_amount": d.total_amount,
            "overall_confidence": d.overall_confidence, "needs_review": d.needs_review,
            "source": d.source, "provider": d.provider, "source_ref": d.source_ref,
            "processing_seconds": d.processing_seconds, "error": d.error,
            "created_at": d.created_at.isoformat(),
        }  # fmt: skip

    def detail(d: Document) -> dict:
        out = summary(d)
        if d.validated_json:
            v = ValidatedDocument.model_validate_json(d.validated_json)
            out.update(
                extraction=v.extraction.model_dump(),
                issues=[i.model_dump() for i in v.issues],
                review_fields=v.review_fields,
            )
        return out

    def run(action, *args, **kwargs):
        try:
            return action(*args, **kwargs)
        except service.StateError as exc:
            raise HTTPException(409, str(exc)) from exc
        except EditError as exc:
            raise HTTPException(422, str(exc)) from exc

    # ---- REST API ---------------------------------------------------------------------
    @app.get("/health")
    def health():
        return {"status": "ok", "llm_provider": llm_client.name}

    @app.post("/documents", status_code=201, dependencies=[Depends(require_budget)])
    def upload_document(
        file: UploadFile = File(...),
        actor: str = Depends(api_write),
        session: Session = Depends(get_session),
    ):
        doc = service.ingest_file(
            session, settings.upload_dir, read_pdf(file), file.filename or "", llm_client, actor
        )
        return detail(doc)

    @app.post("/webhooks/document", status_code=201, dependencies=[Depends(require_budget)])
    def webhook_document(
        file: UploadFile = File(...),
        source_ref: str | None = Form(None),
        actor: str = Depends(api_write),
        session: Session = Depends(get_session),
    ):
        """n8n için giriş noktası: bir PDF eki ve geldiği e-postanın kimliği."""
        ref = source_ref[:200] if source_ref else None
        doc = service.ingest_file(
            session, settings.upload_dir, read_pdf(file), file.filename or "", llm_client,
            actor if actor != "api" else "n8n", ref,
        )  # fmt: skip
        return detail(doc)

    @app.get("/documents")
    def list_documents(
        status: str | None = None,
        _: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        return [summary(d) for d in _queue(session, status)]

    @app.get("/documents/{doc_id}")
    def get_document(doc_id: int, _: str = Depends(api_auth), session: Session = Depends(get_session)):
        return detail(get_doc(session, doc_id))

    @app.get("/documents/{doc_id}/pdf")
    def get_pdf(doc_id: int, _: str = Depends(api_auth), session: Session = Depends(get_session)):
        doc = get_doc(session, doc_id)
        path = settings.upload_dir / doc.stored_name
        if not path.exists():
            raise HTTPException(404, "PDF dosyası bulunamadı")
        if doc.stored_name.endswith(".xml"):  # e-Fatura: tarayıcıda çalıştırılmaz, indirilir
            return FileResponse(path, media_type="application/xml", filename=doc.filename)
        return FileResponse(path, media_type="application/pdf", content_disposition_type="inline")

    @app.get("/documents/{doc_id}/preview.png")
    def get_preview(doc_id: int, _: str = Depends(api_auth), session: Session = Depends(get_session)):
        """PDF'in ilk sayfası PNG olarak: gömülü PDF görüntüleyicisi olmayan tarayıcılarda da görünür."""
        doc = get_doc(session, doc_id)
        path = settings.upload_dir / doc.stored_name
        if not path.exists():
            raise HTTPException(404, "PDF dosyası bulunamadı")
        try:
            png = render_pages(path, scale=1.4, max_pages=1)[0]
        except Exception as exc:  # bozuk PDF: önizleme yok, belge yine incelenebilir
            raise HTTPException(422, "Önizleme oluşturulamadı") from exc
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})

    @app.get("/documents/{doc_id}/audit")
    def get_audit(doc_id: int, _: str = Depends(api_auth), session: Session = Depends(get_session)):
        get_doc(session, doc_id)
        return [_audit_row(a) for a in _audit_for(session, doc_id)]

    @app.patch("/documents/{doc_id}/fields")
    def patch_fields(
        doc_id: int,
        body: FieldChanges,
        actor: str = Depends(api_write),
        session: Session = Depends(get_session),
    ):
        doc = get_doc(session, doc_id)
        applied = run(service.update_fields, session, doc, body.changes, actor)
        return {"applied": [{"field": f, "old": o, "new": n} for f, o, n in applied], **detail(doc)}

    @app.post("/documents/{doc_id}/approve")
    def approve_document(
        doc_id: int, actor: str = Depends(api_write), session: Session = Depends(get_session)
    ):
        return detail(run(service.approve, session, get_doc(session, doc_id), actor))

    @app.post("/documents/{doc_id}/reject")
    def reject_document(
        doc_id: int,
        reason: str | None = None,
        actor: str = Depends(api_write),
        session: Session = Depends(get_session),
    ):
        return detail(run(service.reject, session, get_doc(session, doc_id), actor, reason))

    @app.delete("/documents/{doc_id}")
    def delete_document(
        doc_id: int, actor: str = Depends(api_admin), session: Session = Depends(get_session)
    ):
        """Kalıcı silme (yalnızca yönetici). Herkese açık demoda kapalıdır."""
        if settings.demo_mode:
            raise HTTPException(403, "Herkese açık demoda silme kapalıdır.")
        service.delete_document(session, settings.upload_dir, get_doc(session, doc_id), actor)
        return {"silindi": doc_id}

    @app.get("/stats")
    def get_stats(_: str = Depends(api_auth), session: Session = Depends(get_session)):
        return service.stats(session)

    @app.get("/export.xlsx")
    def export_xlsx(_: str = Depends(api_auth), session: Session = Depends(get_session)):
        return Response(
            build_xlsx(session),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="belgeler.xlsx"'},
        )

    def _range(baslangic: str | None, bitis: str | None) -> tuple[date | None, date | None]:
        try:
            start = date.fromisoformat(baslangic) if baslangic else None
            end = date.fromisoformat(bitis) if bitis else None
        except ValueError as exc:
            raise HTTPException(422, "Tarih YYYY-AA-GG biçiminde olmalı.") from exc
        if start and end and start > end:
            raise HTTPException(422, "Başlangıç tarihi bitişten sonra olamaz.")
        return start, end

    def _range_name(start: date | None, end: date | None, ext: str) -> str:
        span = f"_{start or 'ilk'}_{end or 'son'}" if (start or end) else ""
        return f'attachment; filename="muhasebe-aktarimi{span}.{ext}"'

    @app.get("/export/muhasebe.xlsx")
    def export_accounting_xlsx(
        baslangic: str | None = None,
        bitis: str | None = None,
        _: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        """Muhasebe programları için onaylı faturalar, kalem başına bir satır (fatura tarihine göre aralık)."""
        start, end = _range(baslangic, bitis)
        return Response(
            muhasebe.build_xlsx(session, start, end),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": _range_name(start, end, "xlsx")},
        )

    @app.get("/export/muhasebe.csv")
    def export_accounting_csv(
        baslangic: str | None = None,
        bitis: str | None = None,
        _: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        start, end = _range(baslangic, bitis)
        return Response(
            muhasebe.build_csv(session, start, end),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": _range_name(start, end, "csv")},
        )

    @app.get("/export.csv")
    def export_csv(_: str = Depends(api_auth), session: Session = Depends(get_session)):
        return Response(
            build_csv(session),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="belgeler.csv"'},
        )

    # ---- inceleme arayüzü -------------------------------------------------------------
    def _queue(
        session: Session,
        status: str | None,
        q: str | None = None,
        tur: str | None = None,
        bas: str | None = None,
        son: str | None = None,
    ) -> list[Document]:
        stmt = select(Document)
        if status:
            stmt = stmt.where(Document.status == status)
        if q and q.strip():
            term = q.strip()[:100]
            stmt = stmt.where(
                or_(
                    Document.filename.icontains(term, autoescape=True),
                    Document.document_number.icontains(term, autoescape=True),
                    Document.seller_name.icontains(term, autoescape=True),
                )
            )
        if tur:
            stmt = stmt.where(Document.doc_type == tur)
        if bas:  # belge tarihi (ISO metin olarak sıralanır)
            stmt = stmt.where(Document.issue_date >= bas)
        if son:
            stmt = stmt.where(Document.issue_date <= son)
        # önce inceleme bekleyenler, en düşük güvenliler başta (insana en çok onlar gerekir)
        pending_first = case((Document.status == PENDING, 0), else_=1)
        stmt = stmt.order_by(pending_first, Document.overall_confidence.asc(), Document.id.desc())
        return list(session.scalars(stmt.limit(300)))

    def _audit_for(session: Session, doc_id: int) -> list[AuditLog]:
        stmt = select(AuditLog).where(AuditLog.document_id == doc_id).order_by(AuditLog.id.desc())
        return list(session.scalars(stmt.limit(30)))

    def _audit_row(a: AuditLog) -> dict:
        return {
            "ts": a.ts.isoformat(), "actor": a.actor, "action": a.action, "field": a.field,
            "old": a.old_value, "new": a.new_value,
        }  # fmt: skip

    @app.get("/login")
    def login_page(request: Request):
        return TEMPLATES.TemplateResponse(request, "login.html", {"error": None})

    @app.post("/login")
    def login(
        request: Request,
        token: str = Form(""),
        username: str = Form(""),
        password: str = Form(""),
        session: Session = Depends(get_session),
    ):
        secure = _cookie_secure(request)
        if users_mode:
            ip = client_ip(request, settings.trust_proxy, settings.trust_proxy_hops)
            user = accounts.authenticate(session, username, password)
            if user is None:
                accounts.record_login(session, username, ip, False, "şifre")
                return TEMPLATES.TemplateResponse(
                    request, "login.html", {"error": "Kullanıcı adı veya şifre hatalı."}, status_code=401
                )
            if (
                user.totp_enabled
            ):  # şifre doğru, ikinci adım (doğrulama kodu) bekleniyor; oturum henüz açılmaz
                resp = TEMPLATES.TemplateResponse(
                    request, "login_2fa.html", {"error": None, "username": user.username}
                )
                resp.set_cookie(MFA_COOKIE, accounts.pending_token(user), httponly=True, samesite="strict",
                                secure=secure, max_age=accounts.MFA_PENDING_SECONDS)  # fmt: skip
                return resp
            accounts.record_login(session, user.username, ip, True)
            raw = accounts.start_session(session, user, settings.session_hours)
            resp = RedirectResponse("/", status_code=303)
            resp.set_cookie(SESSION_COOKIE, raw, httponly=True, samesite="strict", secure=secure,
                            max_age=settings.session_hours * 3600)  # fmt: skip
            return resp
        if not secrets.compare_digest(token, settings.api_token):
            return TEMPLATES.TemplateResponse(
                request, "login.html", {"error": "Şifre hatalı."}, status_code=401
            )
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie("api_token", token, httponly=True, samesite="strict", secure=secure, max_age=8 * 3600)
        return resp

    @app.post("/login/dogrulama")
    def login_second_step(request: Request, kod: str = Form(""), session: Session = Depends(get_session)):
        """İki adımlı doğrulamanın ikinci adımı: doğrulama kodu ya da bir kurtarma kodu."""
        user = accounts.user_from_pending(session, request.cookies.get(MFA_COOKIE)) if users_mode else None
        if user is None:  # süre doldu ya da çerez yok: baştan giriş
            return RedirectResponse("/login", status_code=303)
        ip = client_ip(request, settings.trust_proxy, settings.trust_proxy_hops)
        used = accounts.check_second_factor(session, user, kod)
        if used is None:
            accounts.record_login(session, user.username, ip, False, "doğrulama kodu")
            return TEMPLATES.TemplateResponse(
                request, "login_2fa.html",
                {"error": "Kod hatalı ya da süresi geçmiş.", "username": user.username}, status_code=401,
            )  # fmt: skip
        accounts.record_login(session, user.username, ip, True, "kurtarma kodu" if used == "kurtarma" else "")
        raw = accounts.start_session(session, user, settings.session_hours)
        target = "/hesabim?notice=" + quote("Bir kurtarma kodu kullandınız; kalan: ") + str(accounts.recovery_left(user)) \
            if used == "kurtarma" else "/"  # fmt: skip
        resp = RedirectResponse(target, status_code=303)
        resp.set_cookie(SESSION_COOKIE, raw, httponly=True, samesite="strict", secure=_cookie_secure(request),
                        max_age=settings.session_hours * 3600)  # fmt: skip
        resp.delete_cookie(MFA_COOKIE)
        return resp

    @app.post("/logout")
    def logout(request: Request, session: Session = Depends(get_session)):
        accounts.end_session(session, request.cookies.get(SESSION_COOKIE))
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie("api_token")
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    @app.get("/belgeler")
    def dashboard(
        request: Request,
        status: str | None = None,
        q: str | None = None,
        tur: str | None = None,
        bas: str | None = None,
        son: str | None = None,
        error: str | None = None,
        notice: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        keep = {k: v for k, v in {"q": q, "tur": tur, "bas": bas, "son": son}.items() if v}
        chips = [
            (label, "/belgeler" + (f"?{urlencode({**keep, **({'status': key} if key else {})})}" if (keep or key) else ""), (status or "") == key)
            for key, label in [("", "Tümü"), *STATUS_LABELS.items()]
        ]  # fmt: skip
        docs = _queue(session, status, q, tur, bas, son)
        ctx = {
            "stats": service.stats(session),
            "docs": docs,
            "status": status,
            "chips": chips,
            "q": q or "", "tur": tur or "", "bas": bas or "", "son": son or "",
            "filtered": bool(keep or status),
            "limit_hit": len(docs) >= 300,
            "doc_types": doc_type_labels(current_lang(request)),
            "labels": STATUS_LABELS,
            "error": error,
            "notice": notice,
            "page": "belgeler",
        }  # fmt: skip
        return TEMPLATES.TemplateResponse(request, "index.html", ctx)

    MAX_FILES_PER_UPLOAD = 20 if settings.demo_mode else 100  # herkese açık demoda düşük (LLM bütçesi)

    def expand_uploads(uploads: list[UploadFile]) -> tuple[list[tuple[str, bytes]], list[str]]:
        """Yüklenen dosyaları (PDF veya ZIP) (ad, bayt) listesine açar; atlananların nedenlerini döndürür."""
        out: list[tuple[str, bytes]] = []
        problems: list[str] = []
        for f in uploads:
            label = f.filename or "dosya"
            try:
                if (f.filename or "").lower().endswith(".zip"):
                    if service.uploads_full(settings):
                        raise HTTPException(507, "Demo depolama sınırı doldu.")
                    blob = f.file.read(folderwatch.ZIP_MAX_TOTAL_BYTES + 1)
                    if len(blob) > folderwatch.ZIP_MAX_TOTAL_BYTES:
                        raise HTTPException(413, "ZIP dosyası çok büyük.")
                    try:
                        files, skipped = folderwatch.pdfs_from_zip(blob)
                    except folderwatch.ZipError as exc:
                        raise HTTPException(415, str(exc)) from exc
                    out.extend(files)
                    problems.extend(skipped)
                else:
                    out.append((label, read_pdf(f)))
            except HTTPException as exc:
                problems.append(f"{label}: {exc.detail}")
        return out, problems

    @app.post("/documents/batch", status_code=201, dependencies=[Depends(require_budget)])
    def upload_batch(
        file: list[UploadFile] = File(...),
        actor: str = Depends(api_write),
        session: Session = Depends(get_session),
    ):
        """Birden çok PDF ve/veya ZIP yükler; her PDF ayrı belge olarak işlenir (en fazla 100, demoda 20)."""
        pdfs, problems = expand_uploads(file)
        if len(pdfs) > MAX_FILES_PER_UPLOAD:
            problems.append(f"Tek seferde en fazla {MAX_FILES_PER_UPLOAD} belge işlenir; fazlası atlandı.")
        docs = [
            service.ingest_file(session, settings.upload_dir, data, name, llm_client, actor)
            for name, data in pdfs[:MAX_FILES_PER_UPLOAD]
        ]
        return {"documents": [summary(d) for d in docs], "skipped": problems}

    @app.post("/ui/upload")
    def ui_upload(
        file: list[UploadFile] = File(...),
        actor: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        if reason := budget_reason():
            return _redirect("/belgeler", error=reason)
        pdfs, problems = expand_uploads(file)
        if len(pdfs) > MAX_FILES_PER_UPLOAD:
            problems.append(f"Tek seferde en fazla {MAX_FILES_PER_UPLOAD} dosya işlenir; fazlası atlandı.")
        files = pdfs[:MAX_FILES_PER_UPLOAD]
        docs: list[Document] = [
            service.ingest_file(session, settings.upload_dir, data, name, llm_client, actor)
            for name, data in files
        ]
        if len(file) == 1 and len(docs) == 1 and not problems:
            return _redirect(f"/ui/documents/{docs[0].id}")
        if not docs:
            return _redirect("/belgeler", error=" ".join(problems) or "Dosya seçilmedi.")
        auto = sum(d.status == AUTO_APPROVED for d in docs)
        failed = sum(d.status == FAILED for d in docs)
        waiting = len(docs) - auto - failed
        msg = f"{len(docs)} belge işlendi: {auto} otomatik onaylı, {waiting} inceleme bekliyor"
        msg += f", {failed} işlenemedi." if failed else "."
        return _redirect("/belgeler", notice=msg, error=" ".join(problems) or None)

    @app.get("/ui/documents/{doc_id}")
    def review_page(
        request: Request,
        doc_id: int,
        notice: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        doc = get_doc(session, doc_id)
        v = ValidatedDocument.model_validate_json(doc.validated_json) if doc.validated_json else None
        groups, item_rows = [], []
        if v:
            by_field: dict[str, list[str]] = {}
            for iss in v.issues:
                by_field.setdefault(iss.field, []).append(iss.message)
            for title, names in GROUPS:
                rows = []
                for n in names:
                    f = getattr(v.extraction, n)
                    msgs = by_field.get(n, [])
                    rows.append({
                        "name": n, "label": FIELD_LABELS[n], "value": format_value(f.value),
                        "conf": f.confidence, "level": _level(f.confidence, f.value, msgs), "messages": msgs,
                    })  # fmt: skip
                # Tamamen boş bir bölüm (ör. yurt içi faturada sevkiyat) düzenlenemiyorsa gösterilmez.
                empty = all(r["value"] == "" and not r["messages"] for r in rows)
                if not empty or (doc.status == PENDING and doc.source != "efatura"):
                    groups.append((title, rows))
            for i, it in enumerate(v.extraction.items):
                cells = []
                for sub in ITEM_LABELS:
                    f = getattr(it, sub)
                    msgs = by_field.get(f"items[{i}].{sub}", [])
                    cells.append({
                        "name": f"items[{i}].{sub}", "value": format_value(f.value), "conf": f.confidence,
                        "level": _level(f.confidence, f.value, msgs), "messages": msgs,
                    })  # fmt: skip
                item_rows.append(cells)
        ctx = {
            "doc": doc, "status_label": STATUS_LABELS.get(doc.status, doc.status),
            "groups": groups, "item_rows": item_rows, "item_labels": list(ITEM_LABELS.values()),
            "doc_types": doc_type_labels(current_lang(request)),
            "efatura_profiles": efatura.PROFILE_LABELS, "efatura_types": efatura.TYPE_LABELS,
            "issues": list(dict.fromkeys(i.message for i in v.issues)) if v else [], "editable": doc.status == PENDING and request.state.role != "viewer",
            "can_delete": request.state.role == "admin" and not settings.demo_mode,
            "audit": _audit_for(session, doc_id), "notice": notice, "page": "belgeler",
            "email_id": doc.source_ref.removeprefix("email:") if (doc.source_ref or "").startswith("email:") else None,
            "einv": service.einvoice_info(doc),
        }  # fmt: skip
        return TEMPLATES.TemplateResponse(request, "review.html", ctx)

    async def _form_changes(request: Request, doc: Document) -> dict[str, str]:
        form = await request.form()
        return {k.removeprefix("f__"): str(v) for k, v in form.items() if k.startswith("f__")} | {
            k.removeprefix("i__"): str(v) for k, v in form.items() if k.startswith("i__")
        }

    @app.post("/ui/documents/{doc_id}/save")
    async def ui_save(
        request: Request,
        doc_id: int,
        actor: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        doc = get_doc(session, doc_id)
        try:
            applied = service.update_fields(session, doc, await _form_changes(request, doc), actor)
        except (service.StateError, EditError) as exc:
            return _redirect(f"/ui/documents/{doc_id}", notice=str(exc))
        return _redirect(f"/ui/documents/{doc_id}", notice=f"{len(applied)} alan güncellendi")

    @app.post("/ui/documents/{doc_id}/approve")
    async def ui_approve(
        request: Request,
        doc_id: int,
        actor: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        doc = get_doc(session, doc_id)
        try:  # önce bekleyen düzeltmeler kaydedilir, sonra onaylanır: tek tıkla ikisi birden
            service.update_fields(session, doc, await _form_changes(request, doc), actor)
            service.approve(session, doc, actor)
        except (service.StateError, EditError) as exc:
            return _redirect(f"/ui/documents/{doc_id}", notice=str(exc))
        return RedirectResponse("/belgeler", status_code=303)

    @app.post("/ui/documents/{doc_id}/reject")
    def ui_reject(doc_id: int, actor: str = Depends(ui_write), session: Session = Depends(get_session)):
        try:
            service.reject(session, get_doc(session, doc_id), actor)
        except service.StateError as exc:
            return _redirect(f"/ui/documents/{doc_id}", notice=str(exc))
        return RedirectResponse("/belgeler", status_code=303)

    @app.post("/ui/documents/{doc_id}/sil")
    def ui_delete(doc_id: int, actor: str = Depends(ui_admin), session: Session = Depends(get_session)):
        if settings.demo_mode:
            return _redirect(f"/ui/documents/{doc_id}", notice="Herkese açık demoda silme kapalıdır.")
        service.delete_document(session, settings.upload_dir, get_doc(session, doc_id), actor)
        return _redirect("/belgeler", error="Belge kalıcı olarak silindi.")

    add_panel_routes(
        app,
        settings=settings,
        templates=TEMPLATES,
        ui_auth=ui_auth,
        get_session=get_session,
        email_client=email_client,
        llm=llm_client,
        sample_agent=sample_agent,
        ui_write=ui_write,
        ui_admin=ui_admin,
    )
    add_quality_routes(
        app,
        templates=TEMPLATES,
        get_session=get_session,
        ui_auth=ui_auth,
        ui_write=ui_write,
        ui_admin=ui_admin,
    )
    add_feature_routes(
        app,
        templates=TEMPLATES,
        get_session=get_session,
        api_auth=api_auth,
        ui_auth=ui_auth,
        ui_write=ui_write,
        ui_admin=ui_admin,
        settings=settings,
        email_client=email_client,
    )
    add_setup_routes(
        app,
        templates=TEMPLATES,
        get_session=get_session,
        session_factory=SessionLocal,
        ui_admin=ui_admin,
        settings=settings,
        users_mode=users_mode,
        session_cookie=SESSION_COOKIE,
        cookie_secure=_cookie_secure,
    )
    add_admin_routes(
        app,
        templates=TEMPLATES,
        get_session=get_session,
        ui_auth=ui_auth,
        ui_admin=ui_admin,
        users_mode=users_mode,
        settings=settings,
    )
    return app
