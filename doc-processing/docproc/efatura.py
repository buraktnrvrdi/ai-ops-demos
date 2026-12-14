"""e-Fatura / e-Arşiv (UBL-TR XML) okuyucu: yapay zekâ kullanılmaz, alanlar doğrudan dosyadan okunur.

Türkiye'de yurt içi faturaların çoğu GİB standardında UBL-TR XML olarak gelir (e-posta eki, portal
ZIP'i). Bu dosyalardaki bilgiler yapılandırılmıştır; okumak için modele gerek yoktur, sonuç kesindir
(güven 1.0). Tutarlar, kalem toplamları ve KDV yine aynı doğrulama kurallarından geçer.

Güvenlik: DOCTYPE/ENTITY içeren XML reddedilir (XXE, "milyar kahkaha"); boyut, yükleme sınırıyla
sınırlıdır. GİB imzası **doğrulanmaz** (bu modül yalnızca okur; imza kontrolü entegratörün işidir).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .schemas import Extraction, LineItem, NumField, StrField

NS = {
    "inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
_HEAD = 4096
# UN/ECE birim kodları (e-Fatura'da en sık görülenler) -> okunur birim
UNITS = {
    "C62": "adet", "NIU": "adet", "H87": "adet", "PA": "paket", "BX": "kutu", "SET": "set",
    "KGM": "kg", "GRM": "g", "TNE": "ton", "LTR": "lt", "MTR": "m", "MTK": "m2", "MTQ": "m3",
    "KWH": "kWh", "HUR": "saat", "DAY": "gün", "MON": "ay",
}  # fmt: skip


# GİB kodlarının okunur adları (panelde gösterilir; dışa aktarmada kodlar aynen kalır).
PROFILE_LABELS = {
    "TEMELFATURA": "Temel fatura", "TICARIFATURA": "Ticari fatura", "IHRACAT": "İhracat faturası",
    "EARSIVFATURA": "e-Arşiv fatura", "YOLCUBERABERFATURA": "Yolcu beraber fatura", "KAMU": "Kamu faturası",
    "HKS": "Hal kayıt sistemi (HKS)", "ENERJI": "Enerji faturası", "ILAC_TIBBICIHAZ": "İlaç / tıbbi cihaz",
}  # fmt: skip
TYPE_LABELS = {
    "SATIS": "Satış", "IADE": "İade", "TEVKIFAT": "Tevkifatlı", "ISTISNA": "İstisna",
    "OZELMATRAH": "Özel matrah", "IHRACKAYITLI": "İhraç kayıtlı", "SGK": "SGK", "KOMISYONCU": "Komisyoncu",
    "TEVKIFATIADE": "Tevkifat iadesi", "KONAKLAMAVERGISI": "Konaklama vergisi",
}  # fmt: skip


class EFaturaError(ValueError):
    """Kullanıcıya gösterilebilir (Türkçe) okuma hatası."""


@dataclass
class EFatura:
    extraction: Extraction
    ettn: str | None  # GİB evrensel tekil fatura numarası (UUID)
    profile: str | None  # TEMELFATURA | TICARIFATURA | IHRACAT | EARSIVFATURA ...
    invoice_type: str | None  # SATIS | IADE | TEVKIFAT | ISTISNA ...
    vat_rates: list[float | None] = field(default_factory=list)  # kalem başına KDV oranı (%)
    payable: float | None = None  # ödenecek tutar (tevkifatta fatura toplamından düşüktür)
    order_ref: str | None = None  # faturadaki sipariş numarası (cac:OrderReference)


# e-Fatura'da aranan zorunlu alanlar (teslim şekli yalnızca ihracat faturasında, vade çoğu faturada yoktur)
REQUIRED = [
    "document_number", "issue_date", "seller_name", "seller_tax_id", "currency", "subtotal", "total_amount",
]  # fmt: skip


def required_fields(profile: str | None) -> list[str]:
    return [*REQUIRED, "incoterms"] if (profile or "").upper() == "IHRACAT" else list(REQUIRED)


def is_efatura(data: bytes) -> bool:
    """Dosya UBL fatura XML'i mi (uzantıya değil içeriğe bakar)."""
    head = data[:_HEAD].lstrip(b"\xef\xbb\xbf \t\r\n")
    return head.startswith(b"<") and b"ubl:schema:xsd:Invoice-2" in head


def _text(el: ET.Element | None, path: str) -> str | None:
    if el is None:
        return None
    found = el.find(path, NS)
    value = (found.text or "").strip() if found is not None else ""
    return value or None


def _num(el: ET.Element | None, path: str) -> float | None:
    value = _text(el, path)
    if value is None:
        return None
    try:
        return round(float(value.replace(",", ".")), 4)
    except ValueError:
        return None


