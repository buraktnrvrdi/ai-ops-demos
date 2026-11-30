from datetime import date

import pytest

from docproc.schemas import Extraction, LineItem, NumField, StrField
from docproc.validation import PENALTY_CAP, validate

TODAY = date(2026, 11, 27)


def S(v, c=0.95):
    return StrField(value=v, confidence=c)


def N(v, c=0.95):
    return NumField(value=v, confidence=c)


def item(qty=10.0, price=5.0, total=None, hs="1509.20"):
    return LineItem(
        description=S("Olive oil"),
        hs_code=S(hs),
        quantity=N(qty),
        unit=S("pcs"),
        unit_price=N(price),
        total=N(qty * price if total is None else total),
    )


def good(**overrides) -> Extraction:
    data = dict(
        document_type=S("commercial_invoice"),
        document_number=S("INV-1"),
        issue_date=S("2026-03-01"),
        seller_name=S("Rhein Feinkost GmbH"),
        seller_tax_id=S("DE999000111"),
        buyer_name=S("Marmara Gıda İthalat A.Ş."),
        buyer_tax_id=S("9990001001"),
        currency=S("EUR"),
        incoterms=S("FOB"),
        items=[item(10, 5.0), item(20, 2.5)],
        gross_weight_kg=N(120.0),
        net_weight_kg=N(100.0),
        package_count=N(12.0),
        subtotal=N(100.0),
        vat_amount=N(19.0),
        total_amount=N(119.0),
        payment_due_date=S("2026-04-01"),
        shipping_from=S("Hamburg"),
        shipping_to=S("Mersin"),
    )
    data.update(overrides)
    return Extraction(**data)


def codes(v):
    return {i.code for i in v.issues}


def test_clean_document_passes_without_review():
    v = validate(good(), today=TODAY)
    assert v.issues == [] and not v.needs_review and v.overall_confidence > 0.9


def test_subtotal_mismatch_flagged_and_confidence_capped():
    v = validate(good(subtotal=N(160.0), total_amount=N(179.0)), today=TODAY)
    assert "subtotal_mismatch" in codes(v)
    assert v.needs_review and "subtotal" in v.review_fields
    assert v.extraction.subtotal.confidence <= PENALTY_CAP


def test_confident_wrong_total_still_goes_to_review():
    v = validate(good(total_amount=N(999.0, 0.99)), today=TODAY)
    assert "grand_total_mismatch" in codes(v) and v.needs_review


def test_line_total_mismatch():
    v = validate(good(items=[item(10, 5.0, total=51.0), item(20, 2.5)]), today=TODAY)
    assert "line_total_mismatch" in codes(v)
    assert "items[0].total" in v.review_fields


def test_small_rounding_difference_is_tolerated():
    v = validate(good(subtotal=N(100.03), total_amount=N(119.03)), today=TODAY)
    assert "subtotal_mismatch" not in codes(v)


@pytest.mark.parametrize("bad", ["2026-13-40", "15/03/2026", "yesterday"])
def test_invalid_issue_date(bad):
    assert "invalid_date" in codes(validate(good(issue_date=S(bad)), today=TODAY))


def test_future_date_flagged():
    assert "future_date" in codes(validate(good(issue_date=S("2027-06-01")), today=TODAY))


def test_due_date_before_issue_date():
    v = validate(good(payment_due_date=S("2026-02-01")), today=TODAY)
    assert "due_before_issue" in codes(v)


@pytest.mark.parametrize("cur", ["EURO", "XXX", "tl"])
def test_invalid_currency(cur):
    assert "invalid_currency" in codes(validate(good(currency=S(cur)), today=TODAY))


def test_lowercase_iso_currency_is_accepted():
    assert "invalid_currency" not in codes(validate(good(currency=S("eur")), today=TODAY))


def test_duplicate_document_detected_via_callback():
    seen = {("INV-1", "Rhein Feinkost GmbH")}
    v = validate(good(), is_duplicate=lambda n, s: (n, s) in seen, today=TODAY)
    assert "duplicate_document" in codes(v) and v.needs_review


def test_same_number_other_seller_is_not_duplicate():
    seen = {("INV-1", "Someone Else Ltd")}
    v = validate(good(), is_duplicate=lambda n, s: (n, s) in seen, today=TODAY)
    assert "duplicate_document" not in codes(v)


@pytest.mark.parametrize("hs", ["1509.20", "0802.22.00", "150920", "19021900"])
def test_valid_hs_formats(hs):
    assert "invalid_hs_code" not in codes(
        validate(
            good(items=[item(hs=hs)], subtotal=N(50.0), total_amount=N(69.0), vat_amount=N(19.0)),
            today=TODAY,
        )
    )


@pytest.mark.parametrize("hs", ["15-09-20", "ABC", "12.34", "1509.2"])
def test_invalid_hs_formats(hs):
    v = validate(
        good(items=[item(hs=hs)], subtotal=N(50.0), total_amount=N(69.0), vat_amount=N(19.0)),
        today=TODAY,
    )
    assert "invalid_hs_code" in codes(v)


