# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Satın alma siparişleri ve gelen faturanın siparişle karşılaştırılması.

Siparişler ERP'den Excel/CSV ile içe aktarılır (sipariş satırı başına bir satır). Fatura gelince:

1. Hangi sipariş? e-Fatura'da sipariş numarası yazıyorsa (``OrderReference``) o sipariş; yoksa aynı
   tedarikçinin siparişleri arasında kalemleri en çok tutan sipariş.
2. Her kalem siparişteki satırla karşılaştırılır: birim fiyat farkı, sipariş edilenden fazla
   faturalanan miktar (daha önceki faturalar dahil) ve siparişte olmayan kalem incelemeye düşer.

Tedarikçinin hiç siparişi yoksa karşılaştırma yapılmaz (sipariş kullanmayan firmalar etkilenmez).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import products
from .companies import Match, clean_tax_id, core_key, keys_of, normalize
from .db import EXPORTABLE, FAILED, PENDING, REJECTED, Document, LineItemRow, OrderLine, PurchaseOrder
from .schemas import Extraction, Issue

PRICE_TOLERANCE = 0.005  # birim fiyatta %0,5'e kadar fark yuvarlama sayılır
MAX_ROWS = 20_000

# Başlık adları (normalize edilmiş) -> alan. ERP'lerin farklı adlandırmalarını tanır.
HEADERS = {
    "order_no": ("siparis no", "siparis numarasi", "siparis", "po", "po no", "order no", "order number", "belge no"),
    "order_date": ("tarih", "siparis tarihi", "order date", "date"),
    "supplier_name": ("tedarikci", "tedarikci adi", "firma", "firma adi", "cari", "cari unvan", "cari adi",
                      "satici", "unvan", "supplier", "vendor"),
    "supplier_tax_id": ("vkn", "vergi no", "vergi numarasi", "tedarikci vkn", "cari vkn", "vkn tckn",
                        "cari vkn tckn", "tax id"),
    "product_code": ("urun kodu", "stok kodu", "malzeme kodu", "kod", "product code", "sku", "item code"),
    "description": ("urun", "urun adi", "aciklama", "malzeme", "malzeme adi", "stok adi", "kalem",
                    "description", "product", "item"),
    "quantity": ("miktar", "adet", "siparis miktari", "quantity", "qty"),
    "unit": ("birim", "olcu birimi", "unit"),
    "unit_price": ("birim fiyat", "fiyat", "birim fiyati", "unit price", "price"),
    "currency": ("para birimi", "doviz", "doviz cinsi", "currency"),
}  # fmt: skip
REQUIRED = ("order_no", "description", "quantity")
LABELS = {"order_no": "Sipariş No", "description": "Ürün", "quantity": "Miktar"}
SAMPLE_CSV = (
    "Sipariş No;Sipariş Tarihi;Tedarikçi;VKN;Ürün Kodu;Ürün;Miktar;Birim;Birim Fiyat;Para Birimi\n"
    "PO-2026-001;01.12.2026;Ege Zeytin Ürünleri San. Ltd. Şti.;1234567890;ZY-5;"
    "Natürel Sızma Zeytinyağı 5 lt;100;adet;450,00;TRY\n"
    "PO-2026-001;01.12.2026;Ege Zeytin Ürünleri San. Ltd. Şti.;1234567890;ZT-GS;"
    "Gemlik Siyah Zeytin;200;kg;120,00;TRY\n"
)


class OrderError(ValueError):
    pass


