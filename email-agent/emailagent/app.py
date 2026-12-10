"""E-posta ajanı yardımcı servisi (FastAPI).

``uvicorn emailagent.app:create_app --factory --port 8001`` ile çalıştırın (bkz. ``make run-email``).
Servis hiçbir e-posta göndermez; yalnızca analiz eder, kaydeder ve yanıt taslağı üretir.
"""

from __future__ import annotations

import secrets
from dataclasses import replace
from datetime import date, datetime
from email.utils import parseaddr

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from shared.http_limits import install_http_limits, require_budget
from shared.limits import get_budget
from shared.llm import LLMClient, LLMError, get_llm

from . import service
from .analyze import analyze_email
from .db import EmailLog, make_session_factory
from .schemas import (
    AnalyzeRequest,
    AnalyzeResponse,
    AttachmentResult,
    DraftStatus,
    DraftUpdate,
    ErrorReport,
    KnowledgeIn,
    ProcessRequest,
    ProcessResponse,
    StyleSampleIn,
    StyleSettingsIn,
)
from .settings import EmailSettings


def create_app(
    api_token: str | None = None,
    llm: LLMClient | None = None,
    *,
    settings: EmailSettings | None = None,
) -> FastAPI:
    settings = settings or EmailSettings.from_env()
    if api_token is not None:
        settings = replace(settings, api_token=api_token)
    token = settings.api_token
    if not token:
        raise RuntimeError("API_TOKEN tanımlı olmalı (bkz. .env.example).")
    llm_client = llm or get_llm()
    _, SessionLocal = make_session_factory(settings.database_url)
    app = FastAPI(title="E-posta Analiz Servisi", version="0.5.0")
    # n8n doğru token ile çağırdığı için hatalı-token korumasından etkilenmez; hız sınırı varsayılan kapalı.
    install_http_limits(
        app,
        expensive=lambda method, path: path in {"/analyze", "/emails/process"},
        per_minute=settings.rate_limit_per_minute,
        login_failures_per_minute=settings.login_failures_per_minute,
        trust_proxy=settings.trust_proxy,
        trust_proxy_hops=settings.trust_proxy_hops,
    )

    def get_session():
        with SessionLocal() as session:
            yield session

    def auth(request: Request) -> None:
        header = request.headers.get("authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not supplied or not secrets.compare_digest(supplied, token):
            raise HTTPException(401, "Geçersiz veya eksik token", headers={"WWW-Authenticate": "Bearer"})

    def parse_day(tarih: str | None) -> date:
        if not tarih:
            return datetime.now(service.TZ).date()
        try:
            return date.fromisoformat(tarih)
        except ValueError as exc:
            raise HTTPException(422, "tarih YYYY-AA-GG biçiminde olmalı") from exc

    @app.get("/health")
    def health():
        budget = get_budget()
        return {
            "status": "ok", "llm_provider": llm_client.name, "sends_email": False,
            "budget": budget.status() if budget else None,
        }  # fmt: skip

    @app.post(
        "/analyze", response_model=AnalyzeResponse, dependencies=[Depends(auth), Depends(require_budget)]
    )
    def analyze(req: AnalyzeRequest) -> AnalyzeResponse:
        """Yalnızca analiz: hiçbir şey kaydedilmez."""
        try:
            return analyze_email(req, llm_client)
        except LLMError as exc:
            raise HTTPException(502, f"LLM hatası: {exc}") from exc

    @app.post(
        "/emails/process",
        response_model=ProcessResponse,
        dependencies=[Depends(auth), Depends(require_budget)],
    )
    def process(req: ProcessRequest, session: Session = Depends(get_session)) -> ProcessResponse:
        """n8n triyaj akışı: analiz + SQL kaydı + .eml taslak dosyası. Aynı message_id tekrar işlenmez."""
        try:
            return service.process_email(session, req, llm_client, settings.draft_dir)
        except LLMError as exc:
            raise HTTPException(502, f"LLM hatası: {exc}") from exc

    @app.post("/style/samples", dependencies=[Depends(auth)])
    def add_style_sample(item: StyleSampleIn, session: Session = Depends(get_session)):
        """Gönderilmiş yanıtın biçimini (hitap, kapanış, imza) öğrenir; gövde saklanmaz, model çağrılmaz."""
        return service.add_style_sample(session, item)

    @app.get("/style/profile", dependencies=[Depends(auth)])
    def style_profile(owner: str, to: str | None = None, session: Session = Depends(get_session)):
        """Öğrenilmiş üslup profili; ``to`` verilirse o alıcıya özel hitap da döner."""
        _, address = parseaddr(to or "")
        return service.style_profile(session, owner.strip().lower(), address or to).as_dict()

    @app.get("/knowledge", dependencies=[Depends(auth)])
    def knowledge_list(session: Session = Depends(get_session)):
        """Şirketin bilgi tabanı maddeleri (panelden yönetilir)."""
        return service.list_knowledge(session)

    @app.post("/knowledge", dependencies=[Depends(auth)])
    def knowledge_add(item: KnowledgeIn, session: Session = Depends(get_session)):
        try:
            return service.save_knowledge(session, item)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.put("/knowledge/{item_id}", dependencies=[Depends(auth)])
    def knowledge_update(item_id: int, item: KnowledgeIn, session: Session = Depends(get_session)):
        try:
            return service.save_knowledge(session, item, item_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete("/knowledge/{item_id}", dependencies=[Depends(auth)])
    def knowledge_delete(item_id: int, session: Session = Depends(get_session)):
        if not service.delete_knowledge(session, item_id):
            raise HTTPException(404, f"Madde bulunamadı: {item_id}")
        return {"deleted": item_id}

    @app.get("/style/overview", dependencies=[Depends(auth)])
    def style_overview(session: Session = Depends(get_session)):
        """Panel için: hesap başına öğrenilen üslup, ayarlar ve en sık yazılan alıcılar."""
        return service.style_overview(session)

    @app.put("/style/settings", dependencies=[Depends(auth)])
    def style_settings(item: StyleSettingsIn, session: Session = Depends(get_session)):
        """Öğrenmeyi aç/kapat ve elle hitap/kapanış/imza belirle (öğrenileni ezer)."""
        row = service.save_style_settings(session, item)
        return {"owner": row.owner, "enabled": row.enabled}

    @app.delete("/style/samples", dependencies=[Depends(auth)])
    def delete_style_samples(owner: str, session: Session = Depends(get_session)):
        """Bir kullanıcının öğrenilmiş üslup verisini siler."""
        return {"deleted": service.delete_style_samples(session, owner)}

    @app.post("/emails/{email_id}/reanalyze", dependencies=[Depends(auth), Depends(require_budget)])
    def reanalyze(email_id: int, req: ProcessRequest, session: Session = Depends(get_session)):
        """Kayıtlı e-postayı yeniden analiz eder (metni çağıran, posta kutusundan okuyup verir)."""
        email = get_email(session, email_id)
        if req.message_id != email.message_id:
            raise HTTPException(409, "Gönderilen e-posta bu kayıtla eşleşmiyor")
        try:
            return service.reanalyze_email(session, email, req, llm_client, settings.draft_dir)
        except LLMError as exc:
            raise HTTPException(502, f"LLM hatası: {exc}") from exc

    @app.post("/emails/{email_id}/attachments", status_code=201, dependencies=[Depends(auth)])
    def add_attachment(email_id: int, item: AttachmentResult, session: Session = Depends(get_session)):
        """n8n ek akışı: PDF ekinin Proje 1'deki işlenme sonucunu e-posta kaydına bağlar."""
        email = session.get(EmailLog, email_id)
        if email is None:
            raise HTTPException(404, "E-posta kaydı bulunamadı")
        link = service.link_attachment(session, email, item)
        return {"id": link.id, "email_id": email_id, "document_id": link.document_id}

    @app.post("/errors", status_code=201, dependencies=[Depends(auth)])
    def add_error(report: ErrorReport, session: Session = Depends(get_session)):
        """n8n hata akışı buraya yazar; günlük özette hata sayısı görünür."""
        return {"id": service.record_error(session, report).id}

    def get_email(session: Session, email_id: int) -> EmailLog:
        email = session.get(EmailLog, email_id)
        if email is None:
            raise HTTPException(404, "E-posta kaydı bulunamadı")
        return email

    @app.get("/emails", dependencies=[Depends(auth)])
    def list_emails(
        tarih: str | None = None,
        kategori: str | None = None,
        oncelik: str | None = None,
        insan: bool | None = None,
        limit: int = 200,
        session: Session = Depends(get_session),
    ):
        """tarih verilirse o günün e-postaları; verilmezse en yeniler (filtrelenebilir)."""
        if tarih:
            emails = service.emails_on(session, parse_day(tarih))
        else:
            emails = service.recent_emails(session, min(max(limit, 1), 500), kategori, oncelik, insan)
        return [service.email_row(e) for e in emails]

    @app.get("/emails/{email_id}", dependencies=[Depends(auth)])
    def email_detail(email_id: int, session: Session = Depends(get_session)):
        return service.email_detail(get_email(session, email_id))

    @app.patch("/emails/{email_id}/draft", dependencies=[Depends(auth)])
    def edit_draft(email_id: int, body: DraftUpdate, session: Session = Depends(get_session)):
        """İnsan taslağı düzenler; sistem yine göndermez."""
        try:
            service.update_draft(session, get_email(session, email_id), body.body, settings.draft_dir)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return service.email_detail(get_email(session, email_id))

    @app.post("/emails/{email_id}/draft/status", dependencies=[Depends(auth)])
    def draft_status(email_id: int, body: DraftStatus, session: Session = Depends(get_session)):
        try:
            service.set_draft_status(session, get_email(session, email_id), body.status)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return service.email_detail(get_email(session, email_id))

    @app.delete("/emails/{email_id}", dependencies=[Depends(auth)])
    def delete_email(email_id: int, session: Session = Depends(get_session)):
        """Kalıcı silme (KVKK/saklama): kayıt, taslak, ek bağlantıları ve .eml dosyası."""
        service.delete_email(session, get_email(session, email_id))
        return {"silindi": email_id}

    @app.get("/stats", dependencies=[Depends(auth)])
    def get_stats(session: Session = Depends(get_session)):
        return service.stats(session)

    @app.get("/digest", dependencies=[Depends(auth)])
    def digest(tarih: str | None = None, sirket: str = "", session: Session = Depends(get_session)):
        """Günlük özet: JSON + aynı içeriğin HTML hâli (n8n bunu dosyaya ve Mailpit'e yazar)."""
        d = service.build_digest(session, parse_day(tarih))
        return d | {"html": service.render_digest_html(d, sirket[:120])}

    @app.get("/digest.html", response_class=HTMLResponse, dependencies=[Depends(auth)])
    def digest_html(tarih: str | None = None, sirket: str = "", session: Session = Depends(get_session)):
        return service.render_digest_html(service.build_digest(session, parse_day(tarih)), sirket[:120])

    return app
