# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Dışarıya giden her şey: muhasebe/ERP aktarımı (webhook) ve bildirimler (Telegram, Slack, webhook).

Mesajlar önce ``outbox`` tablosuna yazılır, arka plan işçisi gönderir; ağ koparsa üstel bekleme ile yeniden
dener (en fazla ``MAX_ATTEMPTS``). Böylece muhasebe sistemi bir saat kapalı kalsa bile onaylanan belge
kaybolmaz. Aynı olay iki kez gitmesin diye ``dedupe_key`` kullanılır.

**Hiçbir kanal ayarlanmadıysa hiçbir şey kuyruğa alınmaz** (varsayılan davranış değişmez).

Dışa aktarma gövdesi (``document.approved``) örneği ve imza doğrulaması: ``docs/OZELLIKLER.md``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import Document, OutboxJob
from .doctypes import REGISTRY
from .schemas import ValidatedDocument

log = logging.getLogger("docproc.outbox")

MAX_ATTEMPTS = 6
BACKOFF_MINUTES = (1, 5, 30, 120, 360)  # 1., 2., 3. … denemeden sonra bekleme
TIMEOUT = 10
EXPORT_EVENT = "document.approved"
_OPENER = urllib.request.build_opener()  # dış servisler: sistem proxy ayarları geçerli

# Hangi olay hangi gruba girer (NOTIFY_EVENTS listesiyle süzülür)
EVENT_GROUPS = {"inceleme": "inceleme", "hata": "hata", "vade": "vade", "acil": "acil", "test": "test"}


@dataclass
class OutboxConfig:
    export_url: str = ""
    export_secret: str = ""
    telegram_token: str = ""
    telegram_chat: str = ""
    slack_url: str = ""
    notify_url: str = ""
    events: set[str] = field(default_factory=lambda: {"inceleme", "hata", "vade", "acil"})
    base_url: str = ""
    due_days: int = 7
    daily_at: str = "08:30"

    def notify_channels(self) -> list[str]:
        out = []
        if self.telegram_token and self.telegram_chat:
            out.append("telegram")
        if self.slack_url:
            out.append("slack")
        if self.notify_url:
            out.append("notify_webhook")
        return out

    @property
    def active(self) -> bool:
        return bool(self.export_url or self.notify_channels())


CONFIG = OutboxConfig()


def configure(settings) -> OutboxConfig:
    CONFIG.export_url = settings.export_webhook_url
    CONFIG.export_secret = settings.export_webhook_secret
    CONFIG.telegram_token = settings.telegram_bot_token
    CONFIG.telegram_chat = settings.telegram_chat_id
    CONFIG.slack_url = settings.slack_webhook_url
    CONFIG.notify_url = settings.notify_webhook_url
    CONFIG.events = {e.strip().lower() for e in settings.notify_events.split(",") if e.strip()}
    CONFIG.base_url = settings.public_base_url
    CONFIG.due_days = settings.notify_due_days
    CONFIG.daily_at = settings.notify_daily_at
    return CONFIG


class DeliveryError(RuntimeError):
    pass


# -- kuyruğa alma ------------------------------------------------------------------------------------
def _enqueue(
    session: Session,
    kind: str,
    channel: str,
    event: str,
    payload: dict,
    doc_id: int | None,
    dedupe: str | None,
) -> OutboxJob | None:
    if dedupe and session.scalar(select(OutboxJob.id).where(OutboxJob.dedupe_key == dedupe)):
        return None
    job = OutboxJob(
        kind=kind, channel=channel, event=event, document_id=doc_id, dedupe_key=dedupe,
        payload=json.dumps(payload, ensure_ascii=False, default=str),
    )  # fmt: skip
    try:
        with session.begin_nested():
            session.add(job)
    except IntegrityError:  # aynı anda başka süreç aynı anahtarı yazdı
        return None
    return job


def export_payload(doc: Document) -> dict:
    """Muhasebe/ERP için tek belge gövdesi: düz alanlar + kalemler + doğrulama durumu."""
    v = ValidatedDocument.model_validate_json(doc.validated_json) if doc.validated_json else None
    fields: dict = {}
    items: list[dict] = []
    if v:
        for name in type(v.extraction).model_fields:
            if name != "items":
                f = getattr(v.extraction, name)
                fields[name] = f.value
        for i, it in enumerate(v.extraction.items, 1):
            items.append({"position": i} | {k: getattr(it, k).value for k in type(it).model_fields})
    return {
        "event": EXPORT_EVENT,
        "document": {
            "id": doc.id, "filename": doc.filename, "type": doc.doc_type,
            "type_label": REGISTRY.label(doc.doc_type), "status": doc.status,
            "approved_by": "human" if doc.status == "approved" else "auto",
            "confidence": doc.overall_confidence, "company_id": doc.company_id,
            "source_ref": doc.source_ref, "created_at": doc.created_at.isoformat(),
            "url": f"{CONFIG.base_url}/ui/documents/{doc.id}" if CONFIG.base_url else None,
            "pdf_url": f"{CONFIG.base_url}/documents/{doc.id}/pdf" if CONFIG.base_url else None,
        },
        "fields": fields,
        "items": items,
    }  # fmt: skip


def enqueue_export(session: Session, doc: Document) -> bool:
    """Onaylanan (veya otomatik onaylanan) belgeyi muhasebe aktarım kuyruğuna alır."""
    if not CONFIG.export_url:
        return False
    return (
        _enqueue(session, "export", "webhook", EXPORT_EVENT, export_payload(doc), doc.id, f"export:{doc.id}")
        is not None
    )


def doc_link(doc_id: int) -> str:
    return f"{CONFIG.base_url}/ui/documents/{doc_id}" if CONFIG.base_url else f"belge #{doc_id}"


