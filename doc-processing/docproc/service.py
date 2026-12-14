"""İş mantığı: alım -> inceleme -> onay; her değişiklik için denetim kaydıyla."""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.llm import LLMClient, LLMError
from shared.masking import MaskingFilter

from . import companies, efatura, learning, orders, outbox, prices
from .db import (
    APPROVED,
    AUTO_APPROVED,
    FAILED,
    PENDING,
    REJECTED,
    AuditLog,
    Document,
    LineItemRow,
)
from .edits import apply_changes
from .pipeline import process_document
from .policy import POLICY
from .schemas import Extraction, ValidatedDocument
from .validation import validate

log = logging.getLogger("docproc")
log.addFilter(MaskingFilter())

AUDIT_VALUE_MAX = 500


class StateError(RuntimeError):
    """İstenen işlem belgenin mevcut durumunda yapılamaz."""


def audit(
    session: Session,
    actor: str,
    action: str,
    doc_id: int | None,
    field: str | None = None,
    old: str | None = None,
    new: str | None = None,
) -> None:
    clip = lambda v: None if v is None else v[:AUDIT_VALUE_MAX]  # noqa: E731
    session.add(
        AuditLog(
            actor=actor, action=action, document_id=doc_id, field=field,
            old_value=clip(old), new_value=clip(new),
        )
    )  # fmt: skip


def safe_filename(name: str | None) -> str:
    base = Path(name or "document.pdf").name
    return re.sub(r"[^\w.\- ]", "_", base)[:120] or "document.pdf"


def _duplicate_checker(session: Session, doc_id: int):
    """Bir belge, yalnızca aynı anahtara sahip *daha önceki* ve reddedilmemiş bir belgenin mükerreridir."""

    def check(number: str, seller: str) -> bool:
        stmt = select(Document.id).where(
            Document.document_number == number,
            Document.seller_name == seller,
            Document.status != REJECTED,
            Document.id < doc_id,
        )
        return session.scalar(stmt.limit(1)) is not None

    return check


def _store_validation(
    session: Session,
    doc: Document,
    raw: Extraction,
    source_text: str | None = None,
    hidden_chars: int = 0,
    injection_hits: int = 0,
) -> ValidatedDocument:
    # source_text yalnızca ilk işlemede vardır; insan düzenlemesinden sonraki yeniden doğrulamada
    # kaynak-metin kontrolü atlanır (alanı zaten bir insan düzeltti), taranmış belge uyarısı kalır.
    ex0 = raw
    m = companies.match(session, ex0.seller_name.value, ex0.seller_tax_id.value)
    einv = einvoice_info(doc) if doc.source == "efatura" else None
    extra = companies.issues_for(m, ex0, POLICY.require_known_supplier)
    extra += prices.issues_for(session, doc, ex0, m, POLICY.price_alert_pct)
    order_check = (
        orders.check(session, doc, ex0, m, (einv or {}).get("order_ref"))
        if prices.is_priced(ex0.document_type.value)
        else orders.OrderCheck(line_ids=[None] * len(ex0.items))
    )
    extra += order_check.issues
    validated = validate(
        raw,
        is_duplicate=_duplicate_checker(session, doc.id),
        source=doc.source or "text",
        source_text=source_text,
        hidden_chars=hidden_chars,
        injection_hits=injection_hits,
        extra_issues=extra,
        required=efatura.required_fields(einv.get("profile")) if einv else None,
        line_vat_rates=einv.get("vat_rates") if einv else None,
    )
    doc.company_id = m.company.id if m else None
    doc.order_no = order_check.order.order_no if order_check.order else None
    ex = validated.extraction
    doc.raw_json = raw.model_dump_json()
    doc.validated_json = validated.model_dump_json()
    doc.needs_review = validated.needs_review
    doc.overall_confidence = validated.overall_confidence
    doc.doc_type = ex.document_type.value
    doc.document_number = ex.document_number.value
    doc.seller_name = ex.seller_name.value
    doc.currency = ex.currency.value
    doc.issue_date = ex.issue_date.value
    doc.total_amount = ex.total_amount.value
    doc.items = [
        LineItemRow(
            position=i + 1,
            description=it.description.value,
            hs_code=it.hs_code.value,
            quantity=it.quantity.value,
            unit=it.unit.value,
            unit_price=it.unit_price.value,
            total=it.total.value,
            order_line_id=order_check.line_ids[i] if i < len(order_check.line_ids) else None,
        )
        for i, it in enumerate(ex.items)
    ]
    return validated


