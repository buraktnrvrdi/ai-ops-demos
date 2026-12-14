"""Gerçek e-postayı içe aktarma: .eml dosyası ayrıştırma ve yapıştırılan metni e-posta ajanına hazırlama."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime

from . import efatura

MAX_EML_BYTES = 15 * 1024 * 1024


@dataclass
class ParsedMail:
    subject: str
    body: str
    html: str | None
    sender: str | None
    received_at: str | None
    message_id: str
    pdfs: list[tuple[str, bytes]] = field(default_factory=list)  # (dosya adı, içerik)
    other_attachments: list[str] = field(default_factory=list)  # PDF dışı ekler (yalnızca ad)
    to: str | None = None  # alıcı (Kime başlığı); gönderilmiş e-postalardan üslup öğrenmek için

    def payload(self) -> dict:
        return {
            "message_id": self.message_id,
            "subject": self.subject[:500],
            "body": self.body[:20_000],
            "html": (self.html or None) if self.html and len(self.html) <= 200_000 else None,
            "sender": self.sender[:300] if self.sender else None,
            "received_at": self.received_at,
            "attachments": [n for n, _ in self.pdfs][:20],
        }


def _fallback_id(raw: bytes) -> str:
    return "eml-" + hashlib.sha256(raw).hexdigest()[:32]


def parse_eml(raw: bytes) -> ParsedMail:
    if len(raw) > MAX_EML_BYTES:
        raise ValueError("E-posta dosyası çok büyük (en fazla 15 MB).")
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    if not (msg["subject"] or msg["from"] or msg.get_body()):
        raise ValueError("Geçerli bir e-posta dosyası (.eml) değil.")
    text_part = msg.get_body(preferencelist=("plain",))
    html_part = msg.get_body(preferencelist=("html",))
    body = text_part.get_content() if text_part is not None else ""
    html = html_part.get_content() if html_part is not None else None
    if not body.strip() and not html:
        raise ValueError("E-postanın okunabilir bir gövdesi yok.")
    received = None
    if msg["date"]:
        try:
            received = parsedate_to_datetime(str(msg["date"])).isoformat()
        except (TypeError, ValueError):
            received = None
    pdfs: list[tuple[str, bytes]] = []
    others: list[str] = []
    for part in msg.iter_attachments():
        name = part.get_filename() or "ek"
        data = part.get_payload(decode=True) or b""
        if data.startswith(b"%PDF-") or name.lower().endswith(".pdf") or efatura.is_efatura(data):
            pdfs.append((name, data))  # PDF ya da e-Fatura (XML)
        else:
            others.append(name)
    mid = str(msg["message-id"] or "").strip() or _fallback_id(raw)
    return ParsedMail(
        subject=str(msg["subject"] or "(konu yok)"),
        body=body or "",
        html=html,
        sender=str(msg["from"]) if msg["from"] else None,
        received_at=received,
        message_id=mid[:300],
        pdfs=pdfs,
        other_attachments=others,
        to=str(msg["to"]) if msg["to"] else None,
    )


def from_paste(subject: str, sender: str, body: str) -> ParsedMail:
    if not body.strip():
        raise ValueError("E-posta metni boş.")
    digest = hashlib.sha256(f"{subject}\0{sender}\0{body}".encode()).hexdigest()[:32]
    return ParsedMail(
        subject=subject.strip() or "(konu yok)",
        body=body,
        html=None,
        sender=sender.strip() or None,
        received_at=None,
        message_id=f"yapistir-{digest}",
    )
