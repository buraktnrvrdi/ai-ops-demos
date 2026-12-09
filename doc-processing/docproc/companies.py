# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Kayıtlı firmalar ve belge satıcısının bir firmaya eşlenmesi.

"Ege Zeytin Ürünleri San. Ltd. Şti." ile "EGE ZEYTİN" aynı firmadır: ad, şirket türü ekleri
(Ltd., Şti., GmbH, S.r.l. …) ve genel sözcükler (ürünleri, gıda, foods …) atılarak bir **çekirdek ada**
indirgenir. Eşleşme sırası: vergi no > çekirdek ad (veya kayıtlı diğer yazımlar) > çok benzer ad.

Ad eşleşip vergi no farklıysa belge incelemeye düşer: aynı adla farklı bir firma ya da yanlış
okunmuş vergi no olabilir.
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import Company, Document
from .schemas import Extraction, Issue

# Şirket türü ekleri ve bağlaçlar (noktalar silindikten sonraki hâlleri).
LEGAL_WORDS = {
    "san", "sanayi", "tic", "ticaret", "ltd", "limited", "sti", "as", "anonim", "sirketi", "sirket",
    "koll", "kom", "gmbh", "ag", "kg", "ohg", "ug", "srl", "spa", "snc", "sp", "z", "oo", "co", "corp",
    "corporation", "company", "inc", "llc", "lp", "bv", "nv", "sa", "sas", "sarl", "sl", "plc", "pte",
    "pty", "ab", "oy", "aps", "ve", "and", "the", "ltda", "kft", "doo", "sro",
}  # fmt: skip
# Firma adında çok sık geçen, ayırt edici olmayan sözcükler.
GENERIC_WORDS = {
    "urunleri", "urun", "urunler", "gida", "food", "foods", "trading", "trade", "import", "export",
    "ithalat", "ihracat", "dis", "pazarlama", "group", "grup", "holding", "international", "int",
    "imalat", "uretim", "dagitim", "lojistik", "industries", "industry",
}  # fmt: skip
FUZZY_MIN = 0.92
MIN_TAX_LEN = 5


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.replace("ı", "i").replace("İ", "I"))
    out = "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()
    out = out.replace(".", "")  # "S.r.l." -> "srl", "A.Ş." -> "as"
    return re.sub(r"[^0-9a-z]+", " ", out).strip()


def normalize(name: str | None) -> str:
    """Karşılaştırma için düz yazım: aksansız, küçük harf, noktalamasız."""
    return _plain(name or "")


def core_key(name: str | None) -> str:
    """Şirket türü ekleri ve genel sözcükler atılmış çekirdek ad (eşleştirme anahtarı)."""
    tokens = normalize(name).split()
    core = [t for t in tokens if t not in LEGAL_WORDS and t not in GENERIC_WORDS]
    if not core:
        core = [t for t in tokens if t not in LEGAL_WORDS] or tokens
    return " ".join(core)


def clean_tax_id(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"[^0-9A-Za-z]", "", value).upper()
    return cleaned if len(cleaned) >= MIN_TAX_LEN else None


def aliases(company: Company) -> list[str]:
    try:
        data = json.loads(company.aliases_json or "[]")
    except ValueError:
        return []
    return [a for a in data if isinstance(a, str)]


def _set_aliases(company: Company, values: list[str]) -> None:
    clean = []
    for v in values:
        v = v.strip()
        if v and v != company.name and v not in clean:
            clean.append(v[:200])
    company.aliases_json = json.dumps(clean[:50], ensure_ascii=False)


def keys_of(company: Company) -> set[str]:
    return {k for k in [core_key(company.name), *(core_key(a) for a in aliases(company))] if k}


@dataclass
class Match:
    company: Company
    method: str  # vergi_no | ad | benzer_ad


def match(session: Session, name: str | None, tax_id: str | None) -> Match | None:
    tax = clean_tax_id(tax_id)
    if tax:
        hit = session.scalar(select(Company).where(Company.tax_id == tax).limit(1))
        if hit:
            return Match(hit, "vergi_no")
    key = core_key(name)
    if not key:
        return None
    companies = list(session.scalars(select(Company).order_by(Company.id)))
    for c in companies:
        if key in keys_of(c):
            return Match(c, "ad")
    if len(key) >= 6:
        best, score = None, 0.0
        for c in companies:
            for k in keys_of(c):
                r = SequenceMatcher(None, key, k).ratio()
                if r > score:
                    best, score = c, r
        if best is not None and score >= FUZZY_MIN:
            return Match(best, "benzer_ad")
    return None


def issues_for(m: Match | None, ex: Extraction, require_known: bool) -> list[Issue]:
    """Firma eşleşmesinden doğan doğrulama sorunları."""
    out: list[Issue] = []
    seller = ex.seller_name.value
    if m is None:
        if require_known and seller:
            out.append(
                Issue(
                    code="unknown_supplier",
                    field="seller_name",
                    message=f"Satıcı kayıtlı firmalar arasında yok: {seller}. Firmayı ekleyin veya belgeyi inceleyin.",
                )
            )
        return out
    doc_tax = clean_tax_id(ex.seller_tax_id.value)
    if m.method != "vergi_no" and m.company.tax_id and doc_tax and doc_tax != m.company.tax_id:
        out.append(
            Issue(
                code="tax_id_mismatch",
                field="seller_tax_id",
                message=(
                    f"Satıcı vergi no ({doc_tax}) kayıtlı firmanınkiyle ({m.company.tax_id}) uyuşmuyor: "
                    f"{m.company.name}."
                ),
            )
        )
    return out


