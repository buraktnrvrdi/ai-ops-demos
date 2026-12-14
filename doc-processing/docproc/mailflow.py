# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Bir e-postanın uçtan uca işlenmesi: e-posta ajanına analiz ettir, PDF eklerini belge olarak işle, bağla.

Hem panelin elle içe aktarması (``.eml``/yapıştırma) hem de IMAP gelen kutusu okuyucusu bunu kullanır;
böylece iki yol da aynı kurallarla (mükerrer atlama, PDF dışı ekleri uyarı olarak bildirme) çalışır.
Sistem hiçbir e-posta göndermez.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from shared.llm import LLMClient

from . import service
from .db import FAILED
from .integrations import ServiceUnavailable
from .mailimport import ParsedMail

log = logging.getLogger("docproc.mailflow")


@dataclass
class MailResult:
    email_id: int | None = None
    duplicate: bool = False
    documents: int = 0
    problems: list[str] = field(default_factory=list)


def process_mail(
    session: Session,
    *,
    mail: ParsedMail,
    email_client,
    llm: LLMClient,
    upload_dir,
    actor: str,
    account: str | None = None,
    only_pdf_names: bool = True,
) -> MailResult:
    """E-postayı analiz ettirir ve PDF eklerini belge olarak işler.

    E-posta servisine ulaşılamazsa :class:`ServiceUnavailable` fırlatır (çağıran sonra yeniden dener);
    tek bir bozuk ek bütün e-postayı düşürmez, ``problems`` listesine yazılır.
    """
    res = MailResult()
    payload = mail.payload()
    if account:
        payload["account"] = account  # yanıtı yazacak kullanıcının üslup profili için
    result = email_client.process_email(payload)  # ServiceUnavailable yukarı çıkar
    res.email_id = result["email_id"]
    if result["duplicate"]:
        res.duplicate = True
        return res
    for name, data in mail.pdfs:
        try:
            doc = service.ingest_file(session, upload_dir, data, name, llm, actor, f"email:{res.email_id}")
        except Exception as exc:  # noqa: BLE001
            res.problems.append(f"{name}: işlenemedi ({type(exc).__name__})")
            continue
        if doc.status == FAILED:
            res.problems.append(f"{name}: işlenemedi")
            continue
        res.documents += 1
        try:
            email_client.link_attachment(
                res.email_id,
                {
                    "filename": name,
                    "document_id": doc.id,
                    "document_status": doc.status,
                    "needs_review": doc.needs_review,
                },
            )
        except ServiceUnavailable as exc:
            res.problems.append(f"{name}: e-postaya bağlanamadı ({exc})")
    res.problems += [f"{n}: PDF olmadığı için işlenmedi" for n in mail.other_attachments]
    return res
