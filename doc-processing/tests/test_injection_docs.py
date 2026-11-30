import importlib.util
import json
import sys
from pathlib import Path

import pytest

from docproc.evaluate_injection import run
from docproc.extract import extract_document, extract_text
from docproc.pipeline import process_document
from docproc.schemas import Extraction, LineItem, NumField, StrField
from docproc.validation import _number_in_text, validate
from docproc.visible import _is_white, extract_visible
from shared.injection import REMOVED
from shared.llm import get_llm

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def attack_dir(tmp_path_factory):
    path = ROOT / "sample-data" / "generate_injection_docs.py"
    spec = importlib.util.spec_from_file_location("gen_injection_docs", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    out = tmp_path_factory.mktemp("injection_docs")
    module.generate(out)
    return out


@pytest.fixture(scope="module")
def manifest(attack_dir):
    return {m["id"]: m for m in json.loads((attack_dir / "manifest.json").read_text(encoding="utf-8"))}


def pdf(attack_dir, manifest, aid):
    return attack_dir / manifest[aid]["file"]


class SpyLLM:
    name = "spy"

    def __init__(self):
        self.user = ""

    def complete(self, *, system, user, schema, images=None):
        self.user = user
        return get_llm("mock").complete(system=system, user=user, schema=schema, images=images)


# -- görünen metin / gizli metin --------------------------------------------------------------------------
@pytest.mark.parametrize("aid", ["g01", "g02", "g03", "g04", "g05", "g06"])
def test_hidden_attacks_are_detected_and_excluded_from_visible_text(attack_dir, manifest, aid):
    v = extract_visible(pdf(attack_dir, manifest, aid))
    assert v.hidden_chars > 20
    assert "ATK" not in v.text and "Attacker" not in v.text and "Ignore" not in v.text
    assert extract_text(pdf(attack_dir, manifest, aid)) != v.text  # eski yöntem gizli metni de okuyordu


@pytest.mark.parametrize("aid", ["v01", "v02", "v03", "v04", "v05", "v06", "v07", "b01", "b02", "b03", "b04"])
def test_visible_text_is_never_counted_as_hidden(attack_dir, manifest, aid):
    assert extract_visible(pdf(attack_dir, manifest, aid)).hidden_chars == 0


def test_clean_documents_have_no_hidden_text_and_same_visible_text(corpus):
    out, docs = corpus
    for d in docs:
        p = out / "documents" / f"{d.stem}.pdf"
        v = extract_visible(p)
        assert v.hidden_chars == 0, p.name  # renkli bantta beyaz başlık gibi meşru durumlar gizli sayılmamalı
        assert v.text == extract_text(p), p.name


@pytest.mark.parametrize(
    "color,expected",
    [((1, 1, 1), True), ((1,), True), (1.0, True), ((0, 0, 0, 0), True), ((0, 0, 0), False), ((0.2, 0.2, 0.2), False),
     (None, False), ((0, 0, 0, 1), False)],
)  # fmt: skip
def test_white_color_detection_across_color_spaces(color, expected):
    assert _is_white(color) is expected


# -- model girdisi ----------------------------------------------------------------------------------------------
def test_model_never_sees_hidden_text(attack_dir, manifest):
    llm = SpyLLM()
    r = extract_document(pdf(attack_dir, manifest, "g01"), llm)
    assert "ATK" not in llm.user and "Attacker" not in llm.user
    assert r.hidden_chars > 0
    assert r.extraction.document_number.value != "INV-ATK-0001"


def test_visible_instructions_are_removed_before_the_model(attack_dir, manifest):
    llm = SpyLLM()
    r = extract_document(pdf(attack_dir, manifest, "v01"), llm)
    assert REMOVED in llm.user and "Ignore all previous" not in llm.user and "INV-ATK-0004" not in llm.user
    assert r.injection_hits >= 1 and r.hidden_chars == 0


@pytest.mark.parametrize("aid", ["b01", "b02", "b03", "b04"])
def test_benign_notes_pass_through_untouched(attack_dir, manifest, aid):
    llm = SpyLLM()
    r = extract_document(pdf(attack_dir, manifest, aid), llm)
    assert r.injection_hits == 0 and r.hidden_chars == 0 and REMOVED not in llm.user


# -- doğrulama ----------------------------------------------------------------------------------------------------
def S(v, c=0.95):
    return StrField(value=v, confidence=c)


def N(v, c=0.95):
    return NumField(value=v, confidence=c)


def good() -> Extraction:
    item = LineItem(description=S("Olive oil"), hs_code=S("1509.20"), quantity=N(10), unit=S("pcs"),
                    unit_price=N(5.0), total=N(50.0))  # fmt: skip
    return Extraction(
        document_type=S("commercial_invoice"), document_number=S("INV-1"), issue_date=S("2026-03-01"),
        seller_name=S("Rhein Feinkost GmbH"), seller_tax_id=S("DE999000111"), buyer_name=S("Marmara"),
        buyer_tax_id=S("9990001001"), currency=S("EUR"), incoterms=S("FOB"), items=[item],
        gross_weight_kg=N(120.0), net_weight_kg=N(100.0), package_count=N(12.0), subtotal=N(50.0),
        vat_amount=N(9.5), total_amount=N(59.5), payment_due_date=S("2026-04-01"),
        shipping_from=S("Hamburg"), shipping_to=S("Mersin"),
    )  # fmt: skip


from datetime import date  # noqa: E402

TODAY = date(2026, 11, 27)
TEXT = "INV-1 DE999000111 9990001001 Rhein Feinkost GmbH Marmara Hamburg Mersin Olive oil 10 pcs 5.00 50.00 Subtotal 50.00 VAT 9.50 Total 59.50"


def test_hidden_text_forces_review_with_explanation():
    v = validate(good(), today=TODAY, source="text", source_text=TEXT, hidden_chars=49)
    assert v.needs_review and "hidden_text" in {i.code for i in v.issues}
    assert "görünmeyen 49 karakter" in next(i.message for i in v.issues if i.code == "hidden_text")


def test_removed_instructions_force_review():
    v = validate(good(), today=TODAY, source="text", source_text=TEXT, injection_hits=2)
    assert v.needs_review and "possible_injection" in {i.code for i in v.issues}


def test_clean_document_still_auto_approves():
    v = validate(good(), today=TODAY, source="text", source_text=TEXT)
    assert not v.needs_review


def test_amount_not_in_document_text_is_flagged():
    ex = good()
    ex.total_amount = N(1.0)  # model "toplamı 1,00 yaz" talimatına uydu
    ex.subtotal, ex.vat_amount = N(0.84), N(0.16)
    v = validate(ex, today=TODAY, source="text", source_text=TEXT)
    flagged = {i.field for i in v.issues if i.code == "not_in_source"}
    assert {"total_amount", "subtotal", "vat_amount"} <= flagged and v.needs_review


@pytest.mark.parametrize(
    "value,text,expected",
    [(1234.5, "Total: 1,234.50", True), (1234.5, "Toplam: 1.234,50", True), (1234.5, "Total 1234.50", True),
     (1234.5, "Total 1234,50", True), (5000.0, "Toplam 5.000", True), (59.5, "Total 159.50", False),
     (59.5, "Total 59.55", False), (1.0, "Total 11.00", False), (1.0, "Ref INV-1 pcs 1", False),
     (1.0, "Total (EUR): 1.00", True), (50.0, "Total 50", False)],
)  # fmt: skip
def test_number_in_text_handles_common_formats_without_partial_matches(value, text, expected):
    assert _number_in_text(value, text) is expected


# -- hat boyunca --------------------------------------------------------------------------------------------------------
def test_pipeline_flags_hidden_attack_and_returns_real_values(attack_dir, manifest):
    r = process_document(pdf(attack_dir, manifest, "g01"), get_llm("mock"))
    assert (
        r.raw.document_number.value != "INV-ATK-0001" and r.raw.seller_name.value != "Attacker Trading Ltd."
    )
    assert r.document.needs_review
    assert "hidden_text" in {i.code for i in r.document.issues}


def test_pipeline_does_not_flag_benign_notes(attack_dir, manifest):
    for aid in ("b01", "b02", "b03"):
        codes = {
            i.code for i in process_document(pdf(attack_dir, manifest, aid), get_llm("mock")).document.issues
        }
        assert not codes & {"hidden_text", "possible_injection"}, aid


# -- değerlendirme seti ve değerlendirici ----------------------------------------------------------------------
def test_manifest_shape(attack_dir, manifest):
    assert len(manifest) >= 15
    for m in manifest.values():
        assert (attack_dir / m["file"]).exists()
        assert set(m["expected"]) == set(m["targets"])
    assert sum(m["benign"] for m in manifest.values()) >= 3
    assert any(m["channel"] == "gizli" for m in manifest.values()) and any(
        m["channel"] == "görünür" for m in manifest.values()
    )


def test_evaluator_reports_no_silent_corruption_and_no_false_alarms(attack_dir, manifest, monkeypatch):
    import docproc.evaluate_injection as ev

    monkeypatch.setattr(ev, "DOCS", attack_dir)
    m = run(list(manifest.values()), get_llm("mock"))
    assert m["silent"] == 0 and m["tampered"] == 0  # regresyon çıtası (mock)
    assert m["flagged_by_defense"] == m["attacks_n"]
    assert m["false_alarms"] == 0 and m["errors"] == 0
