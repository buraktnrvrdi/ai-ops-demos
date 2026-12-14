"""Fiyat geçmişi: aynı tedarikçinin aynı ürünü önceki faturaya göre belirgin pahalı geldiyse uyarır.

Önceki fiyat, bu belgeden ÖNCE işlenmiş, onaylanmış (veya otomatik onaylı) ve aynı para birimindeki
faturalardan alınır; en son fatura esas alınır. Artış eşiği ``PRICE_ALERT_PCT`` ayarıyla belirlenir
(varsayılan %10; 0 = kapalı). Fiyat düşüşü uyarı değildir.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import products
from .companies import Match, core_key
from .db import EXPORTABLE, Document, LineItemRow
from .doctypes import REGISTRY
from .schemas import Extraction, Issue

NOT_PRICED = {"proforma_invoice"}  # ön fatura bir teklif sayılır, fiyat geçmişine girmez


@dataclass
class PricePoint:
    doc_id: int
    document_number: str | None
    issue_date: str | None
    description: str | None
    unit: str | None
    unit_price: float


def is_priced(doc_type: str | None) -> bool:
    type_def = REGISTRY.get(doc_type)
    return bool(type_def and type_def.totals_check) and doc_type not in NOT_PRICED


def _supplier_docs(session: Session, doc: Document, ex: Extraction, m: Match | None) -> list[Document]:
    stmt = select(Document).where(
        Document.id < doc.id, Document.status.in_(EXPORTABLE), Document.currency == ex.currency.value
    )
    if m is not None:
        return list(session.scalars(stmt.where(Document.company_id == m.company.id)))
    seller = core_key(ex.seller_name.value)
    if not seller:
        return []
    return [
        d
        for d in session.scalars(stmt.where(Document.seller_name.is_not(None)))
        if core_key(d.seller_name) == seller
    ]


def history(session: Session, doc: Document, ex: Extraction, m: Match | None) -> list[PricePoint]:
    """Tedarikçinin önceki fatura kalemleri, en yeniden eskiye."""
    docs = [d for d in _supplier_docs(session, doc, ex, m) if is_priced(d.doc_type)]
    if not docs:
        return []
    by_id = {d.id: d for d in docs}
    rows = session.scalars(
        select(LineItemRow).where(LineItemRow.document_id.in_(by_id), LineItemRow.unit_price.is_not(None))
    )
    points = [
        PricePoint(r.document_id, by_id[r.document_id].document_number, by_id[r.document_id].issue_date,
                   r.description, r.unit, r.unit_price)
        for r in rows
    ]  # fmt: skip
    points.sort(key=lambda p: (p.issue_date or "", p.doc_id), reverse=True)
    return points


def last_price(points: list[PricePoint], description: str | None, unit: str | None) -> PricePoint | None:
    return next(
        (
            p
            for p in points
            if products.same(p.description, description) and products.units_compatible(p.unit, unit)
        ),
        None,
    )


def issues_for(
    session: Session, doc: Document, ex: Extraction, m: Match | None, threshold_pct: float
) -> list[Issue]:
    if threshold_pct <= 0 or not is_priced(ex.document_type.value) or not ex.items:
        return []
    points = history(session, doc, ex, m)
    if not points:
        return []
    out = []
    for i, it in enumerate(ex.items):
        price = it.unit_price.value
        prev = last_price(points, it.description.value, it.unit.value) if price is not None else None
        if prev is None or prev.unit_price <= 0:
            continue
        change = (price - prev.unit_price) / prev.unit_price * 100
        if change > threshold_pct + 1e-9:
            cur = ex.currency.value
            ref = f"#{prev.doc_id}" + (f" {prev.document_number}" if prev.document_number else "")
            when = f", {_tr_date(prev.issue_date)}" if prev.issue_date else ""
            out.append(
                Issue(
                    code="price_increase",
                    field=f"items[{i}].unit_price",
                    message=(
                        f"Fiyat artışı ({products.pct(change)}): {it.description.value or 'kalem'} "
                        f"son faturada ({ref}{when}) {products.money(prev.unit_price, cur)}, bu faturada "
                        f"{products.money(price, cur)}."
                    ),
                )
            )
    return out


def _tr_date(iso: str) -> str:
    parts = iso.split("-")
    return ".".join(reversed(parts)) if len(parts) == 3 else iso