def enqueue_notice(
    session: Session, event: str, text: str, doc_id: int | None = None, dedupe: str | None = None
) -> int:
    """Bildirimi, ayarlı her kanala ve izin verilen olay türü için kuyruğa alır. Eklenen iş sayısını döndürür."""
    if event != "test" and event not in CONFIG.events:
        return 0
    added = 0
    for channel in CONFIG.notify_channels():
        key = f"{dedupe}:{channel}" if dedupe else None
        payload = {"event": event, "text": text, "document_id": doc_id}
        if _enqueue(session, "notify", channel, event, payload, doc_id, key):
            added += 1
    return added


def notify_document(session: Session, doc: Document) -> None:
    """Belge durumuna göre bildirim: inceleme bekliyor / işlenemedi. (Çağıran commit eder.)"""
    if not CONFIG.notify_channels():
        return
    name = doc.filename
    if doc.status == "pending_review":
        who = f"{doc.seller_name or 'satıcı okunamadı'} · {REGISTRY.label(doc.doc_type)}"
        enqueue_notice(
            session,
            "inceleme",
            f"📄 İnceleme bekliyor: {name}\n{who}\n{doc_link(doc.id)}",
            doc.id,
            f"inceleme:{doc.id}",
        )
    elif doc.status == "failed":
        enqueue_notice(
            session, "hata", f"⚠️ Belge işlenemedi: {name}\nNeden: {doc.error or 'bilinmiyor'}\n{doc_link(doc.id)}",
            doc.id, f"hata:{doc.id}",
        )  # fmt: skip


def on_document_stored(session: Session, doc: Document) -> None:
    """Belge işlendikten sonra: otomatik onaylandıysa aktarım, değilse bildirim. (Çağıran commit eder.)"""
    if doc.status == "auto_approved":
        enqueue_export(session, doc)
    else:
        notify_document(session, doc)


# -- gönderim ----------------------------------------------------------------------------------------
def _validate_url(url: str) -> None:
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise DeliveryError("Adres http veya https ile başlamalı.")


def _post(url: str, body: dict | bytes, headers: dict[str, str] | None = None) -> None:
    _validate_url(url)
    data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    req.add_header("User-Agent", "docproc-outbox/1")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            resp.read(2000)
    except urllib.error.HTTPError as exc:
        raise DeliveryError(f"Karşı taraf {exc.code} döndürdü.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DeliveryError("Karşı tarafa ulaşılamadı.") from exc


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def deliver(job: OutboxJob) -> None:
    """İşi ilgili kanala gönderir; başarısızlıkta :class:`DeliveryError` fırlatır."""
    payload = json.loads(job.payload)
    if job.channel == "webhook":
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers = {"X-Docproc-Event": job.event, "X-Docproc-Delivery": str(job.id)}
        if CONFIG.export_secret:
            headers["X-Docproc-Signature"] = sign(CONFIG.export_secret, body)
        _post(CONFIG.export_url, body, headers)
    elif job.channel == "telegram":
        url = f"https://api.telegram.org/bot{CONFIG.telegram_token}/sendMessage"
        _post(
            url, {"chat_id": CONFIG.telegram_chat, "text": payload["text"], "disable_web_page_preview": True}
        )
    elif job.channel == "slack":
        _post(CONFIG.slack_url, {"text": payload["text"]})
    elif job.channel == "notify_webhook":
        _post(CONFIG.notify_url, payload)
    else:
        raise DeliveryError(f"Bilinmeyen kanal: {job.channel}")


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def process_due(session: Session, now: datetime | None = None, limit: int = 20) -> dict[str, int]:
    """Sırası gelen işleri gönderir. {'sent': n, 'failed': n, 'retry': n} döndürür."""
    now = now or datetime.now(UTC)
    result = {"sent": 0, "failed": 0, "retry": 0}
    jobs = session.scalars(
        select(OutboxJob)
        .where(OutboxJob.status == "pending", OutboxJob.next_try_at <= now)
        .order_by(OutboxJob.id)
        .limit(limit)
    )
    for job in list(jobs):
        try:
            deliver(job)
        except DeliveryError as exc:
            job.attempts += 1
            job.last_error = str(exc)[:300]
            if job.attempts >= MAX_ATTEMPTS:
                job.status = "failed"
                result["failed"] += 1
            else:
                job.next_try_at = now + timedelta(
                    minutes=BACKOFF_MINUTES[min(job.attempts - 1, len(BACKOFF_MINUTES) - 1)]
                )
                result["retry"] += 1
            log.warning("giden iş %s (%s) gönderilemedi: %s", job.id, job.channel, job.last_error)
        else:
            job.status, job.sent_at, job.last_error = "sent", now, None
            job.attempts += 1
            result["sent"] += 1
        session.commit()
    return result


def retry(session: Session, job_id: int) -> bool:
    job = session.get(OutboxJob, job_id)
    if job is None or job.status != "failed":
        return False
    job.status, job.attempts, job.next_try_at, job.last_error = "pending", 0, datetime.now(UTC), None
    session.commit()
    return True


def backlog(session: Session) -> dict[str, int]:
    out = {"pending": 0, "failed": 0, "sent": 0}
    for status in out:
        out[status] = len(list(session.scalars(select(OutboxJob.id).where(OutboxJob.status == status))))
    return out


def requeue_all_exports(session: Session) -> int:
    """Onaylı/otomatik onaylı ve henüz aktarılmamış tüm belgeleri kuyruğa alır (ilk kurulumda geçmişi aktarma)."""
    from .db import EXPORTABLE

    n = 0
    for doc in session.scalars(select(Document).where(Document.status.in_(EXPORTABLE)).order_by(Document.id)):
        if enqueue_export(session, doc):
            n += 1
    session.commit()
    return n
