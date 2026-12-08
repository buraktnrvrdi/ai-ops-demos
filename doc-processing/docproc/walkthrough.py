"""Tek tedarikçi e-postası ve PDF ile yürütülen panel demosu."""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.llm import get_llm

from . import service
from .db import FAILED, Document
from .integrations import EmailAgentClient, ServiceUnavailable
from .settings import Settings

SAMPLE_PDF = (
    Path(__file__).resolve().parents[2] / "sample-data" / "documents" / "doc_06_commercial_invoice.pdf"
)
FILENAME = "ornek-tedarikci-faturasi.pdf"
SAMPLE_EMAIL = {
    "message_id": "<fatura-kontrolu-v2@demo.example>",
    "sender": "Ege Zeytin Ürünleri <fatura@tedarikci.example>",
    "subject": "Örnek tedarikçi e-postası · Fatura kontrolü",
    "body": (
        "Merhaba, INV-EZ-2026-0643 numaralı faturamızı ekte gönderiyorum. "
        "Ödeme vadesinden önce fatura tutarlarını kontrol edip bir fark varsa bize bildirebilir misiniz? "
        "Teşekkürler."
    ),
    "attachments": [FILENAME],
}


def open_invoice_demo(session: Session, settings: Settings, email_client: EmailAgentClient) -> int:
    try:
        pdf = SAMPLE_PDF.read_bytes()
    except OSError as exc:
        raise ServiceUnavailable("Örnek fatura bulunamadı. Önce make samples komutunu çalıştırın.") from exc

    email_id = email_client.process_email(SAMPLE_EMAIL)["email_id"]
    source = f"email:{email_id}"
    doc = session.scalar(
        select(Document)
        .where(Document.source_ref == source, Document.filename == FILENAME, Document.status != FAILED)
        .order_by(Document.id)
        .limit(1)
    )
    if doc is None:
        # Sabit örneğin sonucu, seçili belge modeli ve API kotasından bağımsızdır.
        doc = service.ingest_pdf(session, settings.upload_dir, pdf, FILENAME, get_llm("mock"), "demo", source)
        if doc.status == FAILED:
            raise ServiceUnavailable("Örnek fatura işlenemedi. Tekrar deneyin.")
    email = email_client.email(email_id)
    if not any(attachment["belge_id"] == doc.id for attachment in email["ekler"]):
        email_client.link_attachment(
            email_id,
            {
                "filename": FILENAME,
                "document_id": doc.id,
                "document_status": doc.status,
                "needs_review": doc.needs_review,
            },
        )
    return email_id
