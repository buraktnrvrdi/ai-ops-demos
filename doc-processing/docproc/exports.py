"""Excel and CSV export."""

from __future__ import annotations

import csv
import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import EXPORTABLE, FAILED, PENDING, Document
from .edits import FIELD_LABELS
from .schemas import ValidatedDocument

DOC_COLUMNS = [
    ("ID", "id"), ("Dosya", "filename"), ("Belge türü", "doc_type"), ("Belge no", "document_number"),
    ("Tarih", "issue_date"), ("Satıcı", "seller_name"), ("Para birimi", "currency"),
    ("Genel toplam", "total_amount"), ("Durum", "status"), ("Güven", "overall_confidence"),
    ("Kaynak", "source_ref"),
]  # fmt: skip
ITEM_COLUMNS = [
    "Belge no",
    "Satıcı",
    "Sıra",
    "Açıklama",
    "GTİP",
    "Miktar",
    "Birim",
    "Birim fiyat",
    "Tutar",
]
REVIEW_COLUMNS = ["ID", "Dosya", "Durum", "Güven", "Alan", "Sorun / Neden"]
MONEY = "#,##0.00"


def safe_cell(value):
    """Neutralise spreadsheet formula injection from document-derived text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _as_date(value: str | None):
    try:
        return date.fromisoformat(value) if value else value
    except ValueError:
        return value


def exportable_documents(session: Session) -> list[Document]:
    stmt = select(Document).where(Document.status.in_(EXPORTABLE)).order_by(Document.id)
    return list(session.scalars(stmt))


def build_xlsx(session: Session) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Belgeler"
    docs = exportable_documents(session)
    _write(ws, [c[0] for c in DOC_COLUMNS], [
        [_as_date(getattr(d, a)) if a == "issue_date" else safe_cell(getattr(d, a)) for _, a in DOC_COLUMNS]
        for d in docs
    ], money_cols={"Genel toplam"}, pct_cols={"Güven"}, date_cols={"Tarih"})  # fmt: skip

    items = wb.create_sheet("Kalemler")
    rows = [
        [safe_cell(d.document_number), safe_cell(d.seller_name), it.position, safe_cell(it.description),
         safe_cell(it.hs_code), it.quantity, safe_cell(it.unit), it.unit_price, it.total]
        for d in docs for it in d.items
    ]  # fmt: skip
    _write(items, ITEM_COLUMNS, rows, money_cols={"Birim fiyat", "Tutar"})

    review = wb.create_sheet("İnceleme Gerekenler")
    pending = session.scalars(
        select(Document).where(Document.status.in_((PENDING, FAILED))).order_by(Document.id)
    )
    rrows = []
    for d in pending:
        if d.status == FAILED:
            rrows.append([d.id, safe_cell(d.filename), d.status, None, "-", safe_cell(d.error)])
            continue
        v = ValidatedDocument.model_validate_json(d.validated_json)
        reasons: dict[str, list[str]] = {}
        for iss in v.issues:
            reasons.setdefault(iss.field, []).append(iss.message)
        for f in v.review_fields:
            reasons.setdefault(f, ["Düşük güven"])
        for f, msgs in reasons.items():
            label = FIELD_LABELS.get(f, f)
            rrows.append(
                [
                    d.id,
                    safe_cell(d.filename),
                    d.status,
                    d.overall_confidence,
                    label,
                    "; ".join(msgs),
                ]
            )
    _write(review, REVIEW_COLUMNS, rrows, pct_cols={"Güven"})

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _write(ws, headers, rows, money_cols=(), pct_cols=(), date_cols=()):
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in rows:
        ws.append(row)
    for idx, name in enumerate(headers, 1):
        letter = get_column_letter(idx)
        width = max(
            [len(str(name))] + [len(str(r[idx - 1])) for r in rows if r[idx - 1] is not None]
        )
        ws.column_dimensions[letter].width = min(max(width + 2, 10), 50)
        fmt = (
            MONEY
            if name in money_cols
            else "0%"
            if name in pct_cols
            else "yyyy-mm-dd"
            if name in date_cols
            else None
        )
        if fmt:
            for cell in ws[letter][1:]:
                cell.number_format = fmt
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions


def build_csv(session: Session) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([c[0] for c in DOC_COLUMNS])
    for d in exportable_documents(session):
        writer.writerow([safe_cell(getattr(d, a)) for _, a in DOC_COLUMNS])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel opens Turkish characters correctly