def test_missing_required_field():
    v = validate(good(incoterms=S(None, 0.0)), today=TODAY)
    assert "missing_field" in codes(v) and "incoterms" in v.review_fields


def test_missing_items():
    assert "missing_items" in codes(validate(good(items=[]), today=TODAY))


def test_low_confidence_field_goes_to_review_without_issue():
    v = validate(good(buyer_name=S("Marmara Gıda", 0.55)), today=TODAY)
    assert v.issues == [] and v.review_fields == ["buyer_name"] and v.needs_review


def test_implausible_vat_rate():
    v = validate(good(vat_amount=N(33.0), total_amount=N(133.0)), today=TODAY)
    assert "implausible_vat" in codes(v)


def test_net_weight_above_gross_weight():
    v = validate(good(net_weight_kg=N(150.0)), today=TODAY)
    assert "net_exceeds_gross" in codes(v)


def test_packing_list_does_not_need_prices():
    pl = good(
        document_type=S("packing_list"),
        currency=S(None, 0.0), incoterms=S(None, 0.0), seller_tax_id=S(None, 0.0),
        subtotal=N(None, 0.0), vat_amount=N(None, 0.0), total_amount=N(None, 0.0),
        payment_due_date=S(None, 0.0),
        items=[LineItem(description=S("Oil"), hs_code=S("1509.20"), quantity=N(5.0), unit=S("pcs"),
                        unit_price=N(None, 0.0), total=N(None, 0.0))],
    )  # fmt: skip
    v = validate(pl, today=TODAY)
    assert v.issues == [] and not v.needs_review


def test_unknown_document_type():
    assert "invalid_document_type" in codes(validate(good(document_type=S("receipt")), today=TODAY))


def test_validation_does_not_mutate_input():
    ex = good(subtotal=N(160.0))
    validate(ex, today=TODAY)
    assert ex.subtotal.confidence == 0.95


# -- kaynak güvencesi: taranmış belge ve metin katmanı -----------------------------------------
SOURCE = (
    "Exporter: Polska Mleczarnia Sp. z o.o.\nImporter: Marmara Gıda İthalat A.Ş.\n"
    "No INV-1 DE999000111 9990001001 From Hamburg To Mersin\n1 Olive oil 10 pcs 5.00 50.00\n"
    "2 Olive oil 20 pcs 2.50 50.00\nSubtotal 100.00 VAT 19.00 Total 119.00"
)  # tutarlar da metinde geçmeli: tutarlar artık kaynak metne karşı denetlenir


def test_text_source_value_present_in_text_passes():
    ex = good(seller_name=S("Polska Mleczarnia Sp. z o.o."))
    r = validate(ex, today=TODAY, source="text", source_text=SOURCE)
    assert not [i for i in r.issues if i.code == "not_in_source"]


def test_text_source_ignores_line_breaks_case_and_accents():
    ex = good(seller_name=S("POLSKA MLECZARNIA\nSp. z o.o."), buyer_name=S("Marmara Gida Ithalat A.S."))
    r = validate(ex, today=TODAY, source="text", source_text=SOURCE)
    assert not [i for i in r.issues if i.code == "not_in_source"]


def test_text_source_altered_value_is_flagged():
    ex = good(seller_name=S("Polska Mleczarnia Sp: z o.o."))  # Sp. -> Sp:
    r = validate(ex, today=TODAY, source="text", source_text=SOURCE)
    assert [i.field for i in r.issues if i.code == "not_in_source"] == ["seller_name"]
    assert r.needs_review
    assert r.extraction.seller_name.confidence <= PENALTY_CAP


def test_text_source_flags_item_description_missing_from_text():
    ex = good(items=[item()])
    r = validate(ex, today=TODAY, source="text", source_text=SOURCE.replace("Olive oil", "Sugar"))
    assert "items[0].description" in [i.field for i in r.issues if i.code == "not_in_source"]


def test_no_source_text_skips_grounding():
    r = validate(good(), today=TODAY, source="text", source_text=None)
    assert not [i for i in r.issues if i.code == "not_in_source"]


def test_scanned_document_free_text_always_goes_to_review():
    r = validate(good(), today=TODAY, source="vision")
    flagged = {i.field for i in r.issues if i.code == "ocr_unverified"}
    assert {"seller_name", "buyer_name", "document_number", "items[0].description"} <= flagged
    assert r.needs_review


def test_scanned_document_closed_set_fields_not_flagged():
    r = validate(good(), today=TODAY, source="vision")
    flagged = {i.field for i in r.issues if i.code == "ocr_unverified"}
    assert not flagged & {"document_type", "currency", "incoterms"}


def test_clean_text_document_still_auto_approves():
    assert not validate(good(), today=TODAY).needs_review