def ingest_pdf(
    session: Session,
    upload_dir: Path,
    data: bytes,
    filename: str,
    llm: LLMClient,
    actor: str = "api",
    source_ref: str | None = None,
) -> Document:
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.pdf"
    path = upload_dir / stored
    path.write_bytes(data)
    doc = Document(
        filename=safe_filename(filename), stored_name=stored, status=PENDING, source_ref=source_ref
    )
    session.add(doc)
    session.flush()
    try:
        result = process_document(path, llm, is_duplicate=_duplicate_checker(session, doc.id))
    except Exception as exc:  # noqa: BLE001 - one bad file must not break a batch
        doc.status = FAILED
        # LLMError mesajlarını biz yazıyoruz (belge metni içermez); diğer hatalarda yalnızca tür
        doc.error = str(exc)[:200] if isinstance(exc, LLMError) else type(exc).__name__
        audit(session, actor, "ingested", doc.id, new=FAILED)
        outbox.on_document_stored(session, doc)
        session.commit()
        log.warning("belge %s işlenemedi: %s", doc.id, type(exc).__name__)
        return doc
    doc.source, doc.provider = result.source, result.provider
    doc.processing_seconds = result.seconds
    doc.learn_key = learning.learn_key(result.raw)
    if POLICY.learning_enabled:  # insanın daha önce tekrar tekrar düzelttiği hatalar kendiliğinden düzelir
        for field, old, new in learning.apply(session, doc.learn_key, result.raw, POLICY.learn_min_count):
            audit(session, "ogrenilen-kural", "learned_correction", doc.id, field, old, new)
    validated = _store_validation(
        session, doc, result.raw, result.text, result.hidden_chars, result.injection_hits
    )
    doc.status = PENDING if validated.needs_review else AUTO_APPROVED
    audit(session, actor, "ingested", doc.id, new=doc.status)
    outbox.on_document_stored(session, doc)  # otomatik onay: muhasebe aktarımı; inceleme: bildirim
    session.commit()
    log.info("belge %s alındı: durum=%s", doc.id, doc.status)
    return doc


def einvoice_info(doc: Document) -> dict | None:
    """e-Fatura belgesinin ETTN, profil, tür ve kalem KDV oranları; e-Fatura değilse ``None``."""
    if not doc.einvoice_json:
        return None
    try:
        return json.loads(doc.einvoice_json)
    except ValueError:
        return None


def ingest_efatura(
    session: Session,
    upload_dir: Path,
    data: bytes,
    filename: str,
    actor: str = "api",
    source_ref: str | None = None,
) -> Document:
    """e-Fatura (UBL-TR XML) belgesini yapay zekâ kullanmadan işler.

    Alanlar dosyadan kesin olarak okunur; tutar/KDV/mükerrer/firma kontrolleri PDF'lerle aynıdır. Sorun
    yoksa belge otomatik onaylanır, varsa (ör. aynı fatura daha önce geldi) incelemeye düşer."""
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.xml"
    (upload_dir / stored).write_bytes(data)
    doc = Document(
        filename=safe_filename(filename or "e-fatura.xml"),
        stored_name=stored,
        status=PENDING,
        source="efatura",
        provider="efatura",
        source_ref=source_ref,
    )
    session.add(doc)
    session.flush()
    try:
        parsed = efatura.parse(data)
    except efatura.EFaturaError as exc:
        doc.status, doc.error = FAILED, str(exc)[:200]
        audit(session, actor, "ingested", doc.id, new=FAILED)
        outbox.on_document_stored(session, doc)
        session.commit()
        return doc
    doc.processing_seconds = 0.0
    doc.einvoice_json = json.dumps(
        {
            "ettn": parsed.ettn,
            "profile": parsed.profile,
            "invoice_type": parsed.invoice_type,
            "vat_rates": parsed.vat_rates,
            "payable": parsed.payable,
            "order_ref": parsed.order_ref,
        }
    )
    doc.learn_key = learning.learn_key(parsed.extraction)
    validated = _store_validation(session, doc, parsed.extraction)
    doc.status = PENDING if validated.needs_review else AUTO_APPROVED
    audit(session, actor, "ingested", doc.id, new=doc.status)
    outbox.on_document_stored(session, doc)
    session.commit()
    log.info("e-fatura %s alındı: durum=%s", doc.id, doc.status)
    return doc


