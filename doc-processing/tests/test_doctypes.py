"""Ayar dosyasıyla belge türü ekleme (kod yazmadan)."""

from pathlib import Path

import pytest

from docproc import doctypes
from docproc.doctypes import REGISTRY, DocTypeConfigError, parse
from docproc.extract import system_prompt
from docproc.schemas import Extraction, NumField, StrField
from docproc.validation import validate

EXAMPLE = Path(__file__).resolve().parents[1] / "belge_turleri.example.toml"


@pytest.fixture
def custom_types():
    REGISTRY.load(EXAMPLE)
    yield REGISTRY
    REGISTRY.load(None)


def _ex(doc_type: str, **values) -> Extraction:
    data = {}
    for name, field in Extraction.model_fields.items():
        if name == "items":
            continue
        num = field.annotation is NumField or "NumField" in str(field.annotation)
        v = values.get(name)
        data[name] = (NumField if num else StrField)(value=v, confidence=0.95 if v is not None else 0.0)
    data["document_type"] = StrField(value=doc_type, confidence=0.95)
    data["items"] = []
    return Extraction(**data)


def test_example_file_adds_three_types_and_keeps_builtins(custom_types):
    codes = [d.code for d in custom_types.types]
    assert codes[:3] == ["commercial_invoice", "proforma_invoice", "packing_list"]
    assert {"purchase_order", "delivery_note", "customs_declaration"} <= set(codes)
    assert custom_types.label("delivery_note") == "İrsaliye"
    assert custom_types.label("delivery_note", "en") == "Delivery note"


def test_new_type_goes_into_the_model_prompt(custom_types):
    prompt = system_prompt()
    assert "purchase_order" in prompt and "customs_declaration" in prompt


def test_required_fields_of_new_type_are_enforced(custom_types):
    v = validate(
        _ex(
            "delivery_note", document_number="IRS-1", issue_date="2026-01-05", seller_name="A", buyer_name="B"
        )
    )
    missing = {i.field for i in v.issues if i.code == "missing_field"}
    assert missing == {"shipping_to"}
    assert not any(i.code == "invalid_document_type" for i in v.issues)


def test_unknown_type_without_config_is_flagged():
    v = validate(_ex("delivery_note"))
    assert any(i.code == "invalid_document_type" for i in v.issues)


def test_keyword_detection_prefers_specific_custom_types(custom_types):
    assert custom_types.detect("SEVK İRSALİYESİ No: 1") == "delivery_note"
    assert custom_types.detect("PROFORMA INVOICE") == "proforma_invoice"
    assert custom_types.detect("COMMERCIAL INVOICE") == "commercial_invoice"
    assert custom_types.detect("nothing") is None


def test_builtin_type_can_be_overridden():
    types = parse('[[tur]]\nkod = "commercial_invoice"\nzorunlu = ["document_number"]\n')
    inv = next(d for d in types if d.code == "commercial_invoice")
    assert inv.required == ("document_number",) and inv.label == "Ticari fatura" and inv.totals_check


@pytest.mark.parametrize(
    "text, message",
    [
        ('[[tur]]\nkod = "X"\nad = "a"\n', "küçük harf"),
        ('[[tur]]\nkod = "abc"\n', "'ad'"),
        ('[[tur]]\nkod = "abc"\nad = "a"\nzorunlu = ["fiyat"]\n', "bilinmeyen alan"),
        ('[[tur]]\nkod = "abc"\nad = "a"\nrenk = "mavi"\n', "bilinmeyen anahtar"),
        ('[[tur]]\nkod = "abc"\nad = "a"\ntoplam_kontrolu = "evet"\n', "true veya false"),
        ("[[tur]\n", "okunamadı"),
    ],
)
def test_invalid_config_gives_a_clear_error(text, message):
    with pytest.raises(DocTypeConfigError, match=message):
        parse(text)


def test_missing_file_is_an_error(tmp_path):
    with pytest.raises(DocTypeConfigError, match="bulunamadı"):
        doctypes.Registry().load(tmp_path / "yok.toml")
