"""Muhasebe programları için dışa aktarma (Logo, Mikro, Luca, Netsis ...): fatura kalemi başına bir satır.

Bu programların "Excel'den fatura aktarma" ekranları kalem bazlı tablo bekler; fatura bilgileri (no, tarih,
cari VKN, toplamlar) her satırda tekrarlanır. Sütun adları Türkçedir; programın aktarma ekranında
sütunlar bir kez eşleştirilir. Yalnızca onaylanmış faturalar (proforma ve çeki listesi hariç) aktarılır.

- Excel: tarih ve tutarlar gerçek tarih/sayı hücresidir.
- CSV: Türkçe Excel'in doğrudan açtığı biçim (``;`` ayraç, ondalık virgül, GG.AA.YYYY, UTF-8 BOM).

KDV oranı: e-Fatura'da her kalemin kendi oranı dosyadan gelir. PDF faturada kalem oranı yoktur; faturanın
KDV / ara toplam oranı bilinen bir orana (ör. %20) denk geliyorsa o kullanılır, gelmiyorsa boş bırakılır.
"""

from __future__ import annotations

import csv
import io
from datetime import date

from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import EXPORTABLE, Document
from .doctypes import REGISTRY
from .exports import _write, safe_cell
from .schemas import ValidatedDocument
from .service import einvoice_info
from .validation import PLAUSIBLE_VAT_RATES

COLUMNS = [
    "Fatura No", "Fatura Tarihi", "Vade Tarihi", "Kaynak", "ETTN", "Senaryo", "Fatura Tipi",
    "Cari Unvan", "Cari VKN/TCKN", "Alıcı", "Alıcı VKN/TCKN", "Para Birimi",
    "Sıra", "Açıklama", "GTİP", "Miktar", "Birim", "Birim Fiyat", "Tutar (KDV Hariç)", "KDV Oranı (%)",
    "KDV Tutarı", "Satır Toplamı (KDV Dahil)", "Fatura Ara Toplam", "Fatura KDV", "Fatura Toplam",
    "Ödenecek Tutar", "Panel No",
]  # fmt: skip
MONEY_COLS = {
    "Birim Fiyat", "Tutar (KDV Hariç)", "KDV Tutarı", "Satır Toplamı (KDV Dahil)", "Fatura Ara Toplam",
    "Fatura KDV", "Fatura Toplam", "Ödenecek Tutar",
}  # fmt: skip
DATE_COLS = {"Fatura Tarihi", "Vade Tarihi"}
NOT_ACCOUNTING = {"proforma_invoice"}  # ön fatura muhasebeleşmez


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _doc_rate(sub: float | None, vat: float | None) -> float | None:
    if not sub or vat is None:
        return None
    rate = vat / sub * 100
    return next((float(r) for r in PLAUSIBLE_VAT_RATES if abs(rate - r) <= 0.6), None)


def is_accounting_invoice(doc: Document) -> bool:
    type_def = REGISTRY.get(doc.doc_type)
    return bool(type_def and type_def.totals_check) and doc.doc_type not in NOT_ACCOUNTING


def accounting_documents(
    session: Session, start: date | None = None, end: date | None = None
) -> list[Document]:
    docs = session.scalars(select(Document).where(Document.status.in_(EXPORTABLE)).order_by(Document.id))
    out = []
    for d in docs:
        if not is_accounting_invoice(d):
            continue
        issued = _date(d.issue_date)
        if (start or end) and issued is None:
            continue  # tarih aralığı istendiyse tarihsiz fatura dahil edilmez
        if (start and issued < start) or (end and issued > end):
            continue
        out.append(d)
    return out


def rows(session: Session, start: date | None = None, end: date | None = None) -> list[list]:
    """Kalem başına bir satır (kalemsiz faturada tek satır); değerler ham (tarih/sayı) tiptedir."""
    out: list[list] = []
    for d in accounting_documents(session, start, end):
        ex = ValidatedDocument.model_validate_json(d.validated_json).extraction
        einv = einvoice_info(d) or {}
        line_rates = einv.get("vat_rates") or []
        doc_rate = _doc_rate(ex.subtotal.value, ex.vat_amount.value)
        head = [
            ex.document_number.value, _date(ex.issue_date.value), _date(ex.payment_due_date.value),
            "e-Fatura" if d.source == "efatura" else "PDF", einv.get("ettn"), einv.get("profile"),
            einv.get("invoice_type"), ex.seller_name.value, ex.seller_tax_id.value, ex.buyer_name.value,
            ex.buyer_tax_id.value, ex.currency.value,
        ]  # fmt: skip
        tail = [
            ex.subtotal.value,
            ex.vat_amount.value,
            ex.total_amount.value,
            einv.get("payable") if einv.get("payable") is not None else ex.total_amount.value,
            d.id,
        ]
        if not ex.items:
            out.append(head + [None] * 10 + tail)
            continue
        for i, it in enumerate(ex.items):
            rate = line_rates[i] if i < len(line_rates) and line_rates[i] is not None else doc_rate
            amount = it.total.value
            vat = round(amount * rate / 100, 2) if amount is not None and rate is not None else None
            gross = round(amount + vat, 2) if vat is not None else None
            out.append(
                head
                + [i + 1, it.description.value, it.hs_code.value, it.quantity.value, it.unit.value,
                   it.unit_price.value, amount, rate, vat, gross]
                + tail
            )  # fmt: skip
    return out


def build_xlsx(session: Session, start: date | None = None, end: date | None = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Muhasebe Aktarımı"
    data = [[safe_cell(v) for v in r] for r in rows(session, start, end)]
    _write(ws, COLUMNS, data, money_cols=MONEY_COLS, date_cols=DATE_COLS)
    for letter_idx, name in enumerate(COLUMNS, 1):
        if name in ("Miktar", "KDV Oranı (%)"):
            for cell in ws.iter_cols(min_col=letter_idx, max_col=letter_idx, min_row=2):
                for c in cell:
                    c.number_format = "0.####"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _tr(value) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        text = f"{value:.4f}".rstrip("0").rstrip(".") if value != int(value) else f"{int(value)}"
        return text.replace(".", ",")
    return str(safe_cell(value))


def build_csv(session: Session, start: date | None = None, end: date | None = None) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(COLUMNS)
    for r in rows(session, start, end):
        writer.writerow([_tr(v) for v in r])
    return buf.getvalue().encode("utf-8-sig")
