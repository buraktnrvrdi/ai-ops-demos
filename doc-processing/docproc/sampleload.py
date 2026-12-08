"""Örnek verinin doğrudan yüklenmesi (Mailpit ve n8n olmadan).

Herkese açık demoda tek konteyner çalışır: Mailpit (test e-posta sunucusu) ve n8n yoktur. Bu modül,
``make seed-mail`` + n8n'in yaptığı işi doğrudan yapar: örnek e-postaları e-posta servisine verir,
ekli PDF'leri evrak işlemeye alır ve sonucu e-posta kaydına bağlar. İşlem **tekrarlanabilirdir**:
aynı ``message_id`` ikinci kez işlenmez.
"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from emailagent.seed_mail import SAMPLES, TZ, spread_times
from shared.llm import LLMClient

from . import service
from .db import FAILED, Document
from .integrations import EmailAgentClient, ServiceUnavailable
from .settings import Settings


def load_sample_documents(session: Session, settings: Settings, llm: LLMClient) -> int:
    """30 örnek PDF'i işler; veritabanında zaten belge varsa hiçbir şey yapmaz."""
    if session.scalar(select(func.count()).select_from(Document)):
        return 0
    pdfs = sorted((SAMPLES / "documents").glob("*.pdf"))
    for pdf in pdfs:
        service.ingest_pdf(session, settings.upload_dir, pdf.read_bytes(), pdf.name, llm, "demo")
    return len(pdfs)


def load_sample_emails(
    session: Session, settings: Settings, email_client: EmailAgentClient, llm: LLMClient
) -> int:
    """60 örnek e-postayı işler ve PDF eklerini evrak işlemeye bağlar; yeni işlenen e-posta sayısını döner."""
    path = SAMPLES / "emails" / "emails.json"
    if not path.exists():
        raise ServiceUnavailable("Örnek e-posta verisi bulunamadı (sample-data/emails).")
    emails = json.loads(path.read_text(encoding="utf-8"))
    times = spread_times(len(emails), datetime.now(TZ))
    added = 0
    for e, when in zip(emails, times, strict=True):
        result = email_client.process_email(
            {
                "message_id": e["message_id"],
                "subject": e["subject"],
                "body": e["body"],
                "sender": e["from"],
                "received_at": when.isoformat(),
                "attachments": [a["filename"] for a in e["attachments"]],
            }
        )
        if result["duplicate"]:
            continue
        added += 1
        for att in e["attachments"]:
            pdf = (SAMPLES / att["source_document"]).read_bytes()
            doc = service.ingest_pdf(
                session, settings.upload_dir, pdf, att["filename"], llm, "demo", f"email:{result['email_id']}"
            )
            if doc.status == FAILED:
                continue
            email_client.link_attachment(
                result["email_id"],
                {
                    "filename": att["filename"],
                    "document_id": doc.id,
                    "document_status": doc.status,
                    "needs_review": doc.needs_review,
                },
            )
    return added
