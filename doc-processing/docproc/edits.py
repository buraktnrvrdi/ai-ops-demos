"""Bir Extraction'a insan düzeltmelerini uygular (PATCH /fields ve inceleme ekranı kullanır)."""

from __future__ import annotations

import re

from .schemas import SCALAR_FIELDS, Extraction, LineItem, NumField

_ITEM_KEY = re.compile(r"^items\[(\d+)\]\.(\w+)$")

FIELD_LABELS = {
    "document_type": "Belge türü",
    "document_number": "Belge no",
    "issue_date": "Belge tarihi",
    "payment_due_date": "Ödeme vadesi",
    "incoterms": "Incoterms",
    "currency": "Para birimi",
    "seller_name": "Satıcı",
    "seller_tax_id": "Satıcı vergi no",
    "buyer_name": "Alıcı",
    "buyer_tax_id": "Alıcı vergi no",
    "shipping_from": "Yükleme limanı",
    "shipping_to": "Varış limanı",
    "package_count": "Koli sayısı",
    "gross_weight_kg": "Brüt ağırlık (kg)",
    "net_weight_kg": "Net ağırlık (kg)",
    "subtotal": "Ara toplam",
    "vat_amount": "KDV tutarı",
    "total_amount": "Genel toplam",
}
ITEM_LABELS = {
    "description": "Açıklama",
    "hs_code": "GTİP",
    "quantity": "Miktar",
    "unit": "Birim",
    "unit_price": "Birim fiyat",
    "total": "Tutar",
}


class EditError(ValueError):
    pass


def format_value(value: str | float | None) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _parse_number(raw: str) -> float:
    s = raw.strip().replace(" ", "")
    if "," in s and "." not in s:
        s = s.replace(",", ".")  # "12,5" kabul edilir; binlik ayraçlar desteklenmez
    try:
        return float(s)
    except ValueError as exc:
        raise EditError(f"Geçersiz sayı: {raw!r}") from exc


def _locate(ex: Extraction, key: str):
    if key in SCALAR_FIELDS:
        return getattr(ex, key)
    m = _ITEM_KEY.match(key)
    if m:
        idx, sub = int(m.group(1)), m.group(2)
        if idx >= len(ex.items) or sub not in LineItem.model_fields:
            raise EditError(f"Bilinmeyen kalem alanı: {key}")
        return getattr(ex.items[idx], sub)
    raise EditError(f"Bilinmeyen alan: {key}")


def apply_changes(ex: Extraction, changes: dict[str, str | float | None]) -> list[tuple[str, str, str]]:
    """``ex`` nesnesini yerinde değiştirir; gerçekten değişen değerler için [(alan, eski, yeni)] döndürür.

    Düzeltilen alanların güveni 1.0 olur (bir insan doğruladı). Hatalı girdide hiçbir şeyi değiştirmeden
    EditError fırlatır.
    """
    staged = []
    for key, raw in changes.items():
        field = _locate(ex, key)
        text = None if raw is None else str(raw).strip()
        if text == "":
            text = None
        if isinstance(field, NumField):
            new = None if text is None else _parse_number(text)
        else:
            new = text
        if new != field.value:
            staged.append((key, field, new))
    applied = []
    for key, field, new in staged:
        applied.append((key, format_value(field.value), format_value(new)))
        field.value = new
        field.confidence = 1.0
    return applied