def _party_name(party: ET.Element | None) -> str | None:
    if party is None:
        return None
    name = _text(party, "cac:PartyName/cbc:Name")
    if name:
        return name
    first, last = _text(party, "cac:Person/cbc:FirstName"), _text(party, "cac:Person/cbc:FamilyName")
    return " ".join(p for p in (first, last) if p) or None


def _party_tax_id(party: ET.Element | None) -> str | None:
    if party is None:
        return None
    for ident in party.findall("cac:PartyIdentification/cbc:ID", NS):
        if (ident.get("schemeID") or "").upper() in ("VKN", "TCKN") and (ident.text or "").strip():
            return ident.text.strip()
    return None


def _s(value) -> StrField:
    return StrField(value=value, confidence=1.0)


def _n(value) -> NumField:
    return NumField(value=value, confidence=1.0)


def parse(data: bytes) -> EFatura:
    if not is_efatura(data):
        raise EFaturaError("Bu dosya bir e-Fatura (UBL-TR XML) değil.")
    if re.search(rb"<!(DOCTYPE|ENTITY)", data, re.IGNORECASE):
        raise EFaturaError("XML'de DOCTYPE/ENTITY tanımı var; güvenlik nedeniyle okunmadı.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise EFaturaError("XML okunamadı (bozuk dosya).") from exc
    if root.tag != f"{{{NS['inv']}}}Invoice":
        raise EFaturaError("XML bir fatura değil (kök öğe Invoice olmalı).")

    seller = root.find("cac:AccountingSupplierParty/cac:Party", NS)
    buyer = root.find("cac:AccountingCustomerParty/cac:Party", NS)
    totals = root.find("cac:LegalMonetaryTotal", NS)
    due = _text(root, "cac:PaymentMeans/cbc:PaymentDueDate") or _text(
        root, "cac:PaymentTerms/cbc:PaymentDueDate"
    )
    incoterms = None
    for term in root.findall("cac:Delivery/cac:DeliveryTerms/cbc:ID", NS):
        if (term.get("schemeID") or "").upper() == "INCOTERMS" and term.text:
            incoterms = term.text.strip()
    vat = sum(_num(t, "cbc:TaxAmount") or 0 for t in root.findall("cac:TaxTotal", NS))

    items: list[LineItem] = []
    rates: list[float | None] = []
    for line in root.findall("cac:InvoiceLine", NS):
        qty_el = line.find("cbc:InvoicedQuantity", NS)
        unit_code = (qty_el.get("unitCode") or "").upper() if qty_el is not None else ""
        items.append(
            LineItem(
                description=_s(_text(line, "cac:Item/cbc:Name") or _text(line, "cac:Item/cbc:Description")),
                hs_code=_s(_text(line, "cac:Delivery/cac:Shipment/cac:GoodsItem/cbc:RequiredCustomsID")),
                quantity=_n(_num(line, "cbc:InvoicedQuantity")),
                unit=_s(UNITS.get(unit_code, unit_code or None)),
                unit_price=_n(_num(line, "cac:Price/cbc:PriceAmount")),
                total=_n(_num(line, "cbc:LineExtensionAmount")),
            )
        )
        rates.append(_num(line, "cac:TaxTotal/cac:TaxSubtotal/cbc:Percent"))

    extraction = Extraction(
        document_type=_s("commercial_invoice"),
        document_number=_s(_text(root, "cbc:ID")),
        issue_date=_s(_text(root, "cbc:IssueDate")),
        seller_name=_s(_party_name(seller)),
        seller_tax_id=_s(_party_tax_id(seller)),
        buyer_name=_s(_party_name(buyer)),
        buyer_tax_id=_s(_party_tax_id(buyer)),
        currency=_s((_text(root, "cbc:DocumentCurrencyCode") or "").upper() or None),
        incoterms=_s(incoterms),
        items=items,
        gross_weight_kg=_n(None),
        net_weight_kg=_n(None),
        package_count=_n(None),
        subtotal=_n(_num(totals, "cbc:TaxExclusiveAmount") or _num(totals, "cbc:LineExtensionAmount")),
        vat_amount=_n(round(vat, 2)),
        # Fatura toplamı (KDV dahil). Tevkifatta ödenecek tutar bundan düşüktür; ayrıca saklanır.
        total_amount=_n(_num(totals, "cbc:TaxInclusiveAmount") or _num(totals, "cbc:PayableAmount")),
        payment_due_date=_s(due),
        shipping_from=_s(None),
        shipping_to=_s(None),
    )
    if not extraction.document_number.value or extraction.total_amount.value is None:
        raise EFaturaError("e-Fatura'da fatura numarası veya ödenecek tutar yok.")
    return EFatura(
        extraction=extraction,
        ettn=_text(root, "cbc:UUID"),
        profile=_text(root, "cbc:ProfileID"),
        invoice_type=_text(root, "cbc:InvoiceTypeCode"),
        vat_rates=rates,
        payable=_num(totals, "cbc:PayableAmount"),
        order_ref=_text(root, "cac:OrderReference/cbc:ID"),
    )