# -- içe aktarma -----------------------------------------------------------------------------------------------
def _number(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        return float(value)
    s = re.sub(r"[^\d,.\-]", "", str(value))
    if "," in s and "." in s:  # 1.234,50 ya da 1,234.50: son ayraç ondalıktır
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError as exc:
        raise OrderError(f"sayı okunamadı: {value!r}") from exc


def _date(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    raise OrderError(f"tarih okunamadı: {value!r} (GG.AA.YYYY bekleniyor)")


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Excel'de sayı olarak tutulan sipariş/VKN numarası
    s = str(value).strip()
    return s or None


def _rows_from_file(data: bytes, filename: str) -> list[list]:
    if filename.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        from openpyxl import load_workbook

        try:
            ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        except Exception as exc:  # noqa: BLE001 - bozuk dosya kullanıcıya anlaşılır mesajla döner
            raise OrderError("Excel dosyası okunamadı.") from exc
        return [list(r) for r in ws.iter_rows(values_only=True)]
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:4000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    return list(csv.reader(io.StringIO(text), delimiter=delim))


def _columns(header: list) -> dict[str, int]:
    cols: dict[str, int] = {}
    for idx, cell in enumerate(header):
        name = normalize(str(cell) if cell is not None else "")
        for target, names in HEADERS.items():
            if name in names and target not in cols:
                cols[target] = idx
                break
    missing = [LABELS[c] for c in REQUIRED if c not in cols]
    if missing:
        raise OrderError(
            "İlk satırda şu sütun başlıkları bulunamadı: " + ", ".join(missing) + ". Örnek dosyaya bakın."
        )
    return cols


def import_file(session: Session, data: bytes, filename: str = "") -> tuple[int, int, list[str]]:
    """Siparişleri içe aktarır. Dönüş: (eklenen sipariş, eklenen satır, sorunlar).

    Zaten kayıtlı sipariş numaraları atlanır (değiştirmek için önce silinmeli).
    """
    rows = _rows_from_file(data, filename)
    rows = [r for r in rows if any(c not in (None, "") for c in r)]
    if not rows:
        raise OrderError("Dosya boş.")
    cols = _columns(rows[0])

    def cell(row: list, name: str):
        idx = cols.get(name)
        return row[idx] if idx is not None and idx < len(row) else None

    existing = set(session.scalars(select(PurchaseOrder.order_no)))
    new_orders: dict[str, PurchaseOrder] = {}
    skipped: set[str] = set()
    lines, problems = 0, []
    for i, row in enumerate(rows[1:], 2):
        if i > MAX_ROWS:
            problems.append(f"En fazla {MAX_ROWS} satır okunur.")
            break
        try:
            no = _text(cell(row, "order_no"))
            desc = _text(cell(row, "description"))
            qty = _number(cell(row, "quantity"))
            if not no or not desc or qty is None:
                raise OrderError("sipariş no, ürün ve miktar dolu olmalı")
            if no in existing:
                skipped.add(no)
                continue
            order = new_orders.get(no)
            if order is None:
                order = PurchaseOrder(
                    order_no=no,
                    order_date=_date(cell(row, "order_date")),
                    supplier_name=_text(cell(row, "supplier_name")),
                    supplier_tax_id=clean_tax_id(_text(cell(row, "supplier_tax_id"))),
                    currency=(_text(cell(row, "currency")) or "TRY").upper()[:3],
                )
                new_orders[no] = order
                session.add(order)
            order.lines.append(
                OrderLine(
                    position=len(order.lines) + 1,
                    product_code=_text(cell(row, "product_code")),
                    description=desc,
                    quantity=qty,
                    unit=_text(cell(row, "unit")),
                    unit_price=_number(cell(row, "unit_price")),
                )
            )
            lines += 1
        except OrderError as exc:
            problems.append(f"{i}. satır: {exc}")
    if skipped:
        problems.insert(0, f"Zaten kayıtlı olduğu için atlandı: {', '.join(sorted(skipped)[:5])}"
                        + (f" (+{len(skipped) - 5})" if len(skipped) > 5 else ""))  # fmt: skip
    session.flush()
    return len(new_orders), lines, problems


def delete(session: Session, order: PurchaseOrder) -> None:
    ids = [ln.id for ln in order.lines]
    if ids:
        for row in session.scalars(select(LineItemRow).where(LineItemRow.order_line_id.in_(ids))):
            row.order_line_id = None
    session.delete(order)


# -- durum -----------------------------------------------------------------------------------------------------
def invoiced_quantities(
    session: Session, line_ids: list[int], exclude_doc: int | None = None, approved_only: bool = False
) -> dict[int, float]:
    """Sipariş satırı başına faturalanmış miktar.

    Karşılaştırmada incelemedeki faturalar da sayılır (aynı anda gelen iki fatura birbirini yakalasın);
    sipariş durumunda (``approved_only``) yalnızca onaylananlar sayılır.
    """
    if not line_ids:
        return {}
    stmt = (
        select(LineItemRow.order_line_id, func.sum(LineItemRow.quantity))
        .join(Document, Document.id == LineItemRow.document_id)
        .where(LineItemRow.order_line_id.in_(line_ids))
        .where(
            Document.status.in_(EXPORTABLE) if approved_only else Document.status.not_in((REJECTED, FAILED))
        )
        .group_by(LineItemRow.order_line_id)
    )
    if exclude_doc is not None:
        stmt = stmt.where(Document.id != exclude_doc)
    return {lid: float(q or 0) for lid, q in session.execute(stmt).all()}


def listing(session: Session) -> list[dict]:
    orders = list(session.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())))
    invoiced = invoiced_quantities(session, [ln.id for o in orders for ln in o.lines], approved_only=True)
    docs: dict[str, list[dict]] = {}
    for no, did, status in session.execute(
        select(Document.order_no, Document.id, Document.status).where(
            Document.order_no.is_not(None), Document.status.not_in((REJECTED, FAILED))
        )
    ):
        docs.setdefault(no, []).append({"id": did, "pending": status == PENDING})
    out = []
    for o in orders:
        lines = [{"l": ln, "invoiced": invoiced.get(ln.id, 0.0)} for ln in o.lines]
        done = sum(1 for x in lines if x["invoiced"] >= x["l"].quantity - 1e-9)
        status = (
            "tamam"
            if lines and done == len(lines)
            else "kismen"
            if any(x["invoiced"] for x in lines)
            else "acik"
        )
        total = sum((ln.unit_price or 0) * ln.quantity for ln in o.lines)
        out.append(
            {"o": o, "lines": lines, "status": status, "total": total, "docs": docs.get(o.order_no, [])}
        )
    return out


