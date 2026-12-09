"""Kullanıcıya gösterilen Türkçe etiketler."""

DOC_TYPE_LABELS = {
    "commercial_invoice": "Ticari fatura",
    "proforma_invoice": "Proforma fatura",
    "packing_list": "Packing list",
}


def doc_type_label(value: str | None) -> str:
    return DOC_TYPE_LABELS.get(value or "", value or "—")