def file_kind(data: bytes) -> str | None:
    """Kabul edilen belge türü: ``pdf`` | ``efatura``; ikisi de değilse ``None``."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if efatura.is_efatura(data):
        return "efatura"
    return None


def ingest_file(
    session: Session,
    upload_dir: Path,
    data: bytes,
    filename: str,
    llm: LLMClient,
    actor: str = "api",
    source_ref: str | None = None,
) -> Document:
    """PDF'i yapay zekâyla, e-Fatura XML'ini doğrudan okur (içeriğe göre seçer)."""
    if file_kind(data) == "efatura":
        return ingest_efatura(session, upload_dir, data, filename, actor, source_ref)
    return ingest_pdf(session, upload_dir, data, filename, llm, actor, source_ref)


def update_fields(
    session: Session, doc: Document, changes: dict[str, str | float | None], actor: str
) -> list[tuple[str, str, str]]:
    if doc.status != PENDING:
        raise StateError("Yalnızca inceleme bekleyen belgeler düzenlenebilir.")
    raw = Extraction.model_validate_json(doc.raw_json)
    applied = apply_changes(raw, changes)  # hiçbir şey değişmeden önce EditError fırlatır
    for field, old, new in applied:
        audit(session, actor, "field_edited", doc.id, field, old, new)
        if POLICY.learning_enabled:
            learning.record(session, doc.learn_key, field, old, new)
    if applied:
        _store_validation(session, doc, raw)
    session.commit()
    return applied


def approve(session: Session, doc: Document, actor: str) -> Document:
    if doc.status != PENDING:
        raise StateError("Yalnızca inceleme bekleyen belgeler onaylanabilir.")
    remaining = len(ValidatedDocument.model_validate_json(doc.validated_json).issues)
    doc.status = APPROVED
    audit(session, actor, "approved", doc.id, new=f"open_issues={remaining}")
    companies.remember(session, doc)  # satıcı kayıtlı firmalara eklenir / yeni yazımı öğrenilir
    outbox.enqueue_export(session, doc)  # muhasebe/ERP aktarımı (ayarlıysa)
    session.commit()
    return doc


def reject(session: Session, doc: Document, actor: str, reason: str | None = None) -> Document:
    if doc.status != PENDING:
        raise StateError("Yalnızca inceleme bekleyen belgeler reddedilebilir.")
    doc.status = REJECTED
    audit(session, actor, "rejected", doc.id, new=reason)
    session.commit()
    return doc


def delete_document(
    session: Session, upload_dir: Path, doc: Document, actor: str, reason: str = "silindi"
) -> None:
    """Belgeyi, PDF dosyasını ve denetim kaydındaki alan değerlerini kalıcı siler (geri alınamaz).

    Denetim satırları (kim, ne zaman, hangi işlem) kalır; ama eski/yeni **değerler** silinir, çünkü
    kişisel veya ticari veri içerebilirler. Sonuna "silindi" kaydı eklenir.
    """
    doc_id, status = doc.id, doc.status
    path = (upload_dir / doc.stored_name).resolve()
    if path.parent == upload_dir.resolve():  # yalnızca yükleme klasörünün içindeki dosya silinir
        path.unlink(missing_ok=True)
    for row in session.scalars(select(AuditLog).where(AuditLog.document_id == doc_id)):
        row.old_value = row.new_value = None
    session.delete(doc)
    audit(session, actor, reason, doc_id, new=f"durum={status}")
    session.commit()


def purge_older_than(
    session: Session, upload_dir: Path, days: int, *, dry_run: bool = True, actor: str = "saklama-politikası"
) -> int:
    """``days`` günden eski belgeleri siler (dry_run iken yalnızca sayar)."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    old = [d for d in session.scalars(select(Document)) if _aware(d.created_at) < cutoff]
    if not dry_run:
        for d in old:
            delete_document(session, upload_dir, d, actor, reason="saklama_suresi_doldu")
    return len(old)


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def uploads_full(settings) -> bool:
    """Demo modunda sunucu diskini doldurmaya karşı yüklenen PDF'lerin toplam boyut sınırı."""
    if not settings.demo_mode or not settings.upload_dir.exists():
        return False
    total = sum(f.stat().st_size for f in settings.upload_dir.glob("*.*") if f.suffix in (".pdf", ".xml"))
    return total >= settings.demo_max_upload_total_mb * 1024 * 1024


def stats(session: Session) -> dict:
    count = lambda *where: session.scalar(  # noqa: E731
        select(func.count()).select_from(Document).where(*where)
    )
    total = count()
    failed = count(Document.status == FAILED)
    processed = total - failed
    auto = count(Document.status == AUTO_APPROVED)
    avg = session.scalar(select(func.avg(Document.processing_seconds)).where(Document.status != FAILED))
    return {
        "total": total,
        "processed": processed,
        "auto_approved": auto,
        "auto_approval_rate": round(auto / processed, 4) if processed else 0.0,
        "pending_review": count(Document.status == PENDING),
        "approved_by_human": count(Document.status == APPROVED),
        "rejected": count(Document.status == REJECTED),
        "failed": failed,
        "avg_processing_seconds": round(avg, 3) if avg is not None else 0.0,
    }
