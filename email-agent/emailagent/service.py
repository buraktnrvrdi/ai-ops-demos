"""E-posta iş mantığı: analiz et, kaydet, taslağı dosyaya yaz (gönderme!), günlük özet üret."""

from __future__ import annotations

import json
import logging
import os
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate, parseaddr
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.llm import LLMClient
from shared.masking import MaskingFilter

from . import style
from .analyze import analyze_email, sender_display_name
from .db import AttachmentLink, Draft, EmailLog, ErrorLog, KnowledgeItem, StyleSample, StyleSetting
from .htmltext import html_to_visible_text
from .rag import Chunk, Retriever, build_embedder
from .schemas import (
    AttachmentResult,
    ErrorReport,
    ProcessRequest,
    ProcessResponse,
    StyleSampleIn,
    StyleSettingsIn,
)

log = logging.getLogger("emailagent")
log.addFilter(MaskingFilter())

TZ = ZoneInfo("Europe/Istanbul")
COMPANY_FROM = "Marmara Gıda Satış <satis@marmaragida.example>"
CATEGORY_LABELS = {
    "teklif_talebi": "Teklif talebi",
    "siparis": "Sipariş",
    "sevkiyat_gumruk": "Sevkiyat / Gümrük",
    "odeme_finans": "Ödeme / Finans",
    "sikayet": "Şikayet",
    "bilgi": "Bilgi",
    "bildirim": "Bildirim",
    "spam": "Spam",
}
REASON_LABELS = {
    "dusuk_guven": "düşük güven",
    "iki_konu": "iki konu",
    "kizgin_musteri": "kızgın müşteri",
    "taslakta_dogrulanamayan_bilgi": "taslakta doğrulanamayan bilgi",
    "olasi_prompt_injection": "olası prompt injection (e-postada modele yönelik talimat)",
}
_TEMPLATES = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def _parse_received(value: str | None) -> datetime:
    if value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (dt if dt.tzinfo else dt.replace(tzinfo=TZ)).astimezone(UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def reply_from(company) -> str | None:
    """Şirket profilinden taslağın "From" değeri: "Ad Soyad <adres>" ya da yalnızca ad."""
    if company is None or not (company.name or company.sender_name):
        return None
    display = company.sender_name or company.name
    return formataddr((display, company.sender_email)) if company.sender_email else display


def _write_eml(draft_dir: Path, email: EmailLog, body: str) -> Path:
    """Yanıt taslağını .eml dosyası olarak kaydeder. Dosya hiçbir yere gönderilmez."""
    msg = EmailMessage()
    msg["From"] = email.reply_from or COMPANY_FROM
    msg["To"] = f"{email.sender_name} <{email.sender_address}>" if email.sender_address else email.sender_name
    msg["Subject"] = email.subject if email.subject.lower().startswith("re:") else f"Re: {email.subject}"
    msg["In-Reply-To"] = email.message_id
    msg["References"] = email.message_id
    msg["Date"] = formatdate(localtime=True)
    msg["X-Taslak"] = "evet - otomatik gonderilmez, insan onayi gerekir"
    msg.set_content(body)
    draft_dir.mkdir(parents=True, exist_ok=True)
    path = draft_dir / f"taslak-{email.id:04d}.eml"
    path.write_bytes(bytes(msg))
    return path


def process_email(session: Session, req: ProcessRequest, llm: LLMClient, draft_dir: Path) -> ProcessResponse:
    existing = session.scalar(select(EmailLog).where(EmailLog.message_id == req.message_id))
    if existing is not None:  # aynı e-posta iki kez işlenmez (n8n yeniden denese bile)
        return ProcessResponse(
            email_id=existing.id,
            mailpit_id=req.mailpit_id,
            duplicate=True,
            analysis=None,
            draft_id=existing.draft.id if existing.draft else None,
            draft_path=existing.draft.eml_path if existing.draft else None,
            has_pdf_attachments=any(a.lower().endswith(".pdf") for a in req.attachments),
        )

    _, address = parseaddr(req.sender or "")
    owner = resolve_owner(session, req.account)
    profile = style_profile(session, owner, address)
    result = analyze_email(req, llm, retriever=knowledge_retriever(session), style=profile)
    email = EmailLog(
        message_id=req.message_id,
        mailpit_id=req.mailpit_id,
        received_at=_parse_received(req.received_at),
        sender_name=sender_display_name(req.sender),
        sender_address=address or None,
        subject=req.subject,
        category=result.category,
        secondary_category=result.secondary_category,
        confidence=result.confidence,
        priority=result.priority,
        language=result.language,
        summary=result.summary,
        suggested_action=result.suggested_action,
        needs_human=result.needs_human,
        needs_human_reasons=",".join(result.needs_human_reasons),
        entities_json=result.entities.model_dump_json(),
        pii_masked_json=json.dumps(result.pii_masked),
        sources_json=json.dumps([x.model_dump() for x in result.sources], ensure_ascii=False),
        usage_json=result.usage.model_dump_json() if result.usage else "{}",
        has_attachments=result.has_attachments,
        style_owner=owner,
        style_applied=result.style_applied,
        provider=result.provider,
        reply_from=reply_from(req.company),
    )
    session.add(email)
    session.flush()

    draft = None
    if result.draft_reply:
        path = _write_eml(draft_dir, email, result.draft_reply)
        draft = Draft(
            email_id=email.id,
            body=result.draft_reply,
            placeholders=",".join(result.draft_placeholders),
            eml_path=str(path),
        )
        session.add(draft)
    session.commit()
    log.info("e-posta %s kaydedildi: kategori=%s taslak=%s", email.id, email.category, bool(draft))
    return ProcessResponse(
        email_id=email.id,
        mailpit_id=req.mailpit_id,
        duplicate=False,
        analysis=result,
        draft_id=draft.id if draft else None,
        draft_path=draft.eml_path if draft else None,
        has_pdf_attachments=any(a.lower().endswith(".pdf") for a in req.attachments),
    )


def reanalyze_email(
    session: Session, email: EmailLog, req: ProcessRequest, llm: LLMClient, draft_dir: Path
) -> dict:
    """Aynı kaydı güncel kurallarla yeniden analiz eder (kayıt, ek bağlantıları ve kimlik korunur).

    İnsanın emeği korunur: taslak düzeltilmiş ya da onaylanmışsa dokunulmaz; yalnızca dokunulmamış taslak
    yeni analize göre yenilenir. Analiz bozuk gelirse (LLM hatası) eski kayıt olduğu gibi kalır."""
    _, address = parseaddr(req.sender or "")
    owner = resolve_owner(session, req.account) or email.style_owner
    result = analyze_email(
        req, llm, retriever=knowledge_retriever(session), style=style_profile(session, owner, address)
    )
    old = (email.category, email.priority, email.needs_human)
    email.category = result.category
    email.secondary_category = result.secondary_category
    email.confidence = result.confidence
    email.priority = result.priority
    email.language = result.language
    email.summary = result.summary
    email.suggested_action = result.suggested_action
    email.needs_human = result.needs_human
    email.needs_human_reasons = ",".join(result.needs_human_reasons)
    email.entities_json = result.entities.model_dump_json()
    email.pii_masked_json = json.dumps(result.pii_masked)
    email.sources_json = json.dumps([x.model_dump() for x in result.sources], ensure_ascii=False)
    email.usage_json = result.usage.model_dump_json() if result.usage else "{}"
    email.has_attachments = result.has_attachments
    email.style_owner = owner
    email.style_applied = result.style_applied
    email.provider = result.provider
    email.reply_from = reply_from(req.company) or email.reply_from
    draft = email.draft
    draft_kept = draft is not None and (draft.edited or draft.status != "taslak")
    if not draft_kept:
        if result.draft_reply:
            path = _write_eml(draft_dir, email, result.draft_reply)
            if draft is None:
                draft = Draft(email_id=email.id, body="", placeholders="")
                session.add(draft)
            draft.body = result.draft_reply
            draft.placeholders = ",".join(result.draft_placeholders)
            draft.eml_path = str(path)
        elif draft is not None:
            if draft.eml_path:
                Path(draft.eml_path).unlink(missing_ok=True)
            session.delete(draft)
    session.commit()
    log.info("e-posta %s yeniden analiz edildi: %s -> %s", email.id, old[0], email.category)
    return {
        "email_id": email.id,
        "onceki": {"kategori": old[0], "oncelik": old[1], "insan": old[2]},
        "yeni": {"kategori": email.category, "oncelik": email.priority, "insan": email.needs_human},
        "taslak_korundu": draft_kept,
    }


# -- kullanıcı üslubu -----------------------------------------------------------------------------------
def add_style_sample(session: Session, item: StyleSampleIn) -> dict:
    """Gönderilmiş yanıtın biçimini kaydeder (gövde saklanmaz). ``status``: stored | duplicate | skipped."""
    owner = item.owner.strip().lower()
    if not _enabled(session, owner):
        return {"status": "skipped", "reason": "öğrenme kapalı"}
    if session.scalar(select(StyleSample.id).where(StyleSample.message_id == item.message_id)):
        return {"status": "duplicate"}
    name, address = parseaddr(item.to.split(",")[0])
    if not address or "@" not in address:
        return {"status": "skipped", "reason": "alıcı yok"}
    text = item.body
    if not text.strip() and item.html:
        text = html_to_visible_text(item.html).text
    feats = style.extract(text, item.subject)
    if feats.skip_reason:
        return {"status": "skipped", "reason": feats.skip_reason}
    sent = _parse_received(item.sent_at)
    session.add(
        StyleSample(
            owner=owner, message_id=item.message_id, recipient_address=address.lower(),
            recipient_name=(name or "").strip()[:120] or None, greeting=feats.greeting, closing=feats.closing,
            signature=feats.signature, words=feats.words, language=feats.language, formal=feats.formal,
            sent_at=sent,
        )
    )  # fmt: skip
    session.flush()
    stale = session.scalars(
        select(StyleSample.id)
        .where(StyleSample.owner == owner)
        .order_by(StyleSample.sent_at.desc())
        .offset(style.KEEP_PER_OWNER)
    ).all()
    for sid in stale:
        session.delete(session.get(StyleSample, sid))
    session.commit()
    return {"status": "stored"}


def resolve_owner(session: Session, account: str | None) -> str | None:
    """Hesap verilmişse o; verilmediyse (n8n/elle içe aktarma) yalnızca tek hesap varsa o hesap."""
    if account and account.strip():
        return account.strip().lower()
    owners = session.scalars(select(StyleSample.owner).distinct().limit(2)).all()
    return owners[0] if len(owners) == 1 else None


def _setting(session: Session, owner: str) -> StyleSetting | None:
    return session.scalar(select(StyleSetting).where(StyleSetting.owner == owner))


def _enabled(session: Session, owner: str) -> bool:
    s = _setting(session, owner)
    return s is None or s.enabled


def style_profile(session: Session, owner: str | None, recipient: str | None = None) -> style.StyleProfile:
    if not owner:
        return style.StyleProfile()
    setting = _setting(session, owner)
    if setting is not None and not setting.enabled:
        return style.StyleProfile(enabled=False)  # kapalıyken ne öğrenilir ne uygulanır
    rows = session.scalars(
        select(StyleSample)
        .where(StyleSample.owner == owner)
        .order_by(StyleSample.sent_at.desc())
        .limit(style.KEEP_PER_OWNER)
    ).all()
    profile = style.build_profile(list(rows), recipient)
    if setting is not None:
        style.apply_overrides(
            profile, setting.greeting_override, setting.closing_override, setting.signature_override
        )
    return profile


def save_style_settings(session: Session, item: StyleSettingsIn) -> StyleSetting:
    owner = item.owner.strip().lower()
    row = _setting(session, owner)
    if row is None:
        row = StyleSetting(owner=owner)
        session.add(row)
    row.enabled = item.enabled
    row.greeting_override = style.clean_override(item.greeting_override)
    row.closing_override = style.clean_override(item.closing_override)
    row.signature_override = style.clean_override(item.signature_override, 160)
    row.updated_at = datetime.now(UTC)
    session.commit()
    return row


def learn_from_draft(session: Session, email: EmailLog) -> str:
    """İnsanın düzenleyip onayladığı taslak, o kişinin gerçek üslubunun en güvenilir örneğidir."""
    if not email.style_owner or email.draft is None or not email.draft.edited or not email.sender_address:
        return "skipped"
    out = add_style_sample(
        session,
        StyleSampleIn(
            owner=email.style_owner, message_id=f"taslak:{email.id}",
            to=f"{email.sender_name} <{email.sender_address}>", subject="", body=email.draft.body,
            sent_at=datetime.now(UTC).isoformat(),
        ),
    )  # fmt: skip
    return out["status"]


# -- şirketin bilgi tabanı (panelden girilir) ----------------------------------------------------------
MAX_KNOWLEDGE_ITEMS = 200
_RETRIEVER_CACHE: dict[str, object] = {"sig": None, "retriever": None}


def _knowledge_dict(row: KnowledgeItem) -> dict:
    return {"id": row.id, "title": row.title, "body": row.body, "updated_at": row.updated_at.isoformat()}


def list_knowledge(session: Session) -> list[dict]:
    rows = session.scalars(select(KnowledgeItem).order_by(KnowledgeItem.title, KnowledgeItem.id)).all()
    return [_knowledge_dict(r) for r in rows]


def save_knowledge(session: Session, item, item_id: int | None = None) -> dict:
    title, body = item.title.strip(), item.body.strip()
    if len(title) < 2 or len(body) < 5:
        raise ValueError("Başlık ve metin boş olamaz.")
    if item_id is None:
        if session.scalar(select(func.count()).select_from(KnowledgeItem)) >= MAX_KNOWLEDGE_ITEMS:
            raise ValueError(f"En fazla {MAX_KNOWLEDGE_ITEMS} madde eklenebilir.")
        row = KnowledgeItem(title=title, body=body)
        session.add(row)
    else:
        row = session.get(KnowledgeItem, item_id)
        if row is None:
            raise LookupError(f"Madde bulunamadı: {item_id}")
        row.title, row.body, row.updated_at = title, body, datetime.now(UTC)
    session.commit()
    return _knowledge_dict(row)


def delete_knowledge(session: Session, item_id: int) -> bool:
    row = session.get(KnowledgeItem, item_id)
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def knowledge_retriever(session: Session) -> Retriever | None:
    """Şirketin maddelerinden arama nesnesi; madde yoksa ``None`` (eski davranış: örnek/klasör bilgi tabanı).

    Madde değişmedikçe aynı nesne yeniden kullanılır (embedding'ler tekrar hesaplanmaz)."""
    rows = session.scalars(select(KnowledgeItem).order_by(KnowledgeItem.id)).all()
    if not rows:
        _RETRIEVER_CACHE.update(sig=None, retriever=None)
        return None
    sig = hash(tuple((r.id, r.title, r.body) for r in rows))
    if _RETRIEVER_CACHE["sig"] != sig:
        chunks = [Chunk(id=f"bilgi#{r.id}", source="bilgi", title=r.title, text=r.body) for r in rows]
        cache = Path(os.environ.get("RAG_CACHE_DIR", "./data/rag-cache"))
        _RETRIEVER_CACHE.update(sig=sig, retriever=Retriever(chunks, build_embedder(None, cache)))
    return _RETRIEVER_CACHE["retriever"]


def style_overview(session: Session) -> dict:
    """Panel sayfası için: hesap başına örnek sayısı, profil, ayarlar, en sık yazılan alıcılar."""
    owners = sorted(
        set(session.scalars(select(StyleSample.owner).distinct()).all())
        | set(session.scalars(select(StyleSetting.owner)).all())
    )
    out = []
    for owner in owners:
        rows = session.scalars(
            select(StyleSample).where(StyleSample.owner == owner).order_by(StyleSample.sent_at.desc())
        ).all()
        setting = _setting(session, owner)
        enabled = setting is None or setting.enabled
        by_rcpt: dict[str, list] = {}
        for r in rows:
            by_rcpt.setdefault(r.recipient_address, []).append(r)
        recipients = [
            {
                "address": a, "name": v[0].recipient_name, "greeting": v[0].greeting,
                "closing": v[0].closing, "count": len(v),
            }
            for a, v in sorted(by_rcpt.items(), key=lambda kv: -len(kv[1]))[:8]
        ]  # fmt: skip
        out.append(
            {
                "owner": owner,
                "enabled": enabled,
                "samples": len(rows),
                "from_drafts": sum(r.message_id.startswith("taslak:") for r in rows),
                "last_at": rows[0].sent_at.isoformat() if rows else None,
                "settings": {
                    "greeting_override": setting.greeting_override if setting else None,
                    "closing_override": setting.closing_override if setting else None,
                    "signature_override": setting.signature_override if setting else None,
                },
                "profile": style_profile(session, owner).as_dict() if enabled else None,
                "recipients": recipients,
            }
        )  # fmt: skip
    return {"owners": out, "min_samples": style.MIN_SAMPLES_FOR_GENERAL}


def delete_style_samples(session: Session, owner: str) -> int:
    rows = session.scalars(select(StyleSample).where(StyleSample.owner == owner.strip().lower())).all()
    for r in rows:
        session.delete(r)
    session.commit()
    return len(rows)


def link_attachment(session: Session, email: EmailLog, item: AttachmentResult) -> AttachmentLink:
    link = AttachmentLink(
        email_id=email.id,
        filename=item.filename,
        document_id=item.document_id,
        document_status=item.document_status,
        needs_review=item.needs_review,
    )
    session.add(link)
    session.commit()
    return link


def record_error(session: Session, report: ErrorReport) -> ErrorLog:
    entry = ErrorLog(workflow=report.workflow, node=report.node, message=report.message)
    session.add(entry)
    session.commit()
    log.warning("n8n hatası: akış=%s düğüm=%s", report.workflow, report.node)
    return entry


def delete_email(session: Session, email: EmailLog) -> None:
    """E-posta kaydını, yanıt taslağını, ek bağlantılarını ve .eml dosyasını siler (geri alınamaz)."""
    if email.draft is not None:
        if email.draft.eml_path:
            Path(email.draft.eml_path).unlink(missing_ok=True)
        session.delete(email.draft)
    for link in list(email.attachments):
        session.delete(link)
    session.delete(email)
    session.commit()


def purge_older_than(session: Session, days: int, *, dry_run: bool = True) -> int:
    """``days`` günden eski e-posta kayıtlarını siler (dry_run iken yalnızca sayar)."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    old = [e for e in session.scalars(select(EmailLog)) if _as_utc(e.received_at) < cutoff]
    if not dry_run:
        for e in old:
            delete_email(session, e)
    return len(old)


def _as_utc(dt: datetime) -> datetime:
    """SQLite saat dilimini saklamaz; kayıtlar her zaman UTC yazılır, okurken UTC kabul edilir."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    """Türkiye saatine göre bir günün başlangıç/bitişi, UTC olarak."""
    start = datetime.combine(day, time.min, tzinfo=TZ)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def emails_on(session: Session, day: date) -> list[EmailLog]:
    start, end = _day_bounds(day)
    stmt = (
        select(EmailLog)
        .where(EmailLog.received_at >= start, EmailLog.received_at < end)
        .order_by(EmailLog.received_at)
    )
    return list(session.scalars(stmt))


DRAFT_STATUS_LABELS = {"taslak": "Taslak", "onaylandi": "Onaylandı (gönderime hazır)"}


def email_row(e: EmailLog) -> dict:
    local = _as_utc(e.received_at).astimezone(TZ)
    return {
        "id": e.id,
        "gonderen": e.sender_name,
        "gonderen_adres": e.sender_address,
        "konu": e.subject,
        "kategori": CATEGORY_LABELS.get(e.category, e.category),
        "kategori_kodu": e.category,
        "oncelik": e.priority,
        "ozet": e.summary,
        "aksiyon": e.suggested_action,
        "insan": e.needs_human,
        "nedenler": [REASON_LABELS.get(r, r) for r in e.needs_human_reasons.split(",") if r],
        "taslak_yer_tutucular": [p for p in (e.draft.placeholders.split(",") if e.draft else []) if p],
        "taslak_durumu": e.draft.status if e.draft else None,
        "ek_sayisi": len(e.attachments),
        "kaynak_sayisi": len(json.loads(e.sources_json or "[]")),
        "guven": e.confidence,
        "saat": local.strftime("%H:%M"),
        "tarih": local.strftime("%Y-%m-%d %H:%M"),
    }


def recent_emails(
    session: Session,
    limit: int = 200,
    kategori: str | None = None,
    oncelik: str | None = None,
    insan: bool | None = None,
) -> list[EmailLog]:
    stmt = select(EmailLog)
    if kategori:
        stmt = stmt.where(EmailLog.category == kategori)
    if oncelik:
        stmt = stmt.where(EmailLog.priority == oncelik)
    if insan is not None:
        stmt = stmt.where(EmailLog.needs_human == insan)
    return list(session.scalars(stmt.order_by(EmailLog.received_at.desc()).limit(limit)))


def _usage(e: EmailLog) -> dict:
    return json.loads(e.usage_json or "{}")


def _usage_view(e: EmailLog) -> dict | None:
    u = _usage(e)
    if not u:
        return None
    return {
        "model": u.get("model"),
        "giris_token": u.get("input_tokens", 0),
        "cikis_token": u.get("output_tokens", 0),
        "sure": u.get("seconds", 0.0),
        "cagri": u.get("calls", 0),
        "olculdu": bool(u.get("measured")),
        "maliyet_usd": u.get("cost_usd"),
    }


def email_detail(e: EmailLog) -> dict:
    return email_row(e) | {
        "gonderen_adres": e.sender_address,
        "message_id": e.message_id,
        "ikincil_kategori": CATEGORY_LABELS.get(e.secondary_category) if e.secondary_category else None,
        "dil": e.language,
        "varliklar": json.loads(e.entities_json),
        "maskelenen": json.loads(e.pii_masked_json),
        "saglayici": e.provider,
        "kullanim": _usage_view(e),
        "uslup_uygulandi": e.style_applied,
        "kaynaklar": [
            {"id": x["id"], "baslik": x["title"], "metin": x.get("text", "")}
            for x in json.loads(e.sources_json or "[]")
        ],
        "taslak": (
            {
                "id": e.draft.id,
                "metin": e.draft.body,
                "yer_tutucular": [p for p in e.draft.placeholders.split(",") if p],
                "durum": e.draft.status,
                "durum_etiketi": DRAFT_STATUS_LABELS.get(e.draft.status, e.draft.status),
            }
            if e.draft
            else None
        ),
        "ekler": [
            {
                "dosya": a.filename,
                "belge_id": a.document_id,
                "durum": a.document_status,
                "inceleme": a.needs_review,
            }
            for a in e.attachments
        ],
    }


def update_draft(session: Session, email: EmailLog, body: str, draft_dir: Path) -> Draft:
    """İnsan düzeltmesi: metin güncellenir, yer tutucular yeniden sayılır, .eml yeniden yazılır."""
    from .guard import placeholders

    if email.draft is None:
        raise ValueError("Bu e-posta için taslak yok (ör. spam).")
    if body.strip() != email.draft.body.strip():
        email.draft.edited = True
    email.draft.body = body
    email.draft.placeholders = ",".join(placeholders(body))
    email.draft.eml_path = str(_write_eml(draft_dir, email, body))
    session.commit()
    return email.draft


def set_draft_status(session: Session, email: EmailLog, status: str) -> Draft:
    if email.draft is None:
        raise ValueError("Bu e-posta için taslak yok (ör. spam).")
    email.draft.status = status
    session.commit()
    if status == "onaylandi":
        learn_from_draft(session, email)
    return email.draft


def stats(session: Session) -> dict:
    emails = list(session.scalars(select(EmailLog)))
    today = datetime.now(TZ).date()
    real = [e for e in emails if e.category != "spam"]
    used = [u for u in (_usage(e) for e in emails) if u.get("calls")]
    measured = [u for u in used if u.get("measured")]
    costs = [u["cost_usd"] for u in measured if u.get("cost_usd") is not None]
    return {
        "toplam": len(emails),
        "bugun": sum(1 for e in emails if _as_utc(e.received_at).astimezone(TZ).date() == today),
        "acil": sum(1 for e in real if e.priority == "acil"),
        "insan_gereken": sum(1 for e in real if e.needs_human),
        "taslak_bekleyen": sum(1 for e in real if e.draft and e.draft.status == "taslak"),
        "onaylanan_taslak": sum(1 for e in real if e.draft and e.draft.status == "onaylandi"),
        "spam": len(emails) - len(real),
        "llm": {
            "olculen_eposta": len(measured),
            "giris_token_toplam": sum(u["input_tokens"] for u in measured),
            "cikis_token_toplam": sum(u["output_tokens"] for u in measured),
            "token_ortalama": round(
                sum(u["input_tokens"] + u["output_tokens"] for u in measured) / len(measured)
            )
            if measured
            else None,
            "sure_ortalama": round(sum(u["seconds"] for u in used) / len(used), 2) if used else None,
            "maliyet_toplam_usd": round(sum(costs), 6) if costs and len(costs) == len(measured) else None,
            "maliyet_ortalama_usd": round(sum(costs) / len(costs), 6)
            if costs and len(costs) == len(measured)
            else None,
        },
        "son_islenen": (
            max(_as_utc(e.created_at) for e in emails).astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")
            if emails
            else None
        ),
    }


def build_digest(session: Session, day: date) -> dict:
    emails = emails_on(session, day)
    start, end = _day_bounds(day)
    errors = session.scalars(select(ErrorLog).where(ErrorLog.ts >= start, ErrorLog.ts < end)).all()
    counts = Counter(e.category for e in emails)
    real = [e for e in emails if e.category != "spam"]
    attachments = [
        {
            "konu": a.email.subject,
            "dosya": a.filename,
            "belge_id": a.document_id,
            "durum": a.document_status,
            "inceleme": a.needs_review,
        }
        for e in emails
        for a in e.attachments
    ]
    return {
        "tarih": day.isoformat(),
        "toplam": len(emails),
        "kategori_dagilimi": [
            {"kategori": CATEGORY_LABELS[k], "adet": counts.get(k, 0)} for k in CATEGORY_LABELS
        ],
        "acil": [email_row(e) for e in real if e.priority == "acil"],
        "insan_gereken": [email_row(e) for e in real if e.needs_human],
        "yanit_bekleyen": [email_row(e) for e in real if e.draft is not None],
        "aksiyon_ozeti": [
            {"aksiyon": a, "adet": n} for a, n in Counter(e.suggested_action for e in real).most_common()
        ],
        "ekler": attachments,
        "spam": counts.get("spam", 0),
        "hata_sayisi": len(errors),
    }


def render_digest_html(digest: dict, company: str = "") -> str:
    return _TEMPLATES.get_template("digest.html").render(d=digest, company=company)