def remember(session: Session, doc: Document) -> Company | None:
    """Onaylanan belgenin satıcısını kaydeder: yeni firma oluşturur ya da yeni yazımı ekler."""
    seller = (doc.seller_name or "").strip()
    if not seller:
        return None
    tax = None
    try:
        tax = clean_tax_id(json.loads(doc.raw_json or "{}").get("seller_tax_id", {}).get("value"))
    except (ValueError, AttributeError):
        tax = None
    company = session.get(Company, doc.company_id) if doc.company_id else None
    if company is None:
        m = match(session, seller, tax)
        company = m.company if m else None
    if company is None:
        company = Company(name=seller[:200], tax_id=tax, origin="onaydan")
        session.add(company)
        session.flush()
    else:
        if seller != company.name and seller not in aliases(company):
            _set_aliases(company, [*aliases(company), seller])
        if tax and not company.tax_id:
            taken = session.scalar(select(Company.id).where(Company.tax_id == tax, Company.id != company.id))
            if taken is None:
                company.tax_id = tax
    doc.company_id = company.id
    return company


# -- yönetim (panel) ---------------------------------------------------------------------------------
class CompanyError(ValueError):
    pass


def create(
    session: Session, name: str, tax_id: str | None = None, alias_text: str = "", origin: str = "manuel"
) -> Company:
    name = (name or "").strip()
    if not name:
        raise CompanyError("Firma adı boş olamaz.")
    tax = clean_tax_id(tax_id)
    if tax_id and tax_id.strip() and not tax:
        raise CompanyError("Vergi no en az 5 harf/rakam olmalı.")
    if tax and session.scalar(select(Company.id).where(Company.tax_id == tax)):
        raise CompanyError(f"Bu vergi no zaten kayıtlı: {tax}.")
    company = Company(name=name[:200], tax_id=tax, origin=origin)
    _set_aliases(company, alias_text.splitlines())
    session.add(company)
    session.flush()
    return company


def update(session: Session, company: Company, name: str, tax_id: str | None, alias_text: str) -> None:
    name = (name or "").strip()
    if not name:
        raise CompanyError("Firma adı boş olamaz.")
    tax = clean_tax_id(tax_id)
    if tax_id and tax_id.strip() and not tax:
        raise CompanyError("Vergi no en az 5 harf/rakam olmalı.")
    if tax and session.scalar(select(Company.id).where(Company.tax_id == tax, Company.id != company.id)):
        raise CompanyError(f"Bu vergi no başka bir firmada kayıtlı: {tax}.")
    company.name, company.tax_id = name[:200], tax
    _set_aliases(company, alias_text.splitlines())


def merge(session: Session, keep: Company, drop: Company) -> int:
    """``drop`` firmasını ``keep`` içine katar: belgeler taşınır, adı diğer yazımlara eklenir."""
    if keep.id == drop.id:
        raise CompanyError("Bir firma kendisiyle birleştirilemez.")
    moved = 0
    for d in session.scalars(select(Document).where(Document.company_id == drop.id)):
        d.company_id = keep.id
        moved += 1
    _set_aliases(keep, [*aliases(keep), drop.name, *aliases(drop)])
    if drop.tax_id and not keep.tax_id:
        keep.tax_id, drop.tax_id = drop.tax_id, None
        session.flush()
    session.delete(drop)
    return moved


def relink_documents(session: Session) -> int:
    """Firması olmayan belgeleri kayıtlı firmalarla yeniden eşler (firma ekledikten/içe aktardıktan sonra)."""
    linked = 0
    for d in session.scalars(
        select(Document).where(Document.company_id.is_(None), Document.seller_name.is_not(None))
    ):
        tax = None
        try:
            tax = json.loads(d.raw_json or "{}").get("seller_tax_id", {}).get("value")
        except (ValueError, AttributeError):
            pass
        m = match(session, d.seller_name, tax)
        if m and m.method != "benzer_ad":
            d.company_id = m.company.id
            linked += 1
    return linked


def import_csv(session: Session, data: bytes) -> tuple[int, list[str]]:
    """``ad;vergi_no`` (veya virgülle) satırlarından firma ekler. Başlık satırı isteğe bağlıdır."""
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:2000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    added, problems = 0, []
    for i, row in enumerate(csv.reader(io.StringIO(text), delimiter=delim), 1):
        if not row or not row[0].strip():
            continue
        name, tax = row[0].strip(), (row[1].strip() if len(row) > 1 else "")
        if i == 1 and normalize(name) in ("ad", "firma", "firma adi", "name", "company", "unvan"):
            continue
        if match(session, name, tax):
            problems.append(f"{i}. satır zaten kayıtlı: {name}")
            continue
        try:
            create(session, name, tax or None, origin="ice_aktarma")
            added += 1
        except CompanyError as exc:
            problems.append(f"{i}. satır: {exc}")
        if i > 5000:
            problems.append("En fazla 5000 satır okunur.")
            break
    return added, problems


def listing(session: Session) -> list[dict]:
    counts = dict(
        session.execute(
            select(Document.company_id, func.count())
            .where(Document.company_id.is_not(None))
            .group_by(Document.company_id)
        ).all()
    )
    rows = []
    for c in session.scalars(select(Company).order_by(func.lower(Company.name))):
        rows.append({"c": c, "aliases": aliases(c), "docs": counts.get(c.id, 0)})
    return rows