# -- karşılaştırma ---------------------------------------------------------------------------------------------
@dataclass
class OrderCheck:
    order: PurchaseOrder | None = None
    line_ids: list[int | None] = field(default_factory=list)  # fatura kalemi başına eşleşen satır
    issues: list[Issue] = field(default_factory=list)


def _supplier_orders(session: Session, ex: Extraction, m: Match | None) -> list[PurchaseOrder]:
    tax = clean_tax_id(ex.seller_tax_id.value)
    names = keys_of(m.company) if m else set()
    names.add(core_key(ex.seller_name.value))
    names.discard("")
    out = []
    for o in session.scalars(select(PurchaseOrder)):
        if (
            (tax and o.supplier_tax_id == tax)
            or (m and m.company.tax_id and o.supplier_tax_id == m.company.tax_id)
            or (o.supplier_name and core_key(o.supplier_name) in names)
        ):
            out.append(o)
    return out


def _assign(order: PurchaseOrder, ex: Extraction) -> list[OrderLine | None]:
    """Her fatura kalemine siparişteki en benzer (henüz kullanılmamış) satır."""
    used: set[int] = set()
    out: list[OrderLine | None] = []
    for it in ex.items:
        desc = it.description.value
        best, best_score = None, 0.0
        for ln in order.lines:
            if ln.id in used:
                continue
            if ln.product_code and desc and products.key(ln.product_code) in products.key(desc):
                score = 1.0
            else:
                score = products.similarity(ln.description, desc)
            if score >= products.SIMILAR_MIN and score > best_score:
                best, best_score = ln, score
        if best is not None:
            used.add(best.id)
        out.append(best)
    return out


