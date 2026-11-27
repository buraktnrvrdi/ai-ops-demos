"""Pydantic schemas: what the LLM must return, and what the pipeline produces.

LLM output uses ``value`` + ``confidence`` per field. All fields are required (nullable value)
so the schema is compatible with provider-side strict structured outputs.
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
    """Structured result requested from the LLM (one per document)."""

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
]  # fields validated and reviewed one by one


class Issue(BaseModel):
    """A validation problem. ``field`` is a scalar field name or ``items[i].<name>``."""

    code: str
    field: str
    message: str  # Turkish, shown on the review screen


class ValidatedDocument(BaseModel):
    """Extraction after rule-based validation: confidences adjusted, issues listed."""

    extraction: Extraction
    issues: list[Issue]
    review_fields: list[str]  # fields a human must look at
    overall_confidence: float
    needs_review: bool
