"""Pydantic şemaları: LLM'den beklenen çıktı ve işleme hattının ürettiği sonuç.

LLM çıktısında her alan ``value`` + ``confidence`` taşır. Sağlayıcı tarafındaki katı yapılandırılmış
çıktılarla uyumlu olması için tüm alanlar zorunludur (değer null olabilir).
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class DocType(StrEnum):
    COMMERCIAL_INVOICE = "commercial_invoice"
    PACKING_LIST = "packing_list"
    PROFORMA_INVOICE = "proforma_invoice"


class StrField(BaseModel):
    value: str | None
    confidence: float = Field(ge=0.0, le=1.0)


class NumField(BaseModel):
    value: float | None
    confidence: float = Field(ge=0.0, le=1.0)


class LineItem(BaseModel):
    description: StrField
    hs_code: StrField
    quantity: NumField
    unit: StrField
    unit_price: NumField
    total: NumField


class Extraction(BaseModel):
    """LLM'den istenen yapılandırılmış sonuç (belge başına bir tane)."""

    document_type: StrField  # commercial_invoice | packing_list | proforma_invoice
    document_number: StrField
    issue_date: StrField  # ISO 8601, YYYY-MM-DD
    seller_name: StrField
    seller_tax_id: StrField
    buyer_name: StrField
    buyer_tax_id: StrField
    currency: StrField  # ISO 4217
    incoterms: StrField
    items: list[LineItem]
    gross_weight_kg: NumField
    net_weight_kg: NumField
    package_count: NumField
    subtotal: NumField
    vat_amount: NumField
    total_amount: NumField
    payment_due_date: StrField  # ISO 8601
    shipping_from: StrField
    shipping_to: StrField


SCALAR_FIELDS = [
    name for name in Extraction.model_fields if name != "items"
]  # tek tek doğrulanan ve incelenen alanlar


class Issue(BaseModel):
    """Bir doğrulama sorunu. ``field``: skaler alan adı veya ``items[i].<ad>``."""

    code: str
    field: str
    message: str  # Türkçe, inceleme ekranında gösterilir


class ValidatedDocument(BaseModel):
    """Kural tabanlı doğrulama sonrası çıkarım: güvenler ayarlandı, sorunlar listelendi."""

    extraction: Extraction
    issues: list[Issue]
    review_fields: list[str]  # bir insanın bakması gereken alanlar
    overall_confidence: float
    needs_review: bool
