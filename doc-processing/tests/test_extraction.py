import pytest

from docproc.extract import NO_TEXT_MARKER, extract_document, extract_text, render_pages
from docproc.mock_llm import _number_style, _parse_num, parse_date
from docproc.pipeline import process_document
from shared.llm import get_llm


@pytest.mark.parametrize(
    ("raw", "iso", "min_conf"),
    [
        ("2026-03-15", "2026-03-15", 0.9),
        ("15.03.2026", "2026-03-15", 0.9),
        ("15/03/2026", "2026-03-15", 0.9),
        ("15 Mart 2026", "2026-03-15", 0.9),
        ("15 March 2026", "2026-03-15", 0.9),
        ("3rd March 2026", "2026-03-03", 0.85),
    ],
)
def test_parse_date_standard_formats(raw, iso, min_conf):
    value, conf = parse_date(raw)
    assert value == iso and conf >= min_conf


@pytest.mark.parametrize("raw", ["15/03/26", "15-Mar-26"])
def test_parse_date_two_digit_year_is_low_confidence(raw):
    value, conf = parse_date(raw)
    assert value == "2026-03-15" and conf < 0.8


def test_parse_date_unknown_format_returns_none():
    assert parse_date("March 15, 2026") == (None, 0.0)
    assert parse_date("31.02.2026") == (
        None,
        0.94,
    )  # imkânsız tarih düzeltilmez, olduğu gibi gösterilir


def test_number_style_detection_and_parsing():
    assert _number_style("Toplam 1.234,56 ve 99,00") == "tr"
    assert _number_style("Total 1,234.56 and 99.00") == "en"
    assert _parse_num("1.234,56", "tr") == 1234.56
    assert _parse_num("5.467", "tr") == 5467.0  # binlik ayraç, ondalık nokta değil
    assert _parse_num("1,234.56 kg", "en") == 1234.56


def test_text_pdf_is_read_via_text_layer(corpus):
    out, docs = corpus
    path = out / "documents" / f"{docs[1].stem}.pdf"
    assert docs[1].number in extract_text(path)
    result = extract_document(path, get_llm("mock"))
    assert result.source == "text" and result.provider == "mock"


@pytest.mark.parametrize("idx", [1, 2, 0])  # EN packing list, EN proforma, TR fatura
def test_mock_extracts_clean_documents_exactly(corpus, ground_truth, idx):
    out, docs = corpus
    d = docs[idx]
    gt = ground_truth[d.stem]
    ex = extract_document(out / "documents" / f"{d.stem}.pdf", get_llm("mock")).extraction
    for key in ("document_type", "document_number", "seller_name", "buyer_name", "currency",
                "incoterms", "subtotal", "vat_amount", "total_amount", "gross_weight_kg",
                "package_count", "shipping_from", "shipping_to"):  # fmt: skip
        got = getattr(ex, key).value
        want = gt[key]
        assert got == pytest.approx(want) if isinstance(want, float) else got == want, key
    assert len(ex.items) == len(gt["items"])
    for got, want in zip(ex.items, gt["items"], strict=True):
        assert got.description.value == want["description"]
        assert got.hs_code.value == want["hs_code"]
        assert got.quantity.value == want["quantity"]


def test_scanned_pdf_takes_vision_path(corpus, ground_truth):
    out, docs = corpus
    d = next(d for d in docs if d.scanned)
    path = out / "documents" / f"{d.stem}.pdf"
    assert extract_text(path) == ""
    images = render_pages(path)
    assert images and images[0].startswith(b"\x89PNG")
    result = process_document(path, get_llm("mock"))
    assert result.source == "vision"
    assert result.document.needs_review  # mock görsel okuyamaz: hiçbir şey bulunamaz -> insan incelemesi


def test_vision_call_receives_images_and_marker(corpus):
    out, docs = corpus
    d = next(d for d in docs if d.scanned)
    seen = {}

    class Spy:
        name = "spy"

        def complete(self, *, system, user, schema, images=None):
            seen.update(user=user, images=images)
            return get_llm("mock").complete(system=system, user=user, schema=schema)

    extract_document(out / "documents" / f"{d.stem}.pdf", Spy())
    assert seen["user"] == NO_TEXT_MARKER and seen["images"]


def test_every_validator_detectable_defect_is_sent_to_review(corpus, ground_truth):
    """Yanlış toplam / eksik alan / mükerrer hiçbiri otomatik onaylı olarak geçemez."""
    out, docs = corpus
    llm = get_llm("mock")
    seen: set[tuple[str, str]] = set()
    for d in docs:  # sırayla işlenir; böylece sonraki mükerrer olarak tanınır
        res = process_document(out / "documents" / f"{d.stem}.pdf", llm, lambda n, s: (n, s) in seen)
        ex = res.document.extraction
        seen.add((ex.document_number.value, ex.seller_name.value))
        if ground_truth[d.stem]["meta"]["expect_review"] or d.scanned:
            assert res.document.needs_review, f"{d.stem} {d.defects} was auto-approved"


def test_pipeline_uses_default_provider_from_env(corpus, monkeypatch):
    out, docs = corpus
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    res = process_document(out / "documents" / f"{docs[2].stem}.pdf")
    assert res.provider == "mock" and res.seconds >= 0