def _qty(value: float) -> str:
    return (f"{value:.3f}".rstrip("0").rstrip(".")).replace(".", ",")


def check(
    session: Session, doc: Document, ex: Extraction, m: Match | None, order_ref: str | None = None
) -> OrderCheck:
    result = OrderCheck(line_ids=[None] * len(ex.items))
    if order_ref:
        candidates = [
            o
            for o in session.scalars(select(PurchaseOrder))
            if products.key(o.order_no) == products.key(order_ref)
        ]
        if not candidates:
            result.issues.append(
                Issue(code="order_not_found", field="order",
                      message=f"Faturadaki sipariş numarası ({order_ref}) kayıtlı siparişlerde yok.")
            )  # fmt: skip
            return result
    else:
        candidates = _supplier_orders(session, ex, m)
        if not candidates or not ex.items:
            return result

    scored = []
    for o in candidates:
        assigned = _assign(o, ex)
        ids = [ln.id for ln in o.lines]
        left = invoiced_quantities(session, ids, exclude_doc=doc.id)
        open_lines = sum(1 for ln in o.lines if left.get(ln.id, 0) < ln.quantity - 1e-9)
        scored.append((sum(1 for a in assigned if a), open_lines > 0, o.order_date or "", o.id, o, assigned))
    scored.sort(key=lambda s: s[:4], reverse=True)
    matched, _, _, _, order, assigned = scored[0]
    if not matched and not order_ref:
        result.issues.append(
            Issue(code="order_unmatched", field="order",
                  message=f"Bu tedarikçinin {len(candidates)} kayıtlı siparişi var ama faturadaki kalemler "
                          "hiçbirinde bulunamadı.")
        )  # fmt: skip
        return result

    result.order = order
    result.line_ids = [ln.id if ln else None for ln in assigned]
    no, cur = order.order_no, ex.currency.value
    if cur and order.currency and cur.upper() != order.currency.upper():
        result.issues.append(
            Issue(code="order_currency", field="currency",
                  message=f"Sipariş {no} {order.currency} para birimiyle verilmiş, fatura {cur}.")
        )  # fmt: skip
    before = invoiced_quantities(session, [ln.id for ln in order.lines], exclude_doc=doc.id)
    for i, (it, ln) in enumerate(zip(ex.items, assigned, strict=True)):
        if ln is None:
            result.issues.append(
                Issue(code="order_item_missing", field=f"items[{i}].description",
                      message=f"Sipariş {no} içinde bu kalem yok: {it.description.value or '—'}.")
            )  # fmt: skip
            continue
        price = it.unit_price.value
        if price is not None and ln.unit_price:
            diff = price - ln.unit_price
            if abs(diff) > max(0.01, ln.unit_price * PRICE_TOLERANCE):
                result.issues.append(
                    Issue(code="order_price_mismatch", field=f"items[{i}].unit_price",
                          message=f"Sipariş {no}: {ln.description} birim fiyatı {products.money(ln.unit_price, cur)}, "
                                  f"faturada {products.money(price, cur)} ({products.pct(diff / ln.unit_price * 100)}).")
                )  # fmt: skip
        qty = it.quantity.value
        if qty is not None and products.units_compatible(ln.unit, it.unit.value):
            prev = before.get(ln.id, 0.0)
            if prev + qty > ln.quantity + 1e-6:
                unit = f" {ln.unit}" if ln.unit else ""
                prev_txt = f", daha önce faturalanan {_qty(prev)}{unit}" if prev else ""
                result.issues.append(
                    Issue(code="order_qty_exceeded", field=f"items[{i}].quantity",
                          message=f"Sipariş {no}: {ln.description} için sipariş edilen {_qty(ln.quantity)}{unit}"
                                  f"{prev_txt}, bu faturada {_qty(qty)}{unit}; "
                                  f"{_qty(prev + qty - ln.quantity)}{unit} fazla.")
                )  # fmt: skip
    return result
