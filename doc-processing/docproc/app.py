"""FastAPI uygulaması: REST API + sunucu tarafında üretilen inceleme ekranı.

``uvicorn docproc.app:create_app --factory`` ile çalıştırın (bkz. ``make run``).
"""

from __future__ import annotations

import secrets
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from shared.http_limits import budget_reason, install_http_limits, require_budget
from shared.llm import LLMClient, get_llm

from . import service
from .db import PENDING, AuditLog, Document, make_session_factory
from .edits import FIELD_LABELS, ITEM_LABELS, EditError, format_value
from .exports import build_csv, build_xlsx
from .extract import render_pages
from .integrations import EmailAgentClient
from .panel import add_panel_routes
from .schemas import ValidatedDocument
from .settings import MAX_UPLOAD_BYTES, Settings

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
    _, SessionLocal = make_session_factory(settings.database_url)
    app = FastAPI(title="Marmara Gıda — Operasyon Paneli", version="0.6.0")
    llm_client = llm or get_llm()
    app.state.demo_mode = settings.demo_mode
    # Giriş ekranı ipucu: demo şifresi herkese açıktır; varsayılan şifre de yerel kurulum içindir.
    app.state.login_hint = settings.demo_password_hint or (
        "change-me" if settings.api_token == "change-me" else ""
    )

    # ---- altyapı ----------------------------------------------------------------------
    def get_session():
        with SessionLocal() as session:
            yield session

    def _supplied_token(request: Request) -> str | None:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            return header[7:].strip()
        return request.cookies.get("api_token")

    def _authorized(request: Request) -> bool:
        token = _supplied_token(request)
        return bool(token) and secrets.compare_digest(token, settings.api_token)

    def api_auth(request: Request) -> str:
        if not _authorized(request):
            raise HTTPException(401, "Geçersiz veya eksik token", headers={"WWW-Authenticate": "Bearer"})
        return request.headers.get("x-actor", "api")[:60]

    def ui_auth(request: Request) -> str:
        if not _authorized(request):
            raise HTTPException(303, headers={"Location": "/login"})
        return "reviewer"

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "no-referrer"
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

    def uploads_full() -> bool:
        """Demo modunda sunucu diskini doldurmaya karşı yüklenen PDF'lerin toplam boyut sınırı."""
        if not settings.demo_mode or not settings.upload_dir.exists():
            return False
        total = sum(f.stat().st_size for f in settings.upload_dir.glob("*.pdf"))
        return total >= settings.demo_max_upload_total_mb * 1024 * 1024

    def read_pdf(file: UploadFile) -> bytes:
        if uploads_full():
            raise HTTPException(
                507,
                f"Demo depolama sınırı ({settings.demo_max_upload_total_mb} MB) doldu. "
                "Sunucu yeniden başlayınca temizlenir.",
            )
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"Dosya {MAX_UPLOAD_BYTES // 1024 // 1024} MB sınırını aşıyor")
        if not data.startswith(b"%PDF-"):
            raise HTTPException(415, "Yalnızca PDF dosyaları kabul edilir")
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
        actor: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        doc = service.ingest_pdf(
            session, settings.upload_dir, read_pdf(file), file.filename or "", llm_client, actor
        )
        return detail(doc)

    @app.post("/webhooks/document", status_code=201, dependencies=[Depends(require_budget)])
    def webhook_document(
        file: UploadFile = File(...),
        source_ref: str | None = Form(None),
        actor: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        """n8n için giriş noktası: bir PDF eki ve geldiği e-postanın kimliği."""
        ref = source_ref[:200] if source_ref else None
        doc = service.ingest_pdf(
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
        actor: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        doc = get_doc(session, doc_id)
        applied = run(service.update_fields, session, doc, body.changes, actor)
        return {"applied": [{"field": f, "old": o, "new": n} for f, o, n in applied], **detail(doc)}

    @app.post("/documents/{doc_id}/approve")
    def approve_document(
        doc_id: int, actor: str = Depends(api_auth), session: Session = Depends(get_session)
    ):
        return detail(run(service.approve, session, get_doc(session, doc_id), actor))

    @app.post("/documents/{doc_id}/reject")
    def reject_document(
        doc_id: int,
        reason: str | None = None,
        actor: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        return detail(run(service.reject, session, get_doc(session, doc_id), actor, reason))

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

    @app.get("/export.csv")
    def export_csv(_: str = Depends(api_auth), session: Session = Depends(get_session)):
        return Response(
            build_csv(session),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="belgeler.csv"'},
        )

    # ---- inceleme arayüzü -------------------------------------------------------------
    def _queue(session: Session, status: str | None) -> list[Document]:
        stmt = select(Document)
        if status:
            stmt = stmt.where(Document.status == status)
        # önce inceleme bekleyenler, en düşük güvenliler başta (insana en çok onlar gerekir)
        pending_first = case((Document.status == PENDING, 0), else_=1)
        return list(
            session.scalars(
                stmt.order_by(pending_first, Document.overall_confidence.asc(), Document.id.desc())
            )
        )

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
    def login(request: Request, token: str = Form(...)):
        if not secrets.compare_digest(token, settings.api_token):
            return TEMPLATES.TemplateResponse(
                request, "login.html", {"error": "Şifre hatalı."}, status_code=401
            )
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie("api_token", token, httponly=True, samesite="strict", max_age=8 * 3600)
        return resp

    @app.post("/logout")
    def logout():
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie("api_token")
        return resp

    @app.get("/belgeler")
    def dashboard(
        request: Request,
        status: str | None = None,
        error: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        ctx = {
            "stats": service.stats(session),
            "docs": _queue(session, status),
            "status": status,
            "labels": STATUS_LABELS,
            "error": error,
            "page": "belgeler",
        }
        return TEMPLATES.TemplateResponse(request, "index.html", ctx)

    @app.post("/ui/upload")
    def ui_upload(
        file: UploadFile = File(...),
        actor: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        if reason := budget_reason():
            return _redirect("/belgeler", error=reason)
        try:
            data = read_pdf(file)
        except HTTPException as exc:
            return _redirect("/belgeler", error=exc.detail)
        doc = service.ingest_pdf(session, settings.upload_dir, data, file.filename or "", llm_client, actor)
        return _redirect(f"/ui/documents/{doc.id}")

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
            "issues": list(dict.fromkeys(i.message for i in v.issues)) if v else [], "editable": doc.status == PENDING,
            "audit": _audit_for(session, doc_id), "notice": notice, "page": "belgeler",
            "email_id": doc.source_ref.removeprefix("email:") if (doc.source_ref or "").startswith("email:") else None,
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
        actor: str = Depends(ui_auth),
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
        actor: str = Depends(ui_auth),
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
    def ui_reject(doc_id: int, actor: str = Depends(ui_auth), session: Session = Depends(get_session)):
        try:
            service.reject(session, get_doc(session, doc_id), actor)
        except service.StateError as exc:
            return _redirect(f"/ui/documents/{doc_id}", notice=str(exc))
        return RedirectResponse("/belgeler", status_code=303)

    add_panel_routes(
        app,
        settings=settings,
        templates=TEMPLATES,
        ui_auth=ui_auth,
        get_session=get_session,
        email_client=email_client or EmailAgentClient(settings.email_agent_url, settings.api_token),
        llm=llm_client,
        sample_agent=sample_agent,
    )
    return app
